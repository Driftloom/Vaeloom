"""Direct endpoint coverage for the memory feed, history, and chunks routes.

These three endpoints previously had no direct test. Negative controls assert
the exact status for each boundary, and there are two of them:

* **cross-tenant** — a different tenant's memory is not visible at all, so
  the answer is 404. Signups each provision their own tenant (A1), so this
  is reachable over HTTP; a 403 here would confirm that the id exists in
  *some* tenant and turn the endpoint into a cross-tenant existence oracle.
* **same tenant, no workspace membership** — the memory is visible to the
  tenant, so the denial is the workspace-membership 403.

Both are asserted, because a suite that only pinned one of them would pass
against a middleware that got the other one wrong.
"""

import uuid
from datetime import datetime, timedelta

import pytest
from httpx import AsyncClient
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from api.models.schema import Memory

pytestmark = pytest.mark.asyncio


async def _signup(client: AsyncClient) -> dict:
    res = await client.post(
        "/api/v1/auth/signup",
        json={
            "email": f"memcov-{uuid.uuid4().hex[:8]}@test.com",
            "password": "TestPassword123!",
        },
    )
    assert res.status_code == 201
    return {"Authorization": f"Bearer {res.json()['access_token']}"}


async def _create_workspace(
    client: AsyncClient, headers: dict, name: str = "Memory Coverage WS"
) -> str:
    res = await client.post("/api/v1/workspaces", json={"name": name}, headers=headers)
    assert res.status_code == 201
    return res.json()["id"]


async def _set_memory_timestamps(
    db_session: AsyncSession, memory_id: str, when: datetime
) -> None:
    await db_session.execute(
        update(Memory)
        .where(Memory.id == uuid.UUID(memory_id))
        .values(created_at=when, updated_at=when)
    )
    await db_session.commit()


async def _create_memory(
    client: AsyncClient,
    headers: dict,
    ws_id: str,
    title: str = "Before",
    content: str = "Initial content",
    source_uri: str | None = None,
    source_type: str | None = None,
) -> str:
    payload: dict = {
        "type": "profile",
        "title": title,
        "content": content,
        "workspace_id": ws_id,
    }
    if source_uri is not None:
        payload["source_uri"] = source_uri
    if source_type is not None:
        payload["source_type"] = source_type
    res = await client.post("/api/v1/memories", json=payload, headers=headers)
    assert res.status_code == 201
    return res.json()["id"]


class TestMemoryFeed:
    async def test_feed_scopes_to_workspace_and_paginates(self, client: AsyncClient):
        headers = await _signup(client)
        ws = await _create_workspace(client, headers)
        created = {
            await _create_memory(client, headers, ws, title=f"Feed Memory {i}")
            for i in range(3)
        }

        first = await client.get(
            f"/api/v1/memories/feed?workspace_id={ws}&page=1&page_size=2",
            headers=headers,
        )
        assert first.status_code == 200
        body = first.json()
        assert body["total"] == 3
        assert body["page"] == 1
        assert body["page_size"] == 2
        assert body["stats"] == {
            "total_memories": 3,
            "superseded": 0,
            "agent_created": 0,
            "recent_actions": 0,
        }
        page1 = [item["memory"]["id"] for item in body["feed"]]
        assert len(page1) == 2

        second = await client.get(
            f"/api/v1/memories/feed?workspace_id={ws}&page=2&page_size=2",
            headers=headers,
        )
        assert second.status_code == 200
        page2 = [item["memory"]["id"] for item in second.json()["feed"]]
        assert len(page2) == 1

        assert set(page1).isdisjoint(page2)
        assert set(page1) | set(page2) == created

    async def test_feed_stats_count_the_corpus_not_the_page_slice(
        self, client: AsyncClient, db_session: AsyncSession
    ):
        """F-slice-stats: the header stats describe the workspace, not the page.

        The two newest rows (the slice for ``page_size=2``) are both plain
        active memories, yet the corpus holds one superseded and one
        agent-sourced row. Summing the page slice therefore reports 0/0; a
        corpus count must report 1/1.
        """
        headers = await _signup(client)
        ws = await _create_workspace(client, headers)
        original_id = await _create_memory(client, headers, ws, title="Slice Stats Original")
        agent_id = await _create_memory(
            client, headers, ws, title="Slice Stats Agent Note", source_type="agent"
        )
        filler_id = await _create_memory(client, headers, ws, title="Slice Stats Filler")

        superseded = await client.post(
            f"/api/v1/memories/{original_id}/supersede",
            json={"reason": "Correction: the original note was wrong"},
            headers=headers,
        )
        assert superseded.status_code == 201
        successor_id = superseded.json()["id"]

        # SQLite stores whole-second timestamps, so four rows created in one
        # test share a created_at value and the page-two selection is arbitrary.
        # Pin distinct timestamps so the premise (the page holds the successor
        # and filler) is deterministic rather than clock-dependent.
        base = datetime(2026, 1, 1, 12, 0, 0)
        await _set_memory_timestamps(db_session, original_id, base)
        await _set_memory_timestamps(db_session, agent_id, base + timedelta(minutes=1))
        await _set_memory_timestamps(db_session, filler_id, base + timedelta(minutes=2))
        await _set_memory_timestamps(db_session, successor_id, base + timedelta(minutes=3))

        res = await client.get(
            f"/api/v1/memories/feed?workspace_id={ws}&page=1&page_size=2",
            headers=headers,
        )
        assert res.status_code == 200
        body = res.json()

        # Premise: the slice is exactly the two newest rows (active successor +
        # filler), so no superseded or agent-sourced row is on the page.
        slice_ids = [item["memory"]["id"] for item in body["feed"]]
        assert slice_ids == [successor_id, filler_id]

        assert body["stats"] == {
            "total_memories": 4,
            "superseded": 1,
            "agent_created": 1,
            "recent_actions": 0,
        }

    async def test_feed_rejects_foreign_workspace(self, client: AsyncClient):
        """Negative control: user B cannot read a feed scoped to user A's workspace."""
        headers_a = await _signup(client)
        ws_a = await _create_workspace(client, headers_a, name="Feed Owner WS")
        headers_b = await _signup(client)

        res = await client.get(
            f"/api/v1/memories/feed?workspace_id={ws_a}", headers=headers_b
        )
        assert res.status_code == 403
        assert res.json()["detail"] == "Forbidden: Access to specified workspace denied"


class TestMemoryExport:
    """F-export-tags-null: export must survive memories created without tags.

    `MemoryExportItem.tags` used to be a non-optional list, so any row whose
    `tags` column is NULL -- the shape every tagless create produces, since
    the service passes `tags=None` straight through and an explicit None
    suppresses the column default -- made the whole export a 500.
    """

    async def test_export_includes_tagless_memories(self, client: AsyncClient):
        headers = await _signup(client)
        ws = await _create_workspace(client, headers)
        await _create_memory(client, headers, ws, title="Untagged")

        res = await client.get(f"/api/v1/memories/export?workspace_id={ws}", headers=headers)
        assert res.status_code == 200
        body = res.json()
        assert body["total_count"] == 1
        assert body["memories"][0]["title"] == "Untagged"
        assert body["memories"][0]["tags"] == []


class TestMemoryTimestampWireFormat:
    """F-timestamp-skew: wire timestamps must carry an explicit UTC offset.

    SQLite-backed environments (local dev, the e2e launchers) hand SQLAlchemy
    naive datetimes, and a naive ISO string is parsed as *local* time by
    JavaScript -- the chat drawer and memory cards then rendered stored times
    offset by the viewer's UTC offset. The wire contract must be unambiguous
    regardless of which database backend served the request.
    """

    async def test_memory_timestamps_are_utc_on_the_wire(self, client: AsyncClient):
        headers = await _signup(client)
        ws = await _create_workspace(client, headers)

        created = await client.post(
            "/api/v1/memories",
            json={"type": "profile", "title": "Stamped", "content": "c", "workspace_id": ws},
            headers=headers,
        )
        assert created.status_code == 201
        memory_id = created.json()["id"]

        listed = await client.get(f"/api/v1/memories?workspace_id={ws}", headers=headers)
        assert listed.status_code == 200
        listed_memory = next(m for m in listed.json()["memories"] if m["id"] == memory_id)

        detail = await client.get(f"/api/v1/memories/{memory_id}", headers=headers)
        assert detail.status_code == 200

        for payload in (created.json(), listed_memory, detail.json()):
            for field in ("created_at", "updated_at"):
                parsed = datetime.fromisoformat(payload[field])
                assert parsed.tzinfo is not None, (
                    f"{field} must be timezone-explicit on the wire: {payload[field]!r}"
                )
                assert parsed.utcoffset() == timedelta(0), (
                    f"{field} must be UTC on the wire: {payload[field]!r}"
                )

    async def test_export_timestamps_are_utc_on_the_wire(self, client: AsyncClient):
        headers = await _signup(client)
        ws = await _create_workspace(client, headers)
        await _create_memory(client, headers, ws)

        res = await client.get(f"/api/v1/memories/export?workspace_id={ws}", headers=headers)
        assert res.status_code == 200
        body = res.json()
        assert body["total_count"] == 1

        exported = datetime.fromisoformat(body["exported_at"])
        assert exported.tzinfo is not None and exported.utcoffset() == timedelta(0)

        item = body["memories"][0]
        for field in ("created_at", "updated_at"):
            parsed = datetime.fromisoformat(item[field])
            assert parsed.tzinfo is not None, (
                f"{field} must be timezone-explicit on the wire: {item[field]!r}"
            )
            assert parsed.utcoffset() == timedelta(0), (
                f"{field} must be UTC on the wire: {item[field]!r}"
            )


class TestMemoryHistory:
    async def test_history_records_title_update_delta(self, client: AsyncClient):
        headers = await _signup(client)
        ws = await _create_workspace(client, headers)
        memory_id = await _create_memory(client, headers, ws, title="Before")

        put = await client.put(
            f"/api/v1/memories/{memory_id}", json={"title": "After"}, headers=headers
        )
        assert put.status_code == 200

        res = await client.get(f"/api/v1/memories/{memory_id}/history", headers=headers)
        assert res.status_code == 200
        body = res.json()
        assert body["memory_id"] == memory_id
        assert body["total"] == 1
        version = body["versions"][0]
        assert version["version_number"] == 1
        assert version["changes"]["title"] == {"from": "Before", "to": "After"}
        assert version["snapshot"]["title"] == "After"

    async def test_history_rejects_foreign_user(self, client: AsyncClient):
        """Negative control: user B cannot read user A's memory history.

        User B is in another tenant (every signup provisions its own tenant),
        so the memory is not visible to them at all. The answer is 404, not
        403: a 403 would confirm that the id exists in *some* tenant, which
        turns the endpoint into a cross-tenant existence oracle.

        The 404 here comes from the *memory* lookup, which happens before
        the workspace guard runs: the row is not in the caller's tenant, so
        it is not found. The workspace guard's own answer for a workspace the
        caller may not touch is 403 -- the workspace exists, the caller is
        simply not allowed to see it. That distinction is the audit's
        decision D2: 404 means "no such resource", 403 means "not for you".
        """
        headers_a = await _signup(client)
        ws_a = await _create_workspace(client, headers_a)
        memory_id = await _create_memory(client, headers_a, ws_a)
        headers_b = await _signup(client)

        res = await client.get(
            f"/api/v1/memories/{memory_id}/history", headers=headers_b
        )
        assert res.status_code == 404, res.text

    async def test_history_rejects_same_tenant_non_member(
        self, client: AsyncClient, monkeypatch
    ):
        """Negative control: the workspace-membership guard still answers 403.

        The 404 above is the tenant boundary. This is the other boundary: a
        caller who *is* in the tenant but does not belong to the memory's
        workspace. The memory is visible to them, so the denial is a 403 and
        names the workspace rule rather than pretending the memory is gone.
        """
        owner = await _signup(client)
        ws_visible = await _create_workspace(client, owner, name="Visible WS")
        ws_private = await _create_workspace(client, owner, name="Private WS")
        memory_id = await _create_memory(client, owner, ws_private)

        # A second account in the *same* tenant: it joins through an
        # invitation to the other workspace, so it is a tenant member without
        # being a member of the workspace that holds the memory.
        invited_email = "same-tenant-not-member@vaeloom.test"
        captured: list[str] = []

        async def fake_send(
            to_email: str,
            workspace_name: str,
            inviter_name: str,
            invite_url: str,
            role: str = "member",
            expires_days: int = 7,
        ) -> dict:
            captured.append(invite_url.rsplit("/", 1)[-1])
            return {"success": True, "simulated": False}

        from api.services.email_service import email_service

        monkeypatch.setattr(email_service, "send_workspace_invitation", fake_send)

        invite = await client.post(
            f"/api/v1/workspaces/{ws_visible}/invitations",
            json={"email": invited_email, "role": "member"},
            headers=owner,
        )
        assert invite.status_code == 202, invite.text
        assert captured, "no invitation email was delivered"

        signup = await client.post(
            "/api/v1/auth/signup",
            json={
                "email": invited_email,
                "password": "TestPassword123!",
                "invitation_token": captured[-1],
            },
        )
        assert signup.status_code == 201, signup.text
        insider = {"Authorization": f"Bearer {signup.json()['access_token']}"}

        res = await client.get(
            f"/api/v1/memories/{memory_id}/history", headers=insider
        )
        assert res.status_code == 403, res.text
        assert (
            res.json()["detail"]
            == "Forbidden: User does not have access to specified workspace"
        )

    async def test_history_rejects_mismatched_workspace_context(self, client: AsyncClient):
        """A workspace the caller *does* own, but not the memory's, is still a 403."""
        headers = await _signup(client)
        ws_primary = await _create_workspace(client, headers, name="Primary WS")
        ws_other = await _create_workspace(client, headers, name="Other WS")
        memory_id = await _create_memory(client, headers, ws_primary)

        res = await client.get(
            f"/api/v1/memories/{memory_id}/history",
            headers={**headers, "X-Workspace-ID": ws_other},
        )
        assert res.status_code == 403
        assert (
            res.json()["detail"]
            == "Forbidden: Memory does not belong to specified workspace"
        )


class TestMemoryChunks:
    async def test_chunks_are_empty_without_source_document(self, client: AsyncClient):
        headers = await _signup(client)
        ws = await _create_workspace(client, headers)
        memory_id = await _create_memory(client, headers, ws)

        res = await client.get(f"/api/v1/memories/{memory_id}/chunks", headers=headers)
        assert res.status_code == 200
        assert res.json() == {"memory_id": memory_id, "chunks": [], "total": 0}

    async def test_chunks_return_source_document_chunks(
        self, client: AsyncClient, db_session
    ):
        from api.models.schema import Document, DocumentChunk

        headers = await _signup(client)
        ws = await _create_workspace(client, headers)
        ws_uuid = uuid.UUID(ws)

        document = Document(
            id=uuid.uuid4(), workspace_id=ws_uuid, path="vault/notes.md", type="markdown"
        )
        db_session.add(document)
        await db_session.flush()
        for index, text in enumerate(["First chunk text", "Second chunk text"]):
            db_session.add(
                DocumentChunk(
                    id=uuid.uuid4(),
                    workspace_id=ws_uuid,
                    document_id=document.id,
                    chunk_index=index,
                    content=text,
                    start_offset=index * 20,
                    end_offset=index * 20 + len(text),
                    token_count=3,
                )
            )
        await db_session.flush()

        memory_id = await _create_memory(
            client, headers, ws, source_uri=str(document.id)
        )
        res = await client.get(f"/api/v1/memories/{memory_id}/chunks", headers=headers)
        assert res.status_code == 200
        body = res.json()
        assert body["memory_id"] == memory_id
        assert body["document_id"] == str(document.id)
        assert body["total"] == 2
        assert [chunk["index"] for chunk in body["chunks"]] == [0, 1]
        assert body["chunks"][0]["content"] == "First chunk text"
        assert body["chunks"][1]["content"] == "Second chunk text"

    async def test_chunks_reject_foreign_user(self, client: AsyncClient):
        """Negative control: user B cannot read user A's chunk provenance.

        Cross-tenant, so 404: the id must not be an existence oracle across
        tenants (see the history test above for the full reasoning).
        """
        headers_a = await _signup(client)
        ws_a = await _create_workspace(client, headers_a)
        memory_id = await _create_memory(client, headers_a, ws_a)
        headers_b = await _signup(client)

        res = await client.get(
            f"/api/v1/memories/{memory_id}/chunks", headers=headers_b
        )
        assert res.status_code == 404, res.text

    async def test_chunks_reject_same_tenant_non_member(
        self, client: AsyncClient, monkeypatch
    ):
        """Negative control: a tenant member without the workspace is refused.

        Same tenant, so the memory is visible and the denial is the
        workspace-membership 403 — not the cross-tenant 404.
        """
        owner = await _signup(client)
        ws_visible = await _create_workspace(client, owner, name="Visible WS")
        ws_private = await _create_workspace(client, owner, name="Private WS")
        memory_id = await _create_memory(client, owner, ws_private)

        invited_email = "same-tenant-not-member-chunks@vaeloom.test"
        captured: list[str] = []

        async def fake_send(
            to_email: str,
            workspace_name: str,
            inviter_name: str,
            invite_url: str,
            role: str = "member",
            expires_days: int = 7,
        ) -> dict:
            captured.append(invite_url.rsplit("/", 1)[-1])
            return {"success": True, "simulated": False}

        from api.services.email_service import email_service

        monkeypatch.setattr(email_service, "send_workspace_invitation", fake_send)

        invite = await client.post(
            f"/api/v1/workspaces/{ws_visible}/invitations",
            json={"email": invited_email, "role": "member"},
            headers=owner,
        )
        assert invite.status_code == 202, invite.text
        assert captured, "no invitation email was delivered"

        signup = await client.post(
            "/api/v1/auth/signup",
            json={
                "email": invited_email,
                "password": "TestPassword123!",
                "invitation_token": captured[-1],
            },
        )
        assert signup.status_code == 201, signup.text
        insider = {"Authorization": f"Bearer {signup.json()['access_token']}"}

        res = await client.get(
            f"/api/v1/memories/{memory_id}/chunks", headers=insider
        )
        assert res.status_code == 403, res.text
        assert (
            res.json()["detail"]
            == "Forbidden: User does not have access to specified workspace"
        )


class TestMemoryStatusWrites:
    """Caller-facing status writes are validated and keep ``deleted_at`` honest.

    The status vocabulary is the set the system itself writes
    (``active``/``READY``/``PROCESSING``/``superseded``/``deleted``) plus
    ``archived``, the one status only a user picks (bulk archive on the memory
    page). Membership is exact: ``ACTIVE`` is the documents vocabulary and on a
    memory would render it invisible to every filtered view, whose default
    admits only ``active``/``READY``/``PROCESSING``. And because the grounding
    dossier filters on ``deleted_at`` alone, ``deleted_at`` must be an exact
    function of the status -- set on ``deleted``, cleared on the way back out.
    """

    async def test_create_rejects_unknown_status(self, client: AsyncClient):
        headers = await _signup(client)
        ws = await _create_workspace(client, headers)

        # ``ACTIVE`` is real vocabulary -- for documents. On memories it is a
        # typo that no filter ever matches.
        res = await client.post(
            "/api/v1/memories",
            json={
                "type": "profile",
                "title": "Capitalised status",
                "content": "Would be invisible under ?status=ACTIVE",
                "workspace_id": ws,
                "status": "ACTIVE",
            },
            headers=headers,
        )
        assert res.status_code == 422

        # Positive control: the documented in-flight status stays creatable.
        ok = await client.post(
            "/api/v1/memories",
            json={
                "type": "profile",
                "title": "In-flight import",
                "content": "Still being processed",
                "workspace_id": ws,
                "status": "PROCESSING",
            },
            headers=headers,
        )
        assert ok.status_code == 201

    async def test_update_rejects_unknown_status(self, client: AsyncClient):
        headers = await _signup(client)
        ws = await _create_workspace(client, headers)
        memory_id = await _create_memory(client, headers, ws)

        res = await client.put(
            f"/api/v1/memories/{memory_id}",
            json={"status": "actve"},
            headers=headers,
        )
        assert res.status_code == 422

        # The typo must not have landed: the row is still in the default list.
        listing = await client.get(
            f"/api/v1/memories?workspace_id={ws}", headers=headers
        )
        assert listing.status_code == 200
        assert memory_id in [m["id"] for m in listing.json()["memories"]]

    async def test_bulk_status_rejects_unknown_status(self, client: AsyncClient):
        headers = await _signup(client)
        ws = await _create_workspace(client, headers)
        memory_id = await _create_memory(client, headers, ws)

        res = await client.post(
            "/api/v1/memories/bulk-status",
            json={"memory_ids": [memory_id], "status": "Archived", "workspace_id": ws},
            headers=headers,
        )
        assert res.status_code == 422

        listing = await client.get(
            f"/api/v1/memories?workspace_id={ws}", headers=headers
        )
        assert listing.status_code == 200
        assert memory_id in [m["id"] for m in listing.json()["memories"]]

    async def test_update_delete_stamps_deleted_at(self, client: AsyncClient):
        headers = await _signup(client)
        ws = await _create_workspace(client, headers)
        memory_id = await _create_memory(client, headers, ws)

        res = await client.put(
            f"/api/v1/memories/{memory_id}",
            json={"status": "deleted"},
            headers=headers,
        )
        assert res.status_code == 200
        assert res.json()["deleted_at"] is not None

        default_list = await client.get(
            f"/api/v1/memories?workspace_id={ws}", headers=headers
        )
        assert memory_id not in [m["id"] for m in default_list.json()["memories"]]

    async def test_restore_clears_deleted_at(self, client: AsyncClient):
        headers = await _signup(client)
        ws = await _create_workspace(client, headers)
        memory_id = await _create_memory(client, headers, ws)

        deleted = await client.post(
            "/api/v1/memories/bulk-status",
            json={"memory_ids": [memory_id], "status": "deleted", "workspace_id": ws},
            headers=headers,
        )
        assert deleted.status_code == 200

        restored = await client.post(
            "/api/v1/memories/bulk-status",
            json={"memory_ids": [memory_id], "status": "active", "workspace_id": ws},
            headers=headers,
        )
        assert restored.status_code == 200
        detail = await client.get(f"/api/v1/memories/{memory_id}", headers=headers)
        assert detail.status_code == 200
        assert detail.json()["deleted_at"] is None

    async def test_updated_deleted_memory_no_longer_grounds(
        self, client: AsyncClient, db_session
    ):
        """The grounding dossier filters on ``deleted_at`` alone, so a status
        write of ``deleted`` that skipped the timestamp kept the memory in
        every chat's context (``retrieve_grounding_dossier``)."""
        from api.services.memory_service import retrieve_grounding_dossier

        headers = await _signup(client)
        ws = await _create_workspace(client, headers)
        memory_id = await _create_memory(
            client,
            headers,
            ws,
            title="Quokka migration plan",
            content="Quokka migration rollout schedule",
        )

        _, before = await retrieve_grounding_dossier(
            ws, "quokka migration", db_session
        )
        assert any(item["id"] == memory_id for item in before)

        res = await client.put(
            f"/api/v1/memories/{memory_id}",
            json={"status": "deleted"},
            headers=headers,
        )
        assert res.status_code == 200
        assert res.json()["deleted_at"] is not None

        _, after = await retrieve_grounding_dossier(
            ws, "quokka migration", db_session
        )
        assert all(item["id"] != memory_id for item in after)


class TestMemorySearchContentCoverage:
    async def test_keyword_search_matches_content_beyond_the_scan_window(
        self, client: AsyncClient
    ):
        """``memories.content`` is Fernet-encrypted at rest, so the SQL keyword
        fallback can only match title/summary; content-only hits come from the
        decrypted in-Python scan. That scan used to stop after an arbitrary,
        unordered first 100 rows, so once a workspace had more than that, a
        phrase recorded only in a later memory was silently unreachable."""
        headers = await _signup(client)
        ws = await _create_workspace(client, headers, name="Search Coverage WS")

        phrase = "zephyr-quilt salvage route"
        fillers = [
            {
                "type": "note",
                "title": f"Routine entry {i}",
                "summary": "Boilerplate summary with nothing notable",
                "content": "Nothing of interest is recorded here",
            }
            for i in range(100)
        ]
        needle = {
            "type": "note",
            "title": "Field notes",
            "summary": "Observations from the site visit",
            "content": f"The {phrase} was logged only in this body text",
        }
        imp = await client.post(
            "/api/v1/memories/import",
            json={
                "workspace_id": ws,
                "deduplicate_by_hash": False,
                "memories": fillers + [needle],
            },
            headers=headers,
        )
        assert imp.status_code == 200
        body = imp.json()
        assert body["imported_count"] == 101
        needle_id = body["imported_ids"][-1]

        res = await client.post(
            "/api/v1/memories/search",
            json={"workspace_id": ws, "query": phrase, "strategy": "keyword"},
            headers=headers,
        )
        assert res.status_code == 200
        assert needle_id in [item["memory"]["id"] for item in res.json()]

        miss = await client.post(
            "/api/v1/memories/search",
            json={
                "workspace_id": ws,
                "query": "absent-phrase-that-is-nowhere",
                "strategy": "keyword",
            },
            headers=headers,
        )
        assert miss.status_code == 200
        assert miss.json() == []
