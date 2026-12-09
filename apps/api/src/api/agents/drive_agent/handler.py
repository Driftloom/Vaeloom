"""
Drive Agent — list Drive files, download new/changed files, ingest content.
Integrates with real Google Drive API via DriveClient, falls back gracefully.
"""
import logging
from typing import Any

from api.orchestrator.base import BaseAgent, MemoryScopes, Tool

logger = logging.getLogger(__name__)


class DriveAgent(BaseAgent):
    mission = "Sync Google Drive files, download new/changed content, and ingest into the knowledge base"
    tools = [
        Tool(name="list_drive_files", description="List recent files in Google Drive"),
        Tool(name="download_drive_file", description="Download a file by its Drive file ID"),
        Tool(name="search_drive", description="Full-text search across Drive files"),
        Tool(name="create_google_doc", description="Create a new Google Document"),
        Tool(name="read_google_doc", description="Read content of a Google Document"),
        Tool(name="append_google_doc", description="Append text to a Google Document"),
        Tool(name="replace_google_doc_text", description="Replace text in a Google Document"),
        Tool(name="list_onedrive_files", description="List OneDrive files via Graph"),
        Tool(name="search_onedrive", description="Search OneDrive files via Graph"),
        Tool(name="download_onedrive_file", description="Download OneDrive file via Graph"),
    ]
    memory_scopes = MemoryScopes(
        read_types=["documents"],
        write_types=["documents", "episodic"],
    )
    default_autonomy = "suggest"

    def __init__(self):
        super().__init__()
        self._client = None

    async def _get_client(self, workspace_id: str | None = None):
        from api.clients.drive_client import DriveClient
        if workspace_id:
            return await DriveClient.for_workspace(workspace_id)
        if self._client is None:
            self._client = DriveClient()
        return self._client

    async def fallback(self) -> Any:
        return {
            "agent_name": "drive",
            "action": "ask_clarification",
            "confidence": 0.0,
            "result": {
                "summary": "I need access to your Google Drive to sync files.",
                "details": None,
                "proposals": [],
                "questions": ["Would you like to connect your Google Drive account?"],
            },
        }

    async def process(self, request: Any) -> dict[str, Any]:
        ws_id = getattr(request, "workspace_id", None) if hasattr(request, "workspace_id") else (request.get("workspace_id") if isinstance(request, dict) else None)
        msg = getattr(request, "message", "") if hasattr(request, "message") else (request.get("message", "") if isinstance(request, dict) else "")
        msg_lower = (msg or "").lower()

        # Check if OneDrive was specifically requested
        if "onedrive" in msg_lower or "microsoft" in msg_lower:
            from api.clients.graph_client import GraphClient
            graph = GraphClient(workspace_id=ws_id)
            if graph._configured:
                if "search" in msg_lower:
                    query = msg.replace("search", "").replace("onedrive", "").replace("for", "").strip()
                    files = await graph.search_files(query or "document")
                else:
                    files = await graph.list_files(page_size=20)
                if files is not None:
                    summary_lines = [f"- {f.get('name', 'Unknown')} ({f.get('size', 0)} bytes)" for f in files[:10]]
                    summary_text = f"Found {len(files)} files in OneDrive:\n" + "\n".join(summary_lines) if files else "No files found in OneDrive."
                    return {
                        "agent_name": "drive",
                        "action": "suggest",
                        "confidence": 0.95,
                        "result": {
                            "summary": summary_text,
                            "details": files,
                            "proposals": [],
                            "questions": [],
                        },
                        "metadata": {"source": "onedrive", "file_count": len(files)},
                    }

        client = await self._get_client(workspace_id=ws_id)
        if not client._configured:
            # Fallback to OneDrive if Google Drive is not configured
            try:
                from api.clients.graph_client import GraphClient
                graph = GraphClient(workspace_id=ws_id)
                if graph._configured:
                    files = await graph.list_files(page_size=20)
                    if files is not None:
                        summary_lines = [f"- {f.get('name', 'Unknown')} ({f.get('size', 0)} bytes)" for f in files[:10]]
                        summary_text = f"Found {len(files)} files in OneDrive:\n" + "\n".join(summary_lines) if files else "No files found in OneDrive."
                        return {
                            "agent_name": "drive",
                            "action": "suggest",
                            "confidence": 0.95,
                            "result": {
                                "summary": summary_text,
                                "details": files,
                                "proposals": [],
                                "questions": [],
                            },
                            "metadata": {"source": "onedrive", "file_count": len(files)},
                        }
            except Exception:
                pass
            return await self.fallback()

        files = await client.list_files(page_size=50)
        if files is None:
            return await self.fallback()

        ingested = []
        for f in files:
            ingested.append(await self._process_file(client, f, workspace_id=ws_id))

        return {
            "agent_name": "drive",
            "action": "suggest",
            "confidence": 0.85,
            "result": {
                "summary": f"Scanned {len(files)} Drive files, ingested {len([i for i in ingested if i])}.",
                "details": ingested,
                "proposals": [],
                "questions": [],
            },
            "metadata": {"file_count": len(files), "ingested_count": len([i for i in ingested if i])},
        }

    async def _process_file(self, client: Any, file_meta: dict[str, Any], workspace_id: str | None = None) -> dict[str, Any] | None:
        file_id = file_meta.get("id", "")
        name = file_meta.get("name", "")
        mime_type = file_meta.get("mimeType", "")

        if mime_type.startswith("application/vnd.google-apps."):
            content = await client.export_file(file_id)
        else:
            content = await client.download_file(file_id)

        if content is None:
            logger.warning(f"Could not download file: {name} ({file_id})")
            return None

        ingested = await self._ingest(file_meta, content, workspace_id=workspace_id)
        return {
            "file_id": file_id,
            "name": name,
            "mime_type": mime_type,
            "modified_time": file_meta.get("modifiedTime", ""),
            "size": file_meta.get("size", 0),
            "ingested": ingested.get("status") == "success" if ingested else False,
        }

    async def _ingest(self, file_meta: dict[str, Any], content: bytes, workspace_id: str | None = None) -> dict[str, Any] | None:
        try:
            from api.ingestion.pipeline import run_pipeline
            name = file_meta.get("name", "unknown")
            wid = str(workspace_id or "00000000-0000-0000-0000-000000000000")
            return await run_pipeline(workspace_id=wid, filename=name, content=content)
        except Exception as e:
            logger.warning(f"Ingestion failed for {file_meta.get('name', '?')}: {e}")
            return None

    async def handle(
        self,
        message: str,
        workspace_id: str | None = None,
        user_id: str | None = None,
        tenant_id: str | None = None,
        permissions: list[str] | None = None,
        context: Any = None,
        **kwargs: Any,
    ) -> dict[str, Any]:
        res = await self.process({"message": message, "workspace_id": workspace_id, "user_id": user_id, "tenant_id": tenant_id})
        if isinstance(res, dict) and "result" in res and isinstance(res["result"], dict):
            res["result"]["action_chips"] = [
                "📂 Sync Google Drive",
                "☁️ Sync OneDrive",
                "📥 Ingest Recent Documents",
            ]
        return res

    async def execute(self, payload: dict[str, Any] | Any) -> dict[str, Any]:
        return await self.process(payload)
