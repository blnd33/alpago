"""Guests cancel or move their own booking online: count how often a booking was moved

Revision ID: b7d1f4a9c2e6
Revises: a5c8e3f1b9d4
Create Date: 2026-12-22 10:00:00
"""
from alembic import op
import sqlalchemy as sa

revision = 'b7d1f4a9c2e6'
down_revision = 'a5c8e3f1b9d4'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('booking', schema=None) as batch_op:
        batch_op.add_column(sa.Column('move_count', sa.Integer(), nullable=False, server_default='0'))


def downgrade():
    with op.batch_alter_table('booking', schema=None) as batch_op:
        batch_op.drop_column('move_count')
