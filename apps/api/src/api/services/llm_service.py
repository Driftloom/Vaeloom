import asyncio
import contextlib
import hashlib
import os
import time
from collections.abc import AsyncGenerator
from typing import Any

import httpx
from tenacity import (
    retry,
    retry_if_exception_type,
    stop_after_attempt,
    stop_after_delay,
    wait_exponential,
)

# Total retry span per LLM call (Loop 2): attempts are unchanged (3), but the
# whole retry sequence aborts after 60s so one hanging provider call cannot eat
# the 120s run budget by itself. Fast failures behave exactly as before.
_RETRY_SPAN_S = 60

_ORIG_ASYNC_CLIENT = httpx.AsyncClient


class _PooledClientContext:
    """Async context manager wrapper around persistent httpx.AsyncClient.
    Does not close the client on exit so connections are reused.
    """

    def __init__(self, client: Any) -> None:
        self.client = client

    async def __aenter__(self) -> Any:
        return self.client

    async def __aexit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> bool:
        return False

from ..config import settings
from .model_router import MODEL_CATALOG, model_router, resolve_reasoning_effort


def _is_openai_reasoning_model(model: str) -> bool:
    m = (model or "").strip().lower().split("/", 1)[-1]
    return m.startswith(("o1", "o3", "o4-mini", "gpt-5"))


def _resolve_openai_compat_endpoint(
    provider: str,
    api_key: str | None,
    base_url: str | None = None,
) -> tuple[str, str, str]:
    """Single endpoint/name/key resolver shared by all OpenAI-compatible paths."""
    key = api_key or ""
    if provider == "groq":
        return "https://api.groq.com/openai/v1/chat/completions", "Groq", key
    if provider in ("google", "gemini"):
        return "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions", "Gemini", key
    if provider == "openrouter":
        return "https://openrouter.ai/api/v1/chat/completions", "OpenRouter", key
    if provider == "mistral":
        return "https://api.mistral.ai/v1/chat/completions", "Mistral", key
    if provider == "ollama":
        resolved_base = (base_url or getattr(settings, "ollama_base_url", "https://ollama.com") or "https://ollama.com").rstrip("/")
        ollama_key = getattr(settings, "ollama_api_key", "") or os.environ.get("OLLAMA_API_KEY", "")
        if ollama_key and (not key or key == "ollama"):
            key = ollama_key
        if not key:
            key = "ollama"
        endpoint = f"{resolved_base}/chat/completions" if resolved_base.endswith("/v1") else f"{resolved_base}/v1/chat/completions"
        return endpoint, "Ollama", key
    if provider == "custom":
        from .provider_key_service import validate_provider_base_url

        clean = validate_provider_base_url(base_url, provider="custom")
        if not clean:
            raise LLMProviderError("Custom provider requires a valid base_url in Settings > API Keys")
        endpoint = clean if clean.endswith("/chat/completions") else f"{clean}/chat/completions"
        return endpoint, "Custom", key
    return "https://api.openai.com/v1/chat/completions", "OpenAI", key


_OPENAI_COMPAT_PROVIDERS = frozenset({"openai", "groq", "google", "gemini", "ollama", "openrouter", "mistral", "custom"})


def _infer_provider_from_model(model: str | None) -> str:
    if not model:
        return settings.llm_provider
    m = model.strip().lower()
    if m.startswith("groq/") or "groq" in m or m.startswith("openai/gpt-oss") or m.startswith("qwen/"):
        return "groq"
    if m.startswith("gemini") or m.startswith("google"):
        return "google"
    if m.startswith("gpt") or m.startswith("text-embedding") or m.startswith("o1") or m.startswith("o3"):
        return "openai"
    if m.startswith("claude"):
        return "anthropic"
    if m.startswith("mistral"):
        return "mistral"
    if m.startswith("cohere") or m.startswith("command"):
        return "cohere"
    if m.startswith("ollama") or m.startswith("gemma") or "ollama" in m:
        return "ollama"
    # fallback to catalog
    cfg = MODEL_CATALOG.get(model)
    if cfg:
        return cfg.provider
    return settings.llm_provider


class LLMProviderError(Exception):
    pass


class LLMTransientError(LLMProviderError):
    """Raised on retryable provider errors like HTTP 429 (Rate Limit) and HTTP 5xx."""

    def __init__(self, message: str, status_code: int = 500):
        super().__init__(message)
        self.status_code = status_code


def _parse_retry_delay(resp: httpx.Response, default: float = 2.5) -> float:
    """Extract backoff delay in seconds from 429 response headers or error body."""
    import re
    retry_header = resp.headers.get("retry-after")
    if retry_header:
        try:
            return min(float(retry_header), 5.0)
        except (ValueError, TypeError):
            pass
    try:
        match = re.search(r"try again in ([0-9]+(?:\.[0-9]+)?)s", resp.text, re.IGNORECASE)
        if match:
            return min(float(match.group(1)) + 0.5, 5.0)
    except Exception:
        pass
    return default


# ── Deterministic provider failure injection (Muse fallback completion) ──
# Test/development hook ONLY: armed explicitly via inject_provider_failure(),
# never from request data. Checked at the provider boundary inside
# _openai_completion / _anthropic_completion so the FULL runtime path
# (router → BYOK → provider → classifier → fallback → provenance) executes.
# Armed entries raise inside the real path; disarmed (default) = zero behavior
# change. Each entry: {"status_code": int, "error": str, "terminal": bool}.
_FAILURE_INJECTION: dict[str, dict[str, Any]] = {}


def inject_provider_failure(
    provider: str,
    *,
    status_code: int = 503,
    error: str = "injected provider failure",
    terminal: bool = False,
) -> None:
    """Arm deterministic failure for one provider (tests only)."""
    _FAILURE_INJECTION[provider.strip().lower()] = {
        "status_code": status_code, "error": error, "terminal": terminal,
    }


def clear_provider_failure_injection(provider: str | None = None) -> None:
    """Disarm injection (single provider or all)."""
    if provider is None:
        _FAILURE_INJECTION.clear()
    else:
        _FAILURE_INJECTION.pop(provider.strip().lower(), None)


def _check_failure_injection(provider: str) -> None:
    """Raise the armed failure for this provider, if any (provider boundary)."""
    entry = _FAILURE_INJECTION.get((provider or "").strip().lower())
    if not entry:
        return
    msg = f"injected {provider} failure: {entry['status_code']} {entry['error']}"
    if entry.get("terminal"):
        raise LLMProviderError(msg)
    raise LLMTransientError(msg, status_code=int(entry.get("status_code", 503)))


def _classify_exc(exc: BaseException) -> dict[str, Any]:
    """Classify any provider-call exception into the failure taxonomy."""
    import httpx as _httpx

    try:
        from .inference_policy import classify_provider_failure as _classify
    except Exception:  # pragma: no cover
        return {"category": "unknown", "fallback_allowed": True, "retry_same": True,
                "try_different_provider": True, "terminal": False}
    if isinstance(exc, LLMTransientError):
        return _classify(status_code=exc.status_code, error_text=str(exc),
                         exception_type=type(exc).__name__)
    if isinstance(exc, (_httpx.TimeoutException,)):
        return _classify(status_code=None, error_text=str(exc), exception_type="TimeoutException")
    if isinstance(exc, (_httpx.NetworkError,)):
        return _classify(status_code=None, error_text=str(exc), exception_type="NetworkError")
    # LLMProviderError carries the HTTP status inside its message
    # ("... failed: 401 ..."). Extract it so terminal errors short-circuit.
    import re as _re
    m = _re.search(r"\b(4\d\d|5\d\d)\b", str(exc)[:300])
    code = int(m.group(1)) if m else None
    return _classify(status_code=code, error_text=str(exc), exception_type=type(exc).__name__)


def _normalize_anthropic_tools(tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Normalize tool schemas to Anthropic Messages API format:
    {"name": ..., "description": ..., "input_schema": {...}}
    Translates OpenAI {"type": "function", "function": ...} schemas seamlessly.
    """
    normalized = []
    for t in tools:
        if not isinstance(t, dict):
            continue
        if "input_schema" in t and "name" in t:
            normalized.append(t)
        elif t.get("type") == "function" and isinstance(t.get("function"), dict):
            fn = t["function"]
            normalized.append({
                "name": fn.get("name", ""),
                "description": fn.get("description", ""),
                "input_schema": fn.get("parameters") or {"type": "object", "properties": {}},
            })
        elif "parameters" in t and "name" in t:
            normalized.append({
                "name": t.get("name", ""),
                "description": t.get("description", ""),
                "input_schema": t.get("parameters") or {"type": "object", "properties": {}},
            })
        else:
            normalized.append(t)
    return normalized


def _convert_to_anthropic_messages(messages: list[dict[str, Any]]) -> tuple[str | None, list[dict[str, Any]]]:
    """Convert OpenAI/generic chat message history to Anthropic Messages API format.
    - Extracts system messages into a top-level system string.
    - Translates 'tool' role results into 'user' role with 'tool_result' content blocks.
    - Translates assistant tool_calls into 'tool_use' content blocks.
    - Merges consecutive same-role messages to satisfy Anthropic turn-alternation constraint.
    - Ensures the message history starts with a user turn if non-empty.
    """
    import json as _json

    system_parts: list[str] = []
    converted: list[dict[str, Any]] = []

    for msg in messages:
        role = msg.get("role", "user")
        raw_content = msg.get("content", "")

        if role == "system":
            if raw_content:
                system_parts.append(str(raw_content))
            continue

        if role == "tool":
            tool_use_id = msg.get("tool_call_id") or msg.get("id") or ""
            tool_content = raw_content if isinstance(raw_content, str) else _json.dumps(raw_content)
            result_block: dict[str, Any] = {
                "type": "tool_result",
                "tool_use_id": tool_use_id,
                "content": tool_content,
            }
            if msg.get("is_error"):
                result_block["is_error"] = True

            if converted and converted[-1]["role"] == "user":
                prev_content = converted[-1]["content"]
                if isinstance(prev_content, list):
                    prev_content.append(result_block)
                else:
                    converted[-1]["content"] = [{"type": "text", "text": str(prev_content)}, result_block]
            else:
                converted.append({
                    "role": "user",
                    "content": [result_block],
                })
            continue

        if role == "assistant":
            tool_calls = msg.get("tool_calls") or []
            if tool_calls:
                blocks: list[dict[str, Any]] = []
                if raw_content:
                    blocks.append({"type": "text", "text": str(raw_content)})
                for tc in tool_calls:
                    tc_id = tc.get("id", "")
                    fn = tc.get("function", {})
                    fn_name = fn.get("name", "")
                    fn_args = fn.get("arguments", {})
                    if isinstance(fn_args, str):
                        try:
                            fn_args = _json.loads(fn_args)
                        except Exception:
                            fn_args = {"raw": fn_args}
                    blocks.append({
                        "type": "tool_use",
                        "id": tc_id,
                        "name": fn_name,
                        "input": fn_args if isinstance(fn_args, dict) else {"value": fn_args},
                    })

                if converted and converted[-1]["role"] == "assistant":
                    prev_content = converted[-1]["content"]
                    if isinstance(prev_content, list):
                        prev_content.extend(blocks)
                    else:
                        converted[-1]["content"] = [{"type": "text", "text": str(prev_content)}] + blocks
                else:
                    converted.append({
                        "role": "assistant",
                        "content": blocks,
                    })
            else:
                if converted and converted[-1]["role"] == "assistant":
                    prev_content = converted[-1]["content"]
                    if isinstance(prev_content, str):
                        converted[-1]["content"] = f"{prev_content}\n\n{raw_content}"
                    elif isinstance(prev_content, list):
                        prev_content.append({"type": "text", "text": str(raw_content)})
                else:
                    converted.append({
                        "role": "assistant",
                        "content": raw_content,
                    })
            continue

        if role == "user":
            if converted and converted[-1]["role"] == "user":
                prev_content = converted[-1]["content"]
                if isinstance(prev_content, str):
                    converted[-1]["content"] = f"{prev_content}\n\n{raw_content}"
                elif isinstance(prev_content, list):
                    prev_content.append({"type": "text", "text": str(raw_content)})
            else:
                converted.append({
                    "role": "user",
                    "content": raw_content,
                })

    if converted and converted[0]["role"] != "user":
        converted.insert(0, {"role": "user", "content": "Hello"})

    system_prompt = "\n\n".join(system_parts) if system_parts else None
    return system_prompt, converted


class LLMService:
    def __init__(self) -> None:
        self.provider = settings.llm_provider
        self.api_key = settings.llm_api_key
        self.model = settings.llm_model
        self.embedding_model = settings.embedding_model
        # EV-10: Persistent HTTP client for connection pooling
        self._http_client: httpx.AsyncClient = httpx.AsyncClient(
            timeout=120.0,
            limits=httpx.Limits(max_connections=20, max_keepalive_connections=10),
        )
        # EV-08: Output safety validator
        try:
            from api.services.llm_validator import LLMResponseValidator
            self._output_validator = LLMResponseValidator()
        except Exception:
            self._output_validator = None  # type: ignore[assignment]

    async def close(self) -> None:
        """Gracefully close the persistent HTTP client."""
        await self._http_client.aclose()

    def _get_http_client_context(self) -> Any:
        if httpx.AsyncClient is not _ORIG_ASYNC_CLIENT:
            return httpx.AsyncClient(timeout=120.0)
        return _PooledClientContext(self._http_client)

    async def _resolve_api_key(
        self,
        provider: str | None = None,
        *,
        user_id: str | None = None,
        workspace_id: str | None = None,
        db=None,
        explicit_key: str | None = None,
    ) -> tuple[str, str]:
        """Resolve effective (provider, api_key) with BYOK priority: explicit > workspace > user > system.

        Returns (provider, api_key). If no key found, returns (provider, "") and caller should handle.
        Every selected key passes the synthetic-key guard before any provider call.
        """
        import os

        def _guard_key(candidate: str) -> str:
            """Fail closed on synthetic test/mock keys outside test environments."""
            if not candidate:
                return candidate
            in_pytest = bool(os.environ.get("PYTEST_CURRENT_TEST"))
            in_test_env = settings.service_environment in ("test", "testing")
            is_mock = candidate.startswith("mock-")
            is_test = candidate.startswith("test-")
            if is_mock and not in_test_env:
                raise LLMProviderError(
                    "LLM_API_KEY looks like a test/mock key in non-test environment — refusing to call provider"
                )
            if is_test and not (in_test_env or in_pytest):
                raise LLMProviderError(
                    "LLM_API_KEY looks like a test/mock key in non-test environment — refusing to call provider"
                )
            return candidate

        # Explicit override wins
        if explicit_key:
            prov = provider or settings.llm_provider
            return prov, _guard_key(explicit_key)

        # Infer provider if not given
        prov = provider or settings.llm_provider

        # If DB context provided, try BYOK resolution. Guard the resolved key
        # outside this try block so a synthetic-key rejection is not swallowed
        # by the broad fallback handler.
        resolved_byok_key: str | None = None
        if db is not None and user_id:
            try:
                # Lazy import to avoid circular
                from .provider_key_service import provider_key_service
                effective = await provider_key_service.resolve_effective(
                    db, user_id, prov, workspace_id
                )
                if effective.get("key"):
                    row = effective.get("row")
                    if row is not None:
                        await provider_key_service.mark_used(db, row)
                    resolved_byok_key = effective["key"]
            except Exception:
                # Fall through to system key on BYOK lookup failure
                pass
        if resolved_byok_key:
            return prov, _guard_key(resolved_byok_key)

        # System fallback with strict provider isolation

        # Check for provider-specific key
        if prov in ("google", "gemini"):
            key = (
                settings.gemini_api_key
                or os.environ.get("GEMINI_API_KEY", "")
                or (settings.llm_api_key if settings.llm_provider in ("google", "gemini") or settings.llm_api_key.startswith("AIza") else "")
                or (self.api_key if self.provider in ("google", "gemini") or getattr(self, "api_key", "").startswith("AIza") else "")
            )
            if key:
                return prov, _guard_key(key)

        elif prov == "groq":
            key = (
                getattr(settings, "groq_api_key", "")
                or os.environ.get("GROQ_API_KEY", "")
                or (settings.llm_api_key if settings.llm_provider == "groq" or settings.llm_api_key.startswith("gsk_") else "")
                or (self.api_key if self.provider == "groq" or getattr(self, "api_key", "").startswith("gsk_") else "")
            )
            if key:
                return prov, _guard_key(key)

        elif prov == "openai":
            key = getattr(settings, "openai_api_key", "") or os.environ.get("OPENAI_API_KEY", "")
            if not key:
                if settings.llm_provider == "openai" and not settings.llm_api_key.startswith("gsk_") and not settings.llm_api_key.startswith("AIza") or settings.llm_api_key.startswith("sk-") and not settings.llm_api_key.startswith("sk-ant-") and not settings.llm_api_key.startswith("gsk_"):
                    key = settings.llm_api_key
            if not key:
                if self.provider == "openai" and not getattr(self, "api_key", "").startswith("gsk_") and not getattr(self, "api_key", "").startswith("AIza") or getattr(self, "api_key", "").startswith("sk-") and not getattr(self, "api_key", "").startswith("sk-ant-") and not getattr(self, "api_key", "").startswith("gsk_"):
                    key = self.api_key
            if key:
                return prov, _guard_key(key)

        elif prov == "anthropic":
            key = getattr(settings, "anthropic_api_key", "") or os.environ.get("ANTHROPIC_API_KEY", "")
            if not key:
                if settings.llm_provider == "anthropic" and not settings.llm_api_key.startswith("gsk_") and not settings.llm_api_key.startswith("AIza") or settings.llm_api_key.startswith("sk-ant"):
                    key = settings.llm_api_key
            if not key:
                if self.provider == "anthropic" and not getattr(self, "api_key", "").startswith("gsk_") and not getattr(self, "api_key", "").startswith("AIza") or getattr(self, "api_key", "").startswith("sk-ant"):
                    key = self.api_key
            if key:
                return prov, _guard_key(key)

        elif prov == "openrouter":
            key = (
                getattr(settings, "openrouter_api_key", "")
                or os.environ.get("OPENROUTER_API_KEY", "")
                or (settings.llm_api_key if settings.llm_provider == "openrouter" or settings.llm_api_key.startswith("sk-or-") else "")
            )
            if key:
                return prov, _guard_key(key)

        elif prov == "mistral":
            key = (
                getattr(settings, "mistral_api_key", "")
                or os.environ.get("MISTRAL_API_KEY", "")
                or (settings.llm_api_key if settings.llm_provider == "mistral" else "")
            )
            if key:
                return prov, _guard_key(key)

        elif prov == "ollama":
            key = (
                getattr(settings, "ollama_api_key", "")
                or os.environ.get("OLLAMA_API_KEY", "")
                or (settings.llm_api_key if settings.llm_provider == "ollama" else "")
                or (self.api_key if self.provider == "ollama" else "")
                or "ollama"
            )
            if key:
                return prov, _guard_key(key)

        # If prov matches system default provider, use system key
        if settings.llm_provider == prov and settings.llm_api_key:
            return prov, _guard_key(settings.llm_api_key)

        # In test environments ONLY (service_environment test/testing), allow synthetic
        # keys to pass through so the mock harness works offline. In any other env,
        # test-/mock- keys fail closed — they must never reach a provider.
        if settings.service_environment in ("test", "testing"):
            return prov, _guard_key(settings.llm_api_key or self.api_key)
        test_key_in_non_test_env = (
            (settings.llm_api_key or "").startswith(("test-", "mock-"))
            or (getattr(self, "api_key", "") or "").startswith(("test-", "mock-"))
        )
        if test_key_in_non_test_env:
            _guard_key(settings.llm_api_key or getattr(self, "api_key", ""))

        # If no key was found for requested prov, fall back to system default provider
        sys_prov = settings.llm_provider
        sys_key = settings.llm_api_key or self.api_key
        return sys_prov, _guard_key(sys_key)

    @retry(
        stop=(stop_after_attempt(3) | stop_after_delay(_RETRY_SPAN_S)),
        wait=wait_exponential(multiplier=1, min=2, max=30),
        retry=retry_if_exception_type((httpx.TimeoutException, httpx.NetworkError)),
    )
    async def generate_embedding(
        self,
        text: str,
        *,
        user_id: str | None = None,
        workspace_id: str | None = None,
        db=None,
        provider_override: str | None = None,
        api_key_override: str | None = None,
    ) -> list[float]:
        if not text.strip():
            raise LLMProviderError("Cannot generate embedding for empty text")

        effective_prov = provider_override
        if not effective_prov:
            if self.embedding_model.startswith("gemini") or self.embedding_model.startswith("models/embedding") or self.provider in ("google", "gemini"):
                effective_prov = "google"
            elif self.provider == "anthropic":
                effective_prov = "anthropic"
            elif self.provider == "openai":
                effective_prov = "openai"
            else:
                effective_prov = "openai"

        prov, key = await self._resolve_api_key(
            effective_prov,
            user_id=user_id,
            workspace_id=workspace_id,
            db=db,
            explicit_key=api_key_override,
        )
        if prov in ("google", "gemini"):
            return await self._google_embedding(text, api_key=key)
        if prov == "openai":
            return await self._openai_embedding(text, api_key=key)
        raise LLMProviderError(
            f"Provider '{prov}' does not support standalone embeddings; use Google (Gemini) or OpenAI for embeddings. Configure BYOK key in Settings."
        )

    async def _google_embedding(self, text: str, api_key: str | None = None) -> list[float]:
        import time as _t

        key = api_key or settings.gemini_api_key or self.api_key
        if not key:
            raise LLMProviderError("Missing Gemini/Google API key — configure GEMINI_API_KEY")
        _emb_start = _t.monotonic()
        model_name = self.embedding_model or "gemini-embedding-2"
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:embedContent"
        body = {
            "content": {"parts": [{"text": text}]},
            "outputDimensionality": 1536,
        }
        try:
            async with httpx.AsyncClient(timeout=30.0) as client:
                resp = await client.post(
                    url,
                    headers={"x-goog-api-key": key, "Content-Type": "application/json"},
                    json=body,
                )
                if resp.status_code != 200:
                    raise LLMProviderError(f"Gemini embedding failed: {resp.status_code} {resp.text}")
                data = resp.json()
                emb = data.get("embedding", {}).get("values", [])
                if not emb:
                    raise LLMProviderError(f"Gemini embedding returned empty result: {data}")
                try:
                    from ..infrastructure.agent_observability import record_embedding_latency

                    record_embedding_latency((_t.monotonic() - _emb_start) * 1000)
                except Exception:
                    pass
                return emb
        finally:
            pass

    async def _openai_embedding(self, text: str, api_key: str | None = None) -> list[float]:
        import time as _t

        key = api_key or self.api_key
        if not key:
            raise LLMProviderError("Missing OpenAI API key — configure in Settings > API Keys (BYOK) or set LLM_API_KEY")
        _emb_start = _t.monotonic()
        try:
            async with httpx.AsyncClient(timeout=30.0) as client:
                resp = await client.post(
                    "https://api.openai.com/v1/embeddings",
                headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
                json={"input": text, "model": self.embedding_model},
            )
            if resp.status_code != 200:
                raise LLMProviderError(f"OpenAI embedding failed: {resp.status_code} {resp.text}")
            data = resp.json()
            emb = data["data"][0]["embedding"]
            try:
                from ..infrastructure.agent_observability import record_embedding_latency

                record_embedding_latency((_t.monotonic() - _emb_start) * 1000)
            except Exception:
                pass
            return emb
        finally:
            try:
                from ..infrastructure.agent_observability import record_embedding_latency

                # Only record on error path if not already recorded (non-200 already raised)
                pass
            except Exception:
                pass

    async def _anthropic_embedding(self, text: str) -> list[float]:
        raise LLMProviderError("Anthropic does not support standalone embeddings; use OpenAI for embeddings")

    async def _assert_custom_destination(self, base_url: str | None, provider: str) -> str | None:
        """Validate stored custom/Ollama base URLs against SSRF before sending chat requests.

        Matches discovery's local-env rule: loopback hosts are permitted only in local environments.
        """
        if not base_url:
            return None
        from urllib.parse import urlparse

        from ..utils.url_guard import UrlBlockedError, assert_public_http_url
        from .provider_key_service import _LOCAL_ENVS, validate_provider_base_url

        clean = validate_provider_base_url(base_url, provider=provider)
        if not clean:
            return None
        is_local_env = (getattr(settings, "service_environment", "") or "").lower() in _LOCAL_ENVS
        parsed_host = (urlparse(clean).hostname or "").lower()
        if not (is_local_env and parsed_host in ("localhost", "127.0.0.1", "::1")):
            try:
                await assert_public_http_url(clean)
            except UrlBlockedError as exc:
                raise LLMProviderError(f"Blocked {provider} base_url: {exc}") from exc
        return clean

    async def _resolve_model_byok_route(
        self,
        model: str | None,
        *,
        user_id: str | None = None,
        workspace_id: str | None = None,
        db=None,
    ) -> tuple[str | None, str | None, str | None]:
        """Match a user/workspace custom model ID to its BYOK (provider, key, base_url)."""
        if not model or db is None or not user_id:
            return None, None, None
        matched_prov: str | None = None
        matched_key: str | None = None
        matched_base: str | None = None
        try:
            from .provider_key_service import provider_key_service

            rows = await provider_key_service.list_for_user(db, user_id, workspace_id)
            ws_str = str(workspace_id) if workspace_id else None
            # Prefer workspace-scoped keys over user-global keys.
            ordered = sorted(
                (r for r in rows if r.is_active),
                key=lambda r: 0 if (r.workspace_id is not None and str(r.workspace_id) == ws_str) else 1,
            )
            for row in ordered:
                if model in (row.custom_models or []):
                    await provider_key_service.mark_used(db, row)
                    matched_prov = row.provider.lower()
                    matched_key = provider_key_service.decrypt(row)
                    matched_base = row.base_url
                    break
        except Exception:
            return None, None, None
        if matched_prov in ("custom", "ollama") and matched_base:
            matched_base = await self._assert_custom_destination(matched_base, matched_prov)
        return matched_prov, matched_key, matched_base

    async def _resolve_provider_base_url(
        self,
        provider: str,
        *,
        user_id: str | None = None,
        workspace_id: str | None = None,
        db=None,
    ) -> str | None:
        """Look up the effective BYOK row's base_url without falling through to a different row."""
        if provider not in ("custom", "ollama") or db is None or not user_id:
            return None
        raw_base: str | None = None
        found_row = False
        try:
            from .provider_key_service import provider_key_service

            rows = await provider_key_service.list_for_user(db, user_id, workspace_id)
            ws_str = str(workspace_id) if workspace_id else None
            ordered = sorted(
                (r for r in rows if r.is_active and r.provider.lower() == provider),
                key=lambda r: 0 if (r.workspace_id is not None and str(r.workspace_id) == ws_str) else 1,
            )
            if ordered:
                found_row = True
                raw_base = ordered[0].base_url
        except Exception:
            return None
        if not found_row:
            return None
        if raw_base:
            return await self._assert_custom_destination(raw_base, provider)
        if provider == "ollama":
            fallback = (getattr(settings, "ollama_base_url", "") or "").strip().rstrip("/") or "https://ollama.com"
            return await self._assert_custom_destination(fallback, provider)
        return None

    @retry(
        stop=(stop_after_attempt(3) | stop_after_delay(_RETRY_SPAN_S)),
        wait=wait_exponential(multiplier=0.5, min=0.5, max=10),
        retry=retry_if_exception_type((httpx.TimeoutException, httpx.NetworkError, LLMTransientError)),
        reraise=True,
    )
    async def _generate_completion_with_retry(
        self,
        messages: list[dict[str, Any]],
        effective_model: str,
        temperature: float,
        max_tokens: int,
        inferred_provider: str,
        effective_key: str | None,
        json_mode: bool = False,
        base_url: str | None = None,
        reasoning_effort: str | None = None,
    ) -> dict[str, Any]:
        if inferred_provider in _OPENAI_COMPAT_PROVIDERS:
            return await self._openai_completion(
                messages,
                effective_model,
                temperature,
                max_tokens,
                api_key=effective_key,
                provider=inferred_provider,
                json_mode=json_mode,
                base_url=base_url,
                reasoning_effort=reasoning_effort,
            )
        else:
            return await self._anthropic_completion(
                messages,
                effective_model,
                temperature,
                max_tokens,
                api_key=effective_key,
                json_mode=json_mode,
                reasoning_effort=reasoning_effort,
            )

    async def generate_completion(
        self,
        messages: list[dict[str, Any]],
        model: str | None = None,
        temperature: float = 0.7,
        max_tokens: int = 4096,
        task_type: str = "general",
        agent_name: str = "unknown",
        *,
        user_id: str | None = None,
        workspace_id: str | None = None,
        db=None,
        api_key_override: str | None = None,
        provider_override: str | None = None,
        json_mode: bool = False,
        correlation_id: str | None = None,
        fallback_time_budget_s: float = 90.0,
        reasoning_effort: str | None = None,
    ) -> dict[str, Any]:
        """Generate a completion. json_mode=True requests provider-native JSON
        enforcement (Phase B §11): OpenAI/Groq get response_format json_object;
        Anthropic gets an explicit JSON-only system instruction (no native
        equivalent). The result carries json_mode metadata for provenance.

        Cross-provider fallback (Muse completion): the chain fails over across
        provider boundaries on RETRYABLE failures only (timeout/rate-limit/5xx/
        network). TERMINAL failures (auth/invalid-request/context-limit/
        unsupported-capability) abort immediately — fallback cannot help and
        must not burn budget. Every result carries full provenance
        (requested/primary/final provider+model, failure category, attempt
        count, correlation ID). Spend + time budgets are re-checked before each
        fallback hop so primary+fallback retries can never silently overrun.
        """
        # ── P1b: auto-infer task_type from agent_name when caller left it as general
        # This wires model routing without touching 22 handler call-sites (MODEL-001 full wiring)
        if task_type == "general" and agent_name and agent_name != "unknown":
            try:
                from .model_router import AGENT_TASK_TYPE_MAP

                task_type = AGENT_TASK_TYPE_MAP.get(agent_name.lower(), task_type)
            except Exception:
                pass

        start = time.monotonic()
        # Resolve BYOK key for this completion + task-aware model selection (MODEL-001)
        # If caller did not pick a model, route via TASK_MODEL_MAP tier → provider-appropriate model.
        if not model and task_type != "general":
            try:
                from .model_router import model_router as _router

                # Route with provider matching current default so anthropic defaults stay anthropic
                default_provider = provider_override if provider_override else _infer_provider_from_model(self.model)
                routed = _router.select_model(task_type, provider=default_provider)
                # Only override default when routed tier differs from default's tier (e.g., classify→fast)
                default_cfg = MODEL_CATALOG.get(self.model)
                if default_cfg is None or routed.tier != default_cfg.tier:
                    effective_model = routed.name
                else:
                    effective_model = self.model
                    provider_override or _infer_provider_from_model(effective_model)
            except Exception:
                effective_model = model or self.model
                provider_override or _infer_provider_from_model(effective_model)
        else:
            effective_model = model or self.model
            provider_override or _infer_provider_from_model(effective_model)

        # Build fallback tier candidates for resilient degraded operation
        fallback_candidates = [effective_model]
        curr_cfg = MODEL_CATALOG.get(effective_model)
        if curr_cfg:
            if curr_cfg.tier == "powerful":
                # Fallback to balanced, then fast
                fallback_candidates.extend([m.name for m in MODEL_CATALOG.values() if m.provider == curr_cfg.provider and m.tier == "balanced"][:1])
                fallback_candidates.extend([m.name for m in MODEL_CATALOG.values() if m.provider == curr_cfg.provider and m.tier == "fast"][:1])
            elif curr_cfg.tier == "balanced":
                # Fallback to fast
                fallback_candidates.extend([m.name for m in MODEL_CATALOG.values() if m.provider == curr_cfg.provider and m.tier == "fast"][:1])
            # Muse §23 provider diversity: same-tier or fast models on OTHER providers,
            # chat-only (embeddings excluded — no generation support). Candidates
            # without a resolvable key are skipped at call time (missing-key
            # errors continue the chain, never abort it), so semantics only
            # change by tier — never by capability.
            fallback_candidates.extend([
                m.name for m in MODEL_CATALOG.values()
                if m.provider != curr_cfg.provider and m.tier in (curr_cfg.tier, "fast")
                and "embedding" not in m.name and m.name not in fallback_candidates
            ][:3])

        result: dict[str, Any] | None = None
        last_exc: Exception | None = None
        requested_model = fallback_candidates[0]
        requested_provider = provider_override or _infer_provider_from_model(requested_model)
        failure_category: str | None = None
        attempt_count = 0
        corr_id = correlation_id or f"llm-{int(start * 1000)}"

        for hop, candidate_model in enumerate(fallback_candidates):
            hop_override = provider_override if hop == 0 else None
            candidate_provider = hop_override or _infer_provider_from_model(candidate_model)
            # Capability-aware: skip candidates that cannot hold the request
            # (context-window preservation) or cannot generate (embeddings).
            _ccfg = MODEL_CATALOG.get(candidate_model)
            if "embedding" in candidate_model:
                continue
            if _ccfg is not None and max_tokens > _ccfg.max_tokens:
                import logging as _lg
                _lg.getLogger(__name__).warning(
                    f"FALLBACK_SKIP correlation={corr_id} model={candidate_model} "
                    f"reason=context_window max_tokens={max_tokens} capacity={_ccfg.max_tokens}")
                continue
            # Budget-aware: re-check spend + elapsed-time before every fallback hop
            # (hop 0 already passed the loop pre-act gate; hops burn extra calls).
            if hop > 0:
                try:
                    from .agent_costs import agent_cost_tracker as _tracker
                    if workspace_id:
                        _bstat = await _tracker.check_budget(workspace_id)
                        if not _bstat.get("allowed", True):
                            from .agent_costs import BudgetExceededError as _BE
                            raise _BE(f"Workspace spend budget exhausted before fallback hop {hop}")
                except Exception as _be:
                    if type(_be).__name__ == "BudgetExceededError":
                        raise
                if (time.monotonic() - start) > fallback_time_budget_s:
                    raise LLMProviderError(
                        f"Fallback time budget exhausted ({fallback_time_budget_s}s) after {hop} hops")
            custom_prov, custom_key, custom_base_url = await self._resolve_model_byok_route(
                candidate_model, user_id=user_id, workspace_id=workspace_id, db=db
            )
            if custom_prov and custom_key and not hop_override and not api_key_override:
                candidate_provider = custom_prov
                _prov, effective_key = custom_prov, custom_key
            else:
                custom_base_url = await self._resolve_provider_base_url(
                    candidate_provider, user_id=user_id, workspace_id=workspace_id, db=db
                ) if hop_override else None
                _prov, effective_key = await self._resolve_api_key(
                    candidate_provider, user_id=user_id, workspace_id=workspace_id, db=db, explicit_key=api_key_override
                )
            if _prov != candidate_provider or not effective_key:
                import logging as _lg
                _lg.getLogger(__name__).warning(
                    f"FALLBACK_SKIP correlation={corr_id} model={candidate_model} "
                    f"reason=missing_api_key requested_provider={candidate_provider} resolved_provider={_prov}")
                continue
            _hop_start = time.monotonic()
            _effort = resolve_reasoning_effort(reasoning_effort, task_type=task_type, model_id=candidate_model)
            try:
                result = await self._generate_completion_with_retry(
                    messages=messages,
                    effective_model=candidate_model,
                    temperature=temperature,
                    max_tokens=max_tokens,
                    inferred_provider=candidate_provider,
                    effective_key=effective_key,
                    json_mode=json_mode,
                    base_url=custom_base_url,
                    reasoning_effort=_effort,
                )
                effective_model = candidate_model
                try:
                    from .inference_policy import record_provider_outcome as _rpo
                    _rpo(candidate_provider, success=True,
                         latency_ms=(time.monotonic() - _hop_start) * 1000,
                         served_after_fallback=(hop > 0))
                except Exception:
                    pass
                break
            except (LLMProviderError, httpx.TimeoutException, httpx.NetworkError) as exc:
                last_exc = exc
                attempt_count += 1
                _policy = _classify_exc(exc)
                failure_category = _policy["category"]
                try:
                    from .inference_policy import record_provider_outcome as _rpo
                    _rpo(candidate_provider, success=False,
                         latency_ms=(time.monotonic() - _hop_start) * 1000,
                         failure_category=failure_category, fallback_hop=True)
                except Exception:
                    pass
                import logging as _lg
                _lg.getLogger(__name__).warning(
                    f"FALLBACK_HOP correlation={corr_id} agent={agent_name} "
                    f"primary={requested_model} failed_model={candidate_model} "
                    f"provider={candidate_provider} category={failure_category} "
                    f"terminal={_policy['terminal']} hop={hop} attempt={attempt_count}")
                if _policy.get("terminal"):
                    # Terminal failures (auth/invalid/context/capability) must
                    # NOT fail over — raise immediately with category attached.
                    exc._failure_category = failure_category  # type: ignore[attr-defined]
                    raise
                continue

        if result is None:
            if last_exc:
                try:
                    last_exc._failure_category = failure_category  # type: ignore[attr-defined]
                except Exception:
                    pass
                raise last_exc
            raise LLMProviderError("All model tier candidates failed to generate completion")


        # Model downgrade observability (Phase B §12): callers can see whether
        # the requested model served or a fallback tier won. Full provenance
        # block answers: who was requested, who failed how, who ultimately served.
        try:
            result["model"] = effective_model
            result["fallback_chain"] = list(fallback_candidates[: fallback_candidates.index(effective_model) + 1])
            result["downgraded"] = effective_model != fallback_candidates[0]
            result["requested_model"] = requested_model
            result["primary_provider"] = requested_provider
            result["final_provider"] = _infer_provider_from_model(effective_model)
            result["final_model"] = effective_model
            result["failure_category"] = failure_category
            result["fallback_provider"] = result["final_provider"] if result["downgraded"] else None
            result["fallback_model"] = effective_model if result["downgraded"] else None
            result["attempt_count"] = attempt_count + 1
            result["correlation_id"] = corr_id
            if result["downgraded"]:
                from .inference_policy import record_fallback as _record_fallback
                _record_fallback(agent_name, task_type, result["fallback_chain"],
                                 f"failover category={failure_category}")
        except Exception:
            pass

        # Track cost — also thread task_type routing hint (MODEL-001)
        latency_ms = (time.monotonic() - start) * 1000
        usage = result.get("usage", {})
        input_tokens = usage.get("prompt_tokens", usage.get("input_tokens", 0))
        output_tokens = usage.get("completion_tokens", usage.get("output_tokens", 0))
        # If caller passed task_type != general, log routing tier for observability
        try:
            from .model_router import TASK_MODEL_MAP

            tier = TASK_MODEL_MAP.get(task_type)
            if tier and task_type != "general":
                import logging as _lg

                _lg.getLogger(__name__).debug(f"LLM route task_type={task_type}→tier={tier} model={effective_model}")
        except Exception:
            pass
        model_config = MODEL_CATALOG.get(effective_model)
        if model_config:
            model_router.record_usage(
                agent_name=agent_name,
                task_type=task_type,
                model=model_config,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                latency_ms=latency_ms,
            )
        # Record prompt caching tokens if provider returned cached_tokens
        try:
            cached = usage.get("cached_tokens", usage.get("prompt_tokens_details", {}).get("cached_tokens", 0)) if isinstance(usage.get("prompt_tokens_details"), dict) else usage.get("cached_tokens", 0)
            if cached:
                import logging as _lg

                _lg.getLogger(__name__).info(f"LLM cache hit task={task_type} cached={cached} total_in={input_tokens}")
        except Exception:
            pass
        # EV-06: Wire agent cost tracking (was inert — track_usage never called)
        try:
            from .agent_costs import agent_cost_tracker
            if workspace_id and input_tokens + output_tokens > 0:
                await agent_cost_tracker.track_usage(
                    agent_name=agent_name,
                    workspace_id=workspace_id,
                    input_tokens=input_tokens,
                    output_tokens=output_tokens,
                    model=effective_model,
                )
        except Exception as _cost_exc:
            import logging as _lg
            _lg.getLogger(__name__).debug(f"Cost tracking skipped: {_cost_exc}")

        # EV-08: Post-completion output safety validation
        try:
            if self._output_validator:
                safety_errors = await self._output_validator.validate_safety(
                    result.get("content", "")
                )
                if safety_errors:
                    import logging as _lg
                    _lg.getLogger(__name__).warning(
                        "LLM output safety issues: %s", safety_errors
                    )
                    result["safety_warnings"] = safety_errors
        except Exception as _val_exc:
            import logging as _lg
            _lg.getLogger(__name__).debug(f"Output validation skipped: {_val_exc}")

        return result

    _raw_generate_completion = generate_completion

    async def _openai_completion(
        self,
        messages: list[dict[str, Any]],
        model: str,
        temperature: float,
        max_tokens: int,
        api_key: str | None = None,
        provider: str = "openai",
        json_mode: bool = False,
        base_url: str | None = None,
        reasoning_effort: str | None = None,
    ) -> dict[str, Any]:
        url, pname, key = _resolve_openai_compat_endpoint(provider, api_key or self.api_key, base_url=base_url)

        if not key and provider != "ollama":
            raise LLMProviderError(f"Missing {pname} API key — configure in Settings > API Keys (BYOK)")
        _check_failure_injection(provider)
        body: dict[str, Any] = {"model": model, "messages": messages, "max_tokens": max_tokens}
        if not (provider == "openai" and _is_openai_reasoning_model(model)):
            body["temperature"] = temperature
        if reasoning_effort:
            body["reasoning_effort"] = reasoning_effort
        if json_mode:
            # Provider-native structured enforcement (Phase B §11).
            body["response_format"] = {"type": "json_object"}

        resp = None
        for attempt in range(2):
            async with self._get_http_client_context() as client:
                resp = await client.post(
                    url,
                    headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
                    json=body,
                )
            if resp.status_code == 429 and attempt == 0:
                delay = _parse_retry_delay(resp)
                if delay <= 5.0:
                    import logging as _lg
                    _lg.getLogger(__name__).warning(
                        f"{pname} rate limited (429). Backing off {delay:.2f}s before retry 1/1..."
                    )
                    await asyncio.sleep(delay)
                    continue
            break

        if resp is None:
            raise LLMProviderError(f"{pname} completion failed without response")
        if resp.status_code in (429, 500, 502, 503, 504):
            raise LLMTransientError(f"{pname} transient error: {resp.status_code} {resp.text}", status_code=resp.status_code)
        if resp.status_code != 200:
            raise LLMProviderError(f"{pname} completion failed: {resp.status_code} {resp.text}")
        data = resp.json()
        choice = data["choices"][0]
        return {
            "content": choice["message"].get("content", ""),
            "role": choice["message"]["role"],
            "finish_reason": choice["finish_reason"],
            "usage": data.get("usage", {}),
            "json_mode": json_mode,
        }

    async def _anthropic_completion(
        self,
        messages: list[dict[str, Any]],
        model: str,
        temperature: float,
        max_tokens: int,
        api_key: str | None = None,
        json_mode: bool = False,
        reasoning_effort: str | None = None,
    ) -> dict[str, Any]:
        system, anthropic_messages = _convert_to_anthropic_messages(messages)
        if json_mode:
            # No native response_format: constrain via explicit instruction (validated downstream).
            _instr = "Respond with a single valid JSON object only. No prose, no fences."
            system = f"{system}\n\n{_instr}" if system else _instr

        body: dict[str, Any] = {
            "model": model,
            "max_tokens": max_tokens,
            "temperature": temperature,
            "messages": anthropic_messages,
        }
        if reasoning_effort in ("low", "medium", "high"):
            budget_map = {"low": 2048, "medium": 4096, "high": 8192}
            budget = budget_map[reasoning_effort]
            if max_tokens > budget:
                body["thinking"] = {"type": "enabled", "budget_tokens": budget}
                # Anthropic requires temperature=1 (or omitted) when extended thinking is enabled.
                body.pop("temperature", None)
        # P1b: cache stable system prompt (ephemeral ttl) — 75% input savings on repeated ReAct rounds
        if system:
            body["system"] = [{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}]

        key = api_key or self.api_key
        if not key:
            raise LLMProviderError("Missing Anthropic API key — configure in Settings > API Keys (BYOK)")
        _check_failure_injection("anthropic")

        headers = {
            "x-api-key": key,
            "anthropic-version": "2023-06-01",
            "anthropic-beta": "prompt-caching-2024-07-31",
            "Content-Type": "application/json",
        }

        async with self._get_http_client_context() as client:
            resp = await client.post("https://api.anthropic.com/v1/messages", headers=headers, json=body)
        if resp.status_code in (429, 500, 502, 503, 504):
            raise LLMTransientError(f"Anthropic transient error: {resp.status_code} {resp.text}", status_code=resp.status_code)
        if resp.status_code != 200:
            raise LLMProviderError(f"Anthropic completion failed: {resp.status_code} {resp.text}")
        data = resp.json()
        content = ""
        for block in data.get("content", []):
            if block.get("type") == "text":
                content += block.get("text", "")

        usage = data.get("usage", {})
        return {
            "content": content,
            "role": "assistant",
            "finish_reason": data.get("stop_reason", "end_turn"),
            "usage": {
                "input_tokens": usage.get("input_tokens", 0),
                "output_tokens": usage.get("output_tokens", 0),
            },
            "json_mode": json_mode,
        }

    @retry(
        stop=(stop_after_attempt(3) | stop_after_delay(_RETRY_SPAN_S)),
        wait=wait_exponential(multiplier=0.5, min=0.5, max=10),
        retry=retry_if_exception_type((httpx.TimeoutException, httpx.NetworkError, LLMTransientError)),
        reraise=True,
    )
    async def generate_completion_with_tools(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        model: str | None = None,
        temperature: float = 0.7,
        *,
        user_id: str | None = None,
        workspace_id: str | None = None,
        db=None,
        api_key_override: str | None = None,
        provider_override: str | None = None,
        correlation_id: str | None = None,
        fallback_time_budget_s: float = 90.0,
        max_tokens: int = 4096,
        reasoning_effort: str | None = None,
    ) -> dict[str, Any]:
        """Tool-calling completion with capability-aware fallback (Phase B §12).

        Never falls back to a model that cannot satisfy tool calling:
        embedding-only models are excluded from candidates, and candidates
        whose context window cannot hold max_tokens are skipped. Downgrades stay
        within tool-capable chat models and are recorded in the result
        (fallback_chain / downgraded + full provenance) for audit.

        Fallback policy mirrors generate_completion: RETRYABLE failures
        (timeout/rate-limit/5xx/network) fail over across provider boundaries;
        TERMINAL failures (auth/invalid-request/context-limit/unsupported
        capability) abort immediately. Spend + time budgets are re-checked
        before each hop. Tool side effects are NOT duplicated by fallback: the
        hop happens BEFORE any tool executes (model selection), and every
        downstream tool execution carries a deterministic idempotency key
        (inference_policy.idempotency_key + tool_idempotency UNIQUE).
        """
        from .model_router import MODEL_CATALOG as _CAT

        requested = model or self.model
        candidates = [requested]
        _cfg = _CAT.get(requested)
        if _cfg:
            if _cfg.tier == "powerful":
                candidates += [m.name for m in _CAT.values()
                               if m.provider == _cfg.provider and m.tier == "balanced" and "embedding" not in m.name][:1]
                candidates += [m.name for m in _CAT.values()
                               if m.provider == _cfg.provider and m.tier == "fast" and "embedding" not in m.name][:1]
            elif _cfg.tier == "balanced":
                candidates += [m.name for m in _CAT.values()
                               if m.provider == _cfg.provider and m.tier == "fast" and "embedding" not in m.name][:1]
            # Muse §23: same-tier or fast cross-provider tool-capable models. Provider
            # mismatches and missing keys fail over (never abort); temperature,
            # tools, and tier are unchanged across the hop.
            candidates += [m.name for m in _CAT.values()
                           if m.provider != _cfg.provider and m.tier in (_cfg.tier, "fast")
                           and "embedding" not in m.name][:3]
        # Dedupe, keep order; drop embedding-only models (no tool support).
        seen: set[str] = set()
        candidates = [c for c in candidates
                      if "embedding" not in c and not (c in seen or seen.add(c))]

        last_exc: Exception | None = None
        requested_provider = provider_override or _infer_provider_from_model(requested)
        failure_category: str | None = None
        attempt_count = 0
        _tool_start = time.monotonic()
        corr_id = correlation_id or f"llm-tool-{int(_tool_start * 1000)}"
        for hop, candidate_model in enumerate(candidates):
            hop_override = provider_override if hop == 0 else None
            candidate_provider = hop_override or _infer_provider_from_model(candidate_model)
            # Capability-aware: context-window preservation (tool-capable only
            # already enforced by candidate construction + embedding exclusion).
            _ccfg = _CAT.get(candidate_model)
            if _ccfg is not None and max_tokens > _ccfg.max_tokens:
                import logging as _lg
                _lg.getLogger(__name__).warning(
                    f"FALLBACK_SKIP correlation={corr_id} model={candidate_model} "
                    f"reason=context_window max_tokens={max_tokens} capacity={_ccfg.max_tokens}")
                continue
            if hop > 0:
                try:
                    from .agent_costs import agent_cost_tracker as _tracker
                    if workspace_id:
                        _bstat = await _tracker.check_budget(workspace_id)
                        if not _bstat.get("allowed", True):
                            from .agent_costs import BudgetExceededError as _BE
                            raise _BE(f"Workspace spend budget exhausted before tool fallback hop {hop}")
                except Exception as _be:
                    if type(_be).__name__ == "BudgetExceededError":
                        raise
                if (time.monotonic() - _tool_start) > fallback_time_budget_s:
                    raise LLMProviderError(
                        f"Tool fallback time budget exhausted ({fallback_time_budget_s}s) after {hop} hops")
            custom_prov, custom_key, custom_base_url = await self._resolve_model_byok_route(
                candidate_model, user_id=user_id, workspace_id=workspace_id, db=db
            )
            if custom_prov and custom_key and not hop_override and not api_key_override:
                candidate_provider = custom_prov
                _prov, effective_key = custom_prov, custom_key
            else:
                custom_base_url = await self._resolve_provider_base_url(
                    candidate_provider, user_id=user_id, workspace_id=workspace_id, db=db
                ) if hop_override else None
                _prov, effective_key = await self._resolve_api_key(
                    candidate_provider, user_id=user_id, workspace_id=workspace_id, db=db, explicit_key=api_key_override
                )
            if _prov != candidate_provider or not effective_key:
                import logging as _lg
                _lg.getLogger(__name__).warning(
                    f"FALLBACK_SKIP correlation={corr_id} tool-call model={candidate_model} "
                    f"reason=missing_api_key requested_provider={candidate_provider} resolved_provider={_prov}")
                continue
            _hop_start = time.monotonic()
            _effort = resolve_reasoning_effort(reasoning_effort, task_type="general", model_id=candidate_model)
            try:
                if candidate_provider in _OPENAI_COMPAT_PROVIDERS:
                    tool_kwargs: dict[str, Any] = {
                        "api_key": effective_key,
                        "provider": candidate_provider,
                    }
                    if custom_base_url is not None:
                        tool_kwargs["base_url"] = custom_base_url
                    if _effort is not None:
                        tool_kwargs["reasoning_effort"] = _effort
                    result = await self._openai_tool_completion(
                        messages,
                        tools,
                        candidate_model,
                        temperature,
                        **tool_kwargs,
                    )
                else:
                    result = await self._anthropic_tool_completion(messages, tools, candidate_model, temperature, api_key=effective_key)
                try:
                    from .inference_policy import record_provider_outcome as _rpo
                    _rpo(candidate_provider, success=True,
                         latency_ms=(time.monotonic() - _hop_start) * 1000,
                         served_after_fallback=(hop > 0))
                except Exception:
                    pass
                result["model"] = candidate_model
                result["fallback_chain"] = list(candidates[: candidates.index(candidate_model) + 1])
                result["downgraded"] = candidate_model != candidates[0]
                result["requested_model"] = requested
                result["primary_provider"] = requested_provider
                result["final_provider"] = candidate_provider
                result["final_model"] = candidate_model
                result["failure_category"] = failure_category
                result["fallback_provider"] = candidate_provider if result["downgraded"] else None
                result["fallback_model"] = candidate_model if result["downgraded"] else None
                result["attempt_count"] = attempt_count + 1
                result["correlation_id"] = corr_id
                if result["downgraded"]:
                    import logging as _lg
                    _lg.getLogger(__name__).warning(
                        f"FALLBACK_HOP correlation={corr_id} tool-call downgraded {candidates[0]} -> {candidate_model} "
                        f"(capability-preserving, category={failure_category})")
                    try:
                        from .inference_policy import record_fallback as _record_fallback
                        _record_fallback("unknown", "tool_calling", result["fallback_chain"],
                                         f"tool-capability-preserving failover category={failure_category}")
                    except Exception:
                        pass
                return result
            except (LLMProviderError, LLMTransientError, httpx.TimeoutException, httpx.NetworkError) as exc:
                last_exc = exc
                attempt_count += 1
                _policy = _classify_exc(exc)
                failure_category = _policy["category"]
                try:
                    from .inference_policy import record_provider_outcome as _rpo
                    _rpo(candidate_provider, success=False,
                         latency_ms=(time.monotonic() - _hop_start) * 1000,
                         failure_category=failure_category, fallback_hop=True)
                except Exception:
                    pass
                import logging as _lg
                _lg.getLogger(__name__).warning(
                    f"FALLBACK_HOP correlation={corr_id} tool-call model={candidate_model} "
                    f"provider={candidate_provider} category={failure_category} "
                    f"terminal={_policy['terminal']} hop={hop} attempt={attempt_count}")
                if _policy.get("terminal"):
                    try:
                        exc._failure_category = failure_category  # type: ignore[attr-defined]
                    except Exception:
                        pass
                    raise
                continue
        if last_exc:
            try:
                last_exc._failure_category = failure_category  # type: ignore[attr-defined]
            except Exception:
                pass
            raise last_exc
        raise LLMProviderError("All tool-capable model candidates failed")

    def _normalize_openai_messages(self, messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
        import json as _json
        cleaned = []
        for msg in messages:
            m = dict(msg)
            if "tool_calls" in m and isinstance(m["tool_calls"], list):
                tcs = []
                for tc in m["tool_calls"]:
                    tc_copy = dict(tc)
                    if "function" in tc_copy and isinstance(tc_copy["function"], dict):
                        fn = dict(tc_copy["function"])
                        if isinstance(fn.get("arguments"), (dict, list)):
                            fn["arguments"] = _json.dumps(fn["arguments"])
                        tc_copy["function"] = fn
                    tcs.append(tc_copy)
                m["tool_calls"] = tcs
            cleaned.append(m)
        return cleaned

    async def _openai_tool_completion(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        model: str,
        temperature: float,
        api_key: str | None = None,
        provider: str = "openai",
        base_url: str | None = None,
        reasoning_effort: str | None = None,
    ) -> dict[str, Any]:
        url, pname, key = _resolve_openai_compat_endpoint(provider, api_key or self.api_key, base_url=base_url)

        if not key:
            raise LLMProviderError(f"Missing {pname} API key — configure BYOK")
        _check_failure_injection(provider)
        norm_messages = self._normalize_openai_messages(messages)
        body: dict[str, Any] = {"model": model, "messages": norm_messages, "tools": tools}
        if not (provider == "openai" and _is_openai_reasoning_model(model)):
            body["temperature"] = temperature
        if reasoning_effort:
            body["reasoning_effort"] = reasoning_effort
        resp = None
        for attempt in range(2):
            async with httpx.AsyncClient(timeout=120.0) as client:
                resp = await client.post(
                    url,
                    headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
                    json=body,
                )
            if resp.status_code == 429 and attempt == 0:
                delay = _parse_retry_delay(resp)
                if delay <= 5.0:
                    import logging as _lg
                    _lg.getLogger(__name__).warning(
                        f"{pname} tool rate limited (429). Backing off {delay:.2f}s before retry 1/1..."
                    )
                    await asyncio.sleep(delay)
                    continue
            break

        if resp is None:
            raise LLMProviderError(f"{pname} tool completion failed without response")
        if resp.status_code in (429, 500, 502, 503, 504):
            raise LLMTransientError(f"{pname} transient tool error: {resp.status_code} {resp.text}", status_code=resp.status_code)
        if resp.status_code != 200:
            raise LLMProviderError(f"{pname} tool completion failed: {resp.status_code} {resp.text}")
        data = resp.json()
        choice = data["choices"][0]
        msg = choice["message"]
        return {
            "content": msg.get("content", ""),
            "role": msg["role"],
            "tool_calls": msg.get("tool_calls", []),
            "finish_reason": choice["finish_reason"],
            "usage": data.get("usage", {}),
        }

    async def _anthropic_tool_completion(
        self, messages: list[dict[str, Any]], tools: list[dict[str, Any]], model: str, temperature: float, api_key: str | None = None
    ) -> dict[str, Any]:
        system, anthropic_messages = _convert_to_anthropic_messages(messages)

        normalized_tools = _normalize_anthropic_tools(tools)
        body: dict[str, Any] = {
            "model": model,
            "max_tokens": 4096,
            "temperature": temperature,
            "messages": anthropic_messages,
            "tools": normalized_tools,
        }
        if system:
            body["system"] = system

        key = api_key or self.api_key
        if not key:
            raise LLMProviderError("Missing Anthropic API key — configure BYOK")
        _check_failure_injection("anthropic")
        headers = {
            "x-api-key": key,
            "anthropic-version": "2023-06-01",
            "Content-Type": "application/json",
        }

        async with httpx.AsyncClient(timeout=120.0) as client:
            resp = await client.post("https://api.anthropic.com/v1/messages", headers=headers, json=body)
            if resp.status_code in (429, 500, 502, 503, 504):
                raise LLMTransientError(f"Anthropic transient tool error: {resp.status_code} {resp.text}", status_code=resp.status_code)
            if resp.status_code != 200:
                raise LLMProviderError(f"Anthropic tool completion failed: {resp.status_code} {resp.text}")
            data = resp.json()
            content = []
            tool_calls = []
            for block in data.get("content", []):
                if block.get("type") == "text":
                    content.append({"type": "text", "text": block.get("text", "")})
                elif block.get("type") == "tool_use":
                    tool_calls.append({
                        "id": block.get("id", ""),
                        "type": "function",
                        "function": {"name": block.get("name", ""), "arguments": block.get("input", {})},
                    })

            usage = data.get("usage", {})
            return {
                "content": content,
                "role": "assistant",
                "tool_calls": tool_calls,
                "finish_reason": data.get("stop_reason", "end_turn"),
                "usage": {
                    "input_tokens": usage.get("input_tokens", 0),
                    "output_tokens": usage.get("output_tokens", 0),
                },
            }

    async def generate_completion_with_tools_stream(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        model: str | None = None,
        temperature: float = 0.7,
        *,
        api_key_override: str | None = None,
        provider_override: str | None = None,
        user_id: str | None = None,
        workspace_id: str | None = None,
        db=None,
        correlation_id: str | None = None,
        reasoning_effort: str | None = None,
    ) -> AsyncGenerator[dict[str, Any], None]:
        """Streaming variant of generate_completion_with_tools (true SSE token streaming).

        Yields typed events:
          {"type": "text_delta", "text": "..."}       — incremental assistant text as it arrives
          {"type": "tool_calls", "tool_calls": [...]} — complete accumulated tool calls
                                                         (same OpenAI-style shape as the buffered path)
          {"type": "done", "finish_reason": "..."}    — terminal event

        BYOK/auth context (user_id/workspace_id/db) is resolved per call so the
        stream uses the workspace key, never a foreign key. Streaming performs a
        SINGLE provider attempt (no mid-stream hop — a hop would corrupt the
        token stream); retryable stream failures are explicit errors and the
        caller falls back to the buffered path with full fallback semantics.

        When no API key is resolvable (tests / unconfigured), delegates to the buffered
        generate_completion_with_tools and emits its result as single-shot events so
        callers get one uniform contract.
        """
        effective_model = model or self.model
        inferred_provider = provider_override or _infer_provider_from_model(effective_model)
        custom_prov, custom_key, custom_base_url = await self._resolve_model_byok_route(
            effective_model, user_id=user_id, workspace_id=workspace_id, db=db
        )
        if custom_prov and custom_key and not provider_override and not api_key_override:
            inferred_provider = custom_prov
            _prov, effective_key = custom_prov, custom_key
        else:
            custom_base_url = await self._resolve_provider_base_url(
                inferred_provider, user_id=user_id, workspace_id=workspace_id, db=db
            ) if provider_override else None
            _prov, effective_key = await self._resolve_api_key(
                inferred_provider, user_id=user_id, workspace_id=workspace_id, db=db,
                explicit_key=api_key_override
            )
        # Never send a platform/foreign provider key to a custom endpoint or wrong provider.
        if (custom_base_url or inferred_provider == "custom") and (_prov != inferred_provider or not effective_key):
            raise LLMProviderError(
                f"Credential mismatch for provider '{inferred_provider}' — refusing to send key to custom endpoint"
            )
        if provider_override and effective_key and _prov != inferred_provider:
            raise LLMProviderError(
                f"No active credential found for requested provider '{inferred_provider}'"
            )
        if not effective_key:
            # No key — fall back to the buffered path (mocked in tests, raises clearly in prod)
            result = await self.generate_completion_with_tools(
                messages=messages,
                tools=tools,
                model=model,
                temperature=temperature,
                api_key_override=api_key_override,
                provider_override=provider_override,
                user_id=user_id,
                workspace_id=workspace_id,
                db=db,
                correlation_id=correlation_id,
                reasoning_effort=reasoning_effort,
            )
            content = result.get("content", "")
            if isinstance(content, list):  # Anthropic block style
                text = " ".join(b.get("text", "") for b in content if isinstance(b, dict))
            else:
                text = str(content or "")
            if text:
                yield {"type": "text_delta", "text": text}
            tool_calls = result.get("tool_calls") or []
            if tool_calls:
                yield {"type": "tool_calls", "tool_calls": tool_calls}
            yield {"type": "done", "finish_reason": result.get("finish_reason") or ("tool_calls" if tool_calls else "end_turn")}
            return

        _effort = resolve_reasoning_effort(reasoning_effort, task_type="general", model_id=effective_model)
        if inferred_provider in _OPENAI_COMPAT_PROVIDERS:
            async for evt in self._openai_tool_completion_stream(
                messages,
                tools,
                effective_model,
                temperature,
                api_key=effective_key,
                provider=inferred_provider,
                base_url=custom_base_url,
                reasoning_effort=_effort,
            ):
                yield evt
        else:
            async for evt in self._anthropic_tool_completion_stream(messages, tools, effective_model, temperature, api_key=effective_key):
                yield evt

    async def _openai_tool_completion_stream(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        model: str,
        temperature: float,
        api_key: str | None = None,
        provider: str = "openai",
        base_url: str | None = None,
        reasoning_effort: str | None = None,
    ) -> AsyncGenerator[dict[str, Any], None]:
        import json as _json

        url, pname, key = _resolve_openai_compat_endpoint(provider, api_key or self.api_key, base_url=base_url)

        if not key:
            raise LLMProviderError(f"Missing {pname} API key — configure BYOK")
        _check_failure_injection(provider)
        # Accumulate tool_call fragments by index: {"index": 0, "id"?, "function": {"name"?, "arguments"?}}
        fragments: dict[int, dict[str, Any]] = {}
        finish_reason: str | None = None
        norm_messages = self._normalize_openai_messages(messages)
        body: dict[str, Any] = {"model": model, "messages": norm_messages, "tools": tools, "stream": True}
        if not (provider == "openai" and _is_openai_reasoning_model(model)):
            body["temperature"] = temperature
        if reasoning_effort:
            body["reasoning_effort"] = reasoning_effort
        async with httpx.AsyncClient(timeout=120.0) as client:
            async with client.stream(
                "POST", url,
                headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
                json=body,
            ) as resp:
                if resp.status_code != 200:
                    body = (await resp.aread())[:300]
                    raise LLMProviderError(f"{pname} tool stream failed: {resp.status_code} {body!r}")
                async for line in resp.aiter_lines():
                    if not line.startswith("data: "):
                        continue
                    payload = line[6:]
                    if payload == "[DONE]":
                        break
                    data = _json.loads(payload)
                    choice = (data.get("choices") or [{}])[0]
                    delta = choice.get("delta") or {}
                    if delta.get("content"):
                        yield {"type": "text_delta", "text": delta["content"]}
                    for frag in delta.get("tool_calls") or []:
                        idx = int(frag.get("index", 0))
                        acc = fragments.setdefault(idx, {"id": "", "type": "function", "function": {"name": "", "arguments": ""}})
                        if frag.get("id"):
                            acc["id"] = frag["id"]
                        fn = frag.get("function") or {}
                        if fn.get("name"):
                            acc["function"]["name"] += fn["name"]
                        if fn.get("arguments"):
                            acc["function"]["arguments"] += fn["arguments"]
                    if choice.get("finish_reason"):
                        finish_reason = choice["finish_reason"]

        if fragments:
            ordered = [fragments[i] for i in sorted(fragments)]
            for tc in ordered:
                raw_args = tc["function"]["arguments"]
                # Keep raw string on parse failure — ReAct caller handles str args already
                with contextlib.suppress(Exception):
                    tc["function"]["arguments"] = _json.loads(raw_args) if raw_args else {}
            yield {"type": "tool_calls", "tool_calls": ordered}
        yield {"type": "done", "finish_reason": finish_reason or ("tool_calls" if fragments else "stop")}

    async def _anthropic_tool_completion_stream(
        self, messages: list[dict[str, Any]], tools: list[dict[str, Any]], model: str, temperature: float, api_key: str | None = None
    ) -> AsyncGenerator[dict[str, Any], None]:
        import json as _json

        system, anthropic_messages = _convert_to_anthropic_messages(messages)

        normalized_tools = _normalize_anthropic_tools(tools)
        body: dict[str, Any] = {
            "model": model,
            "max_tokens": 4096,
            "temperature": temperature,
            "stream": True,
            "messages": anthropic_messages,
            "tools": normalized_tools,
        }
        if system:
            body["system"] = system

        key = api_key or self.api_key
        if not key:
            raise LLMProviderError("Missing Anthropic API key — configure BYOK")
        _check_failure_injection("anthropic")
        headers = {
            "x-api-key": key,
            "anthropic-version": "2023-06-01",
            "Content-Type": "application/json",
        }

        # Per-index state: {"type": "tool_use"/"text", "id", "name", "json": ""}
        blocks: dict[int, dict[str, Any]] = {}
        stop_reason: str | None = None
        async with httpx.AsyncClient(timeout=120.0) as client:
            async with client.stream("POST", "https://api.anthropic.com/v1/messages", headers=headers, json=body) as resp:
                if resp.status_code != 200:
                    body_txt = (await resp.aread())[:300]
                    raise LLMProviderError(f"Anthropic tool stream failed: {resp.status_code} {body_txt!r}")
                async for line in resp.aiter_lines():
                    if not line.startswith("data: "):
                        continue
                    data = _json.loads(line[6:])
                    etype = data.get("type")
                    if etype == "content_block_start":
                        block = data.get("content_block") or {}
                        idx = int(data.get("index", 0))
                        if block.get("type") == "tool_use":
                            blocks[idx] = {"id": block.get("id", ""), "name": block.get("name", ""), "json": ""}
                    elif etype == "content_block_delta":
                        delta = data.get("delta") or {}
                        idx = int(data.get("index", 0))
                        dtype = delta.get("type")
                        if dtype == "text_delta" and delta.get("text"):
                            yield {"type": "text_delta", "text": delta["text"]}
                        elif dtype == "input_json_delta" and delta.get("partial_json"):
                            blocks.setdefault(idx, {"id": "", "name": "", "json": ""})["json"] += delta["partial_json"]
                    elif etype == "message_delta":
                        stop_reason = (data.get("delta") or {}).get("stop_reason", stop_reason)

        if blocks:
            tool_calls = []
            for idx in sorted(blocks):
                b = blocks[idx]
                try:
                    args = _json.loads(b["json"]) if b["json"] else {}
                except Exception:
                    args = b["json"]
                tool_calls.append({
                    "id": b["id"],
                    "type": "function",
                    "function": {"name": b["name"], "arguments": args},
                })
            yield {"type": "tool_calls", "tool_calls": tool_calls}
        yield {"type": "done", "finish_reason": stop_reason or ("tool_calls" if blocks else "end_turn")}

    async def generate_completion_stream(
        self,
        messages: list[dict[str, Any]],
        model: str | None = None,
        temperature: float = 0.7,
        max_tokens: int = 4096,
        *,
        user_id: str | None = None,
        workspace_id: str | None = None,
        db=None,
        api_key_override: str | None = None,
        provider_override: str | None = None,
        reasoning_effort: str | None = None,
    ) -> AsyncGenerator[dict[str, Any], None]:
        effective_model = model or self.model
        inferred_provider = provider_override or _infer_provider_from_model(effective_model)
        custom_prov, custom_key, custom_base_url = await self._resolve_model_byok_route(
            effective_model, user_id=user_id, workspace_id=workspace_id, db=db
        )
        if custom_prov and custom_key and not provider_override and not api_key_override:
            inferred_provider = custom_prov
            _prov, effective_key = custom_prov, custom_key
        else:
            custom_base_url = await self._resolve_provider_base_url(
                inferred_provider, user_id=user_id, workspace_id=workspace_id, db=db
            ) if provider_override else None
            _prov, effective_key = await self._resolve_api_key(
                inferred_provider, user_id=user_id, workspace_id=workspace_id, db=db, explicit_key=api_key_override
            )
        # Never send a platform/foreign provider key to a custom endpoint or wrong provider.
        if (custom_base_url or inferred_provider == "custom") and (_prov != inferred_provider or not effective_key):
            raise LLMProviderError(
                f"Credential mismatch for provider '{inferred_provider}' — refusing to send key to custom endpoint"
            )
        if provider_override and effective_key and _prov != inferred_provider:
            raise LLMProviderError(
                f"No active credential found for requested provider '{inferred_provider}'"
            )
        _effort = resolve_reasoning_effort(reasoning_effort, task_type="general", model_id=effective_model)
        if inferred_provider in _OPENAI_COMPAT_PROVIDERS:
            async for chunk in self._openai_completion_stream(
                messages,
                effective_model,
                temperature,
                max_tokens,
                api_key=effective_key,
                provider=inferred_provider,
                base_url=custom_base_url,
                reasoning_effort=_effort,
            ):
                yield chunk
        else:
            async for chunk in self._anthropic_completion_stream(
                messages,
                effective_model,
                temperature,
                max_tokens,
                api_key=effective_key,
                reasoning_effort=_effort,
            ):
                yield chunk

    async def _openai_completion_stream(
        self,
        messages: list[dict[str, Any]],
        model: str,
        temperature: float,
        max_tokens: int,
        api_key: str | None = None,
        provider: str = "openai",
        base_url: str | None = None,
        reasoning_effort: str | None = None,
    ) -> AsyncGenerator[dict[str, Any], None]:
        url, pname, key = _resolve_openai_compat_endpoint(provider, api_key or self.api_key, base_url=base_url)

        if not key:
            raise LLMProviderError(f"Missing {pname} API key — configure BYOK")
        _check_failure_injection(provider)
        req_json: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "max_tokens": max_tokens,
            "stream": True,
        }
        if not (provider == "openai" and _is_openai_reasoning_model(model)):
            req_json["temperature"] = temperature
        if reasoning_effort:
            req_json["reasoning_effort"] = reasoning_effort
        if provider in ("openai", "groq", "openrouter"):
            req_json["stream_options"] = {"include_usage": True}

        async with httpx.AsyncClient(timeout=120.0) as client:
            async with client.stream(
                "POST", url,
                headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
                json=req_json,
            ) as resp:
                if resp.status_code != 200:
                    raise LLMProviderError(f"{pname} streaming completion failed: {resp.status_code}")
                async for line in resp.aiter_lines():
                    if not line.startswith("data: "):
                        continue
                    payload = line[6:]
                    if payload == "[DONE]":
                        break
                    import json
                    data = json.loads(payload)
                    if data.get("usage"):
                        yield {"type": "usage", "usage": data["usage"]}
                    choices = data.get("choices") or []
                    if choices:
                        choice = choices[0]
                        delta = choice.get("delta", {})
                        if delta.get("content"):
                            yield {"type": "content", "text": delta["content"]}
                        if choice.get("finish_reason"):
                            yield {"type": "done", "finish_reason": choice["finish_reason"]}

    async def _anthropic_completion_stream(
        self,
        messages: list[dict[str, Any]],
        model: str,
        temperature: float,
        max_tokens: int,
        api_key: str | None = None,
        reasoning_effort: str | None = None,
    ) -> AsyncGenerator[dict[str, Any], None]:
        system = None
        anthropic_messages = []
        for msg in messages:
            if msg["role"] == "system":
                system = msg["content"]
            else:
                anthropic_messages.append({"role": msg["role"], "content": msg["content"]})

        body: dict[str, Any] = {
            "model": model,
            "max_tokens": max_tokens,
            "temperature": temperature,
            "stream": True,
            "messages": anthropic_messages,
        }
        if reasoning_effort in ("low", "medium", "high"):
            budget_map = {"low": 2048, "medium": 4096, "high": 8192}
            budget = budget_map[reasoning_effort]
            if max_tokens > budget:
                body["thinking"] = {"type": "enabled", "budget_tokens": budget}
                body.pop("temperature", None)
        if system:
            body["system"] = system

        key = api_key or self.api_key
        if not key:
            raise LLMProviderError("Missing Anthropic API key — configure BYOK")
        _check_failure_injection("anthropic")
        headers = {
            "x-api-key": key,
            "anthropic-version": "2023-06-01",
            "Content-Type": "application/json",
        }

        async with httpx.AsyncClient(timeout=120.0) as client:
            async with client.stream("POST", "https://api.anthropic.com/v1/messages", headers=headers, json=body) as resp:
                if resp.status_code != 200:
                    raise LLMProviderError(f"Anthropic streaming completion failed: {resp.status_code}")
                async for line in resp.aiter_lines():
                    if not line.startswith("data: "):
                        continue
                    payload = line[6:]
                    import json
                    data = json.loads(payload)
                    if data.get("type") == "content_block_delta" and data.get("delta", {}).get("text"):
                        yield {"type": "content", "text": data["delta"]["text"]}
                    if data.get("type") == "message_stop":
                        yield {"type": "done", "finish_reason": "end_turn"}

    async def check_health(self) -> bool:
        if self.provider == "groq":
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.get(
                    "https://api.groq.com/openai/v1/models",
                    headers={"Authorization": f"Bearer {self.api_key}"},
                )
                return resp.status_code == 200
        elif self.provider == "openai":
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.get(
                    "https://api.openai.com/v1/models",
                    headers={"Authorization": f"Bearer {self.api_key}"},
                )
                return resp.status_code == 200
        elif self.provider == "anthropic":
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.post(
                    "https://api.anthropic.com/v1/messages",
                    headers={"x-api-key": self.api_key, "anthropic-version": "2023-06-01", "Content-Type": "application/json"},
                    json={"model": "claude-3-haiku-20240307", "max_tokens": 1, "messages": [{"role": "user", "content": "ping"}]},
                )
                return resp.status_code == 200
        return False

    def compute_content_hash(self, content: str) -> str:
        return hashlib.sha256(content.encode("utf-8")).hexdigest()


LLMService._ORIGINAL_GENERATE_COMPLETION = LLMService.generate_completion
LLMService._ORIGINAL_GENERATE_COMPLETION_WITH_TOOLS = LLMService.generate_completion_with_tools

llm_service = LLMService()

