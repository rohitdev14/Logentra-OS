"""Add notification channels, rules, preferences and delivery history."""

import sqlalchemy as sa
from alembic import op

revision = "0014_notifications"
down_revision = "0013_must_change_password"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "notification_channels",
        sa.Column("id", sa.Text, primary_key=True),
        sa.Column("name", sa.Text, nullable=False),
        sa.Column("kind", sa.Text, nullable=False),
        sa.Column("enabled", sa.Integer, nullable=False),
        sa.Column("config", sa.Text, nullable=False),
        sa.Column("secret", sa.Text, nullable=False),
        sa.Column("last_test_at", sa.Float),
    )
    op.create_table(
        "notification_rules",
        sa.Column("id", sa.Text, primary_key=True),
        sa.Column("type_key", sa.Text, nullable=False),
        sa.Column("channel_id", sa.Text, sa.ForeignKey("notification_channels.id", ondelete="RESTRICT"), nullable=False, index=True),
        sa.Column("audience", sa.Text, nullable=False),
        sa.Column("target", sa.Text, nullable=False),
        sa.Column("site_id", sa.Text, sa.ForeignKey("sites.id", ondelete="RESTRICT")),
        sa.Column("area_id", sa.Text, sa.ForeignKey("areas.id", ondelete="RESTRICT")),
        sa.Column("enabled", sa.Integer, nullable=False),
        sa.Column("throttle_seconds", sa.Integer),
        sa.Column("mode", sa.Text, nullable=False, server_default="immediate"),
    )
    op.create_table(
        "notification_prefs",
        sa.Column("user_id", sa.Text, sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("type_key", sa.Text, primary_key=True),
        sa.Column("disabled", sa.Integer, nullable=False),
    )
    op.create_table(
        "notification_deliveries",
        sa.Column("id", sa.Text, primary_key=True),
        sa.Column("rule_id", sa.Text, sa.ForeignKey("notification_rules.id", ondelete="SET NULL")),
        sa.Column("channel_id", sa.Text, sa.ForeignKey("notification_channels.id", ondelete="SET NULL")),
        sa.Column("user_id", sa.Text, sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("site_id", sa.Text),
        sa.Column("area_id", sa.Text),
        sa.Column("type_key", sa.Text, nullable=False),
        sa.Column("target", sa.Text, nullable=False),
        sa.Column("subject", sa.Text, nullable=False),
        sa.Column("body", sa.Text, nullable=False),
        sa.Column("html", sa.Text, nullable=False),
        sa.Column("dedupe_key", sa.Text, nullable=False),
        sa.Column("state", sa.Text, nullable=False),
        sa.Column("error", sa.Text),
        sa.Column("claim_token", sa.Text),
        sa.Column("attempts", sa.Integer, nullable=False),
        sa.Column("replays", sa.Integer, nullable=False),
        sa.Column("suppressed_count", sa.Integer, nullable=False),
        sa.Column("available_at", sa.Float),
        sa.Column("created_at", sa.Float, nullable=False),
        sa.Column("finished_at", sa.Float),
    )
    op.create_index("ix_notification_deliveries_queue", "notification_deliveries", ["state", "available_at"])
    op.create_index("ix_notification_deliveries_dedupe", "notification_deliveries", ["dedupe_key", "created_at"])


def downgrade():
    for table in ("notification_deliveries", "notification_prefs", "notification_rules", "notification_channels"):
        op.drop_table(table)
