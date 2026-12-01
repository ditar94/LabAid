"""add reagent orders

Revision ID: h3c4d5e6f7a8
Revises: g2b3c4d5e6f7
Create Date: 2026-12-01 19:00:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = 'h3c4d5e6f7a8'
down_revision: Union[str, None] = 'g2b3c4d5e6f7'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

ORDER_STATUSES = ('requested', 'approved', 'rejected', 'ordered', 'backordered', 'received', 'cancelled')


def upgrade() -> None:
    op.create_table(
        'reagent_orders',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column('lab_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('labs.id'), nullable=False),
        sa.Column('antibody_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('antibodies.id'), nullable=True),
        sa.Column('item_name', sa.String(300), nullable=True),
        sa.Column('vendor', sa.String(200), nullable=True),
        sa.Column('catalog_number', sa.String(100), nullable=True),
        sa.Column('quantity', sa.Integer(), nullable=False),
        sa.Column('quantity_received', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('unit_price', sa.Numeric(10, 2), nullable=True),
        sa.Column('cost_center', sa.String(100), nullable=True),
        sa.Column('notes', sa.Text(), nullable=True),
        sa.Column('status', sa.Enum(*ORDER_STATUSES, name='reagentorderstatus'), nullable=False),
        sa.Column('requested_by', postgresql.UUID(as_uuid=True), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('approved_by', postgresql.UUID(as_uuid=True), sa.ForeignKey('users.id'), nullable=True),
        sa.Column('approved_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('rejection_note', sa.Text(), nullable=True),
        sa.Column('ordered_by', postgresql.UUID(as_uuid=True), sa.ForeignKey('users.id'), nullable=True),
        sa.Column('ordered_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('po_number', sa.String(100), nullable=True),
        sa.Column('vendor_order_number', sa.String(100), nullable=True),
        sa.Column('expected_date', sa.Date(), nullable=True),
        sa.Column('received_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('cancelled_by', postgresql.UUID(as_uuid=True), sa.ForeignKey('users.id'), nullable=True),
        sa.Column('cancelled_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('cancel_note', sa.Text(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
    )
    op.create_index('ix_reagent_orders_lab_id', 'reagent_orders', ['lab_id'])
    op.create_index('ix_reagent_orders_antibody_id', 'reagent_orders', ['antibody_id'])
    op.create_index('ix_reagent_orders_status', 'reagent_orders', ['status'])

    op.create_table(
        'reagent_order_receipts',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column('order_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('reagent_orders.id', ondelete='CASCADE'), nullable=False),
        sa.Column('lot_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('lots.id'), nullable=False),
        sa.Column('quantity', sa.Integer(), nullable=False),
        sa.Column('received_by', postgresql.UUID(as_uuid=True), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('received_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
    )
    op.create_index('ix_reagent_order_receipts_order_id', 'reagent_order_receipts', ['order_id'])


def downgrade() -> None:
    op.drop_index('ix_reagent_order_receipts_order_id', table_name='reagent_order_receipts')
    op.drop_table('reagent_order_receipts')
    op.drop_index('ix_reagent_orders_status', table_name='reagent_orders')
    op.drop_index('ix_reagent_orders_antibody_id', table_name='reagent_orders')
    op.drop_index('ix_reagent_orders_lab_id', table_name='reagent_orders')
    op.drop_table('reagent_orders')
    sa.Enum(name='reagentorderstatus').drop(op.get_bind(), checkfirst=True)
