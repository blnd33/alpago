"""Gift cards as a POS payment: link each gift use to the bill it paid

Revision ID: b3f9d6e2c7a1
Revises: a8d4e2f6b1c3
"""
from alembic import op
import sqlalchemy as sa

revision = 'b3f9d6e2c7a1'
down_revision = 'a8d4e2f6b1c3'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('gift_use') as batch:
        batch.add_column(sa.Column('pos_session_id', sa.Integer(), nullable=True))
        batch.create_foreign_key('fk_gift_use_pos_session', 'pos_session', ['pos_session_id'], ['id'], ondelete='SET NULL')
        batch.create_index('ix_gift_use_pos_session_id', ['pos_session_id'])


def downgrade():
    with op.batch_alter_table('gift_use') as batch:
        batch.drop_index('ix_gift_use_pos_session_id')
        batch.drop_constraint('fk_gift_use_pos_session', type_='foreignkey')
        batch.drop_column('pos_session_id')
