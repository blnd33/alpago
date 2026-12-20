"""Gift cards: how money given back on a refund went to the buyer (cash or card)

Revision ID: d4b8f1a6c3e7
Revises: c6e2a8f4d1b9
"""
from alembic import op
import sqlalchemy as sa

revision = 'd4b8f1a6c3e7'
down_revision = 'c6e2a8f4d1b9'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('gift_use') as batch:
        batch.add_column(sa.Column('method', sa.String(length=20), nullable=True))


def downgrade():
    with op.batch_alter_table('gift_use') as batch:
        batch.drop_column('method')
