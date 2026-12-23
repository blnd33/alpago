"""Coach profile pages: title, years of experience, levels, languages, specialties, Instagram, packages

Revision ID: c4e8a2f1d7b3
Revises: b7d1f4a9c2e6
Create Date: 2026-12-23 10:00:00
"""
from alembic import op
import sqlalchemy as sa

revision = 'c4e8a2f1d7b3'
down_revision = 'b7d1f4a9c2e6'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('coach', schema=None) as batch_op:
        batch_op.add_column(sa.Column('title', sa.String(length=80), nullable=True))
        batch_op.add_column(sa.Column('years_experience', sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column('levels', sa.String(length=60), nullable=True))
        batch_op.add_column(sa.Column('languages', sa.String(length=120), nullable=True))
        batch_op.add_column(sa.Column('specialties', sa.Text(), nullable=True))
        batch_op.add_column(sa.Column('instagram', sa.String(length=60), nullable=True))
        batch_op.add_column(sa.Column('packages', sa.Text(), nullable=True))


def downgrade():
    with op.batch_alter_table('coach', schema=None) as batch_op:
        for col in ('packages', 'instagram', 'specialties', 'languages', 'levels', 'years_experience', 'title'):
            batch_op.drop_column(col)
