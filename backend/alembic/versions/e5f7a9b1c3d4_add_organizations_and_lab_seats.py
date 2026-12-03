"""add organizations and extra lab seats for people in several labs

Labs can now belong to an organization. A person who works in several labs
of one organization keeps one login (their home user row) and gets an extra
user row per other lab, linked by ``users.primary_user_id``. Login emails stay
unique, but extra seats repeat their home row's email, so the plain unique
constraint on ``users.email`` becomes a unique index over home rows only.

Revision ID: e5f7a9b1c3d4
Revises: 8c1e5d2f7a90
Create Date: 2026-12-03 05:00:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = 'e5f7a9b1c3d4'
down_revision: Union[str, None] = '8c1e5d2f7a90'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'organizations',
        sa.Column('id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('name', sa.String(length=200), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=True),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('name'),
    )
    op.add_column('labs', sa.Column('organization_id', postgresql.UUID(as_uuid=True), nullable=True))
    op.create_index('ix_labs_organization_id', 'labs', ['organization_id'])
    op.create_foreign_key('fk_labs_organization_id', 'labs', 'organizations', ['organization_id'], ['id'])

    op.add_column('users', sa.Column('primary_user_id', postgresql.UUID(as_uuid=True), nullable=True))
    op.create_index('ix_users_primary_user_id', 'users', ['primary_user_id'])
    op.create_foreign_key('fk_users_primary_user_id', 'users', 'users', ['primary_user_id'], ['id'])
    op.create_unique_constraint('uq_users_primary_lab', 'users', ['primary_user_id', 'lab_id'])

    op.drop_constraint('users_email_key', 'users', type_='unique')
    op.create_index(
        'uq_users_login_email', 'users', ['email'], unique=True,
        postgresql_where=sa.text('primary_user_id IS NULL'),
    )


def downgrade() -> None:
    conn = op.get_bind()
    seats = conn.execute(sa.text("SELECT COUNT(*) FROM users WHERE primary_user_id IS NOT NULL")).scalar()
    if seats:
        # Extra seats share their home row's email, so the old unique
        # constraint can't come back, and their audit history pins the rows.
        raise RuntimeError(
            f"{seats} extra lab seats exist; deactivate and remove them before downgrading"
        )
    op.drop_index('uq_users_login_email', table_name='users')
    op.create_unique_constraint('users_email_key', 'users', ['email'])

    op.drop_constraint('uq_users_primary_lab', 'users', type_='unique')
    op.drop_constraint('fk_users_primary_user_id', 'users', type_='foreignkey')
    op.drop_index('ix_users_primary_user_id', table_name='users')
    op.drop_column('users', 'primary_user_id')

    op.drop_constraint('fk_labs_organization_id', 'labs', type_='foreignkey')
    op.drop_index('ix_labs_organization_id', table_name='labs')
    op.drop_column('labs', 'organization_id')
    op.drop_table('organizations')
