"""Talking to OUTSIDE MCP servers safely: URL rules, SSRF protection and a minimal Streamable HTTP client.

Threat model: the admin types a URL, and whatever answers is untrusted. The server must never be tricked into
calling something on our own network (cloud metadata at 169.254.169.254, the database, Redis, localhost…).

- Only `https://<hostname>[:443|:8443]/…` — no IP literals, no user:password@, no other ports.
- Every address the hostname resolves to must be public (`address_allowed`). The check runs when the URL is
  saved AND again right before each connection; the connection then goes to that exact, checked IP
  ("pinned": the URL host is the IP; the Host header and TLS SNI/certificate check use the hostname), so a DNS
  answer that changes between check and connect (DNS rebinding) can't redirect us.
- No redirects, no proxies from the environment, 10 s per request, 2 MB per response.
- Errors are fixed sentences written here (`OutsideError.message`); upstream bodies, headers and exception
  text are never stored or returned.
- Text that comes back (tool names, descriptions) is cleaned with `clean_text` and length-limited.
"""

import asyncio
import ipaddress
import json
import logging
import re
import socket
import unicodedata
from collections.abc import AsyncIterator
from contextlib import aclosing
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import httpx

log = logging.getLogger(__name__)

ALLOWED_PORTS = frozenset({443, 8443})
TIMEOUT_SECONDS = 10.0
DNS_TIMEOUT_SECONDS = 5.0
MAX_RESPONSE_BYTES = 2 * 1024 * 1024
MAX_URL_LENGTH = 500
MAX_TOOLS = 200
MAX_TOOL_PAGES = 5
MAX_TOOL_NAME = 128
MAX_TOOL_DESCRIPTION = 1000
PROTOCOL_VERSION = "2025-06-18"
CLIENT_INFO = {"name": "foryou-platform", "version": "1.0.0"}
USER_AGENT = "ForYouPlatform/1.0 (MCP client)"

# Never reachable, whatever `ipaddress` thinks is global (e.g. multicast counts as global in Python 3.11).
BLOCKED_NETWORKS = tuple(ipaddress.ip_network(n) for n in (
    "0.0.0.0/8", "10.0.0.0/8", "100.64.0.0/10", "127.0.0.0/8", "169.254.0.0/16", "172.16.0.0/12",
    "192.0.0.0/24", "192.0.2.0/24", "192.88.99.0/24", "192.168.0.0/16", "198.18.0.0/15", "198.51.100.0/24",
    "203.0.113.0/24", "224.0.0.0/4", "240.0.0.0/4", "255.255.255.255/32",
    "::/128", "::1/128", "::ffff:0:0/96", "64:ff9b::/96", "64:ff9b:1::/48", "100::/64", "2001::/32",
    "2001:db8::/32", "2002::/16", "fc00::/7", "fe80::/10", "fec0::/10", "ff00::/8",
))
BLOCKED_SUFFIXES = (".localhost", ".local", ".internal", ".home.arpa", ".lan", ".intranet")
HOSTNAME_RE = re.compile(r"^(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z](?:[a-z0-9-]{0,61}[a-z0-9])?$")
SESSION_ID_RE = re.compile(r"^[\x21-\x7e]{1,256}$")
VERSION_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

# Tests replace this with httpx.MockTransport; None = a real network transport.
_transport: httpx.AsyncBaseTransport | None = None


class OutsideError(Exception):
    """A failure with a fixed, safe sentence for the admin (never upstream text)."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class UnsafeURL(OutsideError):
    pass


@dataclass(frozen=True)
class Target:
    url: str  # normalized https URL as stored
    host: str  # ASCII (IDNA) hostname, lower case
    port: int
    path_query: str  # "/path?query"

    @property
    def host_header(self) -> str:
        return self.host if self.port == 443 else f"{self.host}:{self.port}"


@dataclass
class Discovered:
    server_name: str
    protocol_version: str
    tools: list[dict] = field(default_factory=list)  # [{"name", "description"}], cleaned


# ---------------------------------------------------------------- untrusted text
def clean_text(value: Any, limit: int) -> str:
    """Plain, single-line text: control/format/private-use characters removed, whitespace collapsed, cut."""
    if not isinstance(value, str):
        return ""
    value = value[: limit * 4]
    out = "".join(" " if unicodedata.category(ch)[0] in ("C", "Z") else ch for ch in value)
    return " ".join(out.split())[:limit]


# ---------------------------------------------------------------- URL + address rules
def parse_url(raw: str) -> Target:
    """Syntax rules only (no DNS). Raises UnsafeURL with a sentence for the admin."""
    raw = (raw or "").strip()
    if not raw or len(raw) > MAX_URL_LENGTH:
        raise UnsafeURL(f"Enter the server address (up to {MAX_URL_LENGTH} characters).")
    if any(ord(ch) < 0x21 or ord(ch) == 0x7F for ch in raw) or "\\" in raw:
        raise UnsafeURL("The address contains spaces or characters that aren't allowed.")
    try:
        parts = urlsplit(raw)
        port = parts.port
    except ValueError:
        raise UnsafeURL("This isn't a valid web address.") from None
    if parts.scheme.lower() != "https":
        raise UnsafeURL("Only https:// addresses are allowed.")
    if "@" in parts.netloc or parts.username is not None or parts.password is not None:
        raise UnsafeURL("Addresses with a user name or password aren't allowed. Put the secret in the credential field.")
    host = parts.hostname or ""
    if not host:
        raise UnsafeURL("The address needs a server name.")
    if parts.netloc.startswith("[") or _is_ip_literal(host):
        raise UnsafeURL("Use the server's name (like mcp.example.com), not an IP address.")
    try:
        host = host.encode("idna").decode("ascii").lower().rstrip(".")
    except UnicodeError:
        raise UnsafeURL("The server name isn't valid.") from None
    if not HOSTNAME_RE.match(host):
        raise UnsafeURL("The server name isn't valid. Use a full public name like mcp.example.com.")
    if host == "localhost" or host.endswith(BLOCKED_SUFFIXES):
        raise UnsafeURL("Addresses on a local or private network aren't allowed.")
    port = port or 443
    if port not in ALLOWED_PORTS:
        allowed = " or ".join(str(p) for p in sorted(ALLOWED_PORTS))
        raise UnsafeURL(f"Only port {allowed} is allowed.")
    path = parts.path or "/"
    netloc = host if port == 443 else f"{host}:{port}"
    return Target(url=urlunsplit(("https", netloc, path, parts.query, "")), host=host, port=port,
                  path_query=path + (f"?{parts.query}" if parts.query else ""))


def _is_ip_literal(host: str) -> bool:
    # Shorthand/hex/decimal IPv4 forms ("127.1", "0x7f.0.0.1", "2130706433") are refused by HOSTNAME_RE
    # (the last label must start with a letter); this catches the standard forms for a clearer message.
    try:
        ipaddress.ip_address(host.split("%", 1)[0])
        return True
    except ValueError:
        return False


def address_allowed(ip: str) -> bool:
    """True only for a public unicast address."""
    try:
        addr = ipaddress.ip_address(ip.split("%", 1)[0])
    except ValueError:
        return False
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        addr = addr.ipv4_mapped
    if any(addr in net for net in BLOCKED_NETWORKS if net.version == addr.version):
        return False
    return addr.is_global and not (addr.is_multicast or addr.is_private or addr.is_loopback or addr.is_link_local
                                   or addr.is_reserved or addr.is_unspecified)


def _lookup(host: str, port: int) -> list[str]:
    """Every address the system resolver returns for host (tests replace this)."""
    infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM, proto=socket.IPPROTO_TCP)
    return list(dict.fromkeys(info[4][0] for info in infos))


def checked_addresses(target: Target) -> list[str]:
    """Resolve and require that EVERY address is public. Blocking (call from a worker thread)."""
    try:
        addresses = _lookup(target.host, target.port)
    except (OSError, UnicodeError):
        raise UnsafeURL("We couldn't find this server's address. Check the name.") from None
    if not addresses:
        raise UnsafeURL("We couldn't find this server's address. Check the name.")
    if not all(address_allowed(a) for a in addresses):
        raise UnsafeURL("This address points to a private, local or reserved network, which isn't allowed.")
    return addresses


async def _checked_addresses_async(target: Target) -> list[str]:
    try:
        async with asyncio.timeout(DNS_TIMEOUT_SECONDS):
            return await asyncio.to_thread(checked_addresses, target)
    except TimeoutError:
        raise OutsideError("Looking up the server's address took too long.") from None


# ---------------------------------------------------------------- Streamable HTTP client
class _Session:
    """One MCP conversation with a pinned address."""

    def __init__(self, client: httpx.AsyncClient, target: Target, ip: str, auth: dict[str, str]) -> None:
        self.client, self.target, self.auth = client, target, auth
        self.url = httpx.URL(scheme="https", host=ip, port=None if target.port == 443 else target.port,
                             raw_path=target.path_query.encode("ascii"))
        self.session_id: str | None = None
        self.version: str | None = None
        self.next_id = 0

    def _headers(self) -> dict[str, str]:
        headers = {"Host": self.target.host_header, "Accept": "application/json, text/event-stream",
                   "Content-Type": "application/json", "User-Agent": USER_AGENT, **self.auth}
        if self.session_id:
            headers["Mcp-Session-Id"] = self.session_id
        if self.version:
            headers["MCP-Protocol-Version"] = self.version
        return headers

    async def _send(self, method: str, body: bytes | None) -> httpx.Response:
        request = self.client.build_request(method, self.url, content=body, headers=self._headers(),
                                            extensions={"sni_hostname": self.target.host})
        try:
            return await self.client.send(request, stream=True, follow_redirects=False)
        except httpx.TimeoutException:
            raise OutsideError("The server took too long to answer (over 10 seconds).") from None
        except httpx.HTTPError as exc:
            if "certificate" in str(exc).lower():
                raise OutsideError("The server's security certificate couldn't be verified.") from None
            raise OutsideError("Couldn't connect to the server.") from None
        except OSError:
            raise OutsideError("Couldn't connect to the server.") from None

    @staticmethod
    def _check_status(response: httpx.Response) -> None:
        code = response.status_code
        if 300 <= code < 400:
            raise OutsideError(f"The server answered with a redirect (HTTP {code}); redirects aren't followed. "
                               "Use the final address.")
        if code in (401, 403):
            raise OutsideError(f"The server refused access (HTTP {code}). Check the authentication settings.")
        if code == 404:
            raise OutsideError("Nothing was found at this address (HTTP 404). Check the path, often /mcp.")
        if not 200 <= code < 300:
            raise OutsideError(f"The server answered with an error (HTTP {code}).")

    async def request(self, method: str, params: dict | None = None) -> dict:
        self.next_id += 1
        message_id = self.next_id
        body = {"jsonrpc": "2.0", "id": message_id, "method": method}
        if params is not None:
            body["params"] = params
        try:
            async with asyncio.timeout(TIMEOUT_SECONDS):
                response = await self._send("POST", json.dumps(body).encode())
                try:
                    self._check_status(response)
                    if method == "initialize":
                        sid = response.headers.get("mcp-session-id")
                        if sid and SESSION_ID_RE.match(sid):
                            self.session_id = sid
                    kind = response.headers.get("content-type", "").split(";", 1)[0].strip().lower()
                    if kind == "application/json":
                        reply = _find_reply(_parse_json(await _read_capped(response)), message_id)
                    elif kind == "text/event-stream":
                        reply = await _reply_from_events(response, message_id)
                    else:
                        raise OutsideError("The server's answer isn't MCP (unexpected content type).")
                finally:
                    await response.aclose()
        except TimeoutError:
            raise OutsideError("The server took too long to answer (over 10 seconds).") from None
        if reply is None:
            raise OutsideError("The server's answer isn't valid MCP.")
        if "error" in reply:
            code = reply["error"].get("code") if isinstance(reply.get("error"), dict) else None
            suffix = f" (code {code})" if isinstance(code, int) and not isinstance(code, bool) else ""
            raise OutsideError(f"The server returned an MCP error for {method}{suffix}.")
        result = reply.get("result")
        if not isinstance(result, dict):
            raise OutsideError("The server's answer isn't valid MCP.")
        return result

    async def notify(self, method: str) -> None:
        body = json.dumps({"jsonrpc": "2.0", "method": method}).encode()
        try:
            async with asyncio.timeout(TIMEOUT_SECONDS):
                response = await self._send("POST", body)
                try:
                    self._check_status(response)
                finally:
                    await response.aclose()
        except TimeoutError:
            raise OutsideError("The server took too long to answer (over 10 seconds).") from None

    async def close(self) -> None:
        """Best effort: end the server-side session (Streamable HTTP: DELETE with the session id)."""
        if not self.session_id:
            return
        try:
            async with asyncio.timeout(3):
                response = await self._send("DELETE", None)
                await response.aclose()
        except (OutsideError, TimeoutError):
            pass


async def _read_capped(response: httpx.Response) -> bytes:
    declared = response.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > MAX_RESPONSE_BYTES:
        raise OutsideError("The server's answer was too large (over 2 MB).")
    body = bytearray()
    try:
        async for chunk in response.aiter_bytes():  # decompressed: also stops gzip bombs
            body += chunk
            if len(body) > MAX_RESPONSE_BYTES:
                raise OutsideError("The server's answer was too large (over 2 MB).")
    except httpx.TimeoutException:
        raise OutsideError("The server took too long to answer (over 10 seconds).") from None
    except httpx.HTTPError:
        raise OutsideError("The connection broke while reading the server's answer.") from None
    return bytes(body)


def _parse_json(data: bytes) -> Any:
    try:
        return json.loads(data)
    except ValueError:
        raise OutsideError("The server's answer isn't valid JSON.") from None


def _find_reply(payload: Any, message_id: int) -> dict | None:
    for message in payload if isinstance(payload, list) else [payload]:
        if isinstance(message, dict) and message.get("id") == message_id and ("result" in message or "error" in message):
            return message
    return None


async def _lines(response: httpx.Response) -> AsyncIterator[str]:
    buffer, total = b"", 0
    try:
        async for chunk in response.aiter_bytes():
            total += len(chunk)
            if total > MAX_RESPONSE_BYTES:
                raise OutsideError("The server's answer was too large (over 2 MB).")
            buffer += chunk
            while b"\n" in buffer:
                line, buffer = buffer.split(b"\n", 1)
                yield line.rstrip(b"\r").decode("utf-8", "replace")
    except httpx.TimeoutException:
        raise OutsideError("The server took too long to answer (over 10 seconds).") from None
    except httpx.HTTPError:
        raise OutsideError("The connection broke while reading the server's answer.") from None
    if buffer:
        yield buffer.rstrip(b"\r").decode("utf-8", "replace")
    yield ""  # end of stream also ends the last event


async def _reply_from_events(response: httpx.Response, message_id: int) -> dict | None:
    """Server-Sent Events: return the JSON-RPC response with our id as soon as it arrives."""
    data: list[str] = []
    async with aclosing(_lines(response)) as lines:
        async for line in lines:
            if line == "":
                if data:
                    try:
                        reply = _find_reply(json.loads("\n".join(data)), message_id)
                    except ValueError:
                        reply = None
                    if reply is not None:
                        return reply
                data = []
            elif line.startswith("data:"):
                data.append(line[5:].removeprefix(" "))
            # "event:", "id:", "retry:" and ":" comments are ignored
    return None


def _client() -> httpx.AsyncClient:
    # A fresh client per test: pinned connections are never pooled across hostnames.
    return httpx.AsyncClient(transport=_transport, timeout=httpx.Timeout(TIMEOUT_SECONDS), follow_redirects=False,
                             trust_env=False, limits=httpx.Limits(max_connections=2, max_keepalive_connections=1))


def _clean_tools(raw: Any) -> list[dict]:
    out: list[dict] = []
    seen: set[str] = set()
    for item in raw if isinstance(raw, list) else []:
        if not isinstance(item, dict):
            continue
        name = clean_text(item.get("name"), MAX_TOOL_NAME)
        if not name or name in seen:
            continue
        seen.add(name)
        out.append({"name": name, "description": clean_text(item.get("description"), MAX_TOOL_DESCRIPTION)})
    return out


async def discover(url: str, auth: dict[str, str]) -> Discovered:
    """initialize → notifications/initialized → tools/list (with pagination). Raises OutsideError."""
    target = parse_url(url)
    addresses = await _checked_addresses_async(target)  # re-checked right before connecting
    async with _client() as client:
        session = _Session(client, target, addresses[0], auth)
        try:
            init = await session.request("initialize", {"protocolVersion": PROTOCOL_VERSION, "capabilities": {},
                                                        "clientInfo": CLIENT_INFO})
            version = init.get("protocolVersion")
            session.version = version if isinstance(version, str) and VERSION_RE.match(version) else PROTOCOL_VERSION
            info = init.get("serverInfo") if isinstance(init.get("serverInfo"), dict) else {}
            await session.notify("notifications/initialized")
            tools: list[dict] = []
            cursor: str | None = None
            for _ in range(MAX_TOOL_PAGES):
                page = await session.request("tools/list", {"cursor": cursor} if cursor else {})
                tools += _clean_tools(page.get("tools"))
                cursor = page.get("nextCursor")
                if not isinstance(cursor, str) or not cursor or len(cursor) > 1000 or len(tools) >= MAX_TOOLS:
                    break
        finally:
            await session.close()
    unique = list({t["name"]: t for t in tools}.values())[:MAX_TOOLS]
    return Discovered(server_name=clean_text(info.get("name"), 80), protocol_version=session.version, tools=unique)
