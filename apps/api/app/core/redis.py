"""Optional Redis connection, shared by every instance when the platform is scaled out.

Without REDIS_URL the platform runs in a single process and these helpers return None; every caller
falls back to its in-memory implementation. Redis failures are never fatal: callers degrade to the
local fallback and log a warning (rate limits stay per-instance, real-time stays per-instance).
"""

import asyncio
import logging
import os
import socket
import uuid
import weakref
from typing import Any

from app.core.config import settings

log = logging.getLogger(__name__)

# Unique per process: identifies this worker in shared real-time bookkeeping.
INSTANCE_ID = f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:8]}"

_sync_client = None
# asyncio clients are bound to the event loop that created them: one per loop (one in production).
_async_clients: "weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, Any]" = weakref.WeakKeyDictionary()


def enabled() -> bool:
    return bool(settings.redis_url)


def sync_client():
    """Blocking client for code running in FastAPI's threadpool (sync endpoints)."""
    global _sync_client
    if not enabled():
        return None
    if _sync_client is None:
        import redis

        _sync_client = redis.Redis.from_url(
            settings.redis_url, socket_timeout=0.5, socket_connect_timeout=1, health_check_interval=30,
            max_connections=max(16, settings.db_pool_max * 4),
        )
    return _sync_client


def async_client():
    """asyncio client for the running event loop (WebSocket hub, weather cache)."""
    if not enabled():
        return None
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return None
    client = _async_clients.get(loop)
    if client is None:
        import redis.asyncio as aredis

        client = aredis.Redis.from_url(
            settings.redis_url, socket_timeout=2, socket_connect_timeout=2, health_check_interval=30,
        )
        _async_clients[loop] = client
    return client


async def close() -> None:
    """Close this loop's asyncio client (called on shutdown)."""
    try:
        client = _async_clients.pop(asyncio.get_running_loop(), None)
    except RuntimeError:
        client = None
    if client is not None:
        await client.aclose()
