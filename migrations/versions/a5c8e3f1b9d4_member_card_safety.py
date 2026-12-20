"""Membership cards: expiry reminders (stage, last WhatsApp, push for the card holder) and one-time
PIN reset links

Revision ID: a5c8e3f1b9d4
Revises: f2b6d9c4a7e1
"""
from alembic import op
import sqlalchemy as sa

revision = 'a5c8e3f1b9d4'
down_revision = 'f2b6d9c4a7e1'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('member') as batch:
        batch.add_column(sa.Column('reminder_stage', sa.Integer(), nullable=False, server_default='0'))
        batch.add_column(sa.Column('reminded_at', sa.DateTime(), nullable=True))
        batch.add_column(sa.Column('pin_reset_hash', sa.String(length=64), nullable=True))
        batch.add_column(sa.Column('pin_reset_until', sa.DateTime(), nullable=True))
    with op.batch_alter_table('customer_push_subscription') as batch:
        batch.add_column(sa.Column('member_id', sa.Integer(), nullable=True))
        batch.create_foreign_key('fk_customer_push_member', 'member', ['member_id'], ['id'], ondelete='SET NULL')
        batch.create_index('ix_customer_push_subscription_member_id', ['member_id'])


def downgrade():
    with op.batch_alter_table('customer_push_subscription') as batch:
        batch.drop_index('ix_customer_push_subscription_member_id')
        batch.drop_constraint('fk_customer_push_member', type_='foreignkey')
        batch.drop_column('member_id')
    with op.batch_alter_table('member') as batch:
        batch.drop_column('pin_reset_until')
        batch.drop_column('pin_reset_hash')
        batch.drop_column('reminded_at')
        batch.drop_column('reminder_stage')
