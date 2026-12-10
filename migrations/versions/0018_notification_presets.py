"""Identify rules created by notification presets."""

import sqlalchemy as sa
from alembic import op

revision = "0018_notification_presets"
down_revision = "0017_notification_digest"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("notification_rules") as batch:
        batch.add_column(sa.Column("preset_key", sa.Text(), nullable=True))
        batch.create_index("ix_notification_rules_preset", ["preset_key"])


def downgrade():
    with op.batch_alter_table("notification_rules") as batch:
        batch.drop_index("ix_notification_rules_preset")
        batch.drop_column("preset_key")
