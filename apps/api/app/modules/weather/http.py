"""One pooled HTTP client for all outside weather providers (keep-alive, bounded concurrency).

`get_json` is the only way the module talks to providers: it takes a slot from the per-process
semaphore, never follows redirects, caps the (decompressed) body size, and turns every failure into
`UpstreamError` that carries no provider text, headers or credentials.
"""

import asyncio
import json
import logging
from typing import Any
from urllib.parse import urlsplit

import httpx

from app.core.config import settings

log = logging.getLogger(__name__)

MAX_RESPONSE_BYTES = 5 * 1024 * 1024

_client: httpx.AsyncClient | None = None
_slots: asyncio.Semaphore | None = None


class UpstreamError(Exception):
    """A provider call failed. `reason` is one of: network, status, too_large, invalid_json."""

    def __init__(self, reason: str, status_code: int | None = None) -> None:
        super().__init__(reason if status_code is None else f"{reason} {status_code}")
        self.reason = reason
        self.status_code = status_code


def client() -> httpx.AsyncClient:
    global _client
    if _client is None:
        _client = httpx.AsyncClient(
            timeout=httpx.Timeout(15, connect=5),
            limits=httpx.Limits(max_connections=64, max_keepalive_connections=32),
            headers={"User-Agent": "ForYouPlatform/1.0 (weather module)"},
            follow_redirects=False,
        )
    return _client


def slots() -> asyncio.Semaphore:
    """Caps simultaneous upstream calls per process so a traffic spike can't overwhelm providers."""
    global _slots
    if _slots is None:
        _slots = asyncio.Semaphore(settings.weather_upstream_concurrency)
    return _slots


async def close() -> None:
    global _client, _slots
    if _client is not None:
        await _client.aclose()
    _client, _slots = None, None


def _host(url: str) -> str:
    return urlsplit(url).netloc or "provider"


async def get_json(url: str, *, params: dict[str, Any] | None = None,
                   headers: dict[str, str] | None = None, allow_empty: bool = False) -> Any:
    """GET a fixed provider URL and parse JSON. Raises UpstreamError on any failure.

    With `allow_empty`, a 204 or an empty 2xx body returns None (some providers answer "no results" that way).

    Only the host and failure reason are logged — never query strings, headers or response text.
    """
    body = bytearray()
    async with slots():
        try:
            async with client().stream("GET", url, params=params, headers=headers,
                                       follow_redirects=False) as response:
                if not 200 <= response.status_code < 300:  # 3xx included: redirects are never followed
                    log.warning("Weather upstream %s answered HTTP %s", _host(url), response.status_code)
                    raise UpstreamError("status", response.status_code)
                declared = response.headers.get("content-length", "")
                if declared.isdigit() and int(declared) > MAX_RESPONSE_BYTES:
                    raise UpstreamError("too_large")
                async for chunk in response.aiter_bytes():  # decompressed: also stops gzip bombs
                    body += chunk
                    if len(body) > MAX_RESPONSE_BYTES:
                        raise UpstreamError("too_large")
        except UpstreamError as exc:
            if exc.reason == "too_large":
                log.warning("Weather upstream %s response exceeded %d bytes", _host(url), MAX_RESPONSE_BYTES)
            raise
        except (httpx.HTTPError, OSError):
            log.warning("Weather upstream %s could not be reached", _host(url))
            raise UpstreamError("network") from None
    if allow_empty and not body.strip():
        return None
    try:
        return json.loads(body)
    except ValueError:
        log.warning("Weather upstream %s returned invalid JSON", _host(url))
        raise UpstreamError("invalid_json") from None
