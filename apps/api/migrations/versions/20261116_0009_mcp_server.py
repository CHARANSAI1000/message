"""MCP server: OAuth clients, grants, tokens, auth codes, tool switches, ring confirmations

Revision ID: 0009
Revises: 0008
Create Date: 2026-11-16 23:30:00
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = '0009'
down_revision: str | None = '0008'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table('mcp_clients',
    sa.Column('id', sa.Text(), nullable=False),
    sa.Column('name', sa.Text(), nullable=False),
    sa.Column('redirect_uris', sa.JSON(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('last_used_at', sa.DateTime(timezone=True), nullable=True),
    sa.CheckConstraint('char_length(name) BETWEEN 1 AND 100', name=op.f('ck_mcp_clients_name_length')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_mcp_clients'))
    )
    op.create_index(op.f('ix_mcp_clients_created_at'), 'mcp_clients', ['created_at'], unique=False)

    op.create_table('mcp_tool_settings',
    sa.Column('tool', sa.Text(), nullable=False),
    sa.Column('enabled', sa.Boolean(), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_by', sa.Uuid(), nullable=True),
    sa.ForeignKeyConstraint(['updated_by'], ['users.id'], name=op.f('fk_mcp_tool_settings_updated_by_users'), ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('tool', name=op.f('pk_mcp_tool_settings'))
    )

    op.create_table('mcp_auth_codes',
    sa.Column('code_hash', sa.LargeBinary(), nullable=False),
    sa.Column('client_id', sa.Text(), nullable=False),
    sa.Column('user_id', sa.Uuid(), nullable=False),
    sa.Column('redirect_uri', sa.Text(), nullable=False),
    sa.Column('code_challenge', sa.Text(), nullable=False),
    sa.Column('scopes', sa.JSON(), nullable=False),
    sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('used_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('grant_id', sa.Uuid(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['client_id'], ['mcp_clients.id'], name=op.f('fk_mcp_auth_codes_client_id_mcp_clients'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('fk_mcp_auth_codes_user_id_users'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('code_hash', name=op.f('pk_mcp_auth_codes'))
    )
    op.create_index(op.f('ix_mcp_auth_codes_expires_at'), 'mcp_auth_codes', ['expires_at'], unique=False)

    op.create_table('mcp_grants',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('user_id', sa.Uuid(), nullable=False),
    sa.Column('client_id', sa.Text(), nullable=False),
    sa.Column('scopes', sa.JSON(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('last_used_at', sa.DateTime(timezone=True), nullable=True),
    sa.ForeignKeyConstraint(['client_id'], ['mcp_clients.id'], name=op.f('fk_mcp_grants_client_id_mcp_clients'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('fk_mcp_grants_user_id_users'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_mcp_grants')),
    sa.UniqueConstraint('user_id', 'client_id', name='uq_mcp_grants_user_client')
    )
    op.create_index(op.f('ix_mcp_grants_client_id'), 'mcp_grants', ['client_id'], unique=False)
    op.create_index(op.f('ix_mcp_grants_user_id'), 'mcp_grants', ['user_id'], unique=False)

    op.create_table('mcp_tokens',
    sa.Column('token_hash', sa.LargeBinary(), nullable=False),
    sa.Column('grant_id', sa.Uuid(), nullable=False),
    sa.Column('kind', sa.Text(), nullable=False),
    sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('used_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("kind IN ('access', 'refresh')", name=op.f('ck_mcp_tokens_kind_valid')),
    sa.ForeignKeyConstraint(['grant_id'], ['mcp_grants.id'], name=op.f('fk_mcp_tokens_grant_id_mcp_grants'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('token_hash', name=op.f('pk_mcp_tokens'))
    )
    op.create_index(op.f('ix_mcp_tokens_expires_at'), 'mcp_tokens', ['expires_at'], unique=False)
    op.create_index(op.f('ix_mcp_tokens_grant_id'), 'mcp_tokens', ['grant_id'], unique=False)

    op.create_table('mcp_ring_requests',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('user_id', sa.Uuid(), nullable=False),
    sa.Column('device_id', sa.Uuid(), nullable=False),
    sa.Column('grant_id', sa.Uuid(), nullable=False),
    sa.Column('client_name', sa.Text(), nullable=False),
    sa.Column('seconds', sa.SmallInteger(), nullable=False),
    sa.Column('status', sa.Text(), server_default='pending', nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('decided_at', sa.DateTime(timezone=True), nullable=True),
    sa.CheckConstraint("status IN ('pending', 'approved', 'denied')", name=op.f('ck_mcp_ring_requests_status_valid')),
    sa.CheckConstraint('seconds BETWEEN 5 AND 120', name=op.f('ck_mcp_ring_requests_seconds_range')),
    sa.ForeignKeyConstraint(['device_id'], ['devices.id'], name=op.f('fk_mcp_ring_requests_device_id_devices'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['grant_id'], ['mcp_grants.id'], name=op.f('fk_mcp_ring_requests_grant_id_mcp_grants'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('fk_mcp_ring_requests_user_id_users'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_mcp_ring_requests'))
    )
    op.create_index(op.f('ix_mcp_ring_requests_grant_id'), 'mcp_ring_requests', ['grant_id'], unique=False)
    op.create_index('ix_mcp_ring_requests_user_status', 'mcp_ring_requests', ['user_id', 'status'], unique=False)


def downgrade() -> None:
    op.drop_index('ix_mcp_ring_requests_user_status', table_name='mcp_ring_requests')
    op.drop_index(op.f('ix_mcp_ring_requests_grant_id'), table_name='mcp_ring_requests')
    op.drop_table('mcp_ring_requests')
    op.drop_index(op.f('ix_mcp_tokens_grant_id'), table_name='mcp_tokens')
    op.drop_index(op.f('ix_mcp_tokens_expires_at'), table_name='mcp_tokens')
    op.drop_table('mcp_tokens')
    op.drop_index(op.f('ix_mcp_grants_user_id'), table_name='mcp_grants')
    op.drop_index(op.f('ix_mcp_grants_client_id'), table_name='mcp_grants')
    op.drop_table('mcp_grants')
    op.drop_index(op.f('ix_mcp_auth_codes_expires_at'), table_name='mcp_auth_codes')
    op.drop_table('mcp_auth_codes')
    op.drop_table('mcp_tool_settings')
    op.drop_index(op.f('ix_mcp_clients_created_at'), table_name='mcp_clients')
    op.drop_table('mcp_clients')
