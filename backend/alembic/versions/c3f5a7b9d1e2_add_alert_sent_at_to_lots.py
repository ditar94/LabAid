"""add expiry_alert_sent_at and qc_alert_sent_at to lots

The daily alert digest stamps a lot when it lists it as expiring soon or
waiting for QC, so the same lot is not emailed again on the next run.

Revision ID: c3f5a7b9d1e2
Revises: z0d1e2f3a4b5
Create Date: 2026-12-02 05:00:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'c3f5a7b9d1e2'
down_revision: Union[str, None] = 'z0d1e2f3a4b5'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('lots', sa.Column('expiry_alert_sent_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column('lots', sa.Column('qc_alert_sent_at', sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column('lots', 'qc_alert_sent_at')
    op.drop_column('lots', 'expiry_alert_sent_at')
