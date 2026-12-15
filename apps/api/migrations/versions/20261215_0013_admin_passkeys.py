"""admin security: passkeys, recovery codes, per-session lock state (idle lock, step-up, WebAuthn challenge)

Revision ID: 0013
Revises: 0012
Create Date: 2026-12-15
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0013"
down_revision: str | None = "0012"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "admin_passkeys",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("credential_id", sa.LargeBinary(), nullable=False),
        sa.Column("public_key", sa.LargeBinary(), nullable=False),
        sa.Column("sign_count", sa.BigInteger(), nullable=False),
        sa.Column("name", sa.LargeBinary(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], name=op.f("fk_admin_passkeys_user_id_users"), ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_admin_passkeys")),
        sa.UniqueConstraint("credential_id", name=op.f("uq_admin_passkeys_credential_id")),
    )
    op.create_index(op.f("ix_admin_passkeys_user_id"), "admin_passkeys", ["user_id"])
    op.create_table(
        "admin_recovery_codes",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("code_hash", sa.LargeBinary(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], name=op.f("fk_admin_recovery_codes_user_id_users"), ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_admin_recovery_codes")),
        sa.UniqueConstraint("code_hash", name=op.f("uq_admin_recovery_codes_code_hash")),
    )
    op.create_index(op.f("ix_admin_recovery_codes_user_id"), "admin_recovery_codes", ["user_id"])
    op.add_column("sessions", sa.Column("admin_active_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("sessions", sa.Column("admin_stepup_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("sessions", sa.Column("admin_challenge", sa.LargeBinary(), nullable=True))
    op.add_column("sessions", sa.Column("admin_challenge_purpose", sa.Text(), nullable=True))
    op.add_column("sessions", sa.Column("admin_challenge_expires_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    for col in ("admin_challenge_expires_at", "admin_challenge_purpose", "admin_challenge", "admin_stepup_at", "admin_active_at"):
        op.drop_column("sessions", col)
    op.drop_index(op.f("ix_admin_recovery_codes_user_id"), table_name="admin_recovery_codes")
    op.drop_table("admin_recovery_codes")
    op.drop_index(op.f("ix_admin_passkeys_user_id"), table_name="admin_passkeys")
    op.drop_table("admin_passkeys")
