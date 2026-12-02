"""add supplies, supply_batches and supply_movements

General lab supplies (gloves, tips, buffers) tracked apart from antibodies:
the catalog item with its pack size, the stock on hand per batch, and a
ledger of every receipt, use, count correction and discard.

Revision ID: y9c0d1e2f3a4
Revises: x8b9c0d1e2f3
Create Date: 2026-12-02 03:31:41
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'y9c0d1e2f3a4'
down_revision: Union[str, None] = 'x8b9c0d1e2f3'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table('supplies',
    sa.Column('id', sa.UUID(), nullable=False),
    sa.Column('lab_id', sa.UUID(), nullable=False),
    sa.Column('name', sa.String(length=200), nullable=False),
    sa.Column('category', sa.String(length=100), nullable=True),
    sa.Column('vendor', sa.String(length=200), nullable=True),
    sa.Column('catalog_number', sa.String(length=100), nullable=True),
    sa.Column('barcode', sa.String(length=255), nullable=True),
    sa.Column('location', sa.String(length=200), nullable=True),
    sa.Column('unit_name', sa.String(length=30), server_default='each', nullable=False),
    sa.Column('package_name', sa.String(length=30), nullable=True),
    sa.Column('units_per_package', sa.Integer(), server_default='1', nullable=False),
    sa.Column('low_stock_threshold', sa.Integer(), nullable=True),
    sa.Column('reorder_quantity', sa.Integer(), nullable=True),
    sa.Column('tracks_expiry', sa.Boolean(), server_default='false', nullable=False),
    sa.Column('notes', sa.Text(), nullable=True),
    sa.Column('is_active', sa.Boolean(), server_default='true', nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=True),
    sa.ForeignKeyConstraint(['lab_id'], ['labs.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('ix_supplies_lab_barcode', 'supplies', ['lab_id', 'barcode'], unique=False)
    op.create_index(op.f('ix_supplies_lab_id'), 'supplies', ['lab_id'], unique=False)
    op.create_table('supply_batches',
    sa.Column('id', sa.UUID(), nullable=False),
    sa.Column('lab_id', sa.UUID(), nullable=False),
    sa.Column('supply_id', sa.UUID(), nullable=False),
    sa.Column('lot_number', sa.String(length=100), nullable=True),
    sa.Column('expiration_date', sa.Date(), nullable=True),
    sa.Column('quantity', sa.Integer(), server_default='0', nullable=False),
    sa.Column('received_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=True),
    sa.ForeignKeyConstraint(['lab_id'], ['labs.id'], ),
    sa.ForeignKeyConstraint(['supply_id'], ['supplies.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_supply_batches_lab_id'), 'supply_batches', ['lab_id'], unique=False)
    op.create_index(op.f('ix_supply_batches_supply_id'), 'supply_batches', ['supply_id'], unique=False)
    op.create_table('supply_movements',
    sa.Column('id', sa.UUID(), nullable=False),
    sa.Column('lab_id', sa.UUID(), nullable=False),
    sa.Column('supply_id', sa.UUID(), nullable=False),
    sa.Column('batch_id', sa.UUID(), nullable=True),
    sa.Column('kind', sa.String(length=20), nullable=False),
    sa.Column('quantity', sa.Integer(), nullable=False),
    sa.Column('note', sa.Text(), nullable=True),
    sa.Column('user_id', sa.UUID(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=True),
    sa.ForeignKeyConstraint(['batch_id'], ['supply_batches.id'], ),
    sa.ForeignKeyConstraint(['lab_id'], ['labs.id'], ),
    sa.ForeignKeyConstraint(['supply_id'], ['supplies.id'], ),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_supply_movements_lab_id'), 'supply_movements', ['lab_id'], unique=False)
    op.create_index('ix_supply_movements_supply_created', 'supply_movements', ['supply_id', 'created_at'], unique=False)


def downgrade() -> None:
    op.drop_index('ix_supply_movements_supply_created', table_name='supply_movements')
    op.drop_index(op.f('ix_supply_movements_lab_id'), table_name='supply_movements')
    op.drop_table('supply_movements')
    op.drop_index(op.f('ix_supply_batches_supply_id'), table_name='supply_batches')
    op.drop_index(op.f('ix_supply_batches_lab_id'), table_name='supply_batches')
    op.drop_table('supply_batches')
    op.drop_index(op.f('ix_supplies_lab_id'), table_name='supplies')
    op.drop_index('ix_supplies_lab_barcode', table_name='supplies')
    op.drop_table('supplies')
