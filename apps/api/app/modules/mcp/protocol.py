"""MCP over JSON-RPC 2.0 (Streamable HTTP transport, JSON responses only; no server-initiated messages).

Methods: initialize, notifications/initialized (and any other notification), ping, tools/list, tools/call.
Stateless: no Mcp-Session-Id is issued, every request is authenticated by its bearer token.
"""

import json
import logging
from typing import Any

from starlette.concurrency import run_in_threadpool

from app.core.database import SessionLocal
from app.core.exceptions import TooManyRequests
from app.core.rate_limit import limiter
from app.modules.admin import audit
from app.modules.mcp import tools
from app.modules.mcp.oauth import Principal

log = logging.getLogger(__name__)

SUPPORTED_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
LATEST_VERSION = SUPPORTED_VERSIONS[0]
SERVER_INFO = {"name": "foryou-platform", "title": "ForYou", "version": "1.0.0"}
INSTRUCTIONS = ("ForYou platform tools: weather, solar estimates, cyclone and hazard information, and the user's own "
                "devices. Only tools the user approved and the administrator enabled are listed. Ringing a device "
                "always needs the user's approval inside the ForYou app.")
MAX_BATCH = 20

PARSE_ERROR, INVALID_REQUEST, METHOD_NOT_FOUND, INVALID_PARAMS, INTERNAL_ERROR = -32700, -32600, -32601, -32602, -32603

# Per-token and per-user budgets for tools/call.
TOKEN_LIMIT, USER_LIMIT, WINDOW = 30, 60, 60
RING_LIMIT, RING_WINDOW = 5, 600


def error(id_: Any, code: int, message: str) -> dict:
    return {"jsonrpc": "2.0", "id": id_, "error": {"code": code, "message": message}}


def result(id_: Any, value: dict) -> dict:
    return {"jsonrpc": "2.0", "id": id_, "result": value}


def tool_error(text: str) -> dict:
    return {"content": [{"type": "text", "text": text}], "isError": True}


def _valid_id(value: Any) -> bool:
    return isinstance(value, (str, int)) and not isinstance(value, bool) and len(str(value)) <= 200


async def handle(message: Any, principal: Principal, ip: str) -> dict | None:
    """One JSON-RPC message → a response, or None for notifications and client responses."""
    if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
        return error(None, INVALID_REQUEST, "Invalid JSON-RPC 2.0 message.")
    if "method" not in message:
        return None  # a response from the client (we never send requests) — accepted and ignored
    method, has_id = message.get("method"), "id" in message
    if not isinstance(method, str):
        return error(message.get("id") if has_id and _valid_id(message.get("id")) else None, INVALID_REQUEST,
                     "method must be a string.")
    if not has_id:
        return None  # notification (notifications/initialized, notifications/cancelled, …)
    id_ = message["id"]
    if not _valid_id(id_):
        return error(None, INVALID_REQUEST, "id must be a string or number.")
    params = message.get("params") or {}
    if not isinstance(params, dict):
        return error(id_, INVALID_PARAMS, "params must be an object.")

    if method == "initialize":
        requested = params.get("protocolVersion")
        version = requested if requested in SUPPORTED_VERSIONS else LATEST_VERSION
        return result(id_, {"protocolVersion": version, "capabilities": {"tools": {"listChanged": False}},
                            "serverInfo": SERVER_INFO, "instructions": INSTRUCTIONS})
    if method == "ping":
        return result(id_, {})
    if method == "tools/list":
        listed = await run_in_threadpool(_available, principal)
        return result(id_, {"tools": [tools.describe(t) for t in listed]})
    if method == "tools/call":
        return await _call(id_, params, principal, ip)
    return error(id_, METHOD_NOT_FOUND, f"Method not found: {method[:80]}")


def _available(principal: Principal) -> list[tools.Tool]:
    with SessionLocal() as db:
        return tools.available(db, principal)


def _audit(principal: Principal, tool: str, ip: str, ok: bool) -> None:
    # Never the arguments: they can contain coordinates or device ids.
    with SessionLocal() as db:
        audit.record(db, actor_id=principal.user_id, actor_label=principal.username, action="mcp.tool",
                     target_type="mcp_client", target_id=principal.client_id,
                     details={"client": principal.client_name, "tool": tool, "ok": ok}, ip=ip)
        db.commit()


async def _call(id_: Any, params: dict, principal: Principal, ip: str) -> dict:
    name, args = params.get("name"), params.get("arguments") or {}
    if not isinstance(name, str) or name not in tools.TOOLS:
        return error(id_, INVALID_PARAMS, f"Unknown tool: {str(name)[:80]}")
    if not isinstance(args, dict):
        return error(id_, INVALID_PARAMS, "arguments must be an object.")
    tool = tools.TOOLS[name]
    try:
        limiter.hit(f"mcp-tok:{principal.token_hash.hex()[:32]}", TOKEN_LIMIT, WINDOW)
        limiter.hit(f"mcp-user:{principal.user_id}", USER_LIMIT, WINDOW)
        if name == "device_ring":
            limiter.hit(f"mcp-ring:{principal.user_id}", RING_LIMIT, RING_WINDOW)
    except TooManyRequests as exc:
        retry = (exc.headers or {}).get("Retry-After", "60")
        return result(id_, tool_error(f"Rate limit reached. Try again in about {retry} seconds."))

    allowed = {t.name for t in await run_in_threadpool(_available, principal)}
    if name not in allowed:
        await run_in_threadpool(_audit, principal, name, ip, False)
        return result(id_, tool_error(
            f"The tool '{name}' isn't available: the user didn't grant '{tool.scope}', or the administrator "
            "turned it off."))
    ok = True
    try:
        value = await tools.call(tool, principal, args)
        out = {"content": [{"type": "text", "text": json.dumps(value, default=str, ensure_ascii=False)}],
               "structuredContent": json.loads(json.dumps(value, default=str)), "isError": False}
    except tools.ToolError as exc:
        ok, out = False, tool_error(str(exc))
    except Exception:  # never an HTTP 500 or a stack trace to the assistant
        log.exception("MCP tool %s failed", name)
        ok, out = False, tool_error("The tool failed unexpectedly. Please try again later.")
    await run_in_threadpool(_audit, principal, name, ip, ok)
    return result(id_, out)


def version_header_ok(value: str | None) -> bool:
    return value is None or value in SUPPORTED_VERSIONS
