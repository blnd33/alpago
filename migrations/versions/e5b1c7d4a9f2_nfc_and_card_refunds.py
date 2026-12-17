"""NFC tag on a membership card; card refunds linked to the charge (and store order) they give back

Revision ID: e5b1c7d4a9f2
Revises: d2f6a9c3e8b1
Create Date: 2026-12-17 16:00:00

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'e5b1c7d4a9f2'
down_revision = 'd2f6a9c3e8b1'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('member') as batch:
        batch.add_column(sa.Column('nfc_uid', sa.String(length=64), nullable=True))
        batch.create_index('ix_member_nfc_uid', ['nfc_uid'], unique=True)
    with op.batch_alter_table('card_transaction') as batch:
        batch.add_column(sa.Column('order_id', sa.Integer(), nullable=True))
        batch.add_column(sa.Column('refund_of_id', sa.Integer(), nullable=True))
        batch.create_index('ix_card_transaction_order_id', ['order_id'])
        batch.create_index('ix_card_transaction_refund_of_id', ['refund_of_id'])


def downgrade():
    with op.batch_alter_table('card_transaction') as batch:
        batch.drop_index('ix_card_transaction_refund_of_id')
        batch.drop_index('ix_card_transaction_order_id')
        batch.drop_column('refund_of_id')
        batch.drop_column('order_id')
    with op.batch_alter_table('member') as batch:
        batch.drop_index('ix_member_nfc_uid')
        batch.drop_column('nfc_uid')
