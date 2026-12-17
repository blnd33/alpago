"""rank perks (perks list, book-ahead days, monthly free hours and credit) and win-back for inactive members

Revision ID: d2f6a9c3e8b1
Revises: c4a8e2f1b6d3
Create Date: 2026-12-17 14:00:00

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'd2f6a9c3e8b1'
down_revision = 'c4a8e2f1b6d3'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('membership_plan') as batch:
        batch.add_column(sa.Column('perks', sa.Text(), nullable=True))
        batch.add_column(sa.Column('book_ahead_days', sa.Integer(), nullable=False, server_default='0'))
        batch.add_column(sa.Column('monthly_free_hours', sa.Integer(), nullable=False, server_default='0'))
        batch.add_column(sa.Column('monthly_credit', sa.Integer(), nullable=False, server_default='0'))
    with op.batch_alter_table('member') as batch:
        batch.add_column(sa.Column('perk_month', sa.String(length=7), nullable=True))
        batch.add_column(sa.Column('last_contacted_at', sa.DateTime(), nullable=True))
    with op.batch_alter_table('settings') as batch:
        batch.add_column(sa.Column('winback_message', sa.Text(), nullable=True))


def downgrade():
    with op.batch_alter_table('settings') as batch:
        batch.drop_column('winback_message')
    with op.batch_alter_table('member') as batch:
        batch.drop_column('last_contacted_at')
        batch.drop_column('perk_month')
    with op.batch_alter_table('membership_plan') as batch:
        batch.drop_column('monthly_credit')
        batch.drop_column('monthly_free_hours')
        batch.drop_column('book_ahead_days')
        batch.drop_column('perks')
