from uuid import UUID

from pydantic import BaseModel, Field, field_validator

from app.modules.messenger.models.public_key import PublicKey
from app.modules.accounts.models.user import User
from app.core.validation import normalize_username
from app.modules.messenger.schemas.key import PublicKeyOut


class UserOut(BaseModel):
    """Public profile: never includes the password hash."""

    id: UUID
    username: str
    key: PublicKeyOut | None
    avatar_version: int | None = None  # changes when the profile photo changes (cache busting)

    @classmethod
    def from_model(cls, user: User, key: PublicKey | None) -> "UserOut":
        return cls(id=user.id, username=user.username, key=PublicKeyOut.from_model(key) if key else None,
                   avatar_version=user.avatar_version)


class UsernameIn(BaseModel):
    username: str = Field(min_length=3, max_length=32)

    @field_validator("username")
    @classmethod
    def normalize(cls, value: str) -> str:
        return normalize_username(value)
