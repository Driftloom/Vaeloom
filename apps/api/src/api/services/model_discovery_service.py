"""Live provider model discovery, metadata enrichment, and honest status reporting.

Replaces hardcoded/static chat model lists with real upstream ``/models`` calls
for every configured provider credential (workspace BYOK -> user BYOK ->
platform env key). Missing metadata (context length, pricing, reasoning flag)
is enriched from cached live feeds (OpenRouter public catalog + models.dev) and
left ``None`` whenever unknown — never fabricated as ``$0.00`` or ``128k``.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import secrets
import time
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlparse

import httpx
from sqlalchemy.ext.asyncio import AsyncSession

from .provider_key_service import (
    _LOCAL_ENVS,
    provider_key_service,
    validate_provider_base_url,
)

logger = logging.getLogger(__name__)

# Ordered display metadata for supported chat providers.
PROVIDER_CATALOG_META: tuple[tuple[str, str], ...] = (
    ("openrouter", "OpenRouter"),
    ("openai", "OpenAI"),
    ("anthropic", "Anthropic"),
    ("google", "Google Gemini"),
    ("groq", "Groq"),
    ("mistral", "Mistral AI"),
    ("ollama", "Ollama"),
    ("custom", "Custom OpenAI-compatible"),
)
PROVIDER_LABELS: dict[str, str] = dict(PROVIDER_CATALOG_META)

# Default placeholder host on Settings; never treat it alone as "connected".
_DEFAULT_OLLAMA_CLOUD_URL = "https://ollama.com"

# Cache TTLs (seconds).
_PROVIDER_CACHE_TTL_OK_S = 900.0
_PROVIDER_CACHE_TTL_ERR_S = 60.0
_METADATA_CACHE_TTL_S = 86_400.0
_METADATA_CACHE_TTL_ERR_S = 60.0
_FETCH_TIMEOUT_S = 6.0

# Per-process salt for scrypt cache-key fingerprints so raw API keys are never stored in dict keys.
_CACHE_SALT = secrets.token_bytes(16)

# Module-level bounded caches.
_provider_cache: dict[tuple[str, str, str], tuple[float, list[dict[str, Any]], str, str | None, str]] = {}
_metadata_cache: tuple[float, float, dict[str, dict[str, Any]]] | None = None
_metadata_sources: dict[str, dict[str, dict[str, Any]]] = {"models_dev": {}, "openrouter": {}}

# Non-chat model ID substrings to exclude from chat pickers.
_NON_CHAT_TOKENS: tuple[str, ...] = (
    "embedding",
    "text-embedding",
    "whisper",
    "tts-",
    "-tts",
    "_tts",
    "dall-e",
    "moderation",
    "realtime",
    "imagen",
    "veo-",
    "lyria",
    "native-audio",
    "babbage-",
    "davinci-",
    "transcribe",
    "omni-moderation",
    "sora",
    "-audio-",
    "robotics",
    "aqa",
)

_REASONING_TOKENS: tuple[str, ...] = (
    "o1",
    "o3",
    "o4-mini",
    "gpt-5",
    "claude-3-7",
    "claude-3.7",
    "claude-sonnet-4",
    "claude-opus-4",
    "gemini-2.5",
    "deepseek-r1",
    "qwq",
    "reasoning",
)


def invalidate_model_discovery_cache(provider: str | None = None) -> None:
    """Drop cached model discovery entries for one provider or all providers."""
    if provider is None:
        _provider_cache.clear()
        return
    target = provider.strip().lower()
    stale_keys = [k for k in _provider_cache if k[0] == target]
    for k in stale_keys:
        _provider_cache.pop(k, None)


def _key_fingerprint(api_key: str) -> str:
    if not api_key:
        return "nokey"
    return hashlib.scrypt(
        api_key.encode("utf-8"),
        salt=_CACHE_SALT,
        n=2**14,
        r=8,
        p=1,
        dklen=16,
    ).hex()[:12]


def _now_iso() -> str:
    return datetime.now(UTC).isoformat()


def _is_chat_capable(provider: str, model_id: str, raw: dict[str, Any] | None = None) -> bool:
    mid = (model_id or "").strip().lower()
    if not mid:
        return False
    if provider == "google" and raw:
        methods = raw.get("supportedGenerationMethods")
        if isinstance(methods, list) and "generateContent" not in methods:
            return False
    if provider == "groq" and raw and raw.get("active") is False:
        return False
    if provider == "mistral" and raw:
        caps = raw.get("capabilities")
        if isinstance(caps, dict) and caps.get("completion_chat") is False:
            return False
    return not any(tok in mid for tok in _NON_CHAT_TOKENS)


def _infer_tier(
    model_id: str,
    cost_per_1k_input: float | None = None,
    supports_reasoning: bool = False,
) -> str:
    mid = (model_id or "").lower()
    if supports_reasoning:
        return "powerful"
    if cost_per_1k_input is not None and cost_per_1k_input > 0:
        if cost_per_1k_input <= 0.0004:
            return "fast"
        if cost_per_1k_input >= 0.0025:
            return "powerful"
        return "balanced"
    if any(k in mid for k in ("mini", "flash", "haiku", "nano", "lite", "instant", "small", "7b", "8b")):
        return "fast"
    if any(k in mid for k in ("opus", "pro", "large", "405b", "ultra")):
        return "powerful"
    return "balanced"


def _infer_reasoning_flag(model_id: str, supported_parameters: list[str] | None = None) -> bool:
    if supported_parameters is not None:
        return ("reasoning" in supported_parameters) or ("reasoning_effort" in supported_parameters)
    base = (model_id or "").strip().lower().split("/", 1)[-1]
    if base.startswith(("o1", "o3", "o4-mini", "gpt-5")):
        return True
    return any(tok in base for tok in _REASONING_TOKENS)


def _parse_openrouter_price_per_1k(raw_val: Any) -> tuple[float | None, bool]:
    """Return (usd_per_1k, is_explicitly_free). Sentinel '-1' means dynamic/unknown."""
    if raw_val is None or raw_val == "":
        return None, False
    try:
        per_token = float(raw_val)
    except (TypeError, ValueError):
        return None, False
    if per_token < 0:
        return None, False
    if per_token == 0:
        return 0.0, True
    return round(per_token * 1000.0, 8), False


def _index_openrouter_entry(item: dict[str, Any]) -> dict[str, Any]:
    mid = str(item.get("id") or "").strip()
    pricing = item.get("pricing") if isinstance(item.get("pricing"), dict) else {}
    in_cost, in_free = _parse_openrouter_price_per_1k(pricing.get("prompt"))
    out_cost, out_free = _parse_openrouter_price_per_1k(pricing.get("completion"))
    params = item.get("supported_parameters")
    param_list = [str(p) for p in params] if isinstance(params, list) else None
    ctx = item.get("context_length")
    max_tokens = int(ctx) if isinstance(ctx, (int, float)) and ctx > 0 else None
    pricing_present = "pricing" in item and isinstance(item.get("pricing"), dict)
    is_free = bool(in_free and out_free)
    return {
        "name": str(item.get("name") or "").strip() or None,
        "description": str(item.get("description") or "").strip() or None,
        "max_tokens": max_tokens,
        "cost_per_1k_input": in_cost,
        "cost_per_1k_output": out_cost,
        "pricing_present": pricing_present,
        "pricing_known": in_cost is not None,
        "is_free": is_free,
        "supports_reasoning_effort": _infer_reasoning_flag(mid, param_list),
        "supports_tools": ("tools" in param_list) if param_list is not None else None,
    }


def _index_models_dev_payload(payload: dict[str, Any]) -> dict[str, dict[str, Any]]:
    index: dict[str, dict[str, Any]] = {}
    if not isinstance(payload, dict):
        return index
    for prov_id, prov_data in payload.items():
        if not isinstance(prov_data, dict):
            continue
        models = prov_data.get("models")
        if not isinstance(models, dict):
            continue
        for raw_id, meta in models.items():
            if not isinstance(meta, dict):
                continue
            mid = str(meta.get("id") or raw_id).strip()
            limit = meta.get("limit") if isinstance(meta.get("limit"), dict) else {}
            cost = meta.get("cost") if isinstance(meta.get("cost"), dict) else {}
            ctx = limit.get("context")
            max_tokens = int(ctx) if isinstance(ctx, (int, float)) and ctx > 0 else None
            in_per_1m = cost.get("input")
            out_per_1m = cost.get("output")
            in_cost = float(in_per_1m) / 1000.0 if isinstance(in_per_1m, (int, float)) and in_per_1m >= 0 else None
            out_cost = float(out_per_1m) / 1000.0 if isinstance(out_per_1m, (int, float)) and out_per_1m >= 0 else None
            entry = {
                "name": str(meta.get("name") or "").strip() or None,
                "max_tokens": max_tokens,
                "cost_per_1k_input": in_cost,
                "cost_per_1k_output": out_cost,
                "pricing_known": in_cost is not None,
                "is_free": in_cost == 0.0 and out_cost == 0.0,
                "supports_reasoning_effort": bool(meta.get("reasoning")) if "reasoning" in meta else None,
                "supports_tools": bool(meta.get("tool_call")) if "tool_call" in meta else None,
            }
            index[f"{prov_id}:{mid}".lower()] = entry
            index.setdefault(mid.lower(), entry)
    return index


async def _load_metadata_index(force: bool = False) -> dict[str, dict[str, Any]]:
    """Fetch and cache external metadata feeds (models.dev + OpenRouter public catalog).

    Strictly fail-open: returns empty dict when offline or blocked, never fabricates specs.
    """
    global _metadata_cache
    now = time.monotonic()
    if not force and _metadata_cache is not None and (now - _metadata_cache[0]) < _metadata_cache[1]:
        return _metadata_cache[2]

    async with httpx.AsyncClient(timeout=_FETCH_TIMEOUT_S) as client:
        results = await asyncio.gather(
            client.get("https://models.dev/api.json"),
            client.get("https://openrouter.ai/api/v1/models"),
            return_exceptions=True,
        )

    models_dev_resp, openrouter_resp = results
    loaded_any = False

    if isinstance(models_dev_resp, httpx.Response) and models_dev_resp.status_code == 200:
        try:
            parsed_md = _index_models_dev_payload(models_dev_resp.json())
            if parsed_md:
                _metadata_sources["models_dev"] = parsed_md
                loaded_any = True
        except Exception as exc:
            logger.debug("models.dev metadata parse skipped: %s", exc)

    if isinstance(openrouter_resp, httpx.Response) and openrouter_resp.status_code == 200:
        try:
            parsed_or: dict[str, dict[str, Any]] = {}
            data = openrouter_resp.json().get("data") or []
            for item in data:
                if isinstance(item, dict) and item.get("id"):
                    mid = str(item["id"]).strip()
                    idx = _index_openrouter_entry(item)
                    parsed_or[f"openrouter:{mid}".lower()] = idx
                    parsed_or.setdefault(mid.lower(), idx)
                    if "/" in mid:
                        parsed_or.setdefault(mid.split("/", 1)[1].lower(), idx)
            if parsed_or:
                _metadata_sources["openrouter"] = parsed_or
                loaded_any = True
        except Exception as exc:
            logger.debug("OpenRouter metadata parse skipped: %s", exc)

    merged: dict[str, dict[str, Any]] = {}
    merged.update(_metadata_sources["models_dev"])
    merged.update(_metadata_sources["openrouter"])

    if not loaded_any and _metadata_cache is not None and _metadata_cache[2]:
        merged = _metadata_cache[2]
    ttl = _METADATA_CACHE_TTL_S if loaded_any else _METADATA_CACHE_TTL_ERR_S
    _metadata_cache = (now, ttl, merged)
    return merged


def _enrich_model(
    provider: str,
    raw: dict[str, Any],
    meta_index: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    mid = str(raw["id"]).strip()
    bare = mid.split("/", 1)[1].lower() if "/" in mid else mid.lower()
    enriched = (
        meta_index.get(f"{provider}:{mid}".lower())
        or meta_index.get(mid.lower())
        or meta_index.get(bare)
        or {}
    )

    name = raw.get("name") or enriched.get("name") or mid
    max_tokens = raw.get("max_tokens") if raw.get("max_tokens") is not None else enriched.get("max_tokens")
    raw_pricing_present = bool(raw.get("pricing_present"))
    if raw_pricing_present:
        # Provider explicitly supplied pricing (including dynamic/unknown "-1" sentinels);
        # never overwrite explicit unknown prices with older cached catalog metadata.
        in_cost = raw.get("cost_per_1k_input")
        out_cost = raw.get("cost_per_1k_output")
        pricing_known = bool(raw.get("pricing_known"))
        is_free = bool(raw.get("is_free")) if pricing_known else False
    else:
        in_cost = (
            raw.get("cost_per_1k_input")
            if raw.get("cost_per_1k_input") is not None
            else enriched.get("cost_per_1k_input")
        )
        out_cost = (
            raw.get("cost_per_1k_output")
            if raw.get("cost_per_1k_output") is not None
            else enriched.get("cost_per_1k_output")
        )
        pricing_known = bool(raw.get("pricing_known") or enriched.get("pricing_known"))
        is_free = bool(raw.get("is_free") if raw.get("pricing_known") else enriched.get("is_free", False))
    supports_reasoning = (
        bool(raw["supports_reasoning_effort"])
        if raw.get("supports_reasoning_effort") is not None
        else (
            bool(enriched["supports_reasoning_effort"])
            if enriched.get("supports_reasoning_effort") is not None
            else _infer_reasoning_flag(mid)
        )
    )
    supports_tools = (
        raw.get("supports_tools")
        if raw.get("supports_tools") is not None
        else enriched.get("supports_tools")
    )
    description = (raw.get("description") or enriched.get("description") or "").strip()
    if description and description.lower() == str(name).strip().lower():
        description = ""
    tier = _infer_tier(mid, cost_per_1k_input=in_cost, supports_reasoning=supports_reasoning)

    return {
        "id": mid,
        "name": name,
        "provider": provider,
        "tier": tier,
        "maxTokens": max_tokens,
        "costPer1kInput": in_cost if pricing_known else None,
        "costPer1kOutput": out_cost if pricing_known else None,
        "pricingKnown": pricing_known,
        "isFree": is_free if pricing_known else False,
        "supportsReasoningEffort": supports_reasoning,
        "supportsTools": supports_tools,
        "status": "ready",
        "healthStatus": "ready",
        "isCustom": bool(raw.get("is_custom", provider == "custom")),
        "isPlatformManaged": raw.get("source") == "platform",
        "source": raw.get("source"),
        "description": description,
    }


async def _fetch_provider_models_uncached(
    provider: str,
    api_key: str,
    base_url: str | None,
    settings: Any,
) -> tuple[list[dict[str, Any]], str, str | None]:
    """Query the upstream provider's real ``/models`` endpoint.

    Returns ``(raw_models, status, error_message)`` where status is ``"connected"`` or ``"error"``.
    """
    try:
        async with httpx.AsyncClient(timeout=_FETCH_TIMEOUT_S) as client:
            if provider == "openai":
                resp = await client.get(
                    "https://api.openai.com/v1/models",
                    headers={"Authorization": f"Bearer {api_key}"},
                )
                if resp.status_code != 200:
                    return [], "error", f"OpenAI returned HTTP {resp.status_code}"
                items = resp.json().get("data") or []
                models = [
                    {"id": str(it["id"])}
                    for it in items
                    if isinstance(it, dict) and _is_chat_capable("openai", str(it.get("id") or ""), it)
                ]
                return models, "connected", None

            if provider == "anthropic":
                collected: list[dict[str, Any]] = []
                after_id: str | None = None
                for _ in range(3):
                    params: dict[str, Any] = {"limit": 100}
                    if after_id:
                        params["after_id"] = after_id
                    resp = await client.get(
                        "https://api.anthropic.com/v1/models",
                        headers={
                            "x-api-key": api_key,
                            "anthropic-version": "2023-06-01",
                        },
                        params=params,
                    )
                    if resp.status_code != 200:
                        return [], "error", f"Anthropic returned HTTP {resp.status_code}"
                    body = resp.json()
                    for it in body.get("data") or []:
                        if isinstance(it, dict) and it.get("id"):
                            collected.append(
                                {
                                    "id": str(it["id"]),
                                    "name": str(it.get("display_name") or "").strip() or None,
                                }
                            )
                    if not body.get("has_more") or not body.get("last_id"):
                        break
                    after_id = str(body["last_id"])
                return collected, "connected", None

            if provider == "google":
                collected = []
                page_token: str | None = None
                for _ in range(3):
                    params = {"pageSize": 200}
                    if page_token:
                        params["pageToken"] = page_token
                    resp = await client.get(
                        "https://generativelanguage.googleapis.com/v1beta/models",
                        headers={"x-goog-api-key": api_key},
                        params=params,
                    )
                    if resp.status_code != 200:
                        return [], "error", f"Google Gemini returned HTTP {resp.status_code}"
                    body = resp.json()
                    for it in body.get("models") or []:
                        if not isinstance(it, dict):
                            continue
                        raw_id = str(it.get("baseModelId") or it.get("name") or "").strip()
                        if raw_id.startswith("models/"):
                            raw_id = raw_id[len("models/") :]
                        if not _is_chat_capable("google", raw_id, it):
                            continue
                        ctx = it.get("inputTokenLimit")
                        collected.append(
                            {
                                "id": raw_id,
                                "name": str(it.get("displayName") or "").strip() or None,
                                "description": str(it.get("description") or "").strip() or None,
                                "max_tokens": int(ctx) if isinstance(ctx, int) and ctx > 0 else None,
                            }
                        )
                    page_token = body.get("nextPageToken")
                    if not page_token:
                        break
                return collected, "connected", None

            if provider == "openrouter":
                headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
                resp = await client.get("https://openrouter.ai/api/v1/models", headers=headers)
                if resp.status_code != 200:
                    return [], "error", f"OpenRouter returned HTTP {resp.status_code}"
                items = resp.json().get("data") or []
                models = []
                for it in items:
                    if not isinstance(it, dict):
                        continue
                    mid = str(it.get("id") or "").strip()
                    if not _is_chat_capable("openrouter", mid, it):
                        continue
                    meta = _index_openrouter_entry(it)
                    models.append({"id": mid, **meta})
                return models, "connected", None

            if provider == "groq":
                resp = await client.get(
                    "https://api.groq.com/openai/v1/models",
                    headers={"Authorization": f"Bearer {api_key}"},
                )
                if resp.status_code != 200:
                    return [], "error", f"Groq returned HTTP {resp.status_code}"
                items = resp.json().get("data") or []
                models = []
                for it in items:
                    if not isinstance(it, dict):
                        continue
                    mid = str(it.get("id") or "").strip()
                    if not _is_chat_capable("groq", mid, it):
                        continue
                    ctx = it.get("context_window")
                    models.append(
                        {
                            "id": mid,
                            "max_tokens": int(ctx) if isinstance(ctx, int) and ctx > 0 else None,
                        }
                    )
                return models, "connected", None

            if provider == "mistral":
                resp = await client.get(
                    "https://api.mistral.ai/v1/models",
                    headers={"Authorization": f"Bearer {api_key}"},
                )
                if resp.status_code != 200:
                    return [], "error", f"Mistral returned HTTP {resp.status_code}"
                items = resp.json().get("data") or []
                models = [
                    {"id": str(it["id"])}
                    for it in items
                    if isinstance(it, dict) and _is_chat_capable("mistral", str(it.get("id") or ""), it)
                ]
                return models, "connected", None

            if provider in ("ollama", "custom"):
                clean_base = validate_provider_base_url(base_url, provider=provider)
                if not clean_base:
                    return [], "error", f"{PROVIDER_LABELS.get(provider, provider)} is missing a valid base URL"
                is_local_env = (getattr(settings, "service_environment", "") or "").lower() in _LOCAL_ENVS
                parsed_host = (urlparse(clean_base).hostname or "").lower()
                if not (is_local_env and parsed_host in ("localhost", "127.0.0.1", "::1")):
                    from ..utils.url_guard import assert_public_http_url

                    await assert_public_http_url(clean_base)

                headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
                if provider == "ollama":
                    root = clean_base[:-3] if clean_base.endswith("/v1") else clean_base
                    resp = await client.get(f"{root.rstrip('/')}/api/tags", headers=headers)
                    if resp.status_code == 200:
                        items = resp.json().get("models") or []
                        models = []
                        for it in items:
                            if not isinstance(it, dict):
                                continue
                            mid = str(it.get("name") or it.get("model") or "").strip()
                            if not _is_chat_capable("ollama", mid, it):
                                continue
                            models.append({"id": mid, "is_custom": False})
                        return models, "connected", None
                    # Fallback to OpenAI-compatible /v1/models for proxies/Ollama Cloud.
                    v1_url = f"{clean_base.rstrip('/')}/models" if clean_base.endswith("/v1") else f"{clean_base.rstrip('/')}/v1/models"
                    resp2 = await client.get(v1_url, headers=headers)
                    if resp2.status_code != 200:
                        return [], "error", f"Ollama returned HTTP {resp2.status_code}"
                    items = resp2.json().get("data") or []
                    models = [
                        {"id": str(it["id"])}
                        for it in items
                        if isinstance(it, dict) and _is_chat_capable("ollama", str(it.get("id") or ""), it)
                    ]
                    return models, "connected", None

                # Custom OpenAI-compatible endpoint.
                models_url = (
                    clean_base
                    if clean_base.endswith("/models")
                    else f"{clean_base.rstrip('/')}/models"
                )
                resp = await client.get(models_url, headers=headers)
                if resp.status_code != 200:
                    return [], "error", f"Endpoint returned HTTP {resp.status_code}"
                body = resp.json()
                items = body.get("data") if isinstance(body, dict) else []
                models = []
                for it in items or []:
                    if not isinstance(it, dict):
                        continue
                    mid = str(it.get("id") or "").strip()
                    if not _is_chat_capable("custom", mid, it):
                        continue
                    ctx = it.get("context_window") or it.get("context_length")
                    models.append(
                        {
                            "id": mid,
                            "max_tokens": int(ctx) if isinstance(ctx, (int, float)) and ctx > 0 else None,
                            "is_custom": True,
                        }
                    )
                return models, "connected", None
    except httpx.TimeoutException:
        return [], "error", f"{PROVIDER_LABELS.get(provider, provider)} timed out"
    except Exception as exc:
        return [], "error", f"{PROVIDER_LABELS.get(provider, provider)} unreachable: {type(exc).__name__}"

    return [], "error", f"Unsupported provider '{provider}'"


async def _fetch_provider_models(
    provider: str,
    api_key: str,
    base_url: str | None,
    settings: Any,
    *,
    refresh: bool = False,
) -> tuple[list[dict[str, Any]], str, str | None, str]:
    fingerprint = await asyncio.to_thread(_key_fingerprint, api_key)
    cache_key = (provider, (base_url or "").rstrip("/"), fingerprint)
    now = time.monotonic()
    if not refresh and cache_key in _provider_cache:
        ts, models, status, err, checked_at = _provider_cache[cache_key]
        ttl = _PROVIDER_CACHE_TTL_OK_S if status == "connected" else _PROVIDER_CACHE_TTL_ERR_S
        if (now - ts) < ttl:
            return models, status, err, checked_at

    models, status, err = await _fetch_provider_models_uncached(provider, api_key, base_url, settings)
    checked_at = _now_iso()
    _provider_cache[cache_key] = (now, models, status, err, checked_at)
    return models, status, err, checked_at


def _resolve_platform_credentials(settings: Any) -> dict[str, dict[str, Any]]:
    """Return only genuinely configured platform credentials.

    Never treats the default ``https://ollama.com`` placeholder URL without an
    API key as connected.
    """
    creds: dict[str, dict[str, Any]] = {}
    llm_prov = (getattr(settings, "llm_provider", "") or "").strip().lower()
    llm_key = (getattr(settings, "llm_api_key", "") or "").strip()

    mapping = {
        "openai": (getattr(settings, "openai_api_key", "") or "").strip(),
        "anthropic": (getattr(settings, "anthropic_api_key", "") or "").strip(),
        "google": (getattr(settings, "gemini_api_key", "") or "").strip(),
        "openrouter": (getattr(settings, "openrouter_api_key", "") or "").strip(),
        "groq": (getattr(settings, "groq_api_key", "") or "").strip(),
        "mistral": (getattr(settings, "mistral_api_key", "") or "").strip(),
    }
    for prov, key in mapping.items():
        if key:
            creds[prov] = {"api_key": key, "base_url": None, "source": "platform", "custom_models": []}
    if llm_key and llm_prov in mapping and llm_prov not in creds:
        creds[llm_prov] = {"api_key": llm_key, "base_url": None, "source": "platform", "custom_models": []}

    ollama_key = (getattr(settings, "ollama_api_key", "") or "").strip()
    if not ollama_key and llm_prov == "ollama" and llm_key:
        ollama_key = llm_key
    ollama_url = (getattr(settings, "ollama_base_url", "") or "").strip().rstrip("/")
    if ollama_key:
        creds["ollama"] = {
            "api_key": ollama_key,
            "base_url": ollama_url or _DEFAULT_OLLAMA_CLOUD_URL,
            "source": "platform",
            "custom_models": [],
        }
    elif ollama_url and ollama_url != _DEFAULT_OLLAMA_CLOUD_URL:
        creds["ollama"] = {
            "api_key": "",
            "base_url": ollama_url,
            "source": "platform",
            "custom_models": [],
        }
    return creds


async def discover_models_payload(
    *,
    settings: Any,
    db: AsyncSession | None = None,
    user_id: str | None = None,
    workspace_id: str | None = None,
    refresh: bool = False,
) -> dict[str, Any]:
    """Build the authoritative live model payload from connected providers only."""
    ws_str = str(workspace_id) if workspace_id else None
    resolved: dict[str, dict[str, Any]] = _resolve_platform_credentials(settings)

    if db is not None and user_id:
        try:
            rows = await provider_key_service.list_for_user(db, str(user_id), ws_str)
            seen_ws: set[str] = set()
            for row in rows:
                if not row.is_active:
                    continue
                prov = row.provider.lower()
                if prov not in PROVIDER_LABELS:
                    continue
                is_ws = row.workspace_id is not None and str(row.workspace_id) == ws_str
                if prov in seen_ws and not is_ws:
                    continue
                if is_ws:
                    seen_ws.add(prov)
                try:
                    decrypted = provider_key_service.decrypt(row)
                except Exception:
                    continue
                effective_base_url = row.base_url
                if prov == "ollama" and not (effective_base_url or "").strip():
                    effective_base_url = (
                        (getattr(settings, "ollama_base_url", "") or "").strip().rstrip("/")
                        or _DEFAULT_OLLAMA_CLOUD_URL
                    )
                resolved[prov] = {
                    "api_key": decrypted,
                    "base_url": effective_base_url,
                    "source": "workspace" if is_ws else "user",
                    "custom_models": list(row.custom_models or []),
                }
        except Exception as exc:
            logger.debug("discover_models_payload: BYOK lookup skipped: %s", exc)

    active_providers = [p for p, _ in PROVIDER_CATALOG_META if p in resolved]
    if not active_providers:
        return {
            "models": [],
            "providers": [
                {
                    "id": pid,
                    "label": label,
                    "status": "missing_key",
                    "source": None,
                    "modelCount": 0,
                    "error": None,
                    "checkedAt": None,
                }
                for pid, label in PROVIDER_CATALOG_META
            ],
            "total": 0,
            "connectedProviderCount": 0,
            "defaultModel": None,
            "default_model": None,
            "active_default": None,
            "fetchedAt": _now_iso(),
        }

    # Fetch configured providers + external metadata feed concurrently.
    meta_task = _load_metadata_index(force=refresh)
    fetch_tasks = [
        _fetch_provider_models(
            prov,
            resolved[prov]["api_key"],
            resolved[prov]["base_url"],
            settings,
            refresh=refresh,
        )
        for prov in active_providers
    ]
    results = await asyncio.gather(meta_task, *fetch_tasks)
    meta_index = results[0]
    fetch_results = results[1:]

    models: list[dict[str, Any]] = []
    seen_pairs: set[tuple[str, str]] = set()
    provider_status_by_id: dict[str, dict[str, Any]] = {}

    for prov, (raw_models, status, err, checked_at) in zip(active_providers, fetch_results, strict=False):
        cred = resolved[prov]
        count_for_prov = 0

        for raw in raw_models:
            mid = str(raw.get("id") or "").strip()
            if not mid or (prov, mid) in seen_pairs:
                continue
            seen_pairs.add((prov, mid))
            models.append(_enrich_model(prov, {**raw, "source": cred["source"]}, meta_index))
            count_for_prov += 1

        # Include explicitly declared custom_models even if /models is unavailable or omits them.
        for declared_id in cred.get("custom_models") or []:
            mid = str(declared_id).strip()
            if not mid or (prov, mid) in seen_pairs:
                continue
            seen_pairs.add((prov, mid))
            models.append(
                _enrich_model(
                    prov,
                    {"id": mid, "is_custom": True, "source": "declared"},
                    meta_index,
                )
            )
            count_for_prov += 1

        final_status = "connected" if (status == "connected" or count_for_prov > 0) else "error"
        provider_status_by_id[prov] = {
            "id": prov,
            "label": PROVIDER_LABELS[prov],
            "status": final_status,
            "source": cred["source"],
            "modelCount": count_for_prov,
            "error": err,
            "checkedAt": checked_at,
        }

    providers_out = [
        provider_status_by_id.get(
            pid,
            {
                "id": pid,
                "label": label,
                "status": "missing_key",
                "source": None,
                "modelCount": 0,
                "error": None,
                "checkedAt": None,
            },
        )
        for pid, label in PROVIDER_CATALOG_META
    ]

    # Prefer the configured settings.llm_model when present in live results;
    # otherwise pick a non-preview tool-capable chat model rather than an arbitrary first item.
    default_model: str | None = None
    default_provider: str | None = None
    env_default = (getattr(settings, "llm_model", "") or "").strip()
    env_default_entry = next((m for m in models if m["id"] == env_default), None) if env_default else None
    if env_default_entry is not None:
        default_model = env_default_entry["id"]
        default_provider = env_default_entry["provider"]
    elif models:
        preferred = (
            next(
                (
                    m
                    for m in models
                    if m.get("supportsTools") is True
                    and "preview" not in m["id"].lower()
                    and "exp" not in m["id"].lower()
                ),
                None,
            )
            or next(
                (m for m in models if "preview" not in m["id"].lower() and "exp" not in m["id"].lower()),
                None,
            )
            or models[0]
        )
        default_model = preferred["id"]
        default_provider = preferred["provider"]

    for m in models:
        is_def = m["id"] == default_model and m["provider"] == default_provider
        m["isDefault"] = is_def
        m["isActive"] = is_def

    return {
        "models": models,
        "providers": providers_out,
        "total": len(models),
        "connectedProviderCount": sum(1 for p in providers_out if p["status"] == "connected"),
        "defaultModel": default_model,
        "defaultProvider": default_provider,
        "default_model": default_model,
        "default_provider": default_provider,
        "active_default": default_model,
        "fetchedAt": _now_iso(),
    }
