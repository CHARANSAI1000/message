"""Admin API for outside MCP servers (included by router.py under /api/v1/admin/mcp/outside).

Every endpoint needs the verified admin (`Admin`), is rate limited, and every change is audited without
secrets. The credential is write-only: no response ever contains it.
"""

import uuid
from typing import Literal

from fastapi import APIRouter, Request, status
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from app.core.database import SessionLocal
from app.core.rate_limit import limiter
from app.core.security import client_ip
from app.modules.accounts.deps import DbSession
from app.modules.admin.router import Admin
from app.modules.mcp import outside

router = APIRouter(prefix="/api/v1/admin/mcp/outside", tags=["mcp-admin"])

AuthType = Literal["none", "bearer", "header"]


class ServerIn(BaseModel):
    name: str = Field(max_length=200)
    url: str = Field(max_length=600)
    auth_type: AuthType = "none"
    header_name: str | None = Field(default=None, max_length=100)
    credential: str | None = Field(default=None, max_length=outside.MAX_CREDENTIAL + 100)


class ServerUpdate(BaseModel):
    """Omitted fields keep their value. An empty or omitted credential keeps the stored one."""

    name: str | None = Field(default=None, max_length=200)
    url: str | None = Field(default=None, max_length=600)
    auth_type: AuthType | None = None
    header_name: str | None = Field(default=None, max_length=100)
    credential: str | None = Field(default=None, max_length=outside.MAX_CREDENTIAL + 100)


class EnabledIn(BaseModel):
    enabled: bool


class ToolAllowIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    allowed: bool


def _read(admin) -> None:
    limiter.hit(f"admin-read:{admin.id}", limit=300, window_seconds=60)


def _write(admin) -> None:
    limiter.hit(f"admin-write:{admin.id}", limit=120, window_seconds=600)


@router.get("")
def list_servers(admin: Admin, db: DbSession) -> dict:
    _read(admin)
    return outside.list_servers(db)


@router.post("", status_code=status.HTTP_201_CREATED)
def create_server(body: ServerIn, request: Request, admin: Admin, db: DbSession) -> dict:
    _write(admin)
    fields = outside.validate(name=body.name, url=body.url, auth_type=body.auth_type, header_name=body.header_name,
                              credential=body.credential, had_credential=False)
    return outside.create(db, admin, fields, client_ip(request))


@router.patch("/{server_id}")
def update_server(server_id: uuid.UUID, body: ServerUpdate, request: Request, admin: Admin, db: DbSession) -> dict:
    _write(admin)
    server = outside.get_server(db, server_id)
    fields = outside.validate(
        name=body.name if body.name is not None else server.name,
        url=body.url if body.url is not None else server.url,
        auth_type=body.auth_type or server.auth_type,
        header_name=body.header_name if body.header_name is not None else server.header_name,
        credential=body.credential, had_credential=bool(server.credential))
    return outside.update(db, admin, server_id, fields, client_ip(request))


@router.delete("/{server_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_server(server_id: uuid.UUID, request: Request, admin: Admin, db: DbSession) -> None:
    _write(admin)
    outside.delete(db, admin, server_id, client_ip(request))


@router.put("/{server_id}/enabled")
def set_enabled(server_id: uuid.UUID, body: EnabledIn, request: Request, admin: Admin, db: DbSession) -> dict:
    _write(admin)
    return outside.set_enabled(db, admin, server_id, body.enabled, client_ip(request))


@router.put("/{server_id}/tools")
def set_tool(server_id: uuid.UUID, body: ToolAllowIn, request: Request, admin: Admin, db: DbSession) -> dict:
    _write(admin)
    return outside.set_tool_allowed(db, admin, server_id, body.name, body.allowed, client_ip(request))


def _connection(server_id: uuid.UUID) -> outside.Connection:
    with SessionLocal() as db:
        return outside.connection_for(db, server_id)


def _save(admin, server_id: uuid.UUID, url: str, outcome, ip: str) -> dict:
    with SessionLocal() as db:
        return outside.save_test(db, admin, server_id, url, outcome, ip)


@router.post("/{server_id}/test")
async def test_server(server_id: uuid.UUID, request: Request, admin: Admin) -> dict:
    """initialize + notifications/initialized + tools/list against the server; stores the outcome."""
    limiter.hit(f"mcp-outside-test:{admin.id}", limit=20, window_seconds=600)
    connection = await run_in_threadpool(_connection, server_id)
    outcome = await outside.run_test(connection)
    return await run_in_threadpool(_save, admin, server_id, connection.url, outcome, client_ip(request))
