"""outside MCP servers the admin registered (credential encrypted at rest)

Revision ID: 0011
Revises: 0010
Create Date: 2026-12-15
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = '0011'
down_revision: str | None = '0010'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table('mcp_outside_servers',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('name', sa.Text(), nullable=False),
    sa.Column('url', sa.Text(), nullable=False),
    sa.Column('auth_type', sa.Text(), server_default='none', nullable=False),
    sa.Column('header_name', sa.Text(), nullable=True),
    sa.Column('credential', sa.LargeBinary(), nullable=True),
    sa.Column('enabled', sa.Boolean(), server_default=sa.false(), nullable=False),
    sa.Column('last_test_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('last_test_ok', sa.Boolean(), nullable=True),
    sa.Column('last_test_error', sa.Text(), nullable=True),
    sa.Column('tools', sa.JSON(), server_default='[]', nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('created_by', sa.Uuid(), nullable=True),
    sa.CheckConstraint('char_length(name) BETWEEN 1 AND 80', name=op.f('ck_mcp_outside_servers_name_length')),
    sa.CheckConstraint("url LIKE 'https://%' AND char_length(url) <= 500", name=op.f('ck_mcp_outside_servers_url_https')),
    sa.CheckConstraint("auth_type IN ('none', 'bearer', 'header')", name=op.f('ck_mcp_outside_servers_auth_type_valid')),
    sa.CheckConstraint("auth_type <> 'header' OR header_name IS NOT NULL", name=op.f('ck_mcp_outside_servers_header_name_required')),
    sa.ForeignKeyConstraint(['created_by'], ['users.id'], name=op.f('fk_mcp_outside_servers_created_by_users'), ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_mcp_outside_servers'))
    )
    op.create_index(op.f('ix_mcp_outside_servers_created_at'), 'mcp_outside_servers', ['created_at'], unique=False)


def downgrade() -> None:
    op.drop_index(op.f('ix_mcp_outside_servers_created_at'), table_name='mcp_outside_servers')
    op.drop_table('mcp_outside_servers')
