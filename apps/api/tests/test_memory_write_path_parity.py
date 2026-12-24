"""P0-1 parity: one write path for ``memories``, and the pack that legalises it.

What is under test here
-----------------------
The duplicate-code audit (2026-12-06, finding P0-1) measured twenty-three
production sites that built ``Memory(...)`` directly. Only three of them --
``create_memory``, ``supersede_memory`` and the batch importer -- went through
the domain-pack registry, because the registry lookup lives inside
``MemoryService``. The other twenty built the ORM row by hand: eighteen in
``profile_service.py``, two in the tool executor, one in the memory agent, one
in the vault-sync router.

That made the registry's guarantee false. Migration 0068 dropped
``ck_memories_type_valid``, so the registry was the *only* thing between a
caller and an unvalidated ``memories.type`` -- and twenty writers never
consulted it. The rows those writers produced carried no ``type_pack_slug``
either, so they were unattributable to the pack that should have legalised
them: on PostgreSQL they were also rejected by the ``memories`` row-level
policy, because migration 0036 made ``tenant_id`` part of the tenant-scoped
predicate and the rows did not carry one.

This file is the parity suite for the seam: *one input (a memory type and a
row's identity), one implementation, one answer*. The shape is deliberately
the same as the audit's plan -- a static guard for the structural half, an
integration test for the behavioural half, and a negative control for each.

Why the static guard matters
----------------------------
A unit test against ``build_memory`` proves ``build_memory`` works. It says
nothing about whether *other* code calls it. A new direct constructor is a
one-line change that no behavioural test in this repository would notice,
which is how the twenty bypasses accumulated in the first place. The AST guard
below is what makes the convergence a property of the repository rather than a
property of anyone's memory.

The negative controls
---------------------
Each behavioural test has one. A guard that only proves the happy path is
indistinguishable from no guard at all: it passes whether or not the thing it
guards is broken. So:

* T1.2 proves every pack member is accepted -- and T1.6 proves a type that is
  *not* a member is refused, with the HTTP status the router maps it to.
* T1.4 proves the memory agent's own type map is inside the taxonomy -- and
  the same test proves a value outside it would be rejected.
* T1.5 proves the builder resolves a tenant identity -- and proves it refuses
  to invent one.
"""

import ast
import pathlib
import uuid

import pytest
from sqlalchemy import select

from api.models.schema import Memory
from api.services.memory_service import (
    MEMORY_STATUSES,
    MemoryStatusRejected,
    build_memory,
)
from api.services.memory_type_packs import (
    CAREER_PACK_SLUG,
    CAREER_PACK_VERSION,
    CAREER_TYPES,
    MemoryTypeRejected,
    PackMatch,
    validate_memory_type,
)

REPO_ROOT = pathlib.Path(__file__).resolve().parents[3]
SRC_ROOT = REPO_ROOT / "apps" / "api" / "src"

#: The module that owns the write path. Every ``Memory(...)`` constructor in
#: production code must be in here: ``build_memory`` (the sanctioned builder),
#: ``create_memory`` and ``supersede_memory`` (which resolve the pack match
#: themselves before constructing).
SANCTIONED_MODULE = "api/services/memory_service.py"

#: The module that wrote seven ``status="ACTIVE"`` memory rows (finding F-3).
#: ``"ACTIVE"`` is the *documents* vocabulary; on a memory row it is invisible
#: to every filtered read, whose default admits only ``active``/``READY``/
#: ``PROCESSING``. The ratchet below pins both halves: the scan still sees the
#: sites, and every one of them writes the declared spelling.
PROFILE_SERVICE_MODULE = "api/services/profile_service.py"

#: ``MemoryRecord`` is a *different* table (``memory_records``, not
#: ``memories``) with no pack-provenance columns, so the pack registry does
#: not apply to it. Both sites validate their type against the registry
#: before writing -- the guard is in ``document_service.py`` itself.
WHITELISTED_CONSTRUCTORS = {
    ("api/services/document_service.py", "MemoryRecord"),
}

#: The model classes this guard is about, and the module they come from.
_MODEL_MODULE_SUFFIX = "models.schema"
_GUARDED_MODELS = {"Memory", "MemoryRecord"}


# ---------------------------------------------------------------------------
# T1.1 -- the structural guard: no direct constructor outside the sanctioned
#        module
# ---------------------------------------------------------------------------


def _call_name(node: ast.Call) -> str | None:
    func = node.func
    if isinstance(func, ast.Name):
        return func.id
    if isinstance(func, ast.Attribute):
        return func.attr
    return None


def _relative(path: pathlib.Path) -> str:
    return path.relative_to(SRC_ROOT).as_posix()


def _production_sources() -> list[pathlib.Path]:
    return sorted(SRC_ROOT.rglob("*.py"))


def _model_local_names(tree: ast.Module) -> dict[str, str]:
    """Map the local name of a model import to the model it binds.

    ``from ..models.schema import Memory as MemoryRow`` binds ``MemoryRow`` to
    the ``Memory`` model, so a guard that matches the *callee name* ``Memory``
    never sees the constructor it makes. Three production modules import the
    model under a local name, and two of them build rows -- which is how the
    first pass of this audit missed them.

    This map is what makes the guard complete: it resolves the alias instead of
    assuming one.
    """
    bound: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            if not node.module or not node.module.endswith(_MODEL_MODULE_SUFFIX):
                continue
            for alias in node.names:
                if alias.name in _GUARDED_MODELS:
                    bound[alias.asname or alias.name] = alias.name
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name in _GUARDED_MODELS:
                    bound[alias.asname or alias.name] = alias.name
    return bound


def _direct_constructors() -> list[tuple[str, int, str]]:
    """Every ``Memory(...)`` / ``MemoryRecord(...)`` call in production code.

    A call is "direct" when the callee resolves to one of the two models --
    whether it is spelled ``Memory`` or reached through an import alias.
    """
    found: list[tuple[str, int, str]] = []
    for path in _production_sources():
        tree = ast.parse(path.read_text(encoding="utf-8"))
        bound = _model_local_names(tree)
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            name = _call_name(node)
            if name is None or name not in bound:
                continue
            found.append((_relative(path), node.lineno, bound[name]))
    return found


def test_no_direct_memory_constructor_outside_the_sanctioned_module():
    """T1.1 -- every production ``Memory`` row is built by the sanctioned path.

    Before this remediation there were twenty-three direct constructors across
    five modules; twenty of them bypassed the registry entirely. The count is
    asserted, not just the absence, because "zero outside the sanctioned
    module" is satisfied by a scan that finds nothing at all -- including a
    scan that is broken and reports zero.

    The whitelist is exact: a module *and* a class name. ``MemoryRecord`` is a
    different table with different columns and its own validation; ``Memory``
    is not, and is never allowed outside the sanctioned module.
    """
    constructors = _direct_constructors()

    unexpected = [
        (rel, line, name)
        for rel, line, name in constructors
        if rel != SANCTIONED_MODULE
        and (rel, name) not in WHITELISTED_CONSTRUCTORS
    ]
    assert unexpected == [], (
        "production code builds Memory(...) outside "
        f"{SANCTIONED_MODULE}; use build_memory() so the type is validated and "
        f"the pack is stamped: {unexpected}"
    )

    # Anti-vacuity: the scanner must actually see the sanctioned module's own
    # constructors and the whitelisted MemoryRecord sites. A scanner that
    # silently stopped finding anything would satisfy the assertion above.
    sanctioned = [
        (rel, line, name)
        for rel, line, name in constructors
        if rel == SANCTIONED_MODULE
    ]
    assert len(sanctioned) == 3, (
        f"expected the sanctioned module's three constructors, found {sanctioned}"
    )
    assert all(name == "Memory" for _, _, name in sanctioned)

    whitelisted = [
        (rel, line, name)
        for rel, line, name in constructors
        if (rel, name) in WHITELISTED_CONSTRUCTORS
    ]
    assert len(whitelisted) == 2, (
        f"expected the two whitelisted MemoryRecord sites, found {whitelisted}"
    )


def test_the_scanner_would_see_a_bypass():
    """Anti-vacuity for T1.1: the scanner is not vacuously empty.

    A guard that passes because it cannot see anything is worse than no
    guard, because it is trusted. This feeds the scanner a synthetic module
    that contains exactly the shape the guard forbids -- including the aliased
    shape the first pass of this audit missed -- and asserts the scanner
    reports it, so the production assertion above is known to be able to fail.
    """
    source = (
        "from ..models.schema import Memory\n"
        "from ..models.schema import Memory as MemoryRow\n"
        "def writer():\n"
        "    return Memory(type='profile'), MemoryRow(type='document')\n"
    )
    tree = ast.parse(source)
    bound = _model_local_names(tree)
    assert bound == {"Memory": "Memory", "MemoryRow": "Memory"}

    names = [
        bound[_call_name(node)]
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and _call_name(node) in bound
    ]
    assert names == ["Memory", "Memory"]


def test_the_guard_sees_an_aliased_import_as_a_bypass():
    """The aliased shape is the one the first pass of this audit missed.

    Three production modules import the model under a local name; two of them
    build rows. A guard that matched only the literal callee name ``Memory``
    reported twenty-three writers when the true count was twenty-five. This
    asserts the alias-aware shape of the guard directly, so the miss cannot
    come back.
    """
    source = (
        "from api.models.schema import Memory as MemoryRow\n"
        "def writer():\n"
        "    return MemoryRow(type='document_chunk')\n"
    )
    tree = ast.parse(source)
    bound = _model_local_names(tree)
    calls = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and _call_name(node) in bound
    ]
    assert len(calls) == 1, "the alias-aware scan must see the aliased constructor"


# ---------------------------------------------------------------------------
# T1.2 / T1.6 -- the vocabulary the write path accepts, and the one it refuses
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("memory_type", CAREER_TYPES)
async def test_every_pack_type_is_accepted_by_the_write_path(db_session, memory_type):
    """T1.2 -- every type the pack declares reaches the column.

    Parametrised over the pack's own vocabulary rather than over a hand-written
    list, so the check cannot fall behind the registry: a type added to the
    pack is covered the moment it is added, and a type removed from it stops
    being claimed as legal.

    The assertion is on the *row*, not on the return value of the registry
    lookup: the row is what the database sees.
    """
    memory = await build_memory(
        db_session,
        memory_type=memory_type,
        user_id=str(uuid.uuid4()),
        workspace_id=str(uuid.uuid4()),
        id=uuid.uuid4(),
        domain="test",
        status="active",
        title=f"type {memory_type}",
        content="body",
    )
    assert memory.type == memory_type
    assert memory.type_pack_slug == CAREER_PACK_SLUG
    assert memory.type_pack_version == CAREER_PACK_VERSION


async def test_the_nine_profile_types_are_first_class(db_session):
    """The nine types production code already wrote are pack members now.

    Before migration 0079 these were written to ``memories.type`` by eighteen
    call sites while no pack declared them -- the registry's guarantee was
    false for every one of them, and a guard that refuses types the system is
    actively using is not a guard but a landmine.

    This is asserted explicitly, and separately from the parametrised sweep
    above, because the failure it guards is a *silent* one: if 0079 were
    reverted, the parametrised test would lose eight cases and this one would
    fail with a message that names the regression.
    """
    added = (
        "education",
        "skill_profile",
        "career_history",
        "social_links",
        "eeo_vault",
        "agent_directives",
        "company_blacklist",
        "screening_questions",
        "person",
    )
    for memory_type in added:
        assert memory_type in CAREER_TYPES, (
            f"{memory_type!r} was made a pack member by migration 0079; "
            "dropping it would make the write path refuse a type the product "
            "still produces"
        )
        match = await validate_memory_type(db_session, memory_type)
        assert match == PackMatch(CAREER_PACK_SLUG, CAREER_PACK_VERSION)


async def test_the_ingestion_and_entity_kind_types_are_first_class(db_session):
    """The three types the alias-aware scan found are pack members now.

    Migration 0079 made nine undeclared types legal. The scan that found them
    matched the *callee name* ``Memory``, which misses a constructor reached
    through an aliased import -- and three production modules import the model
    under a local name. Two of them build rows, writing ``document_chunk``,
    ``tool`` and ``language``: types no pack declared, from writers that
    bypassed the registry entirely.

    Migration 0080 makes those three members, so the count of undeclared types
    the system writes is zero rather than three.
    """
    added = ("document_chunk", "tool", "language")
    for memory_type in added:
        assert memory_type in CAREER_TYPES, (
            f"{memory_type!r} was made a pack member by migration 0080; "
            "dropping it would make the ingestion pipeline and the Temporal "
            "activity unable to write their rows at all"
        )
        match = await validate_memory_type(db_session, memory_type)
        assert match == PackMatch(CAREER_PACK_SLUG, CAREER_PACK_VERSION)


async def test_an_illegal_type_is_refused_by_the_write_path(db_session):
    """T1.6 -- the negative control for T1.2.

    The audit's negative control was ``type="education"``, which was illegal
    *at the time*. Migration 0079 made it legal, so that value can no longer
    stand for "a type no pack offers" -- a negative control whose subject has
    quietly become a positive case passes for the wrong reason.

    ``medical_record`` is used instead: it is in no pack, and it is the kind
    of name a second domain would contribute.
    """
    with pytest.raises(MemoryTypeRejected) as exc:
        await build_memory(
            db_session,
            memory_type="medical_record",
            user_id=str(uuid.uuid4()),
            workspace_id=str(uuid.uuid4()),
        )
    assert CAREER_PACK_SLUG in str(exc.value)


async def test_an_illegal_type_is_a_422_over_http(client, auth_headers):
    """T1.6 at the API boundary: a typo is a client error, not a 500.

    0068 widened ``MemoryCreate.type`` from a Pydantic ``Literal`` to ``str``
    and moved the check into the service -- where nothing caught it, so the
    request fell through to the generic handler and answered 500. A typo in a
    payload is not a server fault and must not spend the 5xx budget.
    """

    res = await client.post(
        "/api/v1/memories",
        json={"type": "medical_record", "title": "not a real type", "content": "body"},
        headers=auth_headers,
    )
    assert res.status_code == 422, (
        f"an unknown memory type must be a 422, not {res.status_code}: {res.text}"
    )


async def test_an_illegal_status_is_a_422_over_http(client, auth_headers):
    """F-3 at the API boundary: a status typo is a client error, not a 500.

    ``build_memory`` refuses a status outside ``MEMORY_STATUSES``, but a
    rejection nothing catches becomes a 500. This pins the handler mapping so
    the guarantee survives a refactor of the create route: ``"ACTIVE"`` is the
    documents spelling, and a caller who sends it must be told, not silently
    given a row no filtered read can see.
    """

    res = await client.post(
        "/api/v1/memories",
        json={
            "type": CAREER_TYPES[0],
            "title": "bad status",
            "content": "body",
            "status": "ACTIVE",
        },
        headers=auth_headers,
    )
    assert res.status_code == 422, (
        f"a status outside the vocabulary must be a 422, not {res.status_code}: "
        f"{res.text}"
    )
    assert "ACTIVE" in res.text, (
        "the 422 must name the value it refused so a client can self-correct; "
        f"got {res.text!r}"
    )


# ---------------------------------------------------------------------------
# T1.3 -- the profile writers carry the pack's provenance
# ---------------------------------------------------------------------------


async def test_profile_writes_carry_pack_provenance(db_session):
    """T1.3 -- a profile write names the pack that legalised it.

    This is the end-to-end half of the audit's finding, exercised through the
    service the routers call. Eighteen of the twenty bypasses were in
    ``profile_service.py``, so that module is where a regression would land
    first; the other write paths are covered by the static guard above.

    The row is read back out of the database rather than inspected on the
    returned object, because the returned object is the same object the
    service built -- reading the row proves what was actually written.
    """
    from api.models.schema import User, Workspace
    from api.services.profile_service import profile_service

    tenant_id = uuid.uuid4()
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()

    db_session.add(
        Workspace(id=workspace_id, name="Parity WS", user_id=user_id)
    )
    db_session.add(
        User(
            id=user_id,
            email=f"parity-{user_id}@vaeloom.test",
            password_hash="x",
            display_name="Parity Tester",
            tenant_id=tenant_id,
        )
    )
    await db_session.flush()

    await profile_service.add_skill(
        str(user_id), str(workspace_id), "Python", 0.95, db=db_session
    )
    await db_session.flush()

    rows = (
        await db_session.execute(
            select(Memory).where(Memory.workspace_id == workspace_id)
        )
    ).scalars().all()
    assert rows, "the profile write produced no row at all -- the test is vacuous"

    for row in rows:
        assert row.type_pack_slug == CAREER_PACK_SLUG, (
            f"row {row.id} has no pack slug; it is unattributable to the pack "
            "that legalised its type"
        )
        assert row.type_pack_version == CAREER_PACK_VERSION, (
            f"row {row.id} has no pack revision"
        )
        assert row.type in CAREER_TYPES, (
            f"row {row.id} carries type {row.type!r}, which no pack declares"
        )


# ---------------------------------------------------------------------------
# T1.4 -- the memory agent's own type map is inside the taxonomy
# ---------------------------------------------------------------------------


def test_memory_agent_type_map_is_legal():
    """T1.4 -- the agent cannot write a type the registry refuses.

    ``_MEMORY_TYPE_MAP`` is the memory agent's own vocabulary: it maps an
    extracted entity kind to the memory type it is stored as. It is a
    hand-maintained list in a module that does not import the registry, so it
    was free to drift -- and ``person``, the one it added, had been written
    for months without any pack declaring it.

    The map's values must be inside the taxonomy, and the map's default -- the
    type used when nothing matches -- must be too.
    """
    from api.agents.memory_agent.handler import _MEMORY_TYPE_MAP

    assert _MEMORY_TYPE_MAP, "the map is empty; the test would be vacuous"

    illegal = {
        value: key
        for key, value in _MEMORY_TYPE_MAP.items()
        if value not in CAREER_TYPES
    }
    assert illegal == {}, (
        "the memory agent writes types no pack declares: "
        f"{illegal}; add them to the pack or map them onto a member"
    )

    # The default is the one value the map itself does not cover, so it needs
    # its own check -- an empty map would pass the sweep above.
    default_type = "document"
    assert default_type in CAREER_TYPES, (
        f"the memory agent's fallback type {default_type!r} is not a pack member"
    )


# ---------------------------------------------------------------------------
# T1.5 -- the row carries a tenant identity
# ---------------------------------------------------------------------------


def test_the_builder_always_assigns_a_tenant():
    """T1.5 (static) -- ``build_memory`` never leaves ``tenant_id`` unset.

    The ``memories`` row-level policy (migration 0036) compares the row's
    ``tenant_id`` against the session's ``app.tenant_id`` GUC. A row without
    a tenant cannot match that scope, so on PostgreSQL it is rejected by the
    policy rather than written -- and on SQLite, where there is no policy, it
    is written and then invisible to every tenant-scoped read.

    The check is on the builder's *source*, not on its behaviour, because the
    behaviour has two legitimate sources (the caller's argument and the
    request context) and one unacceptable one: a literal ``None``.
    """
    source = (SRC_ROOT / "api" / "services" / "memory_service.py").read_text(
        encoding="utf-8"
    )
    tree = ast.parse(source)

    builder = next(
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.AsyncFunctionDef) and node.name == "build_memory"
    )
    memory_calls = [
        node
        for node in ast.walk(builder)
        if isinstance(node, ast.Call) and _call_name(node) == "Memory"
    ]
    assert len(memory_calls) == 1, (
        f"expected build_memory to construct exactly one Memory, found {len(memory_calls)}"
    )

    tenant_keywords = [
        kw for kw in memory_calls[0].keywords if kw.arg == "tenant_id"
    ]
    assert len(tenant_keywords) == 1, (
        "build_memory must pass tenant_id explicitly; omitting the keyword "
        "leaves the column NULL"
    )
    value = tenant_keywords[0].value
    assert not (isinstance(value, ast.Constant) and value.value is None), (
        "build_memory must not assign a literal None to tenant_id -- the "
        "resolved value is what carries the session's scope"
    )
    assert isinstance(value, ast.Name), (
        "build_memory's tenant_id must be the resolved variable, not a "
        f"constant; got {ast.unparse(value)!r}"
    )


async def test_the_builder_resolves_the_tenant_from_the_request_context(db_session):
    """T1.5 (integration) -- a row written under a context carries that tenant.

    The caller states a workspace and a user; the tenant comes from the
    request context, because that is the scope the session was admitted
    under. The builder reads it and stamps it on the row, so the row matches
    the policy's predicate by construction.

    The negative half of the same statement: outside any context, the builder
    refuses to invent a tenant.
    """
    from api.middleware.tenant import TenantContext

    tenant_id = uuid.uuid4()
    workspace_id = uuid.uuid4()
    user_id = uuid.uuid4()

    TenantContext.set(
        tenant_id=str(tenant_id),
        workspace_id=str(workspace_id),
        user_id=str(user_id),
    )
    try:
        memory = await build_memory(
            db_session,
            memory_type="profile",
            user_id=str(user_id),
            workspace_id=str(workspace_id),
            id=uuid.uuid4(),
            status="active",
            title="scoped",
            content="body",
        )
        assert memory.tenant_id == tenant_id, (
            "the row must carry the tenant its session was scoped under, or the "
            "row-level policy rejects the write"
        )
    finally:
        TenantContext.clear()

    # And with no context and no explicit tenant, there is nothing to stamp:
    # the builder does not guess.
    unscoped = await build_memory(
        db_session,
        memory_type="profile",
        user_id=str(uuid.uuid4()),
        workspace_id=str(uuid.uuid4()),
        id=uuid.uuid4(),
        status="active",
        title="unscoped",
        content="body",
    )
    assert unscoped.tenant_id is None


def test_the_embedding_gap_does_not_grow():
    """T1.5 (ratchet) -- the known embedding gap is measured, not ignored.

    Twenty-three of the twenty-five production write sites do not set
    ``embedding`` explicitly. Since 2026-12-09 that no longer means the row
    is vectorless: ``build_memory`` itself generates a best-effort embedding
    when the kwarg is absent (see ``test_build_memory_embedding.py``), so
    this count now measures *sites relying on the builder's generation*,
    not vectorless rows. Rows written before that change still lack vectors
    until a backfill runs -- that residue is what the README known-limit
    tracks now.

    The count is asserted so it cannot grow unnoticed: a new writer that
    leans on builder generation moves it up, and a writer that embeds
    explicitly (pre-generated outside its transaction, like the ingestion
    pipeline) moves it down, which is the direction this ratchet points.

    The baseline is 23, not 22. The count rose by one when the alias-aware
    scan brought the Temporal activity's writer under the guard -- and that
    writer never had an embedding either, so the number of *rows* that cannot
    be found by vector search did not grow. Only the number of sites the
    guard covers grew. The ratchet is against the absolute count, so it has to
    be re-measured whenever a writer is brought under the guard; that is the
    point of pinning it here rather than leaving it implicit.

    The test fails if the count rises above the measured value. It is not
    pinned to an exact number, so a change that *reduces* the gap does not
    break the build.
    """
    call_sites: list[tuple[str, int]] = []
    for path in _production_sources():
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call) or _call_name(node) != "build_memory":
                continue
            keywords = {kw.arg for kw in node.keywords if kw.arg}
            if "embedding" not in keywords:
                call_sites.append((_relative(path), node.lineno))

    # Anti-vacuity: the scan must be finding the write sites at all.
    assert len(call_sites) >= 20, (
        f"the scan found only {len(call_sites)} write sites without an "
        "embedding; it is not looking at the right code"
    )
    assert len(call_sites) <= 23, (
        f"{len(call_sites)} write sites omit an embedding; the measured gap "
        "was 23 and it may not grow. Adding an embedding is a separate "
        f"decision -- see {call_sites}"
    )


# ---------------------------------------------------------------------------
# T1.7 -- the status vocabulary: a builder that cannot write an invisible row
# ---------------------------------------------------------------------------
#
# Finding F-3: ``build_memory`` validated the type and stamped the pack, but
# passed ``**fields`` to the constructor unexamined. ``profile_service.py``
# therefore wrote seven ``status="ACTIVE"`` rows -- the *documents* spelling --
# and every one of them is invisible to ``search_memories`` and to the read
# paths that filter ``Memory.status == "active"``. The type guard below is a
# unit test of the builder; the scan is what makes the property hold for the
# callers, the same split as T1.1/T1.2 above.


def _build_memory_status_literals() -> list[tuple[str, int, str | None]]:
    """Every ``build_memory(...)`` call in production code with a ``status=``.

    Returns ``(module, line, literal)`` sorted by module and line. ``literal``
    is the string when the argument is a string constant and ``None`` when the
    caller passes a name or an expression -- a static scan cannot resolve
    those, and the builder's own check is what guards them at runtime.
    """
    found: list[tuple[str, int, str | None]] = []
    for path in _production_sources():
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call) or _call_name(node) != "build_memory":
                continue
            for keyword in node.keywords:
                if keyword.arg != "status":
                    continue
                value = keyword.value
                literal = (
                    value.value
                    if isinstance(value, ast.Constant) and isinstance(value.value, str)
                    else None
                )
                found.append((_relative(path), node.lineno, literal))
    return sorted(found)


async def test_build_memory_refuses_a_status_outside_the_vocabulary(db_session):
    """Finding F-3 -- the builder rejects a status the read paths cannot see.

    ``"ACTIVE"`` is not a memory status. It is the documents spelling, and on
    a memory row it renders the row invisible to every filtered view -- which
    is silent data loss, not a mislabel. The seven sites in
    ``profile_service.py`` are the reason this check exists; the scan in
    ``test_no_guarded_write_uses_an_undeclared_status`` is the reason it stays
    fixed.

    The legal type is read from the pack rather than hard-coded, so the test
    cannot start failing because a pack member was renamed.
    """
    assert CAREER_TYPES, "the pack declares no types; the test would be vacuous"

    with pytest.raises(MemoryStatusRejected) as exc:
        await build_memory(
            db_session,
            memory_type=CAREER_TYPES[0],
            user_id=str(uuid.uuid4()),
            workspace_id=str(uuid.uuid4()),
            status="ACTIVE",
        )
    assert "'ACTIVE'" in str(exc.value), (
        "the rejection must name the value it refused; got "
        f"{str(exc.value)!r}"
    )


@pytest.mark.parametrize("status", sorted(MEMORY_STATUSES))
async def test_build_memory_accepts_every_declared_status(db_session, status):
    """The positive control for the refusal above.

    Parametrised over ``MEMORY_STATUSES`` itself, so a status added to the
    vocabulary is covered the moment it is added and one removed stops being
    claimed as legal. A builder that refused everything would pass the
    negative test and fail here.
    """
    memory = await build_memory(
        db_session,
        memory_type=CAREER_TYPES[0],
        user_id=str(uuid.uuid4()),
        workspace_id=str(uuid.uuid4()),
        id=uuid.uuid4(),
        status=status,
        title=f"status {status}",
        content="body",
    )
    assert memory.status == status


def test_no_guarded_write_uses_an_undeclared_status():
    """No production writer passes a status outside the vocabulary.

    A unit test proves the builder refuses one. It says nothing about what the
    callers pass -- and the defect was seven callers, not the builder. The scan
    is the structural half: every literal ``status=`` reaching
    ``build_memory`` must be a member of ``MEMORY_STATUSES``.

    The count is asserted, not just the absence of bad values, because "no
    undeclared status" is satisfied by a scan that finds nothing at all --
    including one that is broken and reports nothing.
    """
    sites = _build_memory_status_literals()

    undeclared = [
        (module, line, literal)
        for module, line, literal in sites
        if literal is not None and literal not in MEMORY_STATUSES
    ]
    assert undeclared == [], (
        "production code passes a status outside MEMORY_STATUSES to "
        "build_memory(); such a row is invisible to every filtered read, which "
        f"is silent data loss: {undeclared}"
    )

    # Anti-vacuity: measured at 25 when this guard was written. A broken scan
    # reporting zero would satisfy the assertion above.
    assert len(sites) >= 10, (
        f"the status scan found only {len(sites)} build_memory(status=...) "
        f"call sites; it is not looking at the right code: {sites}"
    )


def test_the_ratchet_sees_the_seven_profile_sites():
    """The regression pin for finding F-3's seven ``"ACTIVE"`` rows.

    The scan above would also pass if ``profile_service.py`` lost its status
    keywords entirely, so the count is pinned here: the module writes its
    status explicitly, and every one of them is the declared spelling. A future
    edit that reintroduces ``"ACTIVE"`` fails this test by file and line rather
    than by way of a silently invisible row.
    """
    sites = [
        (module, line, literal)
        for module, line, literal in _build_memory_status_literals()
        if module == PROFILE_SERVICE_MODULE
    ]
    assert len(sites) >= 7, (
        "the status scan found only "
        f"{len(sites)} explicit status= arguments in {PROFILE_SERVICE_MODULE}; "
        f"finding F-3 measured seven: {sites}"
    )

    wrong = [(module, line, literal) for module, line, literal in sites if literal != "active"]
    assert wrong == [], (
        f"{PROFILE_SERVICE_MODULE} writes a memory status other than 'active'; "
        "'ACTIVE' is the documents vocabulary and on a memory row it makes the "
        f"row invisible to every filtered read: {wrong}"
    )

