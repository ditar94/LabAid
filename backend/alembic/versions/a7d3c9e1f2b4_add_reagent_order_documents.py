"""add reagent_order_documents

Files kept with a reagent order: packing slips, invoices, certificates of
analysis, quotes. Soft-deleted like lot documents.

Revision ID: a7d3c9e1f2b4
Revises: b2e4f6a8c0d1
Create Date: 2026-12-02 04:00:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = 'a7d3c9e1f2b4'
down_revision: Union[str, None] = 'b2e4f6a8c0d1'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'reagent_order_documents',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column('order_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('reagent_orders.id'), nullable=False),
        sa.Column('lab_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('labs.id'), nullable=False),
        sa.Column('user_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('doc_type', sa.String(30), nullable=False, server_default='other'),
        sa.Column('file_path', sa.String(500), nullable=False),
        sa.Column('file_name', sa.String(255), nullable=False),
        sa.Column('file_size', sa.BigInteger(), nullable=True),
        sa.Column('content_type', sa.String(100), nullable=True),
        sa.Column('checksum_sha256', sa.String(64), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column('is_deleted', sa.Boolean(), nullable=False, server_default='false'),
        sa.Column('deleted_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('deleted_by', postgresql.UUID(as_uuid=True), sa.ForeignKey('users.id'), nullable=True),
    )
    op.create_index('ix_reagent_order_documents_order_id', 'reagent_order_documents', ['order_id'])
    op.create_index('ix_reagent_order_documents_lab_id', 'reagent_order_documents', ['lab_id'])


def downgrade() -> None:
    op.drop_index('ix_reagent_order_documents_lab_id', table_name='reagent_order_documents')
    op.drop_index('ix_reagent_order_documents_order_id', table_name='reagent_order_documents')
    op.drop_table('reagent_order_documents')
