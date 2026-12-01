"""add reorder_quantity to antibodies

How many vials an automatic order request asks for when the antibody's
sealed stock drops below its reorder point (low_stock_threshold).

Revision ID: x8b9c0d1e2f3
Revises: h3c4d5e6f7a8
Create Date: 2026-12-01 22:00:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'x8b9c0d1e2f3'
down_revision: Union[str, None] = 'h3c4d5e6f7a8'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('antibodies', sa.Column('reorder_quantity', sa.Integer(), nullable=True))


def downgrade() -> None:
    op.drop_column('antibodies', 'reorder_quantity')
