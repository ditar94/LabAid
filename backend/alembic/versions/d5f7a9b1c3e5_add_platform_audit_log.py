"""add platform_audit_log

Super admins can now invite and deactivate other super admins. Those changes
belong to no lab, and ``audit_log.lab_id`` is required, so they get their own
append-only table, guarded by the same no-update/no-delete trigger function as
``audit_log``.

Revision ID: d5f7a9b1c3e5
Revises: c4e6a8f0b2d1
Create Date: 2026-12-08 04:00:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'd5f7a9b1c3e5'
down_revision: Union[str, None] = 'c4e6a8f0b2d1'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'platform_audit_log',
        sa.Column('id', sa.UUID(), nullable=False),
        sa.Column('actor_id', sa.UUID(), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('action', sa.String(length=100), nullable=False),
        sa.Column('target_user_id', sa.UUID(), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('note', sa.Text(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=True),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_platform_audit_log_created', 'platform_audit_log', ['created_at'])
    # prevent_audit_log_mutation() already exists (c3d4e5f6a7b8) and only raises.
    op.execute("""
        CREATE TRIGGER platform_audit_log_immutable
        BEFORE UPDATE OR DELETE ON platform_audit_log
        FOR EACH ROW EXECUTE FUNCTION prevent_audit_log_mutation();
    """)


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS platform_audit_log_immutable ON platform_audit_log;")
    op.drop_index('ix_platform_audit_log_created', table_name='platform_audit_log')
    op.drop_table('platform_audit_log')
