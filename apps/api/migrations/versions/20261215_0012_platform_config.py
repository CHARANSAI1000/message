"""platform_config: integration settings managed in the admin portal (values encrypted at rest)

Revision ID: 0012
Revises: 0010
Create Date: 2026-12-15

A separate branch from 0011 (outside MCP servers); 0013 merges them.
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0012"
down_revision: str | None = "0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "platform_config",
        sa.Column("key", sa.Text(), nullable=False),
        sa.Column("value", sa.LargeBinary(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_by", sa.Uuid(), nullable=True),
        sa.PrimaryKeyConstraint("key", name=op.f("pk_platform_config")),
    )


def downgrade() -> None:
    op.drop_table("platform_config")
