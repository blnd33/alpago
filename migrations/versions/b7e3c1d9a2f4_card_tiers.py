"""card tiers: rank-up amount per card type, and store orders paid with card credit

Revision ID: b7e3c1d9a2f4
Revises: 9b4d2e6f1a37
Create Date: 2026-12-17 02:00:00

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'b7e3c1d9a2f4'
down_revision = '9b4d2e6f1a37'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('membership_plan') as batch:
        batch.add_column(sa.Column('min_deposit', sa.Integer(), nullable=False, server_default='0'))
    with op.batch_alter_table('order') as batch:
        batch.add_column(sa.Column('payment_method', sa.String(length=20), nullable=True))
        batch.add_column(sa.Column('member_id', sa.Integer(), nullable=True))
        batch.add_column(sa.Column('member_discount', sa.Float(), nullable=False, server_default='0'))
        batch.create_foreign_key('fk_order_member_id', 'member', ['member_id'], ['id'], ondelete='SET NULL')


def downgrade():
    with op.batch_alter_table('order') as batch:
        batch.drop_constraint('fk_order_member_id', type_='foreignkey')
        batch.drop_column('member_discount')
        batch.drop_column('member_id')
        batch.drop_column('payment_method')
    with op.batch_alter_table('membership_plan') as batch:
        batch.drop_column('min_deposit')
