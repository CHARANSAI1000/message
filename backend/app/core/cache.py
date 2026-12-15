"""Shared response cache for slow outside data (weather providers, geocoding, hazard feeds).

Built for traffic spikes: a million people asking for the same city's forecast cost one upstream call.
- **Single flight:** concurrent misses for the same key in this process wait for one loader call.
- **Two tiers:** a bounded in-process LRU (no network hop) in front of Redis (shared by all instances).
- **Stale if error:** if the provider fails, the last good value is served for up to `stale_seconds`
  instead of an error, so an upstream outage doesn't become our outage.

Only JSON-serialisable values are cached. Never cache per-user secrets here.
"""

import asyncio
import json
import logging
import time
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from typing import Any

from app.core import redis as redis_conn

log = logging.getLogger(__name__)

MAX_LOCAL_ENTRIES = 5000


class _Entry:
    __slots__ = ("value", "fresh_until", "stale_until")

    def __init__(self, value: Any, fresh_until: float, stale_until: float) -> None:
        self.value, self.fresh_until, self.stale_until = value, fresh_until, stale_until


class ResponseCache:
    def __init__(self) -> None:
        self._local: OrderedDict[str, _Entry] = OrderedDict()
        self._inflight: dict[str, asyncio.Future] = {}
        self.upstream_calls = 0  # observable in tests / metrics

    # ------------------------------------------------------------ public
    async def get_or_load(self, key: str, loader: Callable[[], Awaitable[Any]], *,
                          ttl: float, stale_seconds: float = 3600) -> Any:
        now = time.time()
        entry = self._local.get(key)
        if entry is not None and entry.fresh_until > now:
            self._local.move_to_end(key)
            return entry.value

        shared = await self._redis_get(key)
        if shared is not None and shared.fresh_until > now:
            self._remember(key, shared)
            return shared.value
        stale = entry if entry is not None and entry.stale_until > now else (
            shared if shared is not None and shared.stale_until > now else None)

        pending = self._inflight.get(key)
        if pending is not None:
            return await asyncio.shield(pending)

        future: asyncio.Future = asyncio.get_running_loop().create_future()
        self._inflight[key] = future
        try:
            self.upstream_calls += 1
            value = await loader()
        except Exception as exc:
            if stale is not None:
                log.warning("Serving stale cache for %s after upstream error", key.split(":", 1)[0])
                future.set_result(stale.value)
                return stale.value
            future.set_exception(exc)
            future.exception()  # mark retrieved; waiters re-raise it
            raise
        else:
            fresh = _Entry(value, now + ttl, now + ttl + stale_seconds)
            self._remember(key, fresh)
            await self._redis_set(key, fresh, ttl + stale_seconds)
            future.set_result(value)
            return value
        finally:
            self._inflight.pop(key, None)

    def clear(self) -> None:
        """Forget every cached value in this process AND the shared (Redis) tier."""
        self._local.clear()
        self.upstream_calls = 0
        client = redis_conn.sync_client()
        if client is not None:
            try:
                keys = list(client.scan_iter("cache:*", count=500))
                if keys:
                    client.delete(*keys)
            except Exception:
                log.warning("Cache: could not clear the shared tier")

    # ------------------------------------------------------------ tiers
    def _remember(self, key: str, entry: _Entry) -> None:
        self._local[key] = entry
        self._local.move_to_end(key)
        while len(self._local) > MAX_LOCAL_ENTRIES:
            self._local.popitem(last=False)

    async def _redis_get(self, key: str) -> _Entry | None:
        client = redis_conn.async_client()
        if client is None:
            return None
        try:
            raw = await client.get(f"cache:{key}")
        except Exception:
            return None
        if raw is None:
            return None
        try:
            data = json.loads(raw)
            return _Entry(data["v"], data["f"], data["s"])
        except (ValueError, KeyError, TypeError):
            return None

    async def _redis_set(self, key: str, entry: _Entry, expire_seconds: float) -> None:
        client = redis_conn.async_client()
        if client is None:
            return
        try:
            payload = json.dumps({"v": entry.value, "f": entry.fresh_until, "s": entry.stale_until},
                                 separators=(",", ":"))
            await client.set(f"cache:{key}", payload, ex=max(1, int(expire_seconds)))
        except Exception:
            log.warning("Cache: Redis write failed")


cache = ResponseCache()
