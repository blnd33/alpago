"""Gift cards: expiry reminders (which reminder went out, when staff last messaged the buyer,
and push notifications for the person holding the gift)

Revision ID: e7c2a9d5b8f3
Revises: d4b8f1a6c3e7
"""
from alembic import op
import sqlalchemy as sa

revision = 'e7c2a9d5b8f3'
down_revision = 'd4b8f1a6c3e7'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('gift_card') as batch:
        batch.add_column(sa.Column('reminder_stage', sa.Integer(), nullable=False, server_default='0'))
        batch.add_column(sa.Column('reminded_at', sa.DateTime(), nullable=True))
    with op.batch_alter_table('customer_push_subscription') as batch:
        batch.add_column(sa.Column('gift_card_id', sa.Integer(), nullable=True))
        batch.add_column(sa.Column('lang', sa.String(length=5), nullable=True))
        batch.create_foreign_key('fk_customer_push_gift_card', 'gift_card', ['gift_card_id'], ['id'], ondelete='SET NULL')
        batch.create_index('ix_customer_push_subscription_gift_card_id', ['gift_card_id'])


def downgrade():
    with op.batch_alter_table('customer_push_subscription') as batch:
        batch.drop_index('ix_customer_push_subscription_gift_card_id')
        batch.drop_constraint('fk_customer_push_gift_card', type_='foreignkey')
        batch.drop_column('lang')
        batch.drop_column('gift_card_id')
    with op.batch_alter_table('gift_card') as batch:
        batch.drop_column('reminded_at')
        batch.drop_column('reminder_stage')
