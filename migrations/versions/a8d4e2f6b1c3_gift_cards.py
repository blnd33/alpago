"""Gift cards bought on the website (paid at the club, then shared by link)

Revision ID: a8d4e2f6b1c3
Revises: f3a7c1e9d2b4
"""
from alembic import op
import sqlalchemy as sa

revision = 'a8d4e2f6b1c3'
down_revision = 'f3a7c1e9d2b4'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'gift_card',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('token', sa.String(32), nullable=False),
        sa.Column('code', sa.String(20), nullable=False),
        sa.Column('amount', sa.Float(), nullable=False),
        sa.Column('balance', sa.Float(), nullable=False),
        sa.Column('style', sa.String(20), nullable=False),
        sa.Column('to_name', sa.String(80), nullable=False),
        sa.Column('from_name', sa.String(80), nullable=False),
        sa.Column('message', sa.String(300), nullable=True),
        sa.Column('buyer_phone', sa.String(30), nullable=False),
        sa.Column('status', sa.String(12), nullable=False),
        sa.Column('paid_method', sa.String(20), nullable=True),
        sa.Column('paid_at', sa.DateTime(), nullable=True),
        sa.Column('paid_by_id', sa.Integer(), sa.ForeignKey('user.id', name='fk_gift_card_paid_by', ondelete='SET NULL'), nullable=True),
        sa.Column('expires_on', sa.Date(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=True),
    )
    op.create_index('ix_gift_card_token', 'gift_card', ['token'], unique=True)
    op.create_index('ix_gift_card_code', 'gift_card', ['code'], unique=True)
    op.create_index('ix_gift_card_status', 'gift_card', ['status'])
    op.create_index('ix_gift_card_created_at', 'gift_card', ['created_at'])
    op.create_table(
        'gift_use',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('gift_id', sa.Integer(), sa.ForeignKey('gift_card.id', name='fk_gift_use_gift', ondelete='CASCADE'), nullable=False),
        sa.Column('amount', sa.Float(), nullable=False),
        sa.Column('kind', sa.String(12), nullable=False),
        sa.Column('member_id', sa.Integer(), sa.ForeignKey('member.id', name='fk_gift_use_member', ondelete='SET NULL'), nullable=True),
        sa.Column('note', sa.String(200), nullable=True),
        sa.Column('user_id', sa.Integer(), sa.ForeignKey('user.id', name='fk_gift_use_user', ondelete='SET NULL'), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=True),
    )
    op.create_index('ix_gift_use_gift_id', 'gift_use', ['gift_id'])


def downgrade():
    op.drop_index('ix_gift_use_gift_id', table_name='gift_use')
    op.drop_table('gift_use')
    for ix in ('ix_gift_card_created_at', 'ix_gift_card_status', 'ix_gift_card_code', 'ix_gift_card_token'):
        op.drop_index(ix, table_name='gift_card')
    op.drop_table('gift_card')
