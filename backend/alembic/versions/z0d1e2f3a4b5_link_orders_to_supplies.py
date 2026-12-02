"""link orders to supplies

An order can now be for a supply (gloves, tips, buffers) as well as an
antibody. ``reagent_orders.supply_id`` names the supply and
``units_per_package`` keeps its pack size at the time of ordering. A supply
delivery is received into a supply batch, so receipts get
``supply_batch_id`` and ``lot_id`` becomes optional.

Revision ID: z0d1e2f3a4b5
Revises: a7d3c9e1f2b4
Create Date: 2026-12-02 04:05:00
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'z0d1e2f3a4b5'
down_revision: Union[str, None] = 'a7d3c9e1f2b4'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('reagent_orders', sa.Column('supply_id', sa.UUID(), nullable=True))
    op.add_column('reagent_orders', sa.Column('units_per_package', sa.Integer(), nullable=True))
    op.create_index(op.f('ix_reagent_orders_supply_id'), 'reagent_orders', ['supply_id'], unique=False)
    op.create_foreign_key(
        'reagent_orders_supply_id_fkey', 'reagent_orders', 'supplies', ['supply_id'], ['id'],
    )
    op.add_column('reagent_order_receipts', sa.Column('supply_batch_id', sa.UUID(), nullable=True))
    op.create_foreign_key(
        'reagent_order_receipts_supply_batch_id_fkey', 'reagent_order_receipts', 'supply_batches',
        ['supply_batch_id'], ['id'],
    )
    op.alter_column('reagent_order_receipts', 'lot_id', existing_type=sa.UUID(), nullable=True)


def downgrade() -> None:
    # Supply receipts have no lot, so they can't survive lot_id becoming required again.
    op.execute("DELETE FROM reagent_order_receipts WHERE lot_id IS NULL")
    op.alter_column('reagent_order_receipts', 'lot_id', existing_type=sa.UUID(), nullable=False)
    op.drop_constraint('reagent_order_receipts_supply_batch_id_fkey', 'reagent_order_receipts', type_='foreignkey')
    op.drop_column('reagent_order_receipts', 'supply_batch_id')
    op.drop_constraint('reagent_orders_supply_id_fkey', 'reagent_orders', type_='foreignkey')
    op.drop_index(op.f('ix_reagent_orders_supply_id'), table_name='reagent_orders')
    op.drop_column('reagent_orders', 'units_per_package')
    op.drop_column('reagent_orders', 'supply_id')
