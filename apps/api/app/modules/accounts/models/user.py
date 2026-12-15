import hashlib
import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, LargeBinary, Text, func, true
from sqlalchemy.orm import Mapped, mapped_column, validates

from app.core.crypto import blind_index
from app.core.encrypted_types import EncryptedBytes, EncryptedText
from app.core.orm import Base


def email_index(email: str) -> bytes:
    """Blind index of a (lowercased) email: finds the account without storing the email readable."""
    return blind_index(email.strip().lower(), "users.email")


def contact_match_hash(sha256_digest: bytes) -> bytes:
    """Keyed form of SHA-256(email) used for phone-contact matching (a plain SHA-256 is guessable)."""
    return blind_index(sha256_digest, "users.email_hash")


class User(Base):
    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint("username ~ '^[a-z0-9_.-]{3,32}$'", name="username_format"),
        CheckConstraint("role IN ('user', 'admin')", name="role_valid"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    username: Mapped[str] = mapped_column(Text, unique=True)
    # Encrypted at rest; `email_index` (blind index) is what lookups and uniqueness use.
    email: Mapped[str | None] = mapped_column(EncryptedText("users.email"))
    email_index: Mapped[bytes | None] = mapped_column(LargeBinary, unique=True)
    email_verified_at: Mapped[datetime | None]
    # NULL for accounts that only sign in with Google or email codes.
    password_hash: Mapped[str | None] = mapped_column(Text)
    # Google's stable account id ("sub" claim), set when Sign in with Google is linked.
    google_sub: Mapped[str | None] = mapped_column(Text, unique=True)
    # Profile photo (public to people who can see the profile), resized by the client.
    avatar: Mapped[bytes | None] = mapped_column(EncryptedBytes("users.avatar"), deferred=True)
    avatar_mime: Mapped[str | None] = mapped_column(Text)
    avatar_updated_at: Mapped[datetime | None]
    # Privacy (WhatsApp-style, reciprocal): hiding yours also hides other people's from you.
    show_presence: Mapped[bool] = mapped_column(default=True, server_default=true())
    read_receipts: Mapped[bool] = mapped_column(default=True, server_default=true())
    discoverable: Mapped[bool] = mapped_column(default=True, server_default=true())  # findable from phone contacts
    last_seen_at: Mapped[datetime | None]
    # Keyed hash of SHA-256(lowercased email): matches phone contacts (clients send SHA-256) without
    # making the stored value guessable from a list of emails.
    email_hash: Mapped[bytes | None] = mapped_column(LargeBinary, index=True)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    # Platform administration
    role: Mapped[str] = mapped_column(Text, default="user", server_default="user")
    suspended_at: Mapped[datetime | None]
    suspend_reason: Mapped[str] = mapped_column(Text, default="", server_default="")
    # Admin two-step sign-in (TOTP). Secret is AES-GCM encrypted with the server key.
    totp_secret_enc: Mapped[bytes | None] = mapped_column(LargeBinary, deferred=True)
    totp_nonce: Mapped[bytes | None] = mapped_column(LargeBinary, deferred=True)
    totp_enabled_at: Mapped[datetime | None]
    totp_last_counter: Mapped[int | None]

    @validates("email")
    def _index_email(self, _key: str, value: str | None) -> str | None:
        if value:
            value = value.strip().lower()
            self.email_index = email_index(value)
            self.email_hash = contact_match_hash(hashlib.sha256(value.encode()).digest())
        else:
            self.email_index = self.email_hash = None
        return value

    @classmethod
    def email_is(cls, email: str):
        """SQL condition "this account's email equals `email`" (uses the blind index)."""
        return cls.email_index == email_index(email)

    @property
    def avatar_version(self) -> int | None:
        return int(self.avatar_updated_at.timestamp()) if self.avatar_updated_at else None

    @property
    def email_verified(self) -> bool:
        # Accounts created before email support have no email and are treated as verified.
        return self.email is None or self.email_verified_at is not None
