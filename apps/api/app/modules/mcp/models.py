"""MCP tables: OAuth clients, user grants, tokens, auth codes, per-tool switches, ring confirmations, and the
outside MCP servers the admin registered.

Secrets (codes, access and refresh tokens) are never stored: only their SHA-256.
"""

import uuid
from datetime import datetime

from sqlalchemy import (JSON, CheckConstraint, ForeignKey, Index, LargeBinary, SmallInteger, Text, UniqueConstraint, false,
                        func)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.encrypted_types import EncryptedText
from app.core.orm import Base

TOKEN_KINDS = ("access", "refresh")
RING_STATUSES = ("pending", "approved", "denied")
OUTSIDE_AUTH_TYPES = ("none", "bearer", "header")


class McpClient(Base):
    """An outside app (AI assistant) registered through dynamic client registration. Public clients only."""

    __tablename__ = "mcp_clients"
    __table_args__ = (CheckConstraint("char_length(name) BETWEEN 1 AND 100", name="name_length"),)

    id: Mapped[str] = mapped_column(Text, primary_key=True)  # the OAuth client_id (random)
    name: Mapped[str] = mapped_column(Text)  # self-declared by the app; shown as unverified
    redirect_uris: Mapped[list] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now(), index=True)
    last_used_at: Mapped[datetime | None]


class McpGrant(Base):
    """A user's approval of one client: the scopes it may use. Deleting it revokes every token at once."""

    __tablename__ = "mcp_grants"
    __table_args__ = (UniqueConstraint("user_id", "client_id", name="uq_mcp_grants_user_client"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    client_id: Mapped[str] = mapped_column(ForeignKey("mcp_clients.id", ondelete="CASCADE"), index=True)
    scopes: Mapped[list] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    last_used_at: Mapped[datetime | None]


class McpToken(Base):
    """Opaque access/refresh token (SHA-256 only). A used (rotated) refresh token is kept until it expires
    so that presenting it again is detected as theft and revokes the whole grant."""

    __tablename__ = "mcp_tokens"
    __table_args__ = (CheckConstraint("kind IN ('access', 'refresh')", name="kind_valid"),)

    token_hash: Mapped[bytes] = mapped_column(LargeBinary, primary_key=True)
    grant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("mcp_grants.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(Text)
    expires_at: Mapped[datetime] = mapped_column(index=True)
    used_at: Mapped[datetime | None]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class McpAuthCode(Base):
    """Single-use authorization code (60 s), bound to client, redirect URI, PKCE challenge, user and scopes.
    Kept briefly after use so a replay is detected (and revokes what the first use issued)."""

    __tablename__ = "mcp_auth_codes"

    code_hash: Mapped[bytes] = mapped_column(LargeBinary, primary_key=True)
    client_id: Mapped[str] = mapped_column(ForeignKey("mcp_clients.id", ondelete="CASCADE"))
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    redirect_uri: Mapped[str] = mapped_column(Text)
    code_challenge: Mapped[str] = mapped_column(Text)
    scopes: Mapped[list] = mapped_column(JSON)
    expires_at: Mapped[datetime] = mapped_column(index=True)
    used_at: Mapped[datetime | None]
    grant_id: Mapped[uuid.UUID | None]  # set when exchanged (no FK: may outlive a revoked grant)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class McpToolSetting(Base):
    """Admin on/off switch for one MCP tool. Missing row = the tool's default."""

    __tablename__ = "mcp_tool_settings"

    tool: Mapped[str] = mapped_column(Text, primary_key=True)
    enabled: Mapped[bool]
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now())
    updated_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))


class McpRingRequest(Base):
    """An assistant asked to ring a device. Nothing rings until the user approves it inside the platform."""

    __tablename__ = "mcp_ring_requests"
    __table_args__ = (
        CheckConstraint("status IN ('pending', 'approved', 'denied')", name="status_valid"),
        CheckConstraint("seconds BETWEEN 5 AND 120", name="seconds_range"),
        Index("ix_mcp_ring_requests_user_status", "user_id", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    device_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("devices.id", ondelete="CASCADE"))
    grant_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("mcp_grants.id", ondelete="CASCADE"), index=True)
    client_name: Mapped[str] = mapped_column(Text)
    seconds: Mapped[int] = mapped_column(SmallInteger)
    status: Mapped[str] = mapped_column(Text, default="pending", server_default="pending")
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    expires_at: Mapped[datetime]
    decided_at: Mapped[datetime | None]


class McpOutsideServer(Base):
    """An outside MCP server the admin registered, so platform features can use its tools later.

    `credential` (bearer token or header value) is encrypted at rest and never returned by any API.
    `tools` holds what the last successful test discovered (untrusted, sanitized text):
    [{"name": str, "description": str, "allowed": bool}] — a tool is usable only once the admin allows it.
    """

    __tablename__ = "mcp_outside_servers"
    __table_args__ = (
        CheckConstraint("char_length(name) BETWEEN 1 AND 80", name="name_length"),
        CheckConstraint("url LIKE 'https://%' AND char_length(url) <= 500", name="url_https"),
        CheckConstraint("auth_type IN ('none', 'bearer', 'header')", name="auth_type_valid"),
        CheckConstraint("auth_type <> 'header' OR header_name IS NOT NULL", name="header_name_required"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(Text)
    url: Mapped[str] = mapped_column(Text)
    auth_type: Mapped[str] = mapped_column(Text, default="none", server_default="none")
    header_name: Mapped[str | None] = mapped_column(Text)
    credential: Mapped[str | None] = mapped_column(EncryptedText("mcp_outside_servers.credential"))
    enabled: Mapped[bool] = mapped_column(default=False, server_default=false())
    last_test_at: Mapped[datetime | None]
    last_test_ok: Mapped[bool | None]
    last_test_error: Mapped[str | None] = mapped_column(Text)
    tools: Mapped[list] = mapped_column(JSON, default=list, server_default="[]")
    created_at: Mapped[datetime] = mapped_column(server_default=func.now(), index=True)
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
