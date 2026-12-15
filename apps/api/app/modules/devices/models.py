"""Find My Device tables. Locations are stored encrypted (AES-256-GCM); see crypto.py."""

import uuid
from datetime import datetime

from sqlalchemy import (
    JSON, BigInteger, CheckConstraint, ForeignKey, Index, LargeBinary, SmallInteger, Text, UniqueConstraint, false, func, true,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.encrypted_types import EncryptedText
from app.core.orm import Base

PLATFORMS = ("android", "ios", "web")
COMMAND_KINDS = ("locate", "ring", "stop_ring", "lost_mode", "wipe")
COMMAND_STATUSES = ("pending", "delivered", "completed", "failed", "expired")
LOCATION_SOURCES = ("fused", "gps", "network", "browser")


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


class Device(Base):
    """A phone/browser signed in to an account. One device per sign-in session."""

    __tablename__ = "devices"
    __table_args__ = (
        CheckConstraint(_in("platform", PLATFORMS), name="platform_valid"),
        CheckConstraint("battery_pct IS NULL OR battery_pct BETWEEN 0 AND 100", name="battery_range"),
        # A reinstall/sign-in again on the same app install reuses its device row (history kept).
        UniqueConstraint("user_id", "install_id", name="uq_devices_user_install"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    # The sign-in this device uses. NULL after sign-out / erase (the device row stays for history).
    session_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("sessions.id", ondelete="SET NULL"), unique=True)
    # Random id the app generates once per install (SHA-256 stored), stable across sign-ins.
    install_id: Mapped[bytes] = mapped_column(LargeBinary)
    # Personal details are encrypted at rest (names often contain the owner's name).
    name: Mapped[str] = mapped_column(EncryptedText("devices.name"))
    platform: Mapped[str] = mapped_column(Text)
    model: Mapped[str] = mapped_column(EncryptedText("devices.model"), default="")
    app_version: Mapped[str] = mapped_column(EncryptedText("devices.app_version"), default="")
    # Firebase token of this installed app, for waking it to locate/ring when it is closed.
    fcm_token: Mapped[str | None] = mapped_column(Text)
    # The owner's consent on this device: when off, it never reports a location and can't be located.
    find_enabled: Mapped[bool] = mapped_column(default=True, server_default=true())

    lost_mode: Mapped[bool] = mapped_column(default=False, server_default=false())
    lost_message: Mapped[str] = mapped_column(EncryptedText("devices.lost_message"), default="")
    lost_contact: Mapped[str] = mapped_column(EncryptedText("devices.lost_contact"), default="")
    lost_since: Mapped[datetime | None]

    battery_pct: Mapped[int | None] = mapped_column(SmallInteger)
    charging: Mapped[bool | None]
    last_seen_at: Mapped[datetime | None]
    last_location_at: Mapped[datetime | None]

    # Remote erase: the session is revoked at once; its token hash is kept so that when the device
    # next contacts us it is told to erase itself (code "device_wiped") even though the session is gone.
    wipe_requested_at: Mapped[datetime | None]
    wipe_completed_at: Mapped[datetime | None]
    wipe_token_hash: Mapped[bytes | None] = mapped_column(LargeBinary, index=True)

    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class DeviceLocation(Base):
    """One reported position. Coordinates are AES-GCM ciphertext; only the time and source are plain."""

    __tablename__ = "device_locations"
    __table_args__ = (
        CheckConstraint(_in("source", LOCATION_SOURCES), name="source_valid"),
        Index("ix_device_locations_device_recorded", "device_id", "recorded_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    device_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("devices.id", ondelete="CASCADE"))
    source: Mapped[str] = mapped_column(Text)
    nonce: Mapped[bytes] = mapped_column(LargeBinary)
    ciphertext: Mapped[bytes] = mapped_column(LargeBinary)
    recorded_at: Mapped[datetime]
    received_at: Mapped[datetime] = mapped_column(server_default=func.now(), index=True)


class DeviceCommand(Base):
    """A remote action on a device, kept as an audit trail (who asked, when, what happened)."""

    __tablename__ = "device_commands"
    __table_args__ = (
        CheckConstraint(_in("kind", COMMAND_KINDS), name="kind_valid"),
        CheckConstraint(_in("status", COMMAND_STATUSES), name="status_valid"),
        Index("ix_device_commands_device_status", "device_id", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    device_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("devices.id", ondelete="CASCADE"))
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, default="pending", server_default="pending")
    # Command options (ring seconds, lost-mode message); never coordinates.
    params: Mapped[dict] = mapped_column(JSON, default=dict, server_default="{}")
    detail: Mapped[str] = mapped_column(Text, default="", server_default="")
    # Which sign-in asked (no FK: the audit row must outlive the session).
    requested_by_session: Mapped[uuid.UUID | None]
    requested_from: Mapped[str] = mapped_column(Text, default="", server_default="")
    created_at: Mapped[datetime] = mapped_column(server_default=func.now(), index=True)
    expires_at: Mapped[datetime]
    delivered_at: Mapped[datetime | None]
    completed_at: Mapped[datetime | None]
