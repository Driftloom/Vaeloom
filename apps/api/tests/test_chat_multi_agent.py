import pytest
from httpx import AsyncClient

pytestmark = pytest.mark.asyncio


class TestChatMultiAgent:
    async def _auth_header(self, client: AsyncClient) -> dict:
        res = await client.post(
            "/api/v1/auth/signup",
            json={"email": "multiagent@test.com", "password": "TestPassword123!"},
        )
        token = res.json()["access_token"]
        return {"Authorization": f"Bearer {token}"}

    async def test_get_model_catalog(self, client: AsyncClient, monkeypatch):
        import httpx

        from api.config import settings
        from api.services import model_discovery_service as mds

        headers = await self._auth_header(client)

        # 1. With zero real reachable providers, the endpoint returns honest empty state
        #    plus per-provider connection statuses — never fake/static fallback rows.
        monkeypatch.setattr(settings, "openai_api_key", "")
        monkeypatch.setattr(settings, "anthropic_api_key", "")
        monkeypatch.setattr(settings, "gemini_api_key", "")
        monkeypatch.setattr(settings, "groq_api_key", "")
        monkeypatch.setattr(settings, "ollama_api_key", "")
        monkeypatch.setattr(settings, "ollama_base_url", "https://ollama.com")
        monkeypatch.setattr(settings, "llm_api_key", "")
        mds.invalidate_model_discovery_cache()

        res_empty = await client.get("/api/v1/agents/models", headers=headers)
        assert res_empty.status_code == 200, res_empty.text
        empty_data = res_empty.json()
        assert empty_data["models"] == []
        assert empty_data["connectedProviderCount"] == 0
        assert empty_data["defaultModel"] is None
        assert empty_data["default_model"] is None
        assert empty_data["active_default"] is None
        assert isinstance(empty_data["providers"], list)
        assert all(p["status"] == "missing_key" for p in empty_data["providers"])

        # 2. When a provider key is configured, /api/v1/agents/models discovers models live.
        monkeypatch.setattr(settings, "openai_api_key", "sk-live-test-key")
        mds.invalidate_model_discovery_cache()
        mds._metadata_cache = None

        class _MockClient:
            def __init__(self, *args, **kwargs):
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

            async def get(self, url: str, headers=None, params=None):
                if url.startswith("https://api.openai.com/v1/models"):
                    return httpx.Response(200, json={"data": [{"id": "gpt-4o"}, {"id": "o3-mini"}]})
                return httpx.Response(503, json={})

        monkeypatch.setattr(httpx, "AsyncClient", _MockClient)
        res = await client.get("/api/v1/agents/models?refresh=true", headers=headers)
        assert res.status_code == 200, res.text
        data = res.json()
        assert len(data["models"]) == 2
        assert data["connectedProviderCount"] == 1
        assert data["default_model"] == data["active_default"]
        assert data["defaultModel"] == data["active_default"]
        defaults = [m for m in data["models"] if m["isDefault"]]
        assert len(defaults) == 1
        assert defaults[0]["id"] == data["active_default"]
        for m in data["models"]:
            val = m.get("description") or ""
            assert not any(ord(ch) > 0x2000 for ch in val), f"non-ASCII icon in {m['id']}: {val!r}"
        first_model = data["models"][0]
        for key in ("id", "provider", "tier", "maxTokens", "costPer1kInput", "costPer1kOutput", "status"):
            assert key in first_model


    async def test_multi_agent_chat_stream(self, client: AsyncClient):
        headers = await self._auth_header(client)
        ws_res = await client.post("/api/v1/workspaces", json={"name": "squad-ws"}, headers=headers)
        assert ws_res.status_code == 201, ws_res.text
        ws_id = ws_res.json().get("id") or ws_res.json().get("workspace_id")

        payload = {
            "workspaceId": str(ws_id),
            "message": "Analyze my technical experience and optimize ATS keywords",
            "agentNames": ["resume", "ats"],
            "model": "gpt-4o-mini",
            "temperature": 0.7,
        }

        res = await client.post(
            "/api/v1/agents/chat/stream",
            json=payload,
            headers=headers,
        )
        assert res.status_code == 200, res.text
        assert "text/event-stream" in res.headers.get("content-type", "")

        events: list[str] = []
        body_text = res.text
        for line in body_text.splitlines():
            if line.startswith("event:"):
                events.append(line.replace("event:", "").strip())

        assert "supervisor_start" in events
        assert "done" in events
        # Verify either agent_start, agent_token, or supervisor_agent_done exists
        assert any(e in events for e in ("agent_start", "agent_token", "agent_done", "supervisor_agent_done"))

    async def test_pin_message_to_memory(self, client: AsyncClient):
        headers = await self._auth_header(client)
        ws_res = await client.post("/api/v1/workspaces", json={"name": "pin-memory-ws"}, headers=headers)
        assert ws_res.status_code == 201, ws_res.text
        ws_id = ws_res.json().get("id") or ws_res.json().get("workspace_id")

        conv_res = await client.post(
            f"/api/v1/workspaces/{ws_id}/conversations",
            json={"title": "Strategy Session", "agent_name": "resume"},
            headers=headers,
        )
        assert conv_res.status_code == 201, conv_res.text
        conv_id = conv_res.json()["id"]

        msg_content = "Key achievement: Scaled distributed system throughput by 300% across Kubernetes clusters."
        msg_res = await client.post(
            f"/api/v1/workspaces/{ws_id}/conversations/{conv_id}/messages",
            json={
                "client_id": "test-msg-client-1",
                "role": "agent",
                "text": msg_content,
                "agent_name": "resume",
            },
            headers=headers,
        )
        assert msg_res.status_code in (200, 201), msg_res.text
        msg_id = msg_res.json()["id"]

        pin_res = await client.post(
            f"/api/v1/workspaces/{ws_id}/conversations/{conv_id}/messages/{msg_id}/pin-memory",
            headers=headers,
        )
        assert pin_res.status_code == 201, pin_res.text
        pin_data = pin_res.json()

        assert pin_data["type"] == "knowledge"
        assert pin_data["domain"] == "chat"
        assert msg_content in pin_data["content"]
        assert pin_data["metadata"]["pinned_from_chat"] is True
        assert pin_data["metadata"]["message_id"] == str(msg_id)

        # Verify retrieval via memory API
        mem_id = pin_data["id"]
        get_res = await client.get(f"/api/v1/memories/{mem_id}", headers=headers)
        assert get_res.status_code == 200, get_res.text
        assert get_res.json()["id"] == mem_id

    async def test_pin_message_to_memory_accepts_client_id(self, client: AsyncClient):
        headers = await self._auth_header(client)
        ws_res = await client.post("/api/v1/workspaces", json={"name": "pin-client-id-ws"}, headers=headers)
        assert ws_res.status_code == 201, ws_res.text
        ws_id = ws_res.json().get("id") or ws_res.json().get("workspace_id")

        conv_res = await client.post(
            f"/api/v1/workspaces/{ws_id}/conversations",
            json={"title": "Client ID Pin", "agent_name": "resume"},
            headers=headers,
        )
        assert conv_res.status_code == 201, conv_res.text
        conv_id = conv_res.json()["id"]

        client_msg_id = "m_3_674c8ea1"
        msg_content = "Prepared leadership story for architecture review."
        msg_res = await client.post(
            f"/api/v1/workspaces/{ws_id}/conversations/{conv_id}/messages",
            json={
                "client_id": client_msg_id,
                "role": "agent",
                "text": msg_content,
                "agent_name": "resume",
            },
            headers=headers,
        )
        assert msg_res.status_code in (200, 201), msg_res.text
        server_msg_id = msg_res.json()["id"]

        pin_res = await client.post(
            f"/api/v1/workspaces/{ws_id}/conversations/{conv_id}/messages/{client_msg_id}/pin-memory",
            headers=headers,
        )
        assert pin_res.status_code == 201, pin_res.text
        pin_data = pin_res.json()
        assert pin_data["metadata"]["message_id"] == str(server_msg_id)
        assert msg_content in pin_data["content"]
