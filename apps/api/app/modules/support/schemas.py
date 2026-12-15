"""Support cases API contract."""

import uuid
from typing import Literal

from pydantic import BaseModel, Field, field_validator

from app.modules.devices.schemas import CleanStr
from app.modules.accounts.schemas.auth import Email

Token = Field(min_length=20, max_length=100, pattern=r"^[A-Za-z0-9_-]+$")


# ---------------------------------------------------------------- public
class CaseIn(BaseModel):
    identifier: CleanStr = Field(min_length=3, max_length=254)  # account email or username
    device_name: CleanStr = Field(min_length=1, max_length=60)
    last_used: CleanStr = Field(default="", max_length=200)
    fir_number: CleanStr = Field(min_length=3, max_length=60)
    contact_email: Email

    @field_validator("identifier")
    @classmethod
    def normalize(cls, value: str) -> str:
        return value.strip().lower()


class CaseRefIn(BaseModel):
    case_ref: str = Field(min_length=8, max_length=12)

    @field_validator("case_ref")
    @classmethod
    def normalize_ref(cls, value: str) -> str:
        return normalize_ref(value)


class VerifyCodeIn(CaseRefIn):
    code: str = Field(pattern=r"^\d{6}$")


class TokenIn(BaseModel):
    token: str = Token


def normalize_ref(value: str) -> str:
    raw = "".join(ch for ch in value.upper() if ch.isalnum())
    return f"{raw[:4]}-{raw[4:]}" if len(raw) == 8 else raw


# ---------------------------------------------------------------- admin
class CheckIn(BaseModel):
    check: Literal["details", "fir"]
    ok: bool


class DeviceChoiceIn(BaseModel):
    device_id: uuid.UUID


class LostModeIn(BaseModel):
    enabled: bool
    message: CleanStr = Field(default="", max_length=200)
    contact: CleanStr = Field(default="", max_length=40, pattern=r"^[0-9A-Za-z+().@ _-]*$")


class RingIn(BaseModel):
    seconds: int = Field(default=30, ge=5, le=120)


class EraseIn(BaseModel):
    confirm: Literal["ERASE"]
