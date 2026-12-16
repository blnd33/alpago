"""no cancel requests: keep any waiting cancellation request as a confirmed booking

The Cancel requests page is gone (cancel requests only came from the Tapane sync,
which was removed). Staff cancel bookings directly, so a booking still marked
"cancellation requested" goes back to confirmed and keeps its slot.

Revision ID: 7c1e0a4d2b90
Revises: 563221a2d520
Create Date: 2026-12-16 12:00:00

"""
from alembic import op


# revision identifiers, used by Alembic.
revision = '7c1e0a4d2b90'
down_revision = '563221a2d520'
branch_labels = None
depends_on = None


def upgrade():
    op.execute("UPDATE booking SET status = 'confirmed' WHERE status = 'pending_cancel'")


def downgrade():
    # The original "cancellation requested" marks cannot be told apart afterwards.
    pass
