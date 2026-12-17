"""card requests: visitors ask for a membership card on the website, staff accept or decline

Revision ID: c4a8e2f1b6d3
Revises: b7e3c1d9a2f4
Create Date: 2026-12-17 12:00:00

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'c4a8e2f1b6d3'
down_revision = 'b7e3c1d9a2f4'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'card_request',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('name', sa.String(length=100), nullable=False),
        sa.Column('phone', sa.String(length=20), nullable=False),
        sa.Column('email', sa.String(length=120), nullable=True),
        sa.Column('note', sa.String(length=500), nullable=True),
        sa.Column('lang', sa.String(length=5), nullable=True),
        sa.Column('status', sa.String(length=20), nullable=False, server_default='pending'),
        sa.Column('member_id', sa.Integer(), nullable=True),
        sa.Column('handled_by', sa.Integer(), nullable=True),
        sa.Column('handled_at', sa.DateTime(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['member_id'], ['member.id'], name='fk_card_request_member_id', ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['handled_by'], ['user.id'], name='fk_card_request_handled_by', ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id'),
    )
    with op.batch_alter_table('card_request') as batch:
        batch.create_index('ix_card_request_phone', ['phone'])
        batch.create_index('ix_card_request_status', ['status'])


def downgrade():
    with op.batch_alter_table('card_request') as batch:
        batch.drop_index('ix_card_request_status')
        batch.drop_index('ix_card_request_phone')
    op.drop_table('card_request')
