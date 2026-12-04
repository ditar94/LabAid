"""add suspended_by_admin to labs

A super admin's suspension is now its own flag, so a Stripe update can't
lift it and lifting it can't grant access that Stripe hasn't paid for.
Existing labs start unsuspended: before this column a suspension of a
Stripe-billed lab was overwritten by the next webhook anyway.

Revision ID: c4e6a8f0b2d1
Revises: a7c3e9f1b2d4
Create Date: 2026-12-04 03:00:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'c4e6a8f0b2d1'
down_revision: Union[str, None] = 'a7c3e9f1b2d4'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        'labs',
        sa.Column('suspended_by_admin', sa.Boolean(), nullable=False, server_default=sa.false()),
    )


def downgrade() -> None:
    op.drop_column('labs', 'suspended_by_admin')
