"""session salt and sync lock

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-02 10:32:01.303555
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = '0003'
down_revision = '0002'
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table('sync_state', schema=None) as batch_op:
        batch_op.add_column(sa.Column('started_at', sa.DateTime(), nullable=True))

    with op.batch_alter_table('users', schema=None) as batch_op:
        batch_op.add_column(sa.Column('session_salt', sa.String(length=32), server_default='', nullable=False))

    # Give every existing account its own random salt (this also invalidates tokens issued before the upgrade).
    import secrets
    conn = op.get_bind()
    users = sa.table("users", sa.column("id", sa.Integer), sa.column("session_salt", sa.String))
    for (uid,) in conn.execute(sa.select(users.c.id)).fetchall():
        conn.execute(users.update().where(users.c.id == uid).values(session_salt=secrets.token_hex(8)))


def downgrade() -> None:
    with op.batch_alter_table('users', schema=None) as batch_op:
        batch_op.drop_column('session_salt')

    with op.batch_alter_table('sync_state', schema=None) as batch_op:
        batch_op.drop_column('started_at')

