"""add max_stock and overstock_alert_sent_at to antibodies and supplies

A reagent or supply can have a maximum stock level. Usable stock above it is
overstock, flagged in the app and listed once in the daily alert digest; the
digest stamps overstock_alert_sent_at so the item isn't emailed again until
its stock has come back down and gone over again.

Revision ID: 8c1e5d2f7a90
Revises: d4e6f8a0b2c3
Create Date: 2026-12-03 05:00:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '8c1e5d2f7a90'
down_revision: Union[str, None] = 'd4e6f8a0b2c3'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    for table in ('antibodies', 'supplies'):
        op.add_column(table, sa.Column('max_stock', sa.Integer(), nullable=True))
        op.add_column(table, sa.Column('overstock_alert_sent_at', sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    for table in ('antibodies', 'supplies'):
        op.drop_column(table, 'overstock_alert_sent_at')
        op.drop_column(table, 'max_stock')
