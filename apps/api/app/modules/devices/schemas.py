"""Find My Device API contract."""

import re
import uuid
from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, BeforeValidator, Field, field_validator, model_validator

_CONTROL = re.compile(r"[\x00-\x1f\x7f\u2028\u2029\u202a-\u202e\u2066-\u2069]")


def _clean(value: object) -> object:
    """Single-line, trimmed, no control or bidi-override characters (shown on lock screens/notifications)."""
    return _CONTROL.sub(" ", value).strip() if isinstance(value, str) else value


CleanStr = Annotated[str, BeforeValidator(_clean)]


# ---------------------------------------------------------------- from the device itself
class DeviceSelfIn(BaseModel):
    install_id: str = Field(min_length=16, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")
    name: CleanStr = Field(min_length=1, max_length=60)
    platform: Literal["android", "ios", "web"]
    model: CleanStr = Field(default="", max_length=80)
    app_version: CleanStr = Field(default="", max_length=40)
    fcm_token: str | None = Field(default=None, min_length=20, max_length=4096)
    find_enabled: bool = True


class FindIn(BaseModel):
    enabled: bool


class HeartbeatIn(BaseModel):
    battery_pct: int | None = Field(default=None, ge=0, le=100)
    charging: bool | None = None


class LocationIn(BaseModel):
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
    accuracy_m: float = Field(gt=0, le=100_000)
    altitude_m: float | None = Field(default=None, ge=-1_000, le=100_000)
    speed_mps: float | None = Field(default=None, ge=0, le=500)
    heading_deg: float | None = Field(default=None, ge=0, lt=360)
    battery_pct: int | None = Field(default=None, ge=0, le=100)
    charging: bool | None = None
    source: Literal["fused", "gps", "network", "browser"] = "browser"
    recorded_at: datetime
    command_id: uuid.UUID | None = None

    @field_validator("recorded_at")
    @classmethod
    def _aware(cls, value: datetime) -> datetime:
        if value.tzinfo is None:
            raise ValueError("recorded_at must include a timezone (UTC)")
        return value


class AckIn(BaseModel):
    status: Literal["completed", "failed"]
    detail: CleanStr = Field(default="", max_length=200)


class UnlockIn(BaseModel):
    password: str | None = Field(default=None, max_length=256)
    code: str | None = Field(default=None, pattern=r"^\d{6}$")

    @model_validator(mode="after")
    def _one(self):
        if not self.password and not self.code:
            raise ValueError("Enter your password or the code we emailed you")
        return self


# ---------------------------------------------------------------- from the owner
class RenameIn(BaseModel):
    name: CleanStr = Field(min_length=1, max_length=60)


class RingIn(BaseModel):
    seconds: int = Field(default=30, ge=5, le=120)


class LostModeIn(BaseModel):
    enabled: bool
    message: CleanStr = Field(default="", max_length=200)
    contact: CleanStr = Field(default="", max_length=40, pattern=r"^[0-9A-Za-z+().@ _-]*$")


class WipeIn(UnlockIn):
    confirm: Literal["ERASE"]


# ---------------------------------------------------------------- responses
class LocationOut(BaseModel):
    latitude: float
    longitude: float
    accuracy_m: float
    altitude_m: float | None = None
    speed_mps: float | None = None
    heading_deg: float | None = None
    source: str
    recorded_at: datetime


class CommandOut(BaseModel):
    id: uuid.UUID
    kind: str
    status: str
    detail: str
    requested_from: str
    created_at: datetime
    completed_at: datetime | None


class PendingCommand(BaseModel):
    id: uuid.UUID
    kind: str
    params: dict


class DeviceOut(BaseModel):
    id: uuid.UUID
    name: str
    platform: str
    model: str
    find_enabled: bool
    signed_in: bool
    online: bool
    current: bool  # the device making this request
    can_wake: bool  # has a push token, so it can be located/rung while the app is closed
    lost_mode: bool
    lost_message: str
    lost_contact: str
    lost_since: datetime | None
    battery_pct: int | None
    charging: bool | None
    last_seen_at: datetime | None
    wipe_requested_at: datetime | None
    wipe_completed_at: datetime | None
    created_at: datetime
    location: LocationOut | None


class DeviceDetailOut(DeviceOut):
    history: list[LocationOut]
    commands: list[CommandOut]


class SelfStateOut(BaseModel):
    """What the device needs to do now (returned by register and heartbeat)."""

    device_id: uuid.UUID
    find_enabled: bool
    lost_mode: bool
    lost_message: str
    lost_contact: str
    commands: list[PendingCommand]
