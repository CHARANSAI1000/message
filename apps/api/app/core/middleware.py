"""Pure-ASGI middleware: security headers, request-size cap, CSRF/origin checks, load shedding,
a per-IP flood guard, and compression for public (non-secret) data."""

from fastapi import HTTPException
from starlette.middleware.gzip import GZipMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.config import settings
from app.core.exceptions import TooManyRequests
from app.core.rate_limit import limiter
from app.core.security import client_ip


def _ws_origins() -> str:
    """WebSocket origins for connect-src ('self' does not cover ws:/wss: in every browser)."""
    out = []
    for origin in sorted(settings.allowed_origins):
        scheme, _, host = origin.partition("://")
        out.append(("wss://" if scheme == "https" else "ws://") + host)
    return " ".join(out)


CSP = "; ".join([
    "default-src 'self'",
    "script-src 'self'",
    "style-src 'self'",
    # decrypted photos are shown from blob: URLs; map tiles (images only, no scripts) for weather/devices
    "img-src 'self' data: blob: https://tile.openstreetmap.org",
    "media-src 'self' blob:",           # voice notes, call streams
    f"connect-src 'self' {_ws_origins()}",
    "worker-src 'self'",                # push service worker
    "font-src 'self'",
    "object-src 'none'",
    "base-uri 'none'",
    "frame-src 'none'",
    "form-action 'self'",
    "frame-ancestors 'none'",
    "manifest-src 'self'",
])
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


def body_limit(path: str, method: str) -> int:
    """Uploads get larger limits than ordinary JSON requests."""
    if method == "POST" and path == "/api/v1/attachments":
        return settings.max_attachment_bytes + 1024
    if method == "PUT" and path == "/api/v1/me/avatar":
        return settings.max_avatar_bytes + 1024
    return settings.max_request_bytes


def security_headers(path: str) -> list[tuple[bytes, bytes]]:
    h = [
        (b"x-content-type-options", b"nosniff"),
        (b"referrer-policy", b"no-referrer"),
        (b"x-frame-options", b"DENY"),
        (b"cross-origin-opener-policy", b"same-origin"),
        (b"cross-origin-resource-policy", b"same-origin"),
        # Calls/voice notes need camera/mic/screen; Find My Device and local weather need location.
        # All for our own origin only; nothing embedded can ask.
        (b"permissions-policy", b"camera=(self), microphone=(self), display-capture=(self), geolocation=(self), payment=(), usb=()"),
    ]
    # FastAPI's /docs page needs a CDN; it is only enabled outside production.
    if not path.startswith(("/docs", "/openapi.json")):
        h.append((b"content-security-policy", CSP.encode()))
    if settings.is_production:
        h.append((b"strict-transport-security", b"max-age=63072000; includeSubDomains"))
    if path.startswith("/api/"):
        h.append((b"cache-control", b"no-store"))
    return h


class SecurityMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        path: str = scope["path"]
        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope["headers"]}

        if path.startswith("/api/") and settings.global_rate_limit_per_minute > 0:
            # Coarse per-IP flood guard, kept in memory (no network hop on every request).
            # Precise per-feature limits are shared across instances via Redis.
            try:
                limiter.hit_local(f"ip:{client_ip(Request(scope))}", settings.global_rate_limit_per_minute, 60)
            except TooManyRequests as exc:
                await self._reject(JSONResponse({"detail": exc.detail, "code": "rate_limited"}, 429, headers=exc.headers),
                                   scope, receive, send)
                return

        if path.startswith("/api/") and scope["method"] not in SAFE_METHODS:
            origin = headers.get("origin")
            # SameSite=Strict cookies already block most CSRF. In addition, require a custom
            # header (forces a CORS preflight, which this server never approves) and a known Origin.
            if headers.get("x-requested-with") != "fetch" or (origin and origin.rstrip("/") not in settings.allowed_origins):
                await self._reject(JSONResponse({"detail": "Cross-site request rejected"}, 403), scope, receive, send)
                return

        limit = body_limit(path, scope["method"])
        declared = headers.get("content-length")
        if declared is not None and (not declared.isdigit() or int(declared) > limit):
            await self._reject(JSONResponse({"detail": "Request too large"}, 413), scope, receive, send)
            return

        received = 0

        async def limited_receive() -> Message:
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > limit:
                    raise HTTPException(413, "Request too large")
            return message

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                existing = {k.lower() for k, _ in message.get("headers", [])}
                message["headers"] = list(message.get("headers", [])) + [
                    (k, v) for k, v in security_headers(path) if k not in existing
                ]
            await send(message)

        await self.app(scope, limited_receive, send_with_headers)

    @staticmethod
    async def _reject(response: Response, scope: Scope, receive: Receive, send: Send) -> None:
        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                message["headers"] = list(message.get("headers", [])) + security_headers(scope["path"])
            await send(message)

        await response(scope, receive, send_with_headers)


class LoadShedMiddleware:
    """Cap requests in flight per process. Over the cap: 503 + Retry-After immediately.

    Queueing past capacity only makes every request slow and then time out; shedding keeps latency
    flat for the requests we do accept, and clients/load balancers retry elsewhere or a moment later.
    """

    EXEMPT = ("/healthz", "/readyz")

    def __init__(self, app: ASGIApp) -> None:
        self.app = app
        self.inflight = 0

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["path"] in self.EXEMPT or not scope["path"].startswith("/api/"):
            await self.app(scope, receive, send)
            return
        if self.inflight >= settings.max_inflight_requests:
            response = JSONResponse({"detail": "The service is busy. Please try again in a moment.", "code": "busy"},
                                    503, headers={"Retry-After": "1"})
            await response(scope, receive, send)
            return
        self.inflight += 1
        try:
            await self.app(scope, receive, send)
        finally:
            self.inflight -= 1


class PublicDataCompression:
    """Gzip only public data (weather/solar API, the static web app).

    Responses that may carry user secrets are left uncompressed, which rules out compression
    side channels (BREACH-style) on authenticated data.
    """

    PREFIXES = ("/api/v1/weather/",)

    def __init__(self, app: ASGIApp) -> None:
        self.app = app
        self.gzip = GZipMiddleware(app, minimum_size=1024, compresslevel=5)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        path = scope.get("path", "") if scope["type"] == "http" else ""
        if path and (path.startswith(self.PREFIXES) or not path.startswith("/api/")):
            await self.gzip(scope, receive, send)
        else:
            await self.app(scope, receive, send)
