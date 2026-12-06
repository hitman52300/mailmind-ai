"""supabase auth link and connected gmail address

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-06 10:00:00
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = '0004'
down_revision = '0003'
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table('users', schema=None) as batch_op:
        batch_op.add_column(sa.Column('supabase_user_id', sa.String(length=64), nullable=True))
        batch_op.add_column(sa.Column('gmail_address', sa.String(length=320), nullable=True))
        batch_op.create_unique_constraint('uq_users_supabase_user_id', ['supabase_user_id'])

    # Accounts created by Google sign-in read the Gmail of their login address.
    op.execute("UPDATE users SET gmail_address = email WHERE mode = 'live' "
               "AND id IN (SELECT user_id FROM oauth_tokens WHERE provider = 'google')")


def downgrade() -> None:
    with op.batch_alter_table('users', schema=None) as batch_op:
        batch_op.drop_constraint('uq_users_supabase_user_id', type_='unique')
        batch_op.drop_column('gmail_address')
        batch_op.drop_column('supabase_user_id')
