"""Persist the structured facts for room deliveries."""

import sqlalchemy as sa
from alembic import op

revision = "0016_notification_chat"
down_revision = "0015_notification_inbox"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("notification_deliveries", sa.Column("meta", sa.Text(), nullable=True))


def downgrade():
    with op.batch_alter_table("notification_deliveries") as batch:
        batch.drop_column("meta")
