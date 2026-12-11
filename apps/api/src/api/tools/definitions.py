"""
MCP-shaped tool definitions for Vaeloom agents.
Every tool follows the MCP format: name, description, input_schema, output_schema, required_scope.
"""
from typing import Any

from pydantic import BaseModel


class ToolDefinition(BaseModel):
    """MCP-shaped tool definition."""
    name: str
    description: str
    input_schema: dict[str, Any]
    output_schema: dict[str, Any]
    required_scope: str
    category: str  # memory_read | memory_write | connector_read | connector_write | system
    trust_class: str = "first_party"  # core_trusted | first_party | mcp.read | mcp.workspace.write | mcp.external.write | untrusted


# ── Memory Read Tools ──────────────────────────────────────────────

SEARCH_DOCUMENTS = ToolDefinition(
    name="search_documents",
    description="Search across user documents with semantic search",
    input_schema={
        "type": "object",
        "properties": {
            "query": {"type": "string"},
            "limit": {"type": "integer", "default": 10},
        },
        "required": ["query"],
    },
    output_schema={"type": "array", "items": {"$ref": "Document"}},
    required_scope="memory.read",
    category="memory_read",
)

QUERY_GRAPH = ToolDefinition(
    name="query_graph",
    description="Query the knowledge graph for entities and relationships",
    input_schema={
        "type": "object",
        "properties": {
            "query": {"type": "string"},
            "entity_type": {"type": "string", "default": "any"},
            "limit": {"type": "integer", "default": 20},
        },
        "required": ["query"],
    },
    output_schema={"type": "array", "items": {"$ref": "GraphNode"}},
    required_scope="memory.read",
    category="memory_read",
)

GET_ENTITY = ToolDefinition(
    name="get_entity",
    description="Retrieve a specific entity by ID from the knowledge graph",
    input_schema={
        "type": "object",
        "properties": {"entity_id": {"type": "string"}},
        "required": ["entity_id"],
    },
    output_schema={"$ref": "GraphNode"},
    required_scope="memory.read",
    category="memory_read",
)

SEARCH_MEMORIES = ToolDefinition(
    name="search_memories",
    description="Search workspace semantic memories and user knowledge base "
    "facts. Uses hybrid vector+keyword retrieval with rank fusion.",
    input_schema={
        "type": "object",
        "properties": {
            "query": {"type": "string"},
            "category": {
                "type": "string",
                "default": "all",
                "description": "Memory type to narrow by, or 'all'. Valid: profile, "
                "document, career, episodic, preference, working, note, fact, project, "
                "skill, organization, relationship, event, insight, goal, feedback, "
                "decision, knowledge, reference, contact, financial, health, learning, workflow.",
            },
            "limit": {"type": "integer", "default": 10},
            "strategy": {
                "type": "string",
                "enum": ["hybrid", "vector", "keyword"],
                "default": "hybrid",
                "description": "hybrid fuses vector and keyword results via RRF; "
                "vector is semantic only; keyword is exact-text only.",
            },
            "include_superseded": {
                "type": "boolean",
                "default": False,
                "description": "Include superseded history so corrections stay auditable.",
            },
        },
        "required": ["query"],
    },
    output_schema={
        "type": "array",
        "items": {
            "type": "object",
            "properties": {
                "id": {"type": "string"},
                "title": {"type": "string"},
                "summary": {"type": "string"},
                "content": {"type": "string"},
                "category": {"type": "string"},
                "source_type": {"type": "string"},
                "tags": {"type": "array", "items": {"type": "string"}},
                "created_at": {"type": "string"},
                "score": {
                    "type": "number",
                    "description": "Real retrieval score from rank fusion; rank by it.",
                },
            },
        },
    },
    required_scope="memory.read",
    category="memory_read",
)


# ── Memory Write Tools ─────────────────────────────────────────────

CREATE_ENTITY = ToolDefinition(
    name="create_entity",
    description="Create a new entity in the knowledge graph",
    input_schema={
        "type": "object",
        "properties": {
            "name": {"type": "string"},
            "entity_type": {"type": "string"},
            "properties": {"type": "object"},
        },
        "required": ["name", "entity_type"],
    },
    output_schema={"$ref": "GraphNode"},
    required_scope="memory.write",
    category="memory_write",
)

MERGE_ENTITIES = ToolDefinition(
    name="merge_entities",
    description="Merge two duplicate entities in the knowledge graph",
    input_schema={
        "type": "object",
        "properties": {
            "source_id": {"type": "string"},
            "target_id": {"type": "string"},
        },
        "required": ["source_id", "target_id"],
    },
    output_schema={"$ref": "GraphNode"},
    required_scope="memory.write",
    category="memory_write",
)

CREATE_MEMORY = ToolDefinition(
    name="create_memory",
    description="Create or store a persistent memory, fact, or user preference in the workspace",
    input_schema={
        "type": "object",
        "properties": {
            "content": {"type": "string"},
            "category": {
                "type": "string",
                "default": "preference",
                "description": "Memory type. Valid: profile, document, career, episodic, "
                "preference, working, note, fact, project, skill, organization, "
                "relationship, event, insight, goal, feedback, decision, knowledge, "
                "reference, contact, financial, health, learning, workflow. "
                "An unrecognised value is stored as 'note'.",
            },
            "confidence": {"type": "number", "default": 1.0},
        },
        "required": ["content"],
    },
    output_schema={
        "type": "object",
        "properties": {
            "id": {"type": "string"},
            "status": {"type": "string"},
            "type": {"type": "string"},
            "embedded": {
                "type": "boolean",
                "description": "False when no vector backend was available, so the "
                "memory is stored but will not match semantic search yet.",
            },
        },
    },
    required_scope="memory.write",
    category="memory_write",
)

SYNC_VAULT = ToolDefinition(
    name="sync_vault",
    description=(
        "Record a manual vault sync request and report current vault state; "
        "the desktop vaultsync client performs the git pull/rebase/commit/push "
        "cycle (there is no server-side sync engine)"
    ),
    input_schema={
        "type": "object",
        "properties": {
            "force": {
                "type": "boolean",
                "default": False,
                "description": "Deprecated no-op: sync execution belongs to the desktop vaultsync client.",
            },
        },
        "required": [],
    },
    output_schema={
        "type": "object",
        "properties": {
            "success": {"type": "boolean"},
            "executed": {"type": "boolean"},
            "workspace_id": {"type": "string"},
            "daemon_status": {"type": "string"},
            "files_found": {"type": "integer"},
            "last_pull_time": {"type": "string"},
            "last_push_time": {"type": "string"},
            "conflicts_count": {"type": "integer"},
            "message": {"type": "string"},
        },
    },
    required_scope="memory.write",
    category="memory_write",
)

INGEST_VAULT_NOTES = ToolDefinition(
    name="ingest_vault_notes",
    description="Parse and ingest vault markdown notes into structured memories and entities",
    input_schema={
        "type": "object",
        "properties": {
            "auto_extract_entities": {"type": "boolean", "default": True},
        },
        "required": [],
    },
    output_schema={
        "type": "object",
        "properties": {
            "status": {"type": "string"},
            "notes_processed": {"type": "integer"},
            "memories_created": {"type": "integer"},
            "entities_extracted": {"type": "integer"},
        },
    },
    required_scope="memory.write",
    category="memory_write",
)

CATEGORIZE_DOCUMENT = ToolDefinition(
    name="categorize_document",
    description="Assign a category and folder to a document",
    input_schema={
        "type": "object",
        "properties": {
            "document_id": {"type": "string"},
            "category": {"type": "string"},
            "folder": {"type": "string"},
        },
        "required": ["document_id", "category"],
    },
    output_schema={"type": "object", "properties": {"status": {"type": "string"}}},
    required_scope="memory.write",
    category="memory_write",
)

GET_DOCUMENT_CONTENT = ToolDefinition(
    name="get_document_content",
    description="Retrieve safe plain text content of a workspace document by ID with token/character bounding",
    input_schema={
        "type": "object",
        "properties": {
            "document_id": {"type": "string"},
            "max_chars": {"type": "integer", "default": 10000},
        },
        "required": ["document_id"],
    },
    output_schema={
        "type": "object",
        "properties": {
            "document_id": {"type": "string"},
            "title": {"type": "string"},
            "content": {"type": "string"},
            "chars_returned": {"type": "integer"},
        },
    },
    required_scope="memory.read",
    category="memory_read",
)

LIST_WORKSPACE_FOLDERS = ToolDefinition(
    name="list_workspace_folders",
    description="List all folders and directories in the workspace",
    input_schema={
        "type": "object",
        "properties": {
            "parent_id": {"type": "string", "description": "Optional parent folder ID"},
        },
        "required": [],
    },
    output_schema={
        "type": "object",
        "properties": {
            "folders": {"type": "array"},
            "count": {"type": "integer"},
        },
    },
    required_scope="memory.read",
    category="memory_read",
)

CREATE_WORKSPACE_FOLDER = ToolDefinition(
    name="create_workspace_folder",
    description="Create a new directory folder in the workspace",
    input_schema={
        "type": "object",
        "properties": {
            "name": {"type": "string"},
            "parent_id": {"type": "string"},
        },
        "required": ["name"],
    },
    output_schema={
        "type": "object",
        "properties": {
            "id": {"type": "string"},
            "name": {"type": "string"},
            "path": {"type": "string"},
        },
    },
    required_scope="workspace.write",
    category="system",
)

GET_DOCUMENT_VERSION = ToolDefinition(
    name="get_document_version",
    description="Retrieve revision history snapshots and checksums for a document",
    input_schema={
        "type": "object",
        "properties": {
            "document_id": {"type": "string"},
        },
        "required": ["document_id"],
    },
    output_schema={
        "type": "object",
        "properties": {
            "document_id": {"type": "string"},
            "versions": {"type": "array"},
        },
    },
    required_scope="memory.read",
    category="memory_read",
)

RESTORE_DOCUMENT_VERSION = ToolDefinition(
    name="restore_document_version",
    description="Restore an older revision snapshot as the active document version",
    input_schema={
        "type": "object",
        "properties": {
            "document_id": {"type": "string"},
            "version_id": {"type": "string"},
        },
        "required": ["document_id", "version_id"],
    },
    output_schema={
        "type": "object",
        "properties": {
            "status": {"type": "string"},
            "document_id": {"type": "string"},
            "restored_version": {"type": "integer"},
        },
    },
    required_scope="workspace.write",
    category="system",
)

SHARE_WORKSPACE_DOCUMENT = ToolDefinition(
    name="share_workspace_document",
    description="Grant explicit view or edit access on a document to another workspace",
    input_schema={
        "type": "object",
        "properties": {
            "document_id": {"type": "string"},
            "target_workspace_id": {"type": "string"},
            "permission": {"type": "string", "enum": ["view", "edit"], "default": "view"},
        },
        "required": ["document_id", "target_workspace_id"],
    },
    output_schema={
        "type": "object",
        "properties": {
            "share_id": {"type": "string"},
            "document_id": {"type": "string"},
            "target_workspace_id": {"type": "string"},
        },
    },
    required_scope="workspace.write",
    category="system",
)

GET_DOCUMENT_AUDIT_HISTORY = ToolDefinition(
    name="get_document_audit_history",
    description="Retrieve immutable audit action log (renames, archives, restores) for a document",
    input_schema={
        "type": "object",
        "properties": {
            "document_id": {"type": "string"},
        },
        "required": ["document_id"],
    },
    output_schema={
        "type": "object",
        "properties": {
            "actions": {"type": "array"},
            "count": {"type": "integer"},
        },
    },
    required_scope="memory.read",
    category="memory_read",
)


# ── Connector Read Tools ───────────────────────────────────────────

SEARCH_GMAIL = ToolDefinition(
    name="search_gmail",
    description="Search the user's Gmail for emails matching a query",
    input_schema={
        "type": "object",
        "properties": {
            "query": {"type": "string"},
            "max_results": {"type": "integer", "default": 20},
            "after_date": {"type": "string", "format": "date"},
        },
        "required": ["query"],
    },
    output_schema={"type": "array", "items": {"$ref": "Email"}},
    required_scope="connector.gmail.read",
    category="connector_read",
)

SEARCH_JOBS = ToolDefinition(
    name="search_jobs",
    description="Search connected job platforms for matching roles",
    input_schema={
        "type": "object",
        "properties": {
            "keywords": {"type": "array", "items": {"type": "string"}},
            "location": {"type": "string"},
            "remote_ok": {"type": "boolean", "default": True},
            "limit": {"type": "integer", "default": 20},
        },
        "required": ["keywords"],
    },
    output_schema={"type": "array", "items": {"$ref": "JobPosting"}},
    required_scope="connector.jobs.read",
    category="connector_read",
)

LIST_CALENDAR_EVENTS = ToolDefinition(
    name="list_calendar_events",
    description="List calendar events in a date range",
    input_schema={
        "type": "object",
        "properties": {
            "start_date": {"type": "string", "format": "date"},
            "end_date": {"type": "string", "format": "date"},
        },
        "required": ["start_date", "end_date"],
    },
    output_schema={"type": "array", "items": {"$ref": "CalendarEvent"}},
    required_scope="connector.calendar.read",
    category="connector_read",
)


LIST_DRIVE_FILES = ToolDefinition(
    name="list_drive_files",
    description="List files in Google Drive (name, mimeType, size, modifiedTime)",
    input_schema={
        "type": "object",
        "properties": {
            "query": {"type": "string", "description": "Drive query (e.g. \"trashed = false\")", "default": "trashed = false"},
            "page_size": {"type": "integer", "default": 50},
        },
        "required": [],
    },
    output_schema={"type": "array", "items": {"type": "object"}},
    required_scope="connector.drive.read",
    category="connector_read",
)

SEARCH_DRIVE = ToolDefinition(
    name="search_drive",
    description="Full-text search across Google Drive files",
    input_schema={
        "type": "object",
        "properties": {
            "query": {"type": "string", "description": "Search terms for fullText search"},
            "page_size": {"type": "integer", "default": 20},
        },
        "required": ["query"],
    },
    output_schema={"type": "array", "items": {"type": "object"}},
    required_scope="connector.drive.read",
    category="connector_read",
)

DOWNLOAD_DRIVE_FILE = ToolDefinition(
    name="download_drive_file",
    description="Download a Google Drive file by file ID (binary content; Google Docs auto-exported as PDF)",
    input_schema={
        "type": "object",
        "properties": {
            "file_id": {"type": "string", "description": "Drive file ID"},
            "mime_type": {"type": "string", "description": "Export MIME for Google Docs (default application/pdf)"},
        },
        "required": ["file_id"],
    },
    output_schema={"type": "object", "properties": {"file_id": {"type": "string"}, "name": {"type": "string"}, "size_bytes": {"type": "integer"}, "content_base64": {"type": "string"}}},
    required_scope="connector.drive.read",
    category="connector_read",
)


CREATE_GOOGLE_DOC = ToolDefinition(
    name="create_google_doc",
    description="Create a new Google Document via Google Docs API",
    input_schema={
        "type": "object",
        "properties": {
            "title": {"type": "string", "description": "Title of the new document"},
            "initial_text": {"type": "string", "description": "Optional initial text/content to insert", "default": ""},
        },
        "required": ["title"],
    },
    output_schema={"type": "object", "properties": {"document_id": {"type": "string"}, "title": {"type": "string"}, "url": {"type": "string"}}},
    required_scope="connector.docs.write",
    category="connector_write",
)

READ_GOOGLE_DOC = ToolDefinition(
    name="read_google_doc",
    description="Read full content of a Google Document via Docs API (returns clean structured Markdown/text)",
    input_schema={
        "type": "object",
        "properties": {
            "document_id": {"type": "string", "description": "Google Document ID"},
        },
        "required": ["document_id"],
    },
    output_schema={"type": "object", "properties": {"document_id": {"type": "string"}, "title": {"type": "string"}, "content": {"type": "string"}}},
    required_scope="connector.docs.read",
    category="connector_read",
)

APPEND_GOOGLE_DOC = ToolDefinition(
    name="append_google_doc",
    description="Append text or section to an existing Google Document via Docs API",
    input_schema={
        "type": "object",
        "properties": {
            "document_id": {"type": "string", "description": "Google Document ID"},
            "text": {"type": "string", "description": "Text to append"},
        },
        "required": ["document_id", "text"],
    },
    output_schema={"type": "object", "properties": {"status": {"type": "string"}, "document_id": {"type": "string"}}},
    required_scope="connector.docs.write",
    category="connector_write",
)

REPLACE_GOOGLE_DOC_TEXT = ToolDefinition(
    name="replace_google_doc_text",
    description="Replace placeholder text (e.g. {{candidate_name}}) in a Google Document via Docs API",
    input_schema={
        "type": "object",
        "properties": {
            "document_id": {"type": "string", "description": "Google Document ID"},
            "find_text": {"type": "string", "description": "Text or placeholder to search for"},
            "replace_text": {"type": "string", "description": "Replacement text"},
            "match_case": {"type": "boolean", "default": True},
        },
        "required": ["document_id", "find_text", "replace_text"],
    },
    output_schema={"type": "object", "properties": {"status": {"type": "string"}, "document_id": {"type": "string"}}},
    required_scope="connector.docs.write",
    category="connector_write",
)


SEARCH_GREENHOUSE_JOBS = ToolDefinition(
    name="search_greenhouse_jobs",
    description="Search Greenhouse boards (public, no auth) — supply board_token (e.g. 'openai', 'datadog')",
    input_schema={
        "type": "object",
        "properties": {
            "board_token": {"type": "string", "description": "Greenhouse board token / company slug"},
            "keywords": {"type": "array", "items": {"type": "string"}},
            "location": {"type": "string"},
            "limit": {"type": "integer", "default": 20},
        },
        "required": ["board_token"],
    },
    output_schema={"type": "array", "items": {"type": "object"}},
    required_scope="connector.jobs.read",
    category="connector_read",
)

SEARCH_LEVER_JOBS = ToolDefinition(
    name="search_lever_jobs",
    description="Search Lever postings (public, no auth) — supply company slug (e.g. 'lever', 'netflix')",
    input_schema={
        "type": "object",
        "properties": {
            "company": {"type": "string", "description": "Lever company slug"},
            "keywords": {"type": "array", "items": {"type": "string"}},
            "location": {"type": "string"},
            "limit": {"type": "integer", "default": 20},
        },
        "required": ["company"],
    },
    output_schema={"type": "array", "items": {"type": "object"}},
    required_scope="connector.jobs.read",
    category="connector_read",
)

SEARCH_JOBS_BOARD = ToolDefinition(
    name="search_jobs_board",
    description="Unified job board search — fans out to Greenhouse + Lever (public) + generic board; aggregates results",
    input_schema={
        "type": "object",
        "properties": {
            "board_token": {"type": "string", "description": "Optional Greenhouse board; if omitted uses Lever company fallback"},
            "company": {"type": "string", "description": "Optional Lever company slug"},
            "keywords": {"type": "array", "items": {"type": "string"}},
            "location": {"type": "string"},
            "limit": {"type": "integer", "default": 20},
        },
        "required": [],
    },
    output_schema={"type": "array", "items": {"type": "object"}},
    required_scope="connector.jobs.read",
    category="connector_read",
)

SEARCH_OUTLOOK_MAIL = ToolDefinition(
    name="search_outlook_mail",
    description="Search Outlook mail via Microsoft Graph (/me/messages, $search)",
    input_schema={
        "type": "object",
        "properties": {
            "query": {"type": "string"},
            "max_results": {"type": "integer", "default": 20},
        },
        "required": ["query"],
    },
    output_schema={"type": "array", "items": {"type": "object"}},
    required_scope="connector.outlook.read",
    category="connector_read",
)

DRAFT_OUTLOOK_MAIL = ToolDefinition(
    name="draft_outlook_mail",
    description="Draft Outlook mail via Graph (never sends — user approves in Outlook)",
    input_schema={
        "type": "object",
        "properties": {
            "to": {"type": "string"},
            "subject": {"type": "string"},
            "body": {"type": "string"},
        },
        "required": ["to", "subject", "body"],
    },
    output_schema={"type": "object", "properties": {"draft_id": {"type": "string"}}},
    required_scope="connector.outlook.write",
    category="connector_write",
)

LIST_OUTLOOK_CALENDAR_EVENTS = ToolDefinition(
    name="list_outlook_calendar_events",
    description="List Outlook calendar events in a date range via Microsoft Graph",
    input_schema={
        "type": "object",
        "properties": {
            "start_date": {"type": "string", "format": "date"},
            "end_date": {"type": "string", "format": "date"},
        },
        "required": ["start_date", "end_date"],
    },
    output_schema={"type": "array", "items": {"type": "object"}},
    required_scope="connector.calendar.read",
    category="connector_read",
)

CREATE_OUTLOOK_CALENDAR_EVENT = ToolDefinition(
    name="create_outlook_calendar_event",
    description="Create Outlook calendar event via Graph (approval-gated)",
    input_schema={
        "type": "object",
        "properties": {
            "title": {"type": "string"},
            "start_time": {"type": "string", "format": "date-time"},
            "end_time": {"type": "string", "format": "date-time"},
            "description": {"type": "string"},
        },
        "required": ["title", "start_time"],
    },
    output_schema={"type": "object", "properties": {"event_id": {"type": "string"}}},
    required_scope="connector.calendar.write",
    category="connector_write",
)

LIST_ONEDRIVE_FILES = ToolDefinition(
    name="list_onedrive_files",
    description="List OneDrive files via Microsoft Graph (/me/drive/root/children)",
    input_schema={
        "type": "object",
        "properties": {
            "query": {"type": "string", "default": ""},
            "page_size": {"type": "integer", "default": 50},
        },
        "required": [],
    },
    output_schema={"type": "array", "items": {"type": "object"}},
    required_scope="connector.drive.read",
    category="connector_read",
)

SEARCH_ONEDRIVE = ToolDefinition(
    name="search_onedrive",
    description="Full-text search OneDrive via Graph (/me/drive/root/search)",
    input_schema={
        "type": "object",
        "properties": {
            "query": {"type": "string"},
            "page_size": {"type": "integer", "default": 20},
        },
        "required": ["query"],
    },
    output_schema={"type": "array", "items": {"type": "object"}},
    required_scope="connector.drive.read",
    category="connector_read",
)

DOWNLOAD_ONEDRIVE_FILE = ToolDefinition(
    name="download_onedrive_file",
    description="Download OneDrive file by item ID via Graph (/me/drive/items/{id}/content)",
    input_schema={
        "type": "object",
        "properties": {
            "file_id": {"type": "string"},
        },
        "required": ["file_id"],
    },
    output_schema={"type": "object", "properties": {"file_id": {"type": "string"}, "name": {"type": "string"}, "size_bytes": {"type": "integer"}, "content_base64": {"type": "string"}}},
    required_scope="connector.drive.read",
    category="connector_read",
)


# ── Connector Write Tools ──────────────────────────────────────────

RENAME_FILE = ToolDefinition(
    name="rename_file",
    description="Rename a file in the user's workspace",
    input_schema={
        "type": "object",
        "properties": {
            "document_id": {"type": "string"},
            "new_name": {"type": "string"},
        },
        "required": ["document_id", "new_name"],
    },
    output_schema={"type": "object", "properties": {"status": {"type": "string"}}},
    required_scope="connector.write",
    category="connector_write",
)

MOVE_FILE = ToolDefinition(
    name="move_file",
    description="Move a file to a different folder in the workspace",
    input_schema={
        "type": "object",
        "properties": {
            "document_id": {"type": "string"},
            "target_folder": {"type": "string"},
        },
        "required": ["document_id", "target_folder"],
    },
    output_schema={"type": "object", "properties": {"status": {"type": "string"}}},
    required_scope="connector.write",
    category="connector_write",
)

DRAFT_EMAIL = ToolDefinition(
    name="draft_email",
    description="Draft an email response (never sends — user must approve)",
    input_schema={
        "type": "object",
        "properties": {
            "to": {"type": "string"},
            "subject": {"type": "string"},
            "body": {"type": "string"},
            "reply_to_id": {"type": "string"},
        },
        "required": ["to", "subject", "body"],
    },
    output_schema={"type": "object", "properties": {"draft_id": {"type": "string"}}},
    required_scope="connector.gmail.write",
    category="connector_write",
)

CREATE_CALENDAR_EVENT = ToolDefinition(
    name="create_calendar_event",
    description="Create a calendar event (requires user approval unless reminder-only)",
    input_schema={
        "type": "object",
        "properties": {
            "title": {"type": "string"},
            "start_time": {"type": "string", "format": "date-time"},
            "end_time": {"type": "string", "format": "date-time"},
            "description": {"type": "string"},
        },
        "required": ["title", "start_time"],
    },
    output_schema={"type": "object", "properties": {"event_id": {"type": "string"}}},
    required_scope="connector.calendar.write",
    category="connector_write",
)


# ── Web / Research Tools ─────────────────────────────────────────

WEB_SEARCH = ToolDefinition(
    name="web_search",
    description="Real-time web search for company news, salaries, and industry trends",
    input_schema={
        "type": "object",
        "properties": {
            "query": {"type": "string", "description": "Search query"},
            "limit": {"type": "integer", "default": 10},
            "domain": {"type": "string", "description": "Optional domain filter e.g. linkedin.com"},
        },
        "required": ["query"],
    },
    output_schema={"type": "array", "items": {"type": "object"}},
    required_scope="system.web_search",
    category="system",
)

PARSE_DOCUMENT_OCR = ToolDefinition(
    name="parse_document_ocr",
    description="Extract structured text from PDFs, DOCX, scanned images, certificates",
    input_schema={
        "type": "object",
        "properties": {
            "document_id": {"type": "string"},
            "filename": {"type": "string"},
            "extract_tables": {"type": "boolean", "default": False},
        },
        "required": ["document_id"],
    },
    output_schema={"type": "object", "properties": {"text": {"type": "string"}, "tables": {"type": "array"}}},
    required_scope="memory.read",
    category="memory_read",
)

CALCULATE_ATS_DIFF = ToolDefinition(
    name="calculate_ats_diff",
    description="Compute granular diffs between master resume and target job descriptions",
    input_schema={
        "type": "object",
        "properties": {
            "resume_text": {"type": "string"},
            "job_description": {"type": "string"},
            "keywords": {"type": "array", "items": {"type": "string"}},
        },
        "required": ["resume_text", "job_description"],
    },
    output_schema={"type": "object"},
    required_scope="memory.read",
    category="memory_read",
)

CALCULATE_SEMANTIC_ATS_SCORE = ToolDefinition(
    name="calculate_semantic_ats_score",
    description=(
        "Score resume-to-job-description compatibility 0-100 using embedding "
        "cosine similarity plus keyword frequency matching"
    ),
    input_schema={
        "type": "object",
        "properties": {
            "resume_text": {"type": "string"},
            "job_description": {"type": "string"},
            "target_title": {"type": "string"},
        },
        "required": ["resume_text", "job_description"],
    },
    output_schema={
        "type": "object",
        "properties": {
            "score": {"type": "number"},
            "semantic_similarity": {"type": "number"},
            "keyword_match_pct": {"type": "number"},
            "matched_keywords": {"type": "array", "items": {"type": "string"}},
            "missing_keywords": {"type": "array", "items": {"type": "string"}},
        },
    },
    required_scope="memory.read",
    category="memory_read",
)

EXTRACT_MISSING_HARD_SKILLS = ToolDefinition(
    name="extract_missing_hard_skills",
    description="Identify technical skills, certifications, and tooling present in a job description but missing from the resume",
    input_schema={
        "type": "object",
        "properties": {
            "resume_text": {"type": "string"},
            "job_description": {"type": "string"},
        },
        "required": ["resume_text", "job_description"],
    },
    output_schema={
        "type": "object",
        "properties": {
            "missing_skills": {"type": "array", "items": {"type": "string"}},
            "present_skills": {"type": "array", "items": {"type": "string"}},
            "certifications": {"type": "array", "items": {"type": "string"}},
        },
    },
    required_scope="memory.read",
    category="memory_read",
)

AUDIT_ATS_FORMATTING = ToolDefinition(
    name="audit_ats_formatting",
    description="Scan resume text/markdown for ATS parser failure points: tables, non-standard headers, invalid date formats, graphics",
    input_schema={
        "type": "object",
        "properties": {
            "resume_markdown": {"type": "string"},
        },
        "required": ["resume_markdown"],
    },
    output_schema={
        "type": "object",
        "properties": {
            "issues": {"type": "array", "items": {"type": "object"}},
            "passed": {"type": "boolean"},
        },
    },
    required_scope="memory.read",
    category="memory_read",
)

# ── Browser / Scraping Tools ──────────────────────────────────────

BROWSE_JOB_PAGE = ToolDefinition(
    name="browse_job_page",
    description=(
        "Open a public job-posting URL in a headless browser and extract "
        "structured data: title, company, description, requirements, skills"
    ),
    input_schema={
        "type": "object",
        "properties": {
            "url": {"type": "string", "description": "Public https URL of the job posting"},
        },
        "required": ["url"],
    },
    output_schema={
        "type": "object",
        "properties": {
            "title": {"type": "string"},
            "company": {"type": "string"},
            "description": {"type": "string"},
            "requirements": {"type": "array", "items": {"type": "string"}},
            "skills_mentioned": {"type": "array", "items": {"type": "string"}},
        },
    },
    required_scope="system.browser.read",
    category="connector_read",
)

SCRAPE_COMPANY_INSIGHTS = ToolDefinition(
    name="scrape_company_insights",
    description=(
        "Aggregate web intelligence about a company: culture, recent news and "
        "funding, interview questions, and engineering tech stack"
    ),
    input_schema={
        "type": "object",
        "properties": {
            "company_name": {"type": "string"},
        },
        "required": ["company_name"],
    },
    output_schema={
        "type": "object",
        "properties": {
            "culture": {"type": "array"},
            "news_funding": {"type": "array"},
            "interview_questions": {"type": "array"},
            "tech_stack": {"type": "array"},
        },
    },
    required_scope="system.browser.read",
    category="connector_read",
)

VERIFY_APPLICATION_LINK = ToolDefinition(
    name="verify_application_link",
    description=(
        "Check that an application URL is live before the user applies — "
        "cheap HEAD probe (GET fallback), never renders the page"
    ),
    input_schema={
        "type": "object",
        "properties": {
            "url": {"type": "string", "description": "Public https application URL"},
        },
        "required": ["url"],
    },
    output_schema={
        "type": "object",
        "properties": {
            "reachable": {"type": "boolean"},
            "status_code": {"type": "integer"},
            "final_url": {"type": "string"},
        },
    },
    required_scope="system.browser.read",
    category="connector_read",
)

# ── GitHub / Slack / Notion / Sandbox Tools ──────────────────────────

FETCH_GITHUB_REPO = ToolDefinition(
    name="fetch_github_repo",
    description="Fetch commits, PRs, repos, and issues from GitHub API",
    input_schema={
        "type": "object",
        "properties": {
            "repo": {"type": "string", "description": "owner/repo"},
            "resource": {"type": "string", "enum": ["repo", "commits", "pulls", "issues", "profile"], "default": "repo"},
            "username": {"type": "string", "description": "GitHub username for profile resource"},
            "limit": {"type": "integer", "default": 20},
        },
        "required": ["repo"],
    },
    output_schema={"type": "object"},
    required_scope="connector.github.read",
    category="connector_read",
)

CREATE_GITHUB_ISSUE = ToolDefinition(
    name="create_github_issue",
    description="Create GitHub issues/PRs (approval-gated)",
    input_schema={
        "type": "object",
        "properties": {
            "repo": {"type": "string", "description": "owner/repo"},
            "title": {"type": "string"},
            "body": {"type": "string"},
            "labels": {"type": "array", "items": {"type": "string"}},
        },
        "required": ["repo", "title"],
    },
    output_schema={"type": "object", "properties": {"issue_id": {"type": "string"}, "url": {"type": "string"}}},
    required_scope="connector.github.write",
    category="connector_write",
)

SEARCH_GITHUB_REPOS = ToolDefinition(
    name="search_github_repos",
    description="Search GitHub repositories by query (stars, topic, language)",
    input_schema={
        "type": "object",
        "properties": {
            "query": {"type": "string", "description": "Search query, e.g. 'fastapi stars:>1000'"},
            "sort": {"type": "string", "enum": ["stars", "forks", "updated"], "default": "stars"},
            "order": {"type": "string", "enum": ["asc", "desc"], "default": "desc"},
            "limit": {"type": "integer", "default": 10},
        },
        "required": ["query"],
    },
    output_schema={"type": "array", "items": {"type": "object"}},
    required_scope="connector.github.read",
    category="connector_read",
)

GET_GITHUB_PROFILE = ToolDefinition(
    name="get_github_profile",
    description="Get public GitHub profile, repos stats and contribution summary",
    input_schema={
        "type": "object",
        "properties": {
            "username": {"type": "string", "description": "GitHub username"},
        },
        "required": ["username"],
    },
    output_schema={"type": "object"},
    required_scope="connector.github.read",
    category="connector_read",
)

LIST_GITHUB_ISSUES = ToolDefinition(
    name="list_github_issues",
    description="List issues for a repo (open/closed/all) with pagination",
    input_schema={
        "type": "object",
        "properties": {
            "repo": {"type": "string", "description": "owner/repo"},
            "state": {"type": "string", "enum": ["open", "closed", "all"], "default": "open"},
            "limit": {"type": "integer", "default": 20},
        },
        "required": ["repo"],
    },
    output_schema={"type": "array"},
    required_scope="connector.github.read",
    category="connector_read",
)

READ_GITHUB_FILE = ToolDefinition(
    name="read_github_file",
    description="Read a file's content from a GitHub repo (branch aware, base64 decoded)",
    input_schema={
        "type": "object",
        "properties": {
            "repo": {"type": "string", "description": "owner/repo"},
            "path": {"type": "string", "description": "File path within repo, e.g. 'README.md'"},
            "ref": {"type": "string", "description": "Branch/tag/commit (default default branch)"},
        },
        "required": ["repo", "path"],
    },
    output_schema={"type": "object", "properties": {"path": {"type": "string"}, "content": {"type": "string"}, "encoding": {"type": "string"}}},
    required_scope="connector.github.read",
    category="connector_read",
)

CREATE_GITHUB_PULL_REQUEST = ToolDefinition(
    name="create_github_pull_request",
    description="Create a GitHub pull request (approval-gated)",
    input_schema={
        "type": "object",
        "properties": {
            "repo": {"type": "string", "description": "owner/repo"},
            "title": {"type": "string"},
            "body": {"type": "string"},
            "head": {"type": "string", "description": "Source branch"},
            "base": {"type": "string", "description": "Target branch (default main)"},
            "draft": {"type": "boolean", "default": True},
        },
        "required": ["repo", "title", "head"],
    },
    output_schema={"type": "object", "properties": {"pr_id": {"type": "string"}, "url": {"type": "string"}}},
    required_scope="connector.github.write",
    category="connector_write",
)

SEND_SLACK_MESSAGE = ToolDefinition(
    name="send_slack_message",
    description="Send Slack alerts and notifications to workspaces",
    input_schema={
        "type": "object",
        "properties": {
            "channel": {"type": "string"},
            "text": {"type": "string"},
            "blocks": {"type": "array", "items": {"type": "object"}},
        },
        "required": ["channel", "text"],
    },
    output_schema={"type": "object", "properties": {"ts": {"type": "string"}, "ok": {"type": "boolean"}}},
    required_scope="connector.slack.write",
    category="connector_write",
)

SYNC_NOTION_PAGES = ToolDefinition(
    name="sync_notion_pages",
    description="Read and write Notion workspace databases",
    input_schema={
        "type": "object",
        "properties": {
            "database_id": {"type": "string"},
            "query": {"type": "string"},
            "page_id": {"type": "string"},
            "properties": {"type": "object"},
            "operation": {"type": "string", "enum": ["query", "create", "update"], "default": "query"},
        },
        "required": ["database_id"],
    },
    output_schema={"type": "array"},
    required_scope="connector.notion.read_write",
    category="connector_read",
)

EXECUTE_CODE_SANDBOX = ToolDefinition(
    name="execute_code_sandbox",
    description=(
        "Approval-gated Python/JavaScript execution for coding problems "
        "(same-host subprocess with pattern filter + timeout + tmp cwd; "
        "NOT an OS sandbox — treat output as untrusted; "
        "disabled unless CODE_EXECUTION_ENABLED is set)"
    ),
    input_schema={
        "type": "object",
        "properties": {
            "code": {"type": "string"},
            "language": {"type": "string", "enum": ["python", "javascript"], "default": "python"},
            "input_data": {"type": "string"},
            "timeout": {"type": "integer", "default": 5},
        },
        "required": ["code"],
    },
    output_schema={"type": "object", "properties": {"stdout": {"type": "string"}, "stderr": {"type": "string"}, "exit_code": {"type": "integer"}}},
    required_scope="system.sandbox_exec",
    category="system",
)


# ── Document Compilation Tools (ReAct-exposed, service-backed) ───────
# Agents can now compile resume/cover-letter via executor rather than only via
# HTTP POST /resumes/{id}/compile . Handlers delegate to services/document_builder.
COMPILE_RESUME_PDF = ToolDefinition(
    name="compile_resume_pdf",
    description="Compile structured resume JSON into a styled PDF (via Playwright Chromium, template-aware, page-fit). Returns artifact bytes metadata or simulation when Chromium unavailable.",
    input_schema={
        "type": "object",
        "properties": {
            "template_slug": {"type": "string", "description": "One of classic-harvard, tech-modern, executive-leadership, minimalist-clean, creative-portfolio", "default": "minimalist-clean"},
            "resume_content": {"type": "object", "description": "Canonical resume_content dict (normalize_resume_content schema). If omitted, master resume for workspace is used"},
            "resume_id": {"type": "string", "description": "Optional resume ID to load content from DB when resume_content not supplied"},
            "max_pages": {"type": "integer", "default": 2, "description": "Page budget for auto-shrink fit loop"},
        },
        "required": [],
    },
    output_schema={"type": "object", "properties": {"media_type": {"type": "string"}, "extension": {"type": "string"}, "size_bytes": {"type": "integer"}, "template": {"type": "string"}}},
    required_scope="system.document.compile",
    category="system",
)

COMPILE_RESUME_DOCX = ToolDefinition(
    name="compile_resume_docx",
    description="Compile structured resume JSON into an editable Word .docx (python-docx, ATS-parseable).",
    input_schema={
        "type": "object",
        "properties": {
            "template_slug": {"type": "string", "default": "minimalist-clean"},
            "resume_content": {"type": "object", "description": "Canonical resume_content dict. If omitted, master resume for workspace is used"},
            "resume_id": {"type": "string"},
        },
        "required": [],
    },
    output_schema={"type": "object", "properties": {"media_type": {"type": "string"}, "extension": {"type": "string"}, "size_bytes": {"type": "integer"}}},
    required_scope="system.document.compile",
    category="system",
)

COMPILE_COVER_LETTER = ToolDefinition(
    name="compile_cover_letter",
    description="Compile a cover letter (resume header + body) into PDF/DOCX/HTML via the resume template engine.",
    input_schema={
        "type": "object",
        "properties": {
            "template_slug": {"type": "string", "default": "minimalist-clean"},
            "resume_content": {"type": "object"},
            "resume_id": {"type": "string"},
            "body": {"type": "string", "description": "Letter body text (paragraphs separated by blank lines)"},
            "company": {"type": "string"},
            "role": {"type": "string"},
            "recipient": {"type": "string"},
            "format": {"type": "string", "enum": ["pdf", "docx", "html"], "default": "pdf"},
        },
        "required": [],
    },
    output_schema={"type": "object"},
    required_scope="system.document.compile",
    category="system",
)

# ── System Tools ───────────────────────────────────────────────────

NOTIFY_USER = ToolDefinition(
    name="notify_user",
    description="Send a notification to the user",
    input_schema={
        "type": "object",
        "properties": {
            "message": {"type": "string"},
            "priority": {"type": "string", "enum": ["low", "medium", "high", "urgent"]},
        },
        "required": ["message"],
    },
    output_schema={"type": "object", "properties": {"delivered": {"type": "boolean"}}},
    required_scope="system.notify",
    category="system",
)

QUERY_NOTEBOOKLM = ToolDefinition(
    name="query_notebooklm",
    description="Query NotebookLM / Gemini Notebook (defaulting to the PIOS Blueprint) for grounded answers, citations, and architectural insights.",
    input_schema={
        "type": "object",
        "properties": {
            "prompt": {"type": "string", "description": "The question or research query"},
            "notebook_id": {"type": "string", "description": "Optional Notebook ID (defaults to PIOS Blueprint 610611eb-a7df-4315-b717-c7398df55441)"},
        },
        "required": ["prompt"],
    },
    output_schema={
        "type": "object",
        "properties": {
            "success": {"type": "boolean"},
            "answer": {"type": "string"},
            "citations": {"type": "array", "items": {"type": "object"}},
            "notebook_id": {"type": "string"},
        },
    },
    required_scope="connector.read",
    category="connector_read",
)


# ── Multi-Agent Sub-Agent Delegation Tools ──────────────────────────

SPAWN_SUB_AGENTS = ToolDefinition(
    name="spawn_sub_agents",
    description="Spawn one or more specialist sub-agents in parallel to execute subtasks concurrently. Available specialist agents: organization, memory, resume, ats, job_search, application, gmail, scheduler, research, career, coding, analytics, recommendation.",
    input_schema={
        "type": "object",
        "properties": {
            "tasks": {
                "type": "array",
                "description": "List of sub-agent task definitions to execute in parallel.",
                "items": {
                    "type": "object",
                    "properties": {
                        "agent_name": {"type": "string", "description": "Target agent name"},
                        "instruction": {"type": "string", "description": "Clear instruction for the sub-agent"},
                        "context": {"type": "object", "description": "Optional prior step outputs or structured parameters"},
                    },
                    "required": ["agent_name", "instruction"],
                },
            },
        },
        "required": ["tasks"],
    },
    output_schema={
        "type": "object",
        "properties": {
            "status": {"type": "string"},
            "results": {"type": "array", "items": {"type": "object"}},
            "aggregated_summary": {"type": "string"},
        },
    },
    required_scope="agent.spawn",
    category="system",
    trust_class="core_trusted",
)

DELEGATE_TO_SUB_AGENT = ToolDefinition(
    name="delegate_to_sub_agent",
    description="Delegate a focused subtask to a single specialist agent and wait for its structured response.",
    input_schema={
        "type": "object",
        "properties": {
            "agent_name": {"type": "string", "description": "Target specialist agent name"},
            "instruction": {"type": "string", "description": "Instruction for the sub-agent"},
            "context": {"type": "object", "description": "Optional context dictionary"},
        },
        "required": ["agent_name", "instruction"],
    },
    output_schema={
        "type": "object",
        "properties": {
            "status": {"type": "string"},
            "result": {"type": "object"},
        },
    },
    required_scope="agent.spawn",
    category="system",
    trust_class="core_trusted",
)


# ── Registry ───────────────────────────────────────────────────────

ALL_TOOLS: dict[str, ToolDefinition] = {
    t.name: t
    for t in [
        SEARCH_DOCUMENTS, QUERY_GRAPH, GET_ENTITY,
        CREATE_ENTITY, MERGE_ENTITIES, CATEGORIZE_DOCUMENT,
        SEARCH_MEMORIES, CREATE_MEMORY, SYNC_VAULT, INGEST_VAULT_NOTES,
        GET_DOCUMENT_CONTENT, LIST_WORKSPACE_FOLDERS, CREATE_WORKSPACE_FOLDER,
        GET_DOCUMENT_VERSION, RESTORE_DOCUMENT_VERSION, SHARE_WORKSPACE_DOCUMENT,
        GET_DOCUMENT_AUDIT_HISTORY,
        SEARCH_GMAIL, SEARCH_JOBS, LIST_CALENDAR_EVENTS,
        LIST_DRIVE_FILES, SEARCH_DRIVE, DOWNLOAD_DRIVE_FILE,
        CREATE_GOOGLE_DOC, READ_GOOGLE_DOC, APPEND_GOOGLE_DOC, REPLACE_GOOGLE_DOC_TEXT,
        SEARCH_GREENHOUSE_JOBS, SEARCH_LEVER_JOBS, SEARCH_JOBS_BOARD,
        SEARCH_OUTLOOK_MAIL, DRAFT_OUTLOOK_MAIL, LIST_OUTLOOK_CALENDAR_EVENTS, CREATE_OUTLOOK_CALENDAR_EVENT,
        LIST_ONEDRIVE_FILES, SEARCH_ONEDRIVE, DOWNLOAD_ONEDRIVE_FILE,
        RENAME_FILE, MOVE_FILE, DRAFT_EMAIL, CREATE_CALENDAR_EVENT,
        NOTIFY_USER,
        COMPILE_RESUME_PDF, COMPILE_RESUME_DOCX, COMPILE_COVER_LETTER,
        WEB_SEARCH, PARSE_DOCUMENT_OCR, CALCULATE_ATS_DIFF,
        CALCULATE_SEMANTIC_ATS_SCORE, EXTRACT_MISSING_HARD_SKILLS,
        AUDIT_ATS_FORMATTING,
        BROWSE_JOB_PAGE, SCRAPE_COMPANY_INSIGHTS, VERIFY_APPLICATION_LINK,
        FETCH_GITHUB_REPO, CREATE_GITHUB_ISSUE, SEARCH_GITHUB_REPOS, GET_GITHUB_PROFILE, LIST_GITHUB_ISSUES, READ_GITHUB_FILE, CREATE_GITHUB_PULL_REQUEST,
        SEND_SLACK_MESSAGE,
        SYNC_NOTION_PAGES, EXECUTE_CODE_SANDBOX,
        QUERY_NOTEBOOKLM,
        SPAWN_SUB_AGENTS, DELEGATE_TO_SUB_AGENT,
    ]
}


# Legacy alias: DriveAgent originally declared "download_file"
ALL_TOOLS["download_file"] = DOWNLOAD_DRIVE_FILE.model_copy(update={"name": "download_file"})


def get_tools_for_agent(tool_names: list[str]) -> list[ToolDefinition]:
    """Return tool definitions for a given agent's declared tool list."""
    return [ALL_TOOLS[name] for name in tool_names if name in ALL_TOOLS]
