"""Website extras: Find me a game, lounge pre-orders with a booking

Revision ID: f3a7c1e9d2b4
Revises: e5b1c7d4a9f2
Create Date: 2026-12-17 20:00:00

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'f3a7c1e9d2b4'
down_revision = 'e5b1c7d4a9f2'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'open_game',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('token', sa.String(length=32), nullable=False),
        sa.Column('day', sa.Date(), nullable=False),
        sa.Column('hour', sa.Integer(), nullable=False),
        sa.Column('hours', sa.Integer(), nullable=False, server_default='1'),
        sa.Column('level', sa.Integer(), nullable=False),
        sa.Column('status', sa.String(length=12), nullable=False),
        sa.Column('booking_id', sa.Integer(), sa.ForeignKey('booking.id', ondelete='SET NULL'), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=True),
    )
    op.create_index('ix_open_game_token', 'open_game', ['token'], unique=True)
    op.create_index('ix_open_game_day', 'open_game', ['day'])
    op.create_index('ix_open_game_status', 'open_game', ['status'])
    op.create_table(
        'open_game_player',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('game_id', sa.Integer(), sa.ForeignKey('open_game.id', ondelete='CASCADE'), nullable=False),
        sa.Column('token', sa.String(length=32), nullable=False),
        sa.Column('name', sa.String(length=100), nullable=False),
        sa.Column('phone', sa.String(length=20), nullable=False),
        sa.Column('is_host', sa.Boolean(), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=True),
    )
    op.create_index('ix_open_game_player_token', 'open_game_player', ['token'], unique=True)
    op.create_index('ix_open_game_player_game_id', 'open_game_player', ['game_id'])

    with op.batch_alter_table('category') as batch:
        batch.add_column(sa.Column('preorder', sa.Boolean(), nullable=False, server_default=sa.false()))
    with op.batch_alter_table('order') as batch:
        batch.add_column(sa.Column('booking_id', sa.Integer(), nullable=True))
        batch.create_index('ix_order_booking_id', ['booking_id'])
        batch.create_foreign_key('fk_order_booking_id', 'booking', ['booking_id'], ['id'], ondelete='SET NULL')


def downgrade():
    with op.batch_alter_table('order') as batch:
        batch.drop_constraint('fk_order_booking_id', type_='foreignkey')
        batch.drop_index('ix_order_booking_id')
        batch.drop_column('booking_id')
    with op.batch_alter_table('category') as batch:
        batch.drop_column('preorder')
    op.drop_index('ix_open_game_player_game_id', table_name='open_game_player')
    op.drop_index('ix_open_game_player_token', table_name='open_game_player')
    op.drop_table('open_game_player')
    op.drop_index('ix_open_game_status', table_name='open_game')
    op.drop_index('ix_open_game_day', table_name='open_game')
    op.drop_index('ix_open_game_token', table_name='open_game')
    op.drop_table('open_game')
