"""WebSocket hub: many connections per user (tabs, devices), optionally across many instances.

Events carry no message content — {"type": "sync"} tells a client to fetch encrypted envelopes,
and call signalling payloads are end-to-end encrypted by the clients.

Single process (no REDIS_URL): everything is in memory.
Scaled out (REDIS_URL): every instance subscribes to one Redis pub/sub channel. An event for a user
is delivered to local sockets and published so the instance holding that user's other sockets
delivers it too. Online state is a per-instance Redis set refreshed by a heartbeat, so a crashed
instance's users drop out within ~30 s. Pending call offers live in Redis with a short TTL.
"""

import asyncio
import contextlib
import json
import logging
import time
import uuid
from collections import defaultdict
from collections.abc import Awaitable, Callable
from typing import Any

from fastapi import WebSocket

from app.core import redis as redis_conn

log = logging.getLogger(__name__)

CHANNEL = "rt:events"
INSTANCES_KEY = "rt:instances"
HEARTBEAT_SECONDS = 10
INSTANCE_TTL_SECONDS = 30
PENDING_SECONDS = 45


def _users_key(instance: str) -> str:
    return f"rt:users:{instance}"


class Hub:
    def __init__(self) -> None:
        self._conns: dict[uuid.UUID, set[WebSocket]] = defaultdict(set)
        self._sessions: dict[WebSocket, uuid.UUID] = {}
        self._loop: asyncio.AbstractEventLoop | None = None
        # target user -> {websocket: watcher user id} for "online / last seen" in open chats
        self._watchers: dict[uuid.UUID, dict[WebSocket, uuid.UUID]] = defaultdict(dict)
        # Local fallback for call offers waiting for an offline callee: user -> [(t, sender, event)]
        self._pending: dict[uuid.UUID, list[tuple[float, uuid.UUID, dict]]] = defaultdict(list)
        self._tasks: list[asyncio.Task] = []
        # Set by the realtime router: called when presence of a user changed on another instance.
        self.on_remote_presence: Callable[[uuid.UUID], Awaitable[None]] | None = None

    # ------------------------------------------------------------ lifecycle
    def bind_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    async def start(self) -> None:
        self.bind_loop(asyncio.get_running_loop())
        if redis_conn.enabled():
            self._tasks = [asyncio.create_task(self._subscribe_forever()),
                           asyncio.create_task(self._heartbeat_forever())]

    async def stop(self) -> None:
        for task in self._tasks:
            task.cancel()
        if self._tasks:
            # Never let shutdown hang on Redis: wait briefly for the background tasks, then move on.
            await asyncio.wait(self._tasks, timeout=5)
        self._tasks = []
        client = redis_conn.async_client()
        if client is not None:
            with contextlib.suppress(Exception):
                await client.zrem(INSTANCES_KEY, redis_conn.INSTANCE_ID)
                await client.delete(_users_key(redis_conn.INSTANCE_ID))

    # ------------------------------------------------------------ connections
    def add(self, user_id: uuid.UUID, ws: WebSocket, session_id: uuid.UUID | None = None) -> bool:
        """Register a connection; True if the user just came online (on this instance)."""
        first = not self._conns.get(user_id)
        self._conns[user_id].add(ws)
        if session_id is not None:
            self._sessions[ws] = session_id
        if first:
            self._redis_fire(lambda c: c.sadd(_users_key(redis_conn.INSTANCE_ID), str(user_id)))
        return first

    def remove(self, user_id: uuid.UUID, ws: WebSocket) -> bool:
        """Drop a connection (and its presence watches); True if the user just went offline here."""
        self._sessions.pop(ws, None)
        for watched in list(self._watchers):
            self._watchers[watched].pop(ws, None)
            if not self._watchers[watched]:
                del self._watchers[watched]
        conns = self._conns.get(user_id)
        if conns and ws in conns:
            conns.discard(ws)
            if not conns:
                del self._conns[user_id]
                self._redis_fire(lambda c: c.srem(_users_key(redis_conn.INSTANCE_ID), str(user_id)))
                return True
        return False

    def watch(self, watcher: uuid.UUID, ws: WebSocket, target: uuid.UUID) -> None:
        self._watchers[target][ws] = watcher

    def unwatch(self, ws: WebSocket, target: uuid.UUID) -> None:
        self._watchers.get(target, {}).pop(ws, None)

    def watchers_of(self, target: uuid.UUID) -> list[tuple[WebSocket, uuid.UUID]]:
        return list(self._watchers.get(target, {}).items())

    def is_online(self, user_id: uuid.UUID) -> bool:
        """Connected to this instance (no I/O)."""
        return bool(self._conns.get(user_id))

    def is_online_anywhere(self, user_id: uuid.UUID) -> bool:
        """Connected to any instance. Blocking (Redis) — call from a thread, not the event loop.

        This instance's own connections come from memory (always current). Redis is asked only about
        OTHER instances: our own Redis entry is updated asynchronously and can lag a disconnect by a few
        milliseconds, which used to make a user who just left look online (and the "offline" update was lost).
        """
        return self.is_online(user_id) or self._remote_online(user_id)

    # ------------------------------------------------------------ delivery
    async def send(self, user_id: uuid.UUID, event: dict[str, Any], *, exclude: WebSocket | None = None) -> int:
        """Deliver to every socket of the user. Returns sockets reached (other instances count as 1)."""
        delivered = await self._send_local(user_id, event, exclude=exclude)
        if redis_conn.enabled():
            await self._publish({"k": "deliver", "u": [str(user_id)], "e": event})
            if delivered == 0 and await asyncio.to_thread(self._remote_online, user_id):
                delivered = 1
        return delivered

    async def _send_local(self, user_id: uuid.UUID, event: dict[str, Any], *, exclude: WebSocket | None = None) -> int:
        delivered = 0
        for ws in list(self._conns.get(user_id, ())):
            if ws is exclude:
                continue
            try:
                await ws.send_json(event)
                delivered += 1
            except Exception:  # connection is closing; its handler will clean up
                self.remove(user_id, ws)
        return delivered

    def notify(self, user_ids: list[uuid.UUID], event: dict[str, Any]) -> None:
        """Fire-and-forget from synchronous (threadpool) code."""
        if self._loop is None or self._loop.is_closed():
            return
        targets = set(user_ids)
        for uid in targets:
            if uid in self._conns:
                asyncio.run_coroutine_threadsafe(self._send_local(uid, event), self._loop)
        if redis_conn.enabled() and targets:
            asyncio.run_coroutine_threadsafe(
                self._publish({"k": "deliver", "u": [str(u) for u in targets], "e": event}), self._loop)

    def disconnect_session(self, session_id: uuid.UUID) -> None:
        """Close every socket of a revoked session (sign-out elsewhere, lost-device wipe), fleet-wide."""
        if self._loop is None or self._loop.is_closed():
            return
        asyncio.run_coroutine_threadsafe(self._close_session_local(session_id), self._loop)
        if redis_conn.enabled():
            asyncio.run_coroutine_threadsafe(self._publish({"k": "close", "s": str(session_id)}), self._loop)

    async def _close_session_local(self, session_id: uuid.UUID) -> None:
        for ws, sid in list(self._sessions.items()):
            if sid == session_id:
                with contextlib.suppress(Exception):
                    await ws.close(code=4401)

    async def presence_changed(self, user_id: uuid.UUID) -> None:
        """Tell other instances so they can update their local watchers of this user."""
        if redis_conn.enabled():
            await self._publish({"k": "presence", "u": [str(user_id)]})

    # ------------------------------------------------------------ pending call offers
    async def add_pending(self, user_id: uuid.UUID, sender: uuid.UUID, event: dict) -> None:
        client = redis_conn.async_client()
        if client is not None:
            try:
                key = f"rt:pending:{user_id}"
                entry = json.dumps({"t": time.time(), "f": str(sender), "e": event})
                await client.rpush(key, entry)
                await client.expire(key, PENDING_SECONDS)
                return
            except Exception:
                log.warning("Pending call offer: Redis unavailable, keeping it locally")
        self._pending[user_id].append((time.monotonic(), sender, event))

    async def take_pending(self, user_id: uuid.UUID) -> list[dict]:
        events: list[dict] = []
        now_mono = time.monotonic()
        events += [e for t, _, e in self._pending.pop(user_id, []) if now_mono - t < PENDING_SECONDS]
        client = redis_conn.async_client()
        if client is not None:
            try:
                key = f"rt:pending:{user_id}"
                async with client.pipeline(transaction=True) as pipe:
                    raw, _ = await pipe.lrange(key, 0, -1).delete(key).execute()
                now = time.time()
                for item in raw:
                    data = json.loads(item)
                    if now - data["t"] < PENDING_SECONDS:
                        events.append(data["e"])
            except Exception:
                pass
        return events

    async def drop_pending(self, user_id: uuid.UUID, sender: uuid.UUID) -> None:
        local = [p for p in self._pending.get(user_id, []) if p[1] != sender]
        if local:
            self._pending[user_id] = local
        else:
            self._pending.pop(user_id, None)
        client = redis_conn.async_client()
        if client is not None:
            try:
                key = f"rt:pending:{user_id}"
                for item in await client.lrange(key, 0, -1):
                    if json.loads(item).get("f") == str(sender):
                        await client.lrem(key, 0, item)
            except Exception:
                pass

    # ------------------------------------------------------------ redis plumbing
    def _remote_online(self, user_id: uuid.UUID) -> bool:
        client = redis_conn.sync_client()
        if client is None:
            return False
        try:
            live = [i.decode() for i in client.zrangebyscore(INSTANCES_KEY, time.time() - INSTANCE_TTL_SECONDS, "+inf")]
            others = [i for i in live if i != redis_conn.INSTANCE_ID]
            if not others:
                return False
            pipe = client.pipeline(transaction=False)
            for inst in others:
                pipe.sismember(_users_key(inst), str(user_id))
            return any(pipe.execute())
        except Exception:
            return False

    def _redis_fire(self, op: Callable[[Any], Awaitable[Any]]) -> None:
        if not redis_conn.enabled() or self._loop is None or self._loop.is_closed():
            return

        async def run() -> None:
            client = redis_conn.async_client()  # resolved inside the hub's loop
            with contextlib.suppress(Exception):
                await op(client)

        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if running is self._loop:
            self._loop.create_task(run())
        else:
            asyncio.run_coroutine_threadsafe(run(), self._loop)

    async def _publish(self, message: dict) -> None:
        client = redis_conn.async_client()
        if client is None:
            return
        try:
            message["o"] = redis_conn.INSTANCE_ID
            await client.publish(CHANNEL, json.dumps(message, separators=(",", ":")))
        except Exception:
            log.warning("Real-time: Redis publish failed")

    async def _heartbeat_forever(self) -> None:
        key = _users_key(redis_conn.INSTANCE_ID)
        while True:
            client = redis_conn.async_client()
            try:
                async with client.pipeline(transaction=False) as pipe:
                    pipe.zadd(INSTANCES_KEY, {redis_conn.INSTANCE_ID: time.time()})
                    pipe.zremrangebyscore(INSTANCES_KEY, "-inf", time.time() - INSTANCE_TTL_SECONDS * 4)
                    pipe.delete(key)
                    if self._conns:
                        pipe.sadd(key, *[str(u) for u in self._conns])
                        pipe.expire(key, INSTANCE_TTL_SECONDS)
                    await pipe.execute()
            except asyncio.CancelledError:
                raise
            except Exception:
                log.warning("Real-time: Redis heartbeat failed")
            await asyncio.sleep(HEARTBEAT_SECONDS)

    async def _subscribe_forever(self) -> None:
        # A dedicated connection WITHOUT a read timeout: a quiet channel is normal, not an error.
        # (The shared client's 2 s socket timeout would drop the subscription whenever nothing happens.)
        import redis.asyncio as aredis

        from app.core.config import settings

        while True:
            client = aredis.Redis.from_url(settings.redis_url, socket_timeout=None, socket_connect_timeout=5,
                                           socket_keepalive=True, health_check_interval=30)
            pubsub = client.pubsub(ignore_subscribe_messages=True)
            try:
                await pubsub.subscribe(CHANNEL)
                async for item in pubsub.listen():
                    if item.get("type") == "message":
                        await self._on_remote(item["data"])
            except asyncio.CancelledError:
                raise
            except Exception:
                log.warning("Real-time: Redis subscription lost; retrying")
                await asyncio.sleep(1)
            finally:
                # Bounded cleanup: with no read timeout, a polite UNSUBSCRIBE could wait forever and
                # block shutdown/deploys. Give it a moment, then drop the connection.
                for closing in (pubsub.aclose(), client.aclose()):
                    with contextlib.suppress(Exception, asyncio.TimeoutError):
                        await asyncio.wait_for(closing, timeout=2)

    async def _on_remote(self, raw: bytes) -> None:
        try:
            msg = json.loads(raw)
        except ValueError:
            return
        if msg.get("o") == redis_conn.INSTANCE_ID:
            return
        kind = msg.get("k")
        try:
            if kind == "deliver":
                for uid in msg.get("u", []):
                    user_id = uuid.UUID(uid)
                    if user_id in self._conns:
                        await self._send_local(user_id, msg["e"])
            elif kind == "close":
                await self._close_session_local(uuid.UUID(msg["s"]))
            elif kind == "presence" and self.on_remote_presence is not None:
                for uid in msg.get("u", []):
                    await self.on_remote_presence(uuid.UUID(uid))
        except Exception:
            log.exception("Real-time: bad remote event")


hub = Hub()
