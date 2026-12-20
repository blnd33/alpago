"""Gift cards: pay a court booking or a store order on the website with a gift card

Revision ID: f2b6d9c4a7e1
Revises: e7c2a9d5b8f3
"""
from alembic import op
import sqlalchemy as sa

revision = 'f2b6d9c4a7e1'
down_revision = 'e7c2a9d5b8f3'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('gift_use') as batch:
        batch.add_column(sa.Column('booking_id', sa.Integer(), nullable=True))
        batch.add_column(sa.Column('order_id', sa.Integer(), nullable=True))
        batch.create_foreign_key('fk_gift_use_booking', 'booking', ['booking_id'], ['id'], ondelete='SET NULL')
        batch.create_foreign_key('fk_gift_use_order', 'order', ['order_id'], ['id'], ondelete='SET NULL')
        batch.create_index('ix_gift_use_booking_id', ['booking_id'])
        batch.create_index('ix_gift_use_order_id', ['order_id'])


def downgrade():
    with op.batch_alter_table('gift_use') as batch:
        batch.drop_index('ix_gift_use_order_id')
        batch.drop_index('ix_gift_use_booking_id')
        batch.drop_constraint('fk_gift_use_order', type_='foreignkey')
        batch.drop_constraint('fk_gift_use_booking', type_='foreignkey')
        batch.drop_column('order_id')
        batch.drop_column('booking_id')
