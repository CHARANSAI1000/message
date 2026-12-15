"""Sliding-window rate limiter.

- One process (free tier): in-memory.
- Scaled out (REDIS_URL set): one atomic Redis script per hit, so every instance and worker shares the
  same counters. If Redis is briefly unreachable the in-memory limiter takes over (still protective,
  per instance) instead of failing open or taking the site down.
"""

import logging
import threading
import time
import uuid
from collections import defaultdict, deque

from app.core import redis as redis_conn
from app.core.exceptions import TooManyRequests

log = logging.getLogger(__name__)

# KEYS[1] = bucket, ARGV = now_ms, window_ms, limit, member. Returns 0 if allowed, else retry-after ms.
_SLIDING_WINDOW_LUA = """
local key, now, window, limit = KEYS[1], tonumber(ARGV[1]), tonumber(ARGV[2]), tonumber(ARGV[3])
redis.call('ZREMRANGEBYSCORE', key, '-inf', now - window)
if redis.call('ZCARD', key) >= limit then
  local oldest = redis.call('ZRANGE', key, 0, 0, 'WITHSCORES')
  return math.max(1, tonumber(oldest[2]) + window - now)
end
redis.call('ZADD', key, now, ARGV[4])
redis.call('PEXPIRE', key, window)
return 0
"""


class RateLimiter:
    def __init__(self) -> None:
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()
        self._last_sweep = time.monotonic()
        self._script = None
        self._redis_down_until = 0.0

    def hit(self, key: str, limit: int, window_seconds: float) -> None:
        if self._hit_redis(key, limit, window_seconds):
            return
        self._hit_local(key, limit, window_seconds)

    # ------------------------------------------------------------ shared (Redis)
    def _hit_redis(self, key: str, limit: int, window_seconds: float) -> bool:
        """True if Redis made the decision (allowed); raises if over the limit; False to fall back."""
        client = redis_conn.sync_client()
        if client is None or time.monotonic() < self._redis_down_until:
            return False
        try:
            if self._script is None:
                self._script = client.register_script(_SLIDING_WINDOW_LUA)
            retry_ms = int(self._script(
                keys=[f"rl:{key}"],
                args=[int(time.time() * 1000), int(window_seconds * 1000), limit, uuid.uuid4().hex],
            ))
        except Exception:
            # Back off for a few seconds so a Redis outage doesn't add latency to every request.
            self._redis_down_until = time.monotonic() + 5
            log.warning("Rate limiter: Redis unavailable, using in-memory limits")
            return False
        if retry_ms > 0:
            raise TooManyRequests("Too many requests. Try again later.",
                                  headers={"Retry-After": str(retry_ms // 1000 + 1)})
        return True

    # ------------------------------------------------------------ local (one process)
    def hit_local(self, key: str, limit: int, window_seconds: float) -> None:
        """Per-process only (no network): for very hot paths such as the global flood guard."""
        self._hit_local(key, limit, window_seconds)

    def _hit_local(self, key: str, limit: int, window_seconds: float) -> None:
        now = time.monotonic()
        with self._lock:
            if now - self._last_sweep > 300:
                self._sweep(now)
            bucket = self._hits[key]
            while bucket and now - bucket[0] > window_seconds:
                bucket.popleft()
            if len(bucket) >= limit:
                retry = int(window_seconds - (now - bucket[0])) + 1
                raise TooManyRequests("Too many requests. Try again later.", headers={"Retry-After": str(retry)})
            bucket.append(now)

    def _sweep(self, now: float) -> None:
        self._last_sweep = now
        for key in [k for k, b in self._hits.items() if not b or now - b[-1] > 3600]:
            del self._hits[key]

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()
        client = redis_conn.sync_client()
        if client is not None:
            try:
                for key in client.scan_iter("rl:*", count=500):
                    client.delete(key)
            except Exception:
                pass


limiter = RateLimiter()
