"""Gift cards: remember when a gift was cancelled, so reports can show the money given back that day

Revision ID: c6e2a8f4d1b9
Revises: b3f9d6e2c7a1
"""
from alembic import op
import sqlalchemy as sa

revision = 'c6e2a8f4d1b9'
down_revision = 'b3f9d6e2c7a1'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('gift_card') as batch:
        batch.add_column(sa.Column('cancelled_at', sa.DateTime(), nullable=True))


def downgrade():
    with op.batch_alter_table('gift_card') as batch:
        batch.drop_column('cancelled_at')
