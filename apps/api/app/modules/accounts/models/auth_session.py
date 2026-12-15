import uuid
from datetime import datetime

from sqlalchemy import ForeignKey, LargeBinary, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.encrypted_types import EncryptedText
from app.core.orm import Base


class AuthSession(Base):
    """A signed-in browser. Only the SHA-256 of the session token is stored."""

    __tablename__ = "sessions"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    token_hash: Mapped[bytes] = mapped_column(LargeBinary, unique=True)
    user_agent: Mapped[str] = mapped_column(EncryptedText("sessions.user_agent"), default="")  # encrypted at rest
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    last_seen_at: Mapped[datetime] = mapped_column(server_default=func.now())
    expires_at: Mapped[datetime] = mapped_column(index=True)
    # Set when the admin enters an authenticator code on this session (admin console access).
    admin_verified_at: Mapped[datetime | None]
    # Admin console lock state for this sign-in: last admin activity (idle lock), last fresh confirmation
    # (step-up for sensitive actions), and the pending WebAuthn challenge.
    admin_active_at: Mapped[datetime | None]
    admin_stepup_at: Mapped[datetime | None]
    admin_challenge: Mapped[bytes | None] = mapped_column(LargeBinary)
    admin_challenge_purpose: Mapped[str | None] = mapped_column(Text)
    admin_challenge_expires_at: Mapped[datetime | None]
