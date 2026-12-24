from __future__ import annotations

import os
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from httpx import AsyncClient

pytestmark = pytest.mark.asyncio


class TestSearchAPI:
    async def _auth_header(self, client: AsyncClient) -> dict:
        res = await client.post("/api/v1/auth/signup", json={
            "email": "search@test.com", "password": "Test1234!",
        })
        token = res.json()["access_token"]
        return {"Authorization": f"Bearer {token}"}

    async def test_search_all(self, client: AsyncClient):
        headers = await self._auth_header(client)
        res = await client.post("/api/v1/search", json={"query": "test query"}, headers=headers)
        assert res.status_code == 200
        data = res.json()
        assert "results" in data
        assert "total" in data

    async def test_search_with_sources(self, client: AsyncClient):
        headers = await self._auth_header(client)
        res = await client.post("/api/v1/search", json={"query": "hello", "sources": ["memory"]}, headers=headers)
        assert res.status_code == 200

    async def test_search_empty_query_fails(self, client: AsyncClient):
        headers = await self._auth_header(client)
        res = await client.post("/api/v1/search", json={"query": ""}, headers=headers)
        assert res.status_code == 422

    async def test_search_provenance_is_honest_keyword(self, client: AsyncClient, db_session):
        # Sprint 1 (FM-12): global search is ILIKE keyword matching. It must
        # not stamp "hybrid"/tsvector/embedding provenance it never used;
        # the vector+RRF path lives in MemoryService.search_memories.
        # Asserted at the service layer: the SearchResult response model does
        # not declare provenance/lineage, so the HTTP response strips them.
        headers = await self._auth_header(client)
        ws_res = await client.post("/api/v1/workspaces", json={"name": "Provenance WS"}, headers=headers)
        assert ws_res.status_code == 201, ws_res.text
        ws_id = ws_res.json()["id"]
        up = await client.post(
            f"/api/v1/documents?workspace_id={ws_id}",
            files={"file": ("provenance_note_x.txt", b"provenance body", "text/plain")},
            headers=headers,
        )
        assert up.status_code == 201, up.text

        from api.services.search_service import search_service

        out = await search_service.search_all(
            query="provenance_note_x",
            tenant_id=None,
            sources=None,
            limit=20,
            offset=0,
            db=db_session,
            filters=None,
            workspace_id=ws_id,
        )
        results = out["results"]
        # Ingestion fans the upload out to document + memory rows, so the
        # count is fan-out dependent; the provenance contract is per-result.
        assert len(results) >= 1
        for r in results:
            assert r["provenance"]["retrieval"] == "keyword"
            assert r["lineage"]["tsvector"] is False
            assert r["lineage"]["embedding_model"] is None


class TestSearchInfrastructure:
    async def test_noop_index(self):
        from api.infrastructure.search import NoopSearchIndex
        idx = NoopSearchIndex()
        await idx.index([])
        results = await idx.search("test")
        assert results == []
        await idx.delete("x")
        await idx.clear()

    async def test_postgres_fallback_index_search(self):
        from api.infrastructure.search import PostgresFallbackIndex

        mock_exec_result = MagicMock()
        mock_exec_result.fetchall.return_value = []
        mock_session = MagicMock()
        mock_session.__aenter__.return_value = mock_session
        mock_session.commit = AsyncMock()
        mock_session.execute = AsyncMock(return_value=mock_exec_result)
        mock_factory = MagicMock(return_value=mock_session)

        idx = PostgresFallbackIndex(session_factory=mock_factory)
        results = await idx.search("test", {"limit": 5, "offset": 0})
        assert isinstance(results, list)

    async def test_postgres_fallback_index(self):
        from api.infrastructure.search import PostgresFallbackIndex

        mock_exec_result = MagicMock()
        mock_exec_result.fetchall.return_value = []
        mock_session = MagicMock()
        mock_session.__aenter__.return_value = mock_session
        mock_session.commit = AsyncMock()
        mock_session.execute = AsyncMock(return_value=mock_exec_result)
        mock_factory = MagicMock(return_value=mock_session)

        idx = PostgresFallbackIndex(session_factory=mock_factory)

        docs = [{"id": "1", "title": "test", "content": "hello world", "source_type": "memory", "tenant_id": "t1"}]
        await idx.index(docs)
        assert mock_session.execute.called

        mock_session.reset_mock()
        mock_session.execute = AsyncMock(return_value=mock_exec_result)
        await idx.delete("1")
        assert mock_session.execute.called

        mock_session.reset_mock()
        mock_session.execute = AsyncMock(return_value=mock_exec_result)
        await idx.clear()
        assert mock_session.execute.called

    async def test_get_search_index_from_env(self):
        from api.infrastructure.search import get_search_index
        with patch.dict(os.environ, {"MEILISEARCH_URL": "", "ALGOLIA_APP_ID": ""}):
            idx = get_search_index()
            from api.infrastructure.search import PostgresFallbackIndex
            assert isinstance(idx, PostgresFallbackIndex)

    async def test_get_search_index_algolia(self):
        from api.infrastructure.search import get_search_index, AlgoliaIndex
        with patch.dict(os.environ, {"ALGOLIA_APP_ID": "test_app_id"}):
            idx = get_search_index()
            assert isinstance(idx, AlgoliaIndex)

    async def test_get_search_index_meili_not_installed(self):
        from api.infrastructure.search import get_search_index
        with patch.dict(os.environ, {"MEILISEARCH_URL": "http://localhost:7700", "ALGOLIA_APP_ID": ""}):
            import builtins
            original_import = builtins.__import__

            def mock_import(name, *args, **kwargs):
                if name == "meilisearch":
                    raise ImportError
                return original_import(name, *args, **kwargs)

            with patch("builtins.__import__", side_effect=mock_import):
                idx = get_search_index()
                from api.infrastructure.search import PostgresFallbackIndex
                assert isinstance(idx, PostgresFallbackIndex)

    async def test_algolia_index_operations(self):
        from api.infrastructure.search import AlgoliaIndex
        idx = AlgoliaIndex(app_id="test_app", api_key="test_key", index_name="test_idx")
        assert idx._app_id == "test_app"
        assert idx._api_key == "test_key"
        assert "test_app-dsn.algolia.net" in idx._base_url

        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {"hits": [{"objectID": "1", "title": "test"}]}

        with patch("httpx.AsyncClient.post", new_callable=AsyncMock) as mock_post:
            mock_post.return_value = mock_resp
            
            await idx.index([{"id": "1", "title": "test"}])
            assert mock_post.called

            res = await idx.search("test")
            assert len(res) == 1
            assert res[0]["title"] == "test"

            await idx.clear()
            assert mock_post.called

        with patch("httpx.AsyncClient.delete", new_callable=AsyncMock) as mock_del:
            mock_del.return_value.status_code = 200
            await idx.delete("1")
            assert mock_del.called

    async def test_meilisearch_index_requires_import(self):
        from api.infrastructure.search import MeilisearchIndex
        idx = MeilisearchIndex()
        with pytest.raises(RuntimeError, match="meilisearch is not installed"):
            await idx.index([])

    async def test_meilisearch_index_search_no_client(self):
        from api.infrastructure.search import MeilisearchIndex
        idx = MeilisearchIndex()
        with pytest.raises(RuntimeError, match="meilisearch is not installed"):
            await idx.search("test")
