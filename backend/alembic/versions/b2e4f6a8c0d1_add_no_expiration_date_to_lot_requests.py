"""add no_expiration_date to lot_requests

Records that the submitter ticked "No expiry printed", so the lot created
when the request is approved gets the same audit note as a direct receipt.

Revision ID: b2e4f6a8c0d1
Revises: y9c0d1e2f3a4
Create Date: 2026-12-02 03:45:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'b2e4f6a8c0d1'
down_revision: Union[str, None] = 'y9c0d1e2f3a4'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        'lot_requests',
        sa.Column('no_expiration_date', sa.Boolean(), nullable=False, server_default=sa.false()),
    )


def downgrade() -> None:
    op.drop_column('lot_requests', 'no_expiration_date')
