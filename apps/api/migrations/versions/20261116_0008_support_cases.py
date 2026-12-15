"""support cases: stolen / lost phone support (verified owners only) + support_case email code purpose

Revision ID: 0008
Revises: 0007
Create Date: 2026-11-16 23:30:00
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

OLD_PURPOSES = "purpose IN ('verify_email', 'login', 'reset_password', 'delete_account', 'device_wipe')"
NEW_PURPOSES = "purpose IN ('verify_email', 'login', 'reset_password', 'delete_account', 'device_wipe', 'support_case')"

revision: str = '0008'
down_revision: str | None = '0007'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table('support_cases',
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('ref', sa.Text(), nullable=False),
    sa.Column('user_id', sa.Uuid(), nullable=True),
    sa.Column('device_id', sa.Uuid(), nullable=True),
    sa.Column('identifier', sa.Text(), nullable=False),
    sa.Column('device_name', sa.Text(), nullable=False),
    sa.Column('last_used', sa.Text(), server_default='', nullable=False),
    sa.Column('fir_number', sa.Text(), nullable=False),
    sa.Column('contact_email', sa.Text(), nullable=False),
    sa.Column('status', sa.Text(), server_default='open', nullable=False),
    sa.Column('email_code_ok', sa.Boolean(), server_default=sa.false(), nullable=False),
    sa.Column('email_code_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('details_ok', sa.Boolean(), server_default=sa.false(), nullable=False),
    sa.Column('details_by', sa.Uuid(), nullable=True),
    sa.Column('details_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('fir_ok', sa.Boolean(), server_default=sa.false(), nullable=False),
    sa.Column('fir_by', sa.Uuid(), nullable=True),
    sa.Column('fir_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('verified_by', sa.Uuid(), nullable=True),
    sa.Column('verified_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('verified_until', sa.DateTime(timezone=True), nullable=True),
    sa.Column('cancel_token_hash', sa.LargeBinary(), nullable=False),
    sa.Column('location_token_hash', sa.LargeBinary(), nullable=True),
    sa.Column('location_expires_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('closed_at', sa.DateTime(timezone=True), nullable=True),
    sa.CheckConstraint("status IN ('open', 'verifying', 'verified', 'closed', 'cancelled', 'expired')",
                       name=op.f('ck_support_cases_status_valid')),
    sa.ForeignKeyConstraint(['device_id'], ['devices.id'], name=op.f('fk_support_cases_device_id_devices'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('fk_support_cases_user_id_users'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_support_cases')),
    sa.UniqueConstraint('ref', name=op.f('uq_support_cases_ref')),
    sa.UniqueConstraint('cancel_token_hash', name=op.f('uq_support_cases_cancel_token_hash')),
    sa.UniqueConstraint('location_token_hash', name=op.f('uq_support_cases_location_token_hash')),
    )
    op.create_index(op.f('ix_support_cases_user_id'), 'support_cases', ['user_id'], unique=False)
    op.create_index('ix_support_cases_status_created', 'support_cases', ['status', 'created_at'], unique=False)

    op.drop_constraint(op.f('ck_email_codes_purpose_valid'), 'email_codes', type_='check')
    op.create_check_constraint(op.f('ck_email_codes_purpose_valid'), 'email_codes', NEW_PURPOSES)


def downgrade() -> None:
    op.execute("DELETE FROM email_codes WHERE purpose = 'support_case'")
    op.drop_constraint(op.f('ck_email_codes_purpose_valid'), 'email_codes', type_='check')
    op.create_check_constraint(op.f('ck_email_codes_purpose_valid'), 'email_codes', OLD_PURPOSES)
    op.drop_index('ix_support_cases_status_created', table_name='support_cases')
    op.drop_index(op.f('ix_support_cases_user_id'), table_name='support_cases')
    op.drop_table('support_cases')
