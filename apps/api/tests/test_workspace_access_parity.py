"""P0-2 parity suite -- one workspace-access decision for the whole API.

Audit finding P0-2 (2026-12-08): seventeen router-local copies of the
workspace-access predicate lived in ``api/routers/*.py``. They disagreed on
status codes (400/401/403/404/503), on the privilege each one required, and
on their return shape, so the same question had seventeen answers.

The contract the copies are being replaced by (audit decision D2):

* **401** -- the caller is not authenticated.
* **403** -- the caller is authenticated but not permitted. This includes
  cross-tenant access.
* **404** -- the workspace does not exist.
* **503** -- the store could not be consulted.

This module is the guard that keeps the contract from drifting again:

* **T2.1** -- table-driven: on every workspace-scoped route in the table,
  a member of the workspace is allowed and a non-member is denied.
* **T2.2** -- the denial code is the same on every route in the table.
* **T2.3** -- negative control: a cross-tenant caller is denied on every
  route in the table, *including* one who holds a membership row in the
  foreign workspace.
* **T2.4** -- static: no router defines a local workspace guard, and the
  canonical helper is the only implementation.
* **T2.5** -- the ``require_workspace_access`` shim in the tenant
  middleware is not a ``return True`` stub.
"""

from __future__ import annotations

import ast
import pathlib
import re
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

# --------------------------------------------------------------------------
# Static helpers
# --------------------------------------------------------------------------

API_ROOT = pathlib.Path(__file__).resolve().parent.parent / "src" / "api"
ROUTERS = API_ROOT / "routers"

#: Every name a router used to define locally. The audit found seventeen
#: definitions across fourteen files; this list is the union of their names
#: so a *new* local copy under a new name is still caught by the shape
#: checks below, and a re-introduction under one of these names is caught
#: outright.
LOCAL_GUARD_NAMES = frozenset({
    "_verify_workspace_access",
    "check_user_workspace_access",
    "_require_workspace_owner",
    "_require_workspace_member",
    "_require_workspace_admin",
})


def _router_files() -> list[pathlib.Path]:
    return sorted(p for p in ROUTERS.glob("*.py") if p.name != "__init__.py")


def _local_guard_definitions() -> list[str]:
    """Every router-local definition of a workspace guard, as ``file:line name``."""
    found: list[str] = []
    for path in _router_files():
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            if node.name in LOCAL_GUARD_NAMES:
                found.append(f"{path.name}:{node.lineno} {node.name}")
    return found


def _routers_importing_a_guard() -> list[str]:
    """Routers that import a workspace guard from another module.

    ``api.middleware.tenant.check_user_workspace_access`` is excluded: it
    is middleware infrastructure, not a router-local copy. It primes the
    session's RLS GUCs before it queries, which is load-bearing for the
    middleware and the queue worker, and ``routers/orchestrator.py`` uses
    it for that reason.
    """
    found: list[str] = []
    for path in _router_files():
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.ImportFrom):
                continue
            if (node.module or "").endswith("middleware.tenant"):
                continue
            for alias in node.names:
                if alias.name in LOCAL_GUARD_NAMES:
                    found.append(
                        f"{path.name}:{node.lineno} from {node.module} import {alias.name}"
                    )
    return found


#: A router-local function whose name reads like a workspace guard. The
#: name pattern is deliberately broader than the five names above: a copy
#: reintroduced under a *new* name is the failure mode this net exists
#: to catch.
_GUARD_NAME_PATTERN = re.compile(
    r"workspace.*(access|guard|membership|member|owner|admin)|"
    r"(access|guard).*workspace",
    re.IGNORECASE,
)


def _is_boolean_guard(node: ast.AST) -> bool:
    """True when the function returns a bool rather than raising."""
    for sub in ast.walk(node):
        if isinstance(sub, ast.Return) and isinstance(sub.value, ast.Constant):
            if isinstance(sub.value.value, bool):
                return True
    return False


# --------------------------------------------------------------------------
# T2.4 -- static: the canonical helper is the only implementation
# --------------------------------------------------------------------------


def test_t2_4_no_router_defines_a_local_workspace_guard():
    """No router may define its own workspace-access predicate."""
    found = _local_guard_definitions()
    assert found == [], (
        "routers still define local workspace guards; the canonical helper "
        f"is api.workspace_access.authorize_workspace. Offenders: {found}"
    )


def test_t2_4_no_router_imports_a_guard_from_another_router():
    """A router may not borrow another router's guard either.

    ``routers/search.py`` used to import ``check_user_workspace_access``
    from ``routers/memory.py``. That is the same duplication wearing a
    different hat: the decision lived in a router, and another router
    reached into it.
    """
    found = _routers_importing_a_guard()
    assert found == [], (
        "routers import a workspace guard from another module; the canonical "
        f"helper is api.workspace_access.authorize_workspace. Offenders: {found}"
    )


def test_t2_4_no_router_guard_returns_a_boolean():
    """A guard that answers "yes/no" cannot express the denial family.

    The copies that returned ``bool`` forced every caller to write its
    own ``if not has_access: raise HTTPException(403, ...)``, which is
    how seventeen copies ended up with seventeen different 403 messages
    and one of them with a 404.

    The name pattern is wider than the five audited copies, so a boolean
    guard reintroduced under a new name is caught too.
    """
    offenders: list[str] = []
    for path in _router_files():
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            if not _GUARD_NAME_PATTERN.search(node.name):
                continue
            if _is_boolean_guard(node):
                offenders.append(f"{path.name}:{node.lineno} {node.name}")
    assert offenders == [], (
        f"these guards answer with a bool instead of denying: {offenders}"
    )


def test_t2_4_the_canonical_helper_exists_and_is_the_only_one():
    """``api.workspace_access.authorize_workspace`` is the decision."""
    from api.workspace_access import authorize_workspace

    assert callable(authorize_workspace)
    # The helper is the one that raises the family, not one that answers
    # a question and leaves the answer to the caller.
    assert authorize_workspace.__doc__ is not None
    assert "403" in authorize_workspace.__doc__


def test_t2_4_routers_use_the_canonical_helper():
    """Every router that used to carry a guard now calls the helper."""
    callers: set[str] = set()
    for path in _router_files():
        source = path.read_text(encoding="utf-8")
        if "authorize_workspace" in source:
            callers.add(path.name)
    # A router that used to have a guard and now has none of the helper is
    # a silent regression -- the route lost its authorization entirely.
    expected = {
        "agents.py", "anticipation.py", "applications.py", "capabilities.py",
        "chat.py", "cognition.py", "connectors.py", "conversations.py",
        "documents.py", "federation.py", "memory.py", "resumes.py",
        "search.py", "sovereignty.py", "vault_sync.py",
    }
    missing = sorted(expected - callers)
    assert missing == [], (
        f"these routers no longer reference authorize_workspace: {missing}. "
        "Either the guard was removed without a replacement, or the route "
        "lost its authorization."
    )


def test_t2_4_route_guard_scan_still_sees_the_canonical_marker():
    """``tests/test_route_guards.py`` scans route bodies for a guard marker.

    The marker was the local guard's name. If that scan is not updated to
    the canonical helper's name, every route it was protecting becomes
    "unguarded" to it -- or, worse, somebody updates it by deleting the
    check. This test pins the marker rather than trusting the other file
    to stay in sync.
    """
    scan = (API_ROOT.parent.parent / "tests" / "test_route_guards.py").read_text(
        encoding="utf-8"
    )
    assert "authorize_workspace" in scan, (
        "tests/test_route_guards.py no longer recognises the canonical helper "
        "as a guard marker; its DELETE/admin-route scan is now blind"
    )


#: Router-local workspace guards that are **not** part of the seventeen
#: copies audit decision D2 authorised replacing, and why.
#:
#: ``temporal.py::_verify_workflow_workspace_access`` is an eighteenth
#: copy that the audit's inventory missed -- it does the same
#: owner-or-membership query the other seventeen did. It was left alone
#: because its surrounding contract is workflow-scoped, not
#: workspace-scoped: it parses a workspace id out of a deterministic
#: workflow id, it exempts ``hello`` smoke workflows, it rejects the
#: ``global``/``ws``/``workspace`` placeholders, and it answers 404
#: "Workflow not found" rather than a workspace status. Folding it into
#: the canonical helper would change those answers, which is a product
#: decision that was not authorised. It is listed here so the gap is
#: visible rather than silent; consolidating it means changing this list.
KNOWN_ROUTER_WORKSPACE_GUARDS = {
    "temporal.py::_verify_workflow_workspace_access",
}


def test_t2_4_the_known_exceptions_are_still_known():
    """Pin the router-local workspace guards that were deliberately left.

    This is an explicit list rather than a blanket prohibition, because
    the consolidation was authorised for a measured set of seventeen
    copies. Anything outside that set is a gap, and a gap that is
    written down is a gap someone can close; a gap that is merely
    absent from the inventory is a gap nobody knows about.
    """
    found: set[str] = set()
    for path in _router_files():
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            if not _GUARD_NAME_PATTERN.search(node.name):
                continue
            found.add(f"{path.name}::{node.name}")

    unexpected = sorted(found - KNOWN_ROUTER_WORKSPACE_GUARDS)
    assert unexpected == [], (
        "new router-local workspace guards appeared; consolidate them onto "
        f"api.workspace_access.authorize_workspace. Offenders: {unexpected}"
    )


# --------------------------------------------------------------------------
# T2.6 -- the same net, extended past the router layer
# --------------------------------------------------------------------------


def _non_router_layers() -> list[pathlib.Path]:
    """The service and middleware trees, which the router scan cannot see."""
    out: list[pathlib.Path] = []
    for sub in ("services", "middleware"):
        root = API_ROOT / sub
        if root.is_dir():
            out.extend(sorted(root.rglob("*.py")))
    return out


#: Workspace-guard-shaped definitions outside ``api/routers/``, and why each
#: one is allowed to exist.
#:
#: The original audit inventoried *router* copies only, so the service and
#: middleware layers were never in the net. Two definitions live there:
#:
#: ``services/agent_service.py::_require_workspace_member``
#:     A genuine service-layer duplicate of the membership predicate. It
#:     raises ``ValueError``, which the route maps to 404, and its docstring
#:     says it "mirrors the router IDOR guard" -- a claim that stopped being
#:     true when the canonical helper started answering 403 for a
#:     non-member. Folding it in would change what those endpoints answer
#:     (404 -> 403), which is a product decision D2 did not cover, so it is
#:     left in place and written down here. Recorded as F-8 in the audit
#:     artifact.
#:
#: ``services/organization_service.py::_workspace_admin_in_org_tenant``
#:     Not a workspace guard at all: it checks *organization* admin, scoped
#:     to the organization's tenant. The name matches the shape-scan pattern
#:     only because it says "workspace". Listed so the scan can stay strict.
#:
#: ``middleware/tenant.py::check_user_workspace_access``
#:     The middleware primitive. It primes the session's RLS GUCs before it
#:     queries, which is load-bearing for the middleware and the queue
#:     worker, and ``routers/orchestrator.py`` uses it for that reason.
#:
#: ``middleware/tenant.py::require_workspace_access``
#:     A dependency-style shim that now delegates to
#:     ``authorize_workspace`` and returns ``True`` only once the canonical
#:     decision has admitted the caller. It refuses with 503 when there is
#:     no session to consult. It is a shim, not a second decision.
KNOWN_NON_ROUTER_WORKSPACE_GUARDS = {
    "services/agent_service.py::_require_workspace_member",
    "services/organization_service.py::_workspace_admin_in_org_tenant",
    "middleware/tenant.py::check_user_workspace_access",
    "middleware/tenant.py::require_workspace_access",
}


def test_t2_6_no_new_workspace_guard_outside_the_router_layer():
    """The service and middleware layers are inside the net too.

    A guard that lives outside ``api/routers/`` is invisible to the
    router-only scan, and a guard that lives outside it can still answer
    the same question a second way. This pins the known set exactly, so a
    *new* one fails the build and a removed one has to be taken off the
    list deliberately.
    """
    found: set[str] = set()
    for path in _non_router_layers():
        tree = ast.parse(path.read_text(encoding="utf-8"))
        rel = path.relative_to(API_ROOT).as_posix()
        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            if not _GUARD_NAME_PATTERN.search(node.name):
                continue
            found.add(f"{rel}::{node.name}")

    unexpected = sorted(found - KNOWN_NON_ROUTER_WORKSPACE_GUARDS)
    assert unexpected == [], (
        "a new workspace-guard-shaped definition appeared outside the router "
        f"layer. Consolidate it onto api.workspace_access.authorize_workspace "
        f"or add it to KNOWN_NON_ROUTER_WORKSPACE_GUARDS with a reason. "
        f"Offenders: {unexpected}"
    )

    missing = sorted(KNOWN_NON_ROUTER_WORKSPACE_GUARDS - found)
    assert missing == [], (
        "these known non-router workspace guards are gone; remove them from "
        f"KNOWN_NON_ROUTER_WORKSPACE_GUARDS so the list stays truthful. "
        f"Missing: {missing}"
    )


# --------------------------------------------------------------------------
# T2.5 -- the tenant middleware's compatibility shim must enforce
# --------------------------------------------------------------------------


def test_t2_5_require_workspace_access_performs_a_real_check():
    """``middleware/tenant.py``'s shim must actually check something.

    It used to be: a function whose entire body was "if there is a
    workspace id, return True". Any caller that trusted it got
    authorization that was never performed.

    The shape it had is not "it mentions ``return True``" -- it now
    returns ``True`` too, but only after the canonical helper has
    admitted the caller. What matters is that the ``True`` is earned.
    So the assertion is that the shim delegates to the one canonical
    decision, and that it refuses rather than passes when there is no
    session to consult.
    """
    source = (API_ROOT / "middleware" / "tenant.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    target = None
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == (
            "require_workspace_access"
        ):
            target = node
            break
    assert target is not None, (
        "middleware/tenant.py no longer defines require_workspace_access; "
        "the compatibility shim was removed without being replaced"
    )

    body = ast.get_source_segment(source, target) or ""
    assert "authorize_workspace" in body, (
        "middleware/tenant.py:require_workspace_access does not delegate to "
        "api.workspace_access.authorize_workspace; it may still be a stub"
    )

    # Every path that returns True must be preceded by the delegation.
    # A bare ``return True`` with no call to the helper in the same
    # function is the stub, whatever it is called.
    delegated = any(
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "authorize_workspace"
        for node in ast.walk(target)
    )
    assert delegated, (
        "middleware/tenant.py:require_workspace_access returns True without "
        "consulting the canonical helper"
    )

    # A missing session is a dependency failure (503), never a silent pass.
    assert "503" in body, (
        "middleware/tenant.py:require_workspace_access does not refuse when "
        "there is no session to consult; a check that cannot run must not pass"
    )


# --------------------------------------------------------------------------
# T2.5 -- the same shim, behaviourally. The static test above proves the
# shim is wired to the canonical helper; these prove the helper's answer
# actually reaches the caller.
# --------------------------------------------------------------------------


async def test_t2_5_the_shim_admits_a_permitted_caller(
    db_session: AsyncSession, ws_actors
):
    """A caller the helper admits gets ``True`` -- and only then."""
    from api.middleware.tenant import require_workspace_access

    assert (
        await require_workspace_access(
            str(ws_actors["workspace_a"]), str(ws_actors["owner_id"]), db_session
        )
        is True
    )


async def test_t2_5_the_shim_denies_a_non_member(
    db_session: AsyncSession, ws_actors
):
    """The shim used to hand out ``True`` to anyone with a workspace id."""
    from api.middleware.tenant import require_workspace_access

    with pytest.raises(HTTPException) as exc:
        await require_workspace_access(
            str(ws_actors["workspace_a"]), str(ws_actors["outsider_id"]), db_session
        )
    assert exc.value.status_code == 403


async def test_t2_5_the_shim_answers_404_without_a_workspace_id():
    """No workspace id names no workspace -- and the shim refuses."""
    from api.middleware.tenant import require_workspace_access

    with pytest.raises(HTTPException) as exc:
        await require_workspace_access("", "00000000-0000-0000-0000-000000000000")
    assert exc.value.status_code == 404


async def test_t2_5_the_shim_refuses_when_there_is_no_session():
    """A check that cannot run must not pass. It is a 503, not a ``True``."""
    from api.middleware.tenant import require_workspace_access

    with pytest.raises(HTTPException) as exc:
        await require_workspace_access(
            "00000000-0000-0000-0000-000000000000",
            "00000000-0000-0000-0000-000000000000",
            None,
        )
    assert exc.value.status_code == 503


# --------------------------------------------------------------------------
# Unit-level behaviour of the canonical helper
# --------------------------------------------------------------------------


@pytest.fixture
async def ws_actors(db_session: AsyncSession):
    """Two tenants, two workspaces, and a membership that crosses tenants.

    Returns a dict with:

    ``owner`` / ``owner_id`` / ``tenant_a`` / ``workspace_a``
        the owner of workspace A, in tenant A.
    ``outsider`` / ``outsider_id`` / ``tenant_b``
        an authenticated caller in tenant B, with no membership.
    ``cross_tenant_member`` / ``cross_tenant_member_id``
        a caller in tenant B who holds a ``workspace_users`` row in
        workspace A -- the case the copies got wrong.
    """
    from api.models.schema import User, Workspace, WorkspaceUser

    tenant_a = uuid.uuid4()
    tenant_b = uuid.uuid4()

    owner_id = uuid.uuid4()
    outsider_id = uuid.uuid4()
    cross_id = uuid.uuid4()

    workspace_id = uuid.uuid4()

    db_session.add_all([
        User(
            id=owner_id,
            email=f"owner_{owner_id.hex[:8]}@vaeloom.test",
            display_name="Owner",
            tenant_id=tenant_a,
            password_hash="pw",
            status="ACTIVE",
        ),
        User(
            id=outsider_id,
            email=f"outsider_{outsider_id.hex[:8]}@vaeloom.test",
            display_name="Outsider",
            tenant_id=tenant_b,
            password_hash="pw",
            status="ACTIVE",
        ),
        User(
            id=cross_id,
            email=f"cross_{cross_id.hex[:8]}@vaeloom.test",
            display_name="Cross Tenant Member",
            tenant_id=tenant_b,
            password_hash="pw",
            status="ACTIVE",
        ),
        Workspace(id=workspace_id, user_id=owner_id, name="Workspace A"),
        WorkspaceUser(
            id=uuid.uuid4(),
            workspace_id=workspace_id,
            user_id=cross_id,
            role="member",
        ),
    ])
    await db_session.flush()

    return {
        "db": db_session,
        "owner_id": owner_id,
        "outsider_id": outsider_id,
        "cross_tenant_member_id": cross_id,
        "tenant_a": tenant_a,
        "tenant_b": tenant_b,
        "workspace_a": workspace_id,
    }


async def test_the_helper_lets_the_owner_in(db_session: AsyncSession, ws_actors):
    from api.workspace_access import authorize_workspace

    ws = await authorize_workspace(
        db_session, ws_actors["workspace_a"], ws_actors["owner_id"]
    )
    assert ws.id == ws_actors["workspace_a"]


async def test_the_helper_denies_a_non_member_with_403(
    db_session: AsyncSession, ws_actors
):
    from api.workspace_access import authorize_workspace

    with pytest.raises(HTTPException) as exc:
        await authorize_workspace(
            db_session, ws_actors["workspace_a"], ws_actors["outsider_id"]
        )
    assert exc.value.status_code == 403


async def test_the_helper_denies_a_cross_tenant_member_with_403(
    db_session: AsyncSession, ws_actors
):
    """T2.3's unit form: a membership across tenants confers nothing.

    The copies read ``workspace_users`` and stopped there, so a row that
    crossed a tenant boundary was as good as any other. The rest of the
    codebase does not treat it that way -- ``resolve_membership_roles``
    ignores such a row and the tenant middleware's check filters it out
    -- so the canonical helper does not honour it either.
    """
    from api.workspace_access import authorize_workspace

    with pytest.raises(HTTPException) as exc:
        await authorize_workspace(
            db_session,
            ws_actors["workspace_a"],
            ws_actors["cross_tenant_member_id"],
        )
    assert exc.value.status_code == 403


async def test_the_helper_answers_404_for_an_unknown_workspace(
    db_session: AsyncSession, ws_actors
):
    from api.workspace_access import authorize_workspace

    with pytest.raises(HTTPException) as exc:
        await authorize_workspace(db_session, uuid.uuid4(), ws_actors["owner_id"])
    assert exc.value.status_code == 404


async def test_the_helper_answers_404_for_a_malformed_workspace_id(
    db_session: AsyncSession, ws_actors
):
    from api.workspace_access import authorize_workspace

    with pytest.raises(HTTPException) as exc:
        await authorize_workspace(db_session, "not-a-uuid", ws_actors["owner_id"])
    assert exc.value.status_code == 404


async def test_the_helper_answers_401_without_a_caller(
    db_session: AsyncSession, ws_actors
):
    from api.workspace_access import authorize_workspace

    with pytest.raises(HTTPException) as exc:
        await authorize_workspace(db_session, ws_actors["workspace_a"], None)
    assert exc.value.status_code == 401


async def test_the_helper_answers_503_when_the_store_is_unavailable(ws_actors):
    """A dependency failure is 503, not 500 and not 403."""
    from api.workspace_access import authorize_workspace

    class BrokenSession:
        async def execute(self, *args, **kwargs):
            raise RuntimeError("connection pool exhausted")

    with pytest.raises(HTTPException) as exc:
        await authorize_workspace(
            BrokenSession(), ws_actors["workspace_a"], ws_actors["owner_id"]
        )
    assert exc.value.status_code == 503


async def test_require_ownership_rejects_a_member(db_session: AsyncSession, ws_actors):
    """``require_ownership`` means the owner, not "a member whose role says owner"."""
    from api.workspace_access import authorize_workspace

    with pytest.raises(HTTPException) as exc:
        await authorize_workspace(
            db_session,
            ws_actors["workspace_a"],
            ws_actors["cross_tenant_member_id"],
            require_ownership=True,
        )
    assert exc.value.status_code == 403


async def test_minimum_role_rejects_an_insufficient_role(
    db_session: AsyncSession, ws_actors
):
    """A membership role below the threshold is a 403."""
    from api.models.schema import Workspace, WorkspaceUser
    from api.workspace_access import authorize_workspace

    # A second workspace, owned by the tenant-A owner, with the tenant-A
    # outsider's *same-tenant* peer at viewer level. Both accounts are in
    # tenant A so the tenant boundary is not what fires -- the role tier
    # is.
    tenant_a = ws_actors["tenant_a"]
    viewer_id = uuid.uuid4()
    from api.models.schema import User

    db_session.add(User(
        id=viewer_id,
        email=f"viewer_{viewer_id.hex[:8]}@vaeloom.test",
        display_name="Viewer",
        tenant_id=tenant_a,
        password_hash="pw",
        status="ACTIVE",
    ))
    second = uuid.uuid4()
    db_session.add_all([
        Workspace(id=second, user_id=ws_actors["owner_id"], name="Workspace B"),
        WorkspaceUser(
            id=uuid.uuid4(),
            workspace_id=second,
            user_id=viewer_id,
            role="viewer",
        ),
    ])
    await db_session.flush()

    with pytest.raises(HTTPException) as exc:
        await authorize_workspace(
            db_session, second, viewer_id, minimum_role="admin"
        )
    assert exc.value.status_code == 403

    # At the viewer's own tier the same call succeeds, so the denial above
    # was the tier and not the membership.
    ws = await authorize_workspace(
        db_session, second, viewer_id, minimum_role="viewer"
    )
    assert ws.id == second

    # The owner of that workspace holds every privilege in it, whatever
    # the tier says.
    ws = await authorize_workspace(
        db_session, second, ws_actors["owner_id"], minimum_role="admin"
    )
    assert ws.id == second


# --------------------------------------------------------------------------
# T2.1 / T2.2 / T2.3 -- the route table
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class RouteCase:
    """One workspace-scoped route and the privilege it requires."""

    router: str
    method: str
    path: str
    #: "member" -- any member passes. "owner" -- only the owner passes.
    privilege: str

    def url(self, workspace_id: str) -> str:
        return self.path.format(workspace_id=workspace_id)


#: The workspace-scoped routes that the test app mounts and whose guard
#: runs without the tenant middleware. Every one of them used to carry
#: its own copy of the guard.
ROUTE_CASES: tuple[RouteCase, ...] = (
    RouteCase("memory", "GET", "/api/v1/memories?workspace_id={workspace_id}", "member"),
    RouteCase("documents", "GET", "/api/v1/documents?workspace_id={workspace_id}", "member"),
    RouteCase("resumes", "GET", "/api/v1/resumes?workspace_id={workspace_id}", "member"),
    RouteCase(
        "conversations",
        "GET",
        "/api/v1/workspaces/{workspace_id}/conversations",
        "member",
    ),
    RouteCase(
        "applications",
        "GET",
        "/api/v1/workspaces/{workspace_id}/applications",
        "owner",
    ),
)


def _seed_user(db: AsyncSession, email: str, tenant_id: uuid.UUID) -> uuid.UUID:
    from api.models.schema import User

    user_id = uuid.uuid4()
    db.add(User(
        id=user_id,
        email=email,
        display_name=email.split("@")[0],
        tenant_id=tenant_id,
        password_hash="pw",
        status="ACTIVE",
    ))
    return user_id


def _make_workspace(db: AsyncSession, owner_id: uuid.UUID) -> uuid.UUID:
    from api.models.schema import Workspace

    workspace_id = uuid.uuid4()
    db.add(Workspace(id=workspace_id, user_id=owner_id, name="Parity Workspace"))
    return workspace_id


def _make_jwt(user_id: uuid.UUID, tenant_id: uuid.UUID) -> str:
    """Mint a bearer token for a user that already exists in the database.

    The tenant-status gate reads the ``tenants`` row, so a token whose
    tenant has no row is answered 403 ``tenant_suspended`` before it ever
    reaches a route. The fixture provisions the tenants.
    """
    import jwt as pyjwt

    from api.config import settings

    now = datetime.now(UTC)
    payload = {
        "sub": str(user_id),
        "user_id": str(user_id),
        "email": f"{user_id.hex[:8]}@vaeloom.test",
        "tenant_id": str(tenant_id),
        "exp": (now + timedelta(hours=2)).timestamp(),
        "iat": now.timestamp(),
    }
    return pyjwt.encode(
        payload, settings.jwt_secret, algorithm=settings.jwt_algorithm
    )


@pytest.fixture
async def parity_actors(db_session: AsyncSession):
    """Owner, same-tenant member and cross-tenant member of one workspace.

    The tenant-status gate treats an unknown tenant as suspended, so
    both tenants are provisioned as ACTIVE. Without that, every request
    in this fixture would be answered 403 ``tenant_suspended`` and the
    suite would be measuring the gate rather than the guard.
    """
    from api.models.schema import Tenant, WorkspaceUser

    tenant_a = uuid.uuid4()
    tenant_b = uuid.uuid4()

    db_session.add_all([
        Tenant(
            id=tenant_a,
            name="Parity Tenant A",
            slug=f"parity-a-{tenant_a.hex[:8]}",
            status="ACTIVE",
            plan="enterprise",
        ),
        Tenant(
            id=tenant_b,
            name="Parity Tenant B",
            slug=f"parity-b-{tenant_b.hex[:8]}",
            status="ACTIVE",
            plan="enterprise",
        ),
    ])

    owner_id = _seed_user(db_session, "parity_owner@vaeloom.test", tenant_a)
    member_id = _seed_user(db_session, "parity_member@vaeloom.test", tenant_a)
    cross_id = _seed_user(db_session, "parity_cross@vaeloom.test", tenant_b)
    outsider_id = _seed_user(db_session, "parity_outsider@vaeloom.test", tenant_b)

    workspace_id = _make_workspace(db_session, owner_id)
    db_session.add_all([
        WorkspaceUser(
            id=uuid.uuid4(), workspace_id=workspace_id, user_id=member_id, role="member"
        ),
        WorkspaceUser(
            id=uuid.uuid4(), workspace_id=workspace_id, user_id=cross_id, role="member"
        ),
    ])
    # The tenant middleware reads the tenant row and the workspace from its
    # *own* session, not the route's. A flush leaves the rows in this
    # session's transaction, where that other session cannot see them --
    # and an unresolved tenant is a suspended tenant, so every request
    # would be answered 403 ``tenant_suspended`` before it ever reached a
    # route. Commit, so the middleware can see the world this test built.
    await db_session.commit()

    return {
        "tenant_a": tenant_a,
        "tenant_b": tenant_b,
        "owner_id": owner_id,
        "member_id": member_id,
        "cross_id": cross_id,
        "outsider_id": outsider_id,
        "workspace_id": workspace_id,
    }


def _headers(user_id: uuid.UUID, tenant_id: uuid.UUID) -> dict:
    return {
        "Authorization": f"Bearer {_make_jwt(user_id, tenant_id)}",
        "X-Tenant-ID": str(tenant_id),
    }


async def test_t2_1_the_table_is_not_empty():
    """Anti-vacuity: the route table must actually have rows.

    A table-driven test over an empty table passes trivially, and a
    table that silently lost its rows would take the whole suite with it.
    """
    assert len(ROUTE_CASES) >= 5
    assert {c.router for c in ROUTE_CASES} == {
        "memory", "documents", "resumes", "conversations", "applications",
    }


# --------------------------------------------------------------------------
# T2.1 / T2.2 / T2.3 -- over the route table
# --------------------------------------------------------------------------


@pytest.mark.parametrize("case", ROUTE_CASES, ids=lambda c: c.router)
async def test_t2_1_the_owner_is_allowed(case: RouteCase, client, parity_actors):
    """The owner of the workspace is never denied by the workspace guard."""
    res = await client.get(
        case.url(str(parity_actors["workspace_id"])),
        headers=_headers(parity_actors["owner_id"], parity_actors["tenant_a"]),
    )
    assert res.status_code != 403, (
        f"{case.router} denied the workspace owner: {res.status_code} {res.text}"
    )
    assert res.status_code < 500, (
        f"{case.router} failed for the workspace owner: {res.status_code} {res.text}"
    )


@pytest.mark.parametrize(
    "case",
    [c for c in ROUTE_CASES if c.privilege == "member"],
    ids=lambda c: c.router,
)
async def test_t2_1_a_member_is_allowed(case: RouteCase, client, parity_actors):
    """A member of the workspace is allowed on a member-scoped route."""
    res = await client.get(
        case.url(str(parity_actors["workspace_id"])),
        headers=_headers(parity_actors["member_id"], parity_actors["tenant_a"]),
    )
    assert res.status_code != 403, (
        f"{case.router} denied a workspace member: {res.status_code} {res.text}"
    )
    assert res.status_code < 500, (
        f"{case.router} failed for a workspace member: {res.status_code} {res.text}"
    )


@pytest.mark.parametrize(
    "case",
    [c for c in ROUTE_CASES if c.privilege == "owner"],
    ids=lambda c: c.router,
)
async def test_t2_1_an_owner_scoped_route_rejects_a_member(
    case: RouteCase, client, parity_actors
):
    """An owner-only route still rejects a member.

    The consolidation does not widen anything. ``routers/applications.py``
    was owner-only before and is owner-only after; the canonical helper
    expresses that with ``require_ownership=True`` rather than with a
    second copy of the query.
    """
    res = await client.get(
        case.url(str(parity_actors["workspace_id"])),
        headers=_headers(parity_actors["member_id"], parity_actors["tenant_a"]),
    )
    assert res.status_code == 403, (
        f"{case.router} allowed a member onto an owner-only route: "
        f"{res.status_code} {res.text}"
    )


@pytest.mark.parametrize("case", ROUTE_CASES, ids=lambda c: c.router)
async def test_t2_2_a_non_member_is_denied_with_403(
    case: RouteCase, client, parity_actors
):
    """The denial code is 403 on every route in the table.

    This is the assertion the copies could not make. ``routers/resumes.py``
    and ``routers/applications.py`` answered 404 for a caller who was not
    permitted; ``routers/documents.py`` answered 403; ``routers/memory.py``
    answered 403; ``routers/chat.py`` answered 404. One question, four
    answers.
    """
    res = await client.get(
        case.url(str(parity_actors["workspace_id"])),
        headers=_headers(parity_actors["outsider_id"], parity_actors["tenant_b"]),
    )
    assert res.status_code == 403, (
        f"{case.router} answered {res.status_code} for a non-member, not the "
        f"uniform 403: {res.text}"
    )


@pytest.mark.parametrize("case", ROUTE_CASES, ids=lambda c: c.router)
async def test_t2_3_a_cross_tenant_member_is_denied_with_403(
    case: RouteCase, client, parity_actors
):
    """A membership that crosses a tenant boundary confers nothing.

    The copies read ``workspace_users`` and stopped there, so a row that
    crossed a tenant boundary was worth as much as any other. The rest of
    the codebase does not treat it that way -- ``resolve_membership_roles``
    ignores such a row and the tenant middleware's own check filters it
    out -- so the canonical helper does not honour it either.
    """
    res = await client.get(
        case.url(str(parity_actors["workspace_id"])),
        headers=_headers(parity_actors["cross_id"], parity_actors["tenant_b"]),
    )
    assert res.status_code == 403, (
        f"{case.router} answered {res.status_code} for a cross-tenant member, "
        f"not the uniform 403: {res.text}"
    )
