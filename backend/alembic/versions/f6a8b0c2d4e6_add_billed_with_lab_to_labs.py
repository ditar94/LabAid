"""add labs.billed_with_lab_id for sister sites billed on another lab's subscription

Revision ID: f6a8b0c2d4e6
Revises: a7c3e9f1b2d4
Create Date: 2026-12-03 21:00:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = 'f6a8b0c2d4e6'
down_revision: Union[str, None] = 'a7c3e9f1b2d4'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('labs', sa.Column('billed_with_lab_id', postgresql.UUID(as_uuid=True), nullable=True))
    op.create_index('ix_labs_billed_with_lab_id', 'labs', ['billed_with_lab_id'])
    op.create_foreign_key(
        'fk_labs_billed_with_lab_id', 'labs', 'labs', ['billed_with_lab_id'], ['id'], ondelete='SET NULL',
    )


def downgrade() -> None:
    op.drop_constraint('fk_labs_billed_with_lab_id', 'labs', type_='foreignkey')
    op.drop_index('ix_labs_billed_with_lab_id', table_name='labs')
    op.drop_column('labs', 'billed_with_lab_id')
