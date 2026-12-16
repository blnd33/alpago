"""sponsors: logos and names for the moving bar at the top of the website

Revision ID: 9b4d2e6f1a37
Revises: 7c1e0a4d2b90
Create Date: 2026-12-16 12:30:00

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = '9b4d2e6f1a37'
down_revision = '7c1e0a4d2b90'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'sponsor',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('name', sa.String(length=120), nullable=False),
        sa.Column('logo', sa.String(length=200), nullable=True),
        sa.Column('url', sa.String(length=300), nullable=True),
        sa.Column('sort_order', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('is_active', sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column('created_at', sa.DateTime(), nullable=True),
        sa.PrimaryKeyConstraint('id'),
    )


def downgrade():
    op.drop_table('sponsor')
