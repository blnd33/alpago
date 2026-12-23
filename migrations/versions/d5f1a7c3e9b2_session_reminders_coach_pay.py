"""Session reminders and coach pay: push reminders for coach sessions, each coach's pay rule

Revision ID: d5f1a7c3e9b2
Revises: c4e8a2f1d7b3
Create Date: 2026-12-24 10:00:00
"""
from alembic import op
import sqlalchemy as sa

revision = 'd5f1a7c3e9b2'
down_revision = 'c4e8a2f1d7b3'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('customer_push_subscription', schema=None) as batch_op:
        batch_op.add_column(sa.Column('coach_lesson_id', sa.Integer(), nullable=True))
        batch_op.create_index('ix_customer_push_subscription_coach_lesson_id', ['coach_lesson_id'])
        batch_op.create_foreign_key('fk_push_sub_coach_lesson', 'coach_lesson', ['coach_lesson_id'], ['id'], ondelete='SET NULL')
    with op.batch_alter_table('coach', schema=None) as batch_op:
        batch_op.add_column(sa.Column('pay_mode', sa.String(length=10), nullable=True))   # percent | hourly | None
        batch_op.add_column(sa.Column('pay_rate', sa.Integer(), nullable=True))


def downgrade():
    with op.batch_alter_table('coach', schema=None) as batch_op:
        batch_op.drop_column('pay_rate')
        batch_op.drop_column('pay_mode')
    with op.batch_alter_table('customer_push_subscription', schema=None) as batch_op:
        batch_op.drop_constraint('fk_push_sub_coach_lesson', type_='foreignkey')
        batch_op.drop_index('ix_customer_push_subscription_coach_lesson_id')
        batch_op.drop_column('coach_lesson_id')
