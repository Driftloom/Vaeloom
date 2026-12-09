"""
Gmail API client. Handles OAuth2 token refresh, email fetching, and draft creation.
Falls back to mock emails when API is unavailable.
"""
import base64
import email
import logging
from typing import Any

import httpx
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_exponential

from api.clients.refresh import capture_rotated_token, persist_rotated_token
from api.config import settings

logger = logging.getLogger(__name__)

OAUTH_TOKEN_URL = "https://oauth2.googleapis.com/token"
GMAIL_API_BASE = "https://gmail.googleapis.com/gmail/v1/users/me"


class GmailAuthError(Exception):
    pass


class GmailClient:
    def __init__(
        self,
        client_id: str = "",
        client_secret: str = "",
        refresh_token: str = "",
        workspace_id: str | None = None,
    ):
        self.workspace_id = workspace_id
        self.client_id = client_id or settings.google_client_id
        self.client_secret = client_secret or settings.google_client_secret
        self.refresh_token = refresh_token or settings.google_refresh_token
        self._access_token: str | None = None
        self._configured = bool(self.client_id and self.client_secret and self.refresh_token)

    @classmethod
    async def for_workspace(cls, workspace_id: str | None = None) -> "GmailClient":
        if not workspace_id:
            return cls()
        try:
            import uuid

            from sqlalchemy import select

            from api.database import scoped_session
            from api.models.schema import Connector
            from api.services.encryption import decrypt_value

            async with scoped_session(workspace_id=workspace_id, require=False) as db:
                result = await db.execute(
                    select(Connector).where(
                        Connector.workspace_id == uuid.UUID(str(workspace_id)),
                        Connector.type.in_(["gmail", "google_mail", "google-mail"]),
                    ).limit(1)
                )
                conn = result.scalar_one_or_none()
                if conn and conn.token_ref:
                    token = decrypt_value(conn.token_ref)
                    if token:
                        return cls(refresh_token=token, workspace_id=workspace_id)
        except Exception as e:
            logger.debug(f"Could not load workspace gmail connector: {e}")
        return cls(workspace_id=workspace_id)

    async def _refresh_access_token(self) -> str:
        if not self._configured:
            raise GmailAuthError("Gmail API not configured")
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(
                OAUTH_TOKEN_URL,
                data={
                    "client_id": self.client_id,
                    "client_secret": self.client_secret,
                    "refresh_token": self.refresh_token,
                    "grant_type": "refresh_token",
                },
            )
            if resp.status_code != 200:
                raise GmailAuthError(f"Token refresh failed: {resp.status_code} {resp.text}")
            data = resp.json()
            # Google does not rotate refresh tokens by default, but a provider
            # or Workspace policy can; keep the replacement if one arrives.
            before = self.refresh_token
            self.refresh_token = capture_rotated_token(data, self.refresh_token)
            if self.refresh_token != before:
                await persist_rotated_token(
                    self.workspace_id,
                    ("gmail", "google_mail", "google-mail"),
                    self.refresh_token,
                )
            self._access_token = data["access_token"]
            return self._access_token

    async def _get_headers(self) -> dict[str, str]:
        if not self._access_token:
            await self._refresh_access_token()
        return {"Authorization": f"Bearer {self._access_token}", "Content-Type": "application/json"}

    @retry(
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=1, min=2, max=30),
        retry=retry_if_exception_type((httpx.TimeoutException, httpx.NetworkError, GmailAuthError)),
    )
    async def _request(self, method: str, path: str, **kwargs) -> dict[str, Any]:
        headers = await self._get_headers()
        if "headers" in kwargs:
            headers.update(kwargs.pop("headers"))
        url = f"{GMAIL_API_BASE}{path}"
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.request(method, url, headers=headers, **kwargs)
            if resp.status_code == 401:
                self._access_token = None
                await self._refresh_access_token()
                headers["Authorization"] = f"Bearer {self._access_token}"
                resp = await client.request(method, url, headers=headers, **kwargs)
            if resp.status_code >= 400:
                logger.error(f"Gmail API error: {resp.status_code} {resp.text}")
                resp.raise_for_status()
            return resp.json()

    async def fetch_emails(
        self, max_results: int = 20, query: str | None = None
    ) -> list[dict[str, Any]] | None:
        if not self._configured:
            logger.info("Gmail API not configured — returning None for mock fallback")
            return None
        try:
            params: dict[str, Any] = {"maxResults": min(max_results, 50), "userId": "me"}
            if query:
                params["q"] = query
            list_data = await self._request("GET", "/messages", params=params)
            messages = []
            for msg_summary in list_data.get("messages", []):
                msg_data = await self._request(
                    "GET", f"/messages/{msg_summary['id']}", params={"format": "metadata"}
                )
                parsed = self._parse_message(msg_data)
                if parsed:
                    messages.append(parsed)
            return messages
        except Exception as e:
            logger.warning(f"Gmail fetch failed: {e}")
            return None

    def _parse_message(self, raw: dict[str, Any]) -> dict[str, Any] | None:
        try:
            msg_id = raw.get("id", "unknown")
            headers_dict: dict[str, str] = {}
            for h in raw.get("payload", {}).get("headers", []):
                headers_dict[h["name"].lower()] = h["value"]

            subject = headers_dict.get("subject", "")
            sender = headers_dict.get("from", headers_dict.get("sender", ""))
            body = raw.get("snippet", "")

            return {
                "id": msg_id,
                "subject": subject,
                "sender": sender,
                "body": body,
            }
        except Exception as e:
            logger.warning(f"Failed to parse email {raw.get('id', '?')}: {e}")
            return None

    async def create_draft(self, to: str, subject: str, body: str) -> dict[str, Any] | None:
        if not self._configured:
            logger.info("Gmail API not configured — cannot create draft")
            return None
        try:
            mime_message = email.message.EmailMessage()
            mime_message.set_content(body)
            mime_message["To"] = to
            mime_message["Subject"] = subject

            encoded = base64.urlsafe_b64encode(mime_message.as_bytes()).decode("utf-8")
            draft_data = await self._request("POST", "/drafts", json={"message": {"raw": encoded}})
            logger.info(f"Draft created for {to}: {draft_data.get('id', '?')}")
            return draft_data
        except Exception as e:
            logger.warning(f"Failed to create draft: {e}")
            return None

    async def list_drafts(self, max_results: int = 20) -> list[dict[str, Any]] | None:
        if not self._configured:
            logger.info("Gmail API not configured — cannot list drafts")
            return None
        try:
            list_data = await self._request(
                "GET", "/drafts", params={"maxResults": min(max_results, 100), "userId": "me"}
            )
            return list_data.get("drafts", [])
        except Exception as e:
            logger.warning(f"Failed to list drafts: {e}")
            return None

    async def start_watch(self, topic_name: str) -> dict[str, Any] | None:
        if not self._configured:
            logger.info("Gmail API not configured — cannot start watch")
            return None
        try:
            watch_data = await self._request(
                "POST", "/watch", json={"topic": topic_name, "labelIds": ["INBOX"]}
            )
            logger.info(f"Gmail watch started: {watch_data.get('id', '?')}")
            return watch_data
        except Exception as e:
            logger.warning(f"Failed to start watch: {e}")
            return None

    async def stop_watch(self, channel_id: str, resource_id: str | None = None) -> bool:
        if not self._configured:
            logger.info("Gmail API not configured — cannot stop watch")
            return False
        try:
            body: dict[str, Any] = {"id": channel_id}
            if resource_id:
                body["resourceId"] = resource_id
            await self._request("POST", "/stop", json=body)
            logger.info(f"Gmail watch stopped: {channel_id}")
            return True
        except Exception as e:
            logger.warning(f"Failed to stop watch: {e}")
            return False

    async def check_health(self) -> bool:
        if not self._configured:
            return False
        try:
            await self._request("GET", "/profile")
            return True
        except Exception:
            return False
