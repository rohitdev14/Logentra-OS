"""Store scheduled digest slots and per-type digest preferences."""

import sqlalchemy as sa
from alembic import op

revision = "0017_notification_digest"
down_revision = "0016_notification_chat"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("notification_deliveries") as batch:
        batch.add_column(sa.Column("digest_slot", sa.Float(), nullable=True))
        batch.create_index("ix_notification_deliveries_digest", ["state", "digest_slot"])
    with op.batch_alter_table("notification_prefs") as batch:
        batch.add_column(sa.Column("mode", sa.Text(), nullable=True))


def downgrade():
    with op.batch_alter_table("notification_prefs") as batch:
        batch.drop_column("mode")
    with op.batch_alter_table("notification_deliveries") as batch:
        batch.drop_index("ix_notification_deliveries_digest")
        batch.drop_column("digest_slot")
