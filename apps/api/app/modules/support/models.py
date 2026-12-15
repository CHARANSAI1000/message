"""Support case table: one row per "my phone was lost or stolen" request.

Kept deliberately small: what the person typed (to compare with the account), the three verification
checks, and hashes of the links we emailed. Raw link tokens are never stored. Cases stop being usable
after 7 days and are deleted 30 days after they were opened (the audit log keeps the history).
"""

import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, ForeignKey, Index, LargeBinary, Text, false, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.encrypted_types import EncryptedText
from app.core.orm import Base

STATUSES = ("open", "verifying", "verified", "closed", "cancelled", "expired")
ACTIVE = ("open", "verifying", "verified")


class SupportCase(Base):
    __tablename__ = "support_cases"
    __table_args__ = (
        CheckConstraint(f"status IN ({', '.join(repr(s) for s in STATUSES)})", name="status_valid"),
        Index("ix_support_cases_status_created", "status", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    # Short public reference (e.g. "K7M2-9QXD") shown to the person and in emails.
    ref: Mapped[str] = mapped_column(Text, unique=True)
    # The account the identifier matched (NULL when nothing matched: the case is kept so the public
    # response never reveals whether an account exists).
    user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    device_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("devices.id", ondelete="SET NULL"))

    # As typed by the person (compared by the admin with the real account details).
    # What the visitor typed — personal, encrypted at rest.
    identifier: Mapped[str] = mapped_column(EncryptedText("support_cases.identifier"))
    device_name: Mapped[str] = mapped_column(EncryptedText("support_cases.device_name"))
    last_used: Mapped[str] = mapped_column(EncryptedText("support_cases.last_used"), default="")
    fir_number: Mapped[str] = mapped_column(EncryptedText("support_cases.fir_number"))
    contact_email: Mapped[str] = mapped_column(EncryptedText("support_cases.contact_email"))

    status: Mapped[str] = mapped_column(Text, default="open", server_default="open")

    # Verification: all three are required. The code check is set only by the owner entering the
    # code sent to the account email; the other two are ticked by the admin.
    email_code_ok: Mapped[bool] = mapped_column(default=False, server_default=false())
    email_code_at: Mapped[datetime | None]
    details_ok: Mapped[bool] = mapped_column(default=False, server_default=false())
    details_by: Mapped[uuid.UUID | None]  # no FK: like the audit log, outlives the admin account
    details_at: Mapped[datetime | None]
    fir_ok: Mapped[bool] = mapped_column(default=False, server_default=false())
    fir_by: Mapped[uuid.UUID | None]
    fir_at: Mapped[datetime | None]
    verified_by: Mapped[uuid.UUID | None]
    verified_at: Mapped[datetime | None]
    verified_until: Mapped[datetime | None]  # end of the 24-hour action window

    # SHA-256 of the "not you? cancel" link token and of the owner's live-location link token.
    cancel_token_hash: Mapped[bytes] = mapped_column(LargeBinary, unique=True)
    location_token_hash: Mapped[bytes | None] = mapped_column(LargeBinary, unique=True)
    location_expires_at: Mapped[datetime | None]

    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    closed_at: Mapped[datetime | None]
