import json
import time
from typing import Any


class CacheService:
    def __init__(self):
        self._store: dict[str, tuple[Any, float]] = {}
        self._redis = None

    async def _ensure_redis(self):
        if self._redis is None:
            try:
                import redis.asyncio as aioredis

                from ..config import settings

                self._redis = aioredis.from_url(
                    settings.redis__url,
                    socket_connect_timeout=2,
                    decode_responses=True,
                )
                await self._redis.ping()
            except Exception:
                self._redis = False

    async def get(self, key: str) -> Any:
        await self._ensure_redis()
        if self._redis:
            val = await self._redis.get(key)
            return json.loads(val) if val else None
        if key in self._store:
            value, expires = self._store[key]
            if expires == 0 or time.time() < expires:
                return value
            del self._store[key]
        return None

    async def set(self, key: str, value: Any, ttl: int = 300) -> None:
        await self._ensure_redis()
        if self._redis:
            if ttl:
                await self._redis.setex(key, ttl, json.dumps(value))
            else:
                # Redis rejects SETEX with a zero (or negative) TTL --
                # "invalid expire time in setex" -- so a ttl of 0 has to be
                # written as a plain SET. A zero TTL means "no expiry" here;
                # the in-memory branch below has always meant exactly that,
                # and the two paths must agree.
                await self._redis.set(key, json.dumps(value))
        else:
            self._store[key] = (value, time.time() + ttl if ttl else 0)

    async def delete(self, key: str) -> None:
        await self._ensure_redis()
        if self._redis:
            await self._redis.delete(key)
        else:
            self._store.pop(key, None)

    async def invalidate(self, pattern: str) -> None:
        await self._ensure_redis()
        if self._redis:
            keys = await self._redis.keys(pattern)
            if keys:
                await self._redis.delete(*keys)
        else:
            import fnmatch

            self._store = {
                k: v
                for k, v in self._store.items()
                if not fnmatch.fnmatch(k, pattern)
            }

    @staticmethod
    def make_key(
        tenant_id: str | None,
        workspace_id: str | None,
        resource: str,
        *params: str,
    ) -> str:
        """Build a zero-trust namespaced cache key.

        Prevents cross-workspace and cross-tenant cache poisoning (P0-06).
        All document/search/agent cache lookups MUST use this method.

        Format: cache:{tenant_id}:{workspace_id}:{resource}:{params_hash}

        Args:
            tenant_id:    Tenant identifier (None → "global")
            workspace_id: Workspace identifier (None → "global")
            resource:     Resource category (e.g. "documents", "search", "chunks")
            *params:      Arbitrary discriminators (page, query, filters, etc.)

        Returns:
            Deterministic, collision-resistant cache key string.
        """
        import hashlib

        parts = "|".join(str(p) for p in params)
        params_hash = hashlib.sha256(parts.encode()).hexdigest()[:16]
        tid = (tenant_id or "global").replace(":", "_")
        wid = (workspace_id or "global").replace(":", "_")
        return f"cache:{tid}:{wid}:{resource}:{params_hash}"


cache_service = CacheService()
