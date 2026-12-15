"""Outside MCP servers the admin registered (so platform features can use their tools later).

Nothing in the platform calls them yet except the admin's "Test connection". Future features read
`enabled_outside_tools(db)` (only enabled servers, only tools the admin allowed) and `connection_for(db, id)`.

Credentials are stored with EncryptedText and never leave this module except as request headers to the
server they belong to; API views show only `has_credential` and, for long credentials, the last 4 characters.
"""

import logging
import re
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from urllib.parse import urlsplit

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.core.exceptions import Conflict, InvalidInput, NotFound
from app.modules.accounts.models.user import User
from app.modules.accounts.services.session_service import CurrentUser
from app.modules.admin import audit
from app.modules.mcp import outside_client
from app.modules.mcp.models import OUTSIDE_AUTH_TYPES, McpOutsideServer
from app.modules.mcp.outside_client import Discovered, OutsideError, Target, clean_text

log = logging.getLogger(__name__)

MAX_SERVERS = 20
MAX_NAME = 80
MAX_CREDENTIAL = 4096
MIN_CREDENTIAL_FOR_HINT = 12  # shorter credentials don't show their last 4 characters
HEADER_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9-]{0,63}$")
RESERVED_HEADERS = frozenset({
    "host", "content-length", "content-type", "content-encoding", "accept", "accept-encoding", "connection",
    "transfer-encoding", "te", "trailer", "upgrade", "keep-alive", "expect", "proxy-authorization",
    "proxy-connection", "cookie", "user-agent", "mcp-session-id", "mcp-protocol-version", "last-event-id",
})
CREDENTIAL_RE = re.compile(r"^[\x21-\x7e](?:[\x20-\x7e]*[\x21-\x7e])?$")  # printable ASCII, no CR/LF


@dataclass(frozen=True)
class OutsideTool:
    server_id: uuid.UUID
    server_name: str
    name: str
    description: str


@dataclass(frozen=True)
class Connection:
    url: str
    headers: dict[str, str]  # authentication headers (contain the secret: never log or return)


@dataclass(frozen=True)
class ServerFields:
    name: str
    url: str
    auth_type: str
    header_name: str | None
    credential: str | None  # None = keep the existing one


def _now() -> datetime:
    return datetime.now(timezone.utc)


# ---------------------------------------------------------------- validation
def _bad(message: str, code: str = "invalid_outside_server") -> InvalidInput:
    return InvalidInput(message, code=code)


def parse_target(url: str) -> Target:
    try:
        return outside_client.parse_url(url)
    except OutsideError as exc:
        raise _bad(exc.message, "unsafe_url") from None


def check_destination(url: str) -> Target:
    """Syntax + DNS: every resolved address must be public. Blocking (sync endpoints run in a worker thread)."""
    target = parse_target(url)
    try:
        outside_client.checked_addresses(target)
    except OutsideError as exc:
        raise _bad(exc.message, "unsafe_url") from None
    return target


def validate(*, name: str, url: str, auth_type: str, header_name: str | None, credential: str | None,
             had_credential: bool) -> ServerFields:
    clean_name = clean_text(name, MAX_NAME + 1)
    if not 1 <= len(clean_name) <= MAX_NAME:
        raise _bad(f"Enter a name of 1–{MAX_NAME} characters.")
    if auth_type not in OUTSIDE_AUTH_TYPES:
        raise _bad("Choose how the server checks who we are.")
    target = check_destination(url)
    if auth_type != "header":
        header_name = None
    else:
        header_name = (header_name or "").strip()
        if not HEADER_NAME_RE.match(header_name) or header_name.lower() in RESERVED_HEADERS:
            raise _bad("Enter a valid header name, like X-API-Key (letters, digits and dashes).")
    if auth_type == "none":
        return ServerFields(clean_name, target.url, auth_type, None, "")  # "" = remove any stored credential
    value = (credential or "").strip()
    if auth_type == "bearer" and value.lower().startswith("bearer "):
        value = value[7:].strip()
    if not value:
        if not had_credential:
            raise _bad("Enter the token or key the server gave you.")
        return ServerFields(clean_name, target.url, auth_type, header_name, None)
    if len(value) > MAX_CREDENTIAL or not CREDENTIAL_RE.match(value):
        raise _bad(f"The token or key must be printable characters without line breaks (up to {MAX_CREDENTIAL}).")
    return ServerFields(clean_name, target.url, auth_type, header_name, value)


# ---------------------------------------------------------------- views
def _view(server: McpOutsideServer, creator: str | None) -> dict:
    secret = server.credential or ""
    return {
        "id": str(server.id), "name": server.name, "url": server.url, "host": urlsplit(server.url).hostname or "",
        "auth_type": server.auth_type, "header_name": server.header_name, "has_credential": bool(secret),
        "credential_last4": secret[-4:] if len(secret) >= MIN_CREDENTIAL_FOR_HINT else None,
        "enabled": server.enabled, "last_test_at": server.last_test_at, "last_test_ok": server.last_test_ok,
        "last_test_error": server.last_test_error,
        "tools": [{"name": t["name"], "description": t.get("description", ""), "allowed": bool(t.get("allowed"))}
                  for t in server.tools or []],
        "created_at": server.created_at, "created_by": creator,
    }


def list_servers(db: Session) -> dict:
    rows = db.execute(select(McpOutsideServer, User.username).outerjoin(User, User.id == McpOutsideServer.created_by)
                      .order_by(McpOutsideServer.created_at)).all()
    return {"servers": [_view(s, u) for s, u in rows], "max_servers": MAX_SERVERS}


def get_server(db: Session, server_id: uuid.UUID, *, lock: bool = False) -> McpOutsideServer:
    query = select(McpOutsideServer).where(McpOutsideServer.id == server_id)
    server = db.scalar(query.with_for_update() if lock else query)
    if server is None:
        raise NotFound("Server not found")
    return server


def _one(db: Session, server: McpOutsideServer) -> dict:
    creator = db.scalar(select(User.username).where(User.id == server.created_by)) if server.created_by else None
    return _view(server, creator)


def _audit(db: Session, admin: CurrentUser, action: str, server: McpOutsideServer, ip: str, **details) -> None:
    # Never the URL (its query may hold a key), the credential or upstream text other than sanitized tool names.
    audit.record(db, actor_id=admin.id, actor_label=admin.username, action=action, target_type="mcp_outside_server",
                 target_id=str(server.id), details={"server": server.name, **details}, ip=ip)


# ---------------------------------------------------------------- admin actions
def create(db: Session, admin: CurrentUser, fields: ServerFields, ip: str) -> dict:
    db.execute(text("SELECT pg_advisory_xact_lock(hashtext('mcp_outside_servers'))"))  # serialise the cap check
    if db.scalar(select(func.count()).select_from(McpOutsideServer)) >= MAX_SERVERS:
        raise Conflict(f"You can add up to {MAX_SERVERS} outside servers. Remove one first.",
                       code="outside_server_limit")
    server = McpOutsideServer(name=fields.name, url=fields.url, auth_type=fields.auth_type,
                              header_name=fields.header_name, credential=fields.credential or None, enabled=False,
                              tools=[], created_by=admin.id)
    db.add(server)
    db.flush()
    _audit(db, admin, "mcp.outside_added", server, ip, host=urlsplit(server.url).hostname or "",
           auth=server.auth_type)
    db.commit()
    return _one(db, server)


def update(db: Session, admin: CurrentUser, server_id: uuid.UUID, fields: ServerFields, ip: str) -> dict:
    server = get_server(db, server_id, lock=True)
    changed: list[str] = []
    if fields.name != server.name:
        changed.append("name")
    if fields.url != server.url:
        changed.append("url")
    if fields.auth_type != server.auth_type or fields.header_name != server.header_name:
        changed.append("authentication")
    new_credential = server.credential if fields.credential is None else (fields.credential or None)
    if new_credential != server.credential:
        changed.append("credential")
    server.name, server.auth_type, server.header_name = fields.name, fields.auth_type, fields.header_name
    server.credential = new_credential
    if "url" in changed:
        # A different server: what was discovered and allowed before doesn't apply to it.
        server.url, server.enabled, server.tools = fields.url, False, []
    if {"url", "authentication", "credential"} & set(changed):
        server.last_test_at, server.last_test_ok, server.last_test_error = None, None, None
    if changed:
        _audit(db, admin, "mcp.outside_updated", server, ip, changed=", ".join(changed),
               host=urlsplit(server.url).hostname or "")
    db.commit()
    return _one(db, server)


def delete(db: Session, admin: CurrentUser, server_id: uuid.UUID, ip: str) -> None:
    server = get_server(db, server_id, lock=True)
    _audit(db, admin, "mcp.outside_removed", server, ip)
    db.delete(server)
    db.commit()


def set_enabled(db: Session, admin: CurrentUser, server_id: uuid.UUID, enabled: bool, ip: str) -> dict:
    server = get_server(db, server_id, lock=True)
    if enabled and not server.last_test_ok:
        raise Conflict("Run a successful connection test before turning this server on.", code="outside_not_tested")
    if server.enabled != enabled:
        server.enabled = enabled
        _audit(db, admin, "mcp.outside_on" if enabled else "mcp.outside_off", server, ip)
        db.commit()
    return _one(db, server)


def set_tool_allowed(db: Session, admin: CurrentUser, server_id: uuid.UUID, tool: str, allowed: bool, ip: str) -> dict:
    server = get_server(db, server_id, lock=True)
    tools = [dict(t) for t in server.tools or []]
    match = next((t for t in tools if t.get("name") == tool), None)
    if match is None:
        raise NotFound("Unknown tool. Test the connection to refresh the list.")
    if bool(match.get("allowed")) != allowed:
        match["allowed"] = allowed
        server.tools = tools  # new list object: SQLAlchemy sees the change
        _audit(db, admin, "mcp.outside_tool_allowed" if allowed else "mcp.outside_tool_denied", server, ip,
               tool=tool[:80])
        db.commit()
    return _one(db, server)


# ---------------------------------------------------------------- connection test
def connection_for(db: Session, server_id: uuid.UUID) -> Connection:
    """URL + authentication headers for talking to one server (for the test, and for future features)."""
    server = get_server(db, server_id)
    headers: dict[str, str] = {}
    if server.auth_type == "bearer" and server.credential:
        headers["Authorization"] = f"Bearer {server.credential}"
    elif server.auth_type == "header" and server.header_name and server.credential:
        headers[server.header_name] = server.credential
    return Connection(url=server.url, headers=headers)


async def run_test(connection: Connection) -> Discovered | str:
    """Discovered tools, or a safe sentence explaining the failure."""
    try:
        return await outside_client.discover(connection.url, connection.headers)
    except OutsideError as exc:
        return exc.message
    except Exception as exc:  # never leak unexpected exception text
        log.warning("Outside MCP test failed unexpectedly: %s", type(exc).__name__)
        return "The test failed unexpectedly. Try again."


def save_test(db: Session, admin: CurrentUser, server_id: uuid.UUID, tested_url: str, outcome: Discovered | str,
              ip: str) -> dict:
    server = get_server(db, server_id, lock=True)
    if server.url != tested_url:
        raise Conflict("The server's address changed during the test. Test again.", code="outside_changed")
    server.last_test_at = _now()
    if isinstance(outcome, Discovered):
        allowed = {t.get("name"): bool(t.get("allowed")) for t in server.tools or []}
        server.tools = [{**t, "allowed": allowed.get(t["name"], False)} for t in outcome.tools]
        server.last_test_ok, server.last_test_error = True, None
        _audit(db, admin, "mcp.outside_tested", server, ip, ok=True, tools=len(server.tools))
    else:
        server.last_test_ok, server.last_test_error = False, clean_text(outcome, 200)
        _audit(db, admin, "mcp.outside_tested", server, ip, ok=False)
    db.commit()
    view = _one(db, server)
    if isinstance(outcome, Discovered):
        view["test_server_name"] = outcome.server_name
    return view


# ---------------------------------------------------------------- for future platform features
def enabled_outside_tools(db: Session) -> list[OutsideTool]:
    """Tools of enabled outside servers that the admin allowed. Names/descriptions are untrusted text."""
    servers = db.scalars(select(McpOutsideServer).where(McpOutsideServer.enabled.is_(True))
                         .order_by(McpOutsideServer.created_at)).all()
    return [OutsideTool(server_id=s.id, server_name=s.name, name=t["name"], description=t.get("description", ""))
            for s in servers for t in s.tools or [] if t.get("allowed") is True and t.get("name")]
