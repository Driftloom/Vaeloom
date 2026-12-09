"""P2-6 / FM-05: OAuth refresh-token rotation capture and persistence.

Google does not rotate refresh tokens by default. These tests lock in the
defensive behaviour anyway: when a provider (or a customer's Google Workspace
configuration) *does* hand back a new refresh token, the old one is normally
invalidated at that moment. Dropping the new value silently loses the
credential; storing it on the workspace connector (encrypted) also gives the
existing ``connectors.refresh_token_rotated_at`` column a writer.

The parity test is deliberately static: a sixth refreshing client with an
inline rotation capture must fail the build rather than quietly re-introduce
the same gap.
"""

import ast
import contextlib
import uuid
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker

from api.models.schema import Connector, Workspace
from api.services.encryption import decrypt_value, encrypt_value

CLIENTS_DIR = Path(__file__).resolve().parents[1] / "src" / "api" / "clients"


async def _seed_connector(db_session, connector_type: str, token: str):
    workspace = Workspace(
        id=uuid.uuid4(),
        user_id=uuid.uuid4(),
        name=f"refresh-rotation-{uuid.uuid4().hex[:8]}",
    )
    connector = Connector(
        id=uuid.uuid4(),
        workspace_id=workspace.id,
        type=connector_type,
        name=f"{connector_type} connector",
        status="CONNECTED",
        token_ref=encrypt_value(token),
    )
    db_session.add(workspace)
    db_session.add(connector)
    await db_session.commit()
    return workspace, connector


@pytest.fixture
def test_store(monkeypatch, db_session):
    """Point ``persist_rotated_token`` at the per-test SQLite database.

    The helper imports ``scoped_session`` function-locally (to avoid an import
    cycle), so replacing the attribute on ``api.database`` is what it reads.
    A fresh session per call mirrors production: the helper owns and commits
    its own session.
    """

    @contextlib.asynccontextmanager
    async def _session_cm(workspace_id=None, tenant_id=None, user_id=None, **kwargs):
        factory = async_sessionmaker(db_session.bind, expire_on_commit=False)
        async with factory() as session:
            yield session

    monkeypatch.setattr("api.database.scoped_session", _session_cm)
    return db_session


async def _read_connector(db_session, connector_id):
    factory = async_sessionmaker(db_session.bind, expire_on_commit=False)
    async with factory() as session:
        result = await session.execute(select(Connector).where(Connector.id == connector_id))
        return result.scalar_one()


class _TokenResponse:
    status_code = 200
    text = ""

    def __init__(self, payload):
        self._payload = payload

    def json(self):
        return self._payload


class TestCaptureRotatedToken:
    def test_capture_keeps_the_token_when_the_provider_does_not_rotate(self):
        from api.clients.refresh import capture_rotated_token

        assert capture_rotated_token({"access_token": "a"}, "old-token") == "old-token"

    def test_capture_uses_the_rotated_token(self):
        from api.clients.refresh import capture_rotated_token

        assert capture_rotated_token({"refresh_token": "new-token"}, "old-token") == "new-token"

    def test_capture_treats_an_empty_string_as_no_rotation(self):
        from api.clients.refresh import capture_rotated_token

        assert capture_rotated_token({"refresh_token": ""}, "old-token") == "old-token"


class TestPersistRotatedToken:
    async def test_persist_writes_the_encrypted_token_and_the_stamp(self, db_session, test_store):
        from api.clients.refresh import persist_rotated_token

        workspace, connector = await _seed_connector(db_session, "calendar", "old-token")

        stored_ok = await persist_rotated_token(
            str(workspace.id),
            ("calendar", "google_calendar", "google-calendar"),
            "new-token",
        )

        assert stored_ok is True
        stored = await _read_connector(db_session, connector.id)
        assert stored.token_ref != "new-token"
        assert decrypt_value(stored.token_ref) == "new-token"
        assert stored.refresh_token_rotated_at is not None

    async def test_persist_swallows_a_store_failure(self, monkeypatch):
        from api.clients.refresh import persist_rotated_token

        def _explode(*args, **kwargs):
            raise RuntimeError("store offline")

        monkeypatch.setattr("api.database.scoped_session", _explode)

        assert await persist_rotated_token(
            str(uuid.uuid4()), ("calendar",), "new-token"
        ) is False

    async def test_persist_is_a_no_op_without_a_workspace_or_token(self):
        from api.clients.refresh import persist_rotated_token

        assert await persist_rotated_token(None, ("calendar",), "new-token") is False
        assert await persist_rotated_token(str(uuid.uuid4()), ("calendar",), "") is False


class TestClientParity:
    def test_every_refreshing_client_persists_a_rotation(self):
        """Anti-vacuous AST scan: >= 5 clients send a refresh grant, and every
        one of them references ``capture_rotated_token``.
        """
        found: list[tuple[Path, str]] = []
        for path in sorted(CLIENTS_DIR.glob("*.py")):
            source = path.read_text(encoding="utf-8")
            tree = ast.parse(source, filename=str(path))
            sends_refresh_grant = any(
                isinstance(key, ast.Constant)
                and key.value == "grant_type"
                and isinstance(value, ast.Constant)
                and value.value == "refresh_token"
                for node in ast.walk(tree)
                if isinstance(node, ast.Dict)
                for key, value in zip(node.keys, node.values, strict=True)
            )
            if sends_refresh_grant:
                found.append((path, source))

        assert len(found) >= 5, (
            "expected at least 5 refresh-token clients; found only "
            f"{[p.name for p, _ in found]}"
        )
        missing = [
            path.name
            for path, source in found
            if "capture_rotated_token" not in source
            or "persist_rotated_token" not in source
        ]
        assert missing == [], (
            "these clients refresh but either never capture or never persist a "
            f"rotated refresh token: {missing}"
        )

    def test_every_graph_client_construction_is_workspace_scoped(self):
        """Anti-vacuity for the Graph half: capture without a workspace is
        in-memory only, so every production construction must pass one.

        ``GraphClient`` is the one client with no ``for_workspace`` resolver, so
        its workspace arrives as a constructor argument. A new call site that
        omits it would still capture a rotated token and still drop it on the
        next restart -- the exact failure this finding is about.
        """
        src_root = CLIENTS_DIR.parents[1]
        unscoped: list[str] = []
        seen = 0
        for path in sorted(src_root.rglob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call):
                    continue
                func = node.func
                name = (
                    func.id
                    if isinstance(func, ast.Name)
                    else func.attr
                    if isinstance(func, ast.Attribute)
                    else None
                )
                if name != "GraphClient":
                    continue
                seen += 1
                keywords = {kw.arg for kw in node.keywords if kw.arg}
                if "workspace_id" not in keywords:
                    rel = path.relative_to(src_root).as_posix()
                    unscoped.append(f"{rel}:{node.lineno}")

        assert seen >= 10, (
            f"expected at least 10 production GraphClient constructions, found "
            f"{seen}; the scan is not looking at the right code"
        )
        assert unscoped == [], (
            "these GraphClient constructions pass no workspace_id, so a rotated "
            f"refresh token would be captured and then dropped: {unscoped}"
        )


class TestClientBehaviour:
    async def test_calendar_client_persists_a_rotated_refresh_token(
        self, db_session, test_store
    ):
        from api.clients.calendar_client import CalendarClient

        workspace, connector = await _seed_connector(db_session, "calendar", "old-token")
        token_payload = {"access_token": "new-access", "refresh_token": "rotated-token"}

        with patch(
            "httpx.AsyncClient.post",
            new=AsyncMock(return_value=_TokenResponse(token_payload)),
        ):
            client = CalendarClient(
                client_id="cid",
                client_secret="cs",
                refresh_token="old-token",
                workspace_id=str(workspace.id),
            )
            access_token = await client._refresh_access_token()

        assert access_token == "new-access"
        assert client.refresh_token == "rotated-token"

        stored = await _read_connector(db_session, connector.id)
        assert decrypt_value(stored.token_ref) == "rotated-token"
        assert stored.refresh_token_rotated_at is not None

    async def test_drive_client_for_workspace_keeps_the_workspace_id(
        self, db_session, test_store
    ):
        from api.clients.drive_client import DriveClient

        workspace, _connector = await _seed_connector(db_session, "drive", "drive-token")

        client = await DriveClient.for_workspace(str(workspace.id))

        assert client.refresh_token == "drive-token"
        assert client.workspace_id == str(workspace.id)
