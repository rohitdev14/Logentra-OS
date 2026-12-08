"""Store per-user inbox items and register the built-in inbox channel."""

import sqlalchemy as sa
from alembic import op

revision = "0015_notification_inbox"
down_revision = "0014_notifications"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "notification_inbox",
        sa.Column("id", sa.Text, primary_key=True),
        sa.Column("user_id", sa.Text, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("delivery_id", sa.Text, sa.ForeignKey("notification_deliveries.id", ondelete="SET NULL")),
        sa.Column("type_key", sa.Text, nullable=False),
        sa.Column("severity", sa.Text, nullable=False, server_default="info"),
        sa.Column("title", sa.Text, nullable=False),
        sa.Column("body", sa.Text, nullable=False),
        sa.Column("link_path", sa.Text, nullable=False),
        sa.Column("site_id", sa.Text),
        sa.Column("area_id", sa.Text),
        sa.Column("dedupe_key", sa.Text, nullable=False),
        sa.Column("created_at", sa.Float, nullable=False),
        sa.Column("read_at", sa.Float),
        sa.Column("archived_at", sa.Float),
    )
    op.create_index("ix_notification_inbox_user_state", "notification_inbox",
                    ["user_id", "archived_at", "read_at", "created_at"])
    op.execute(sa.text("""
        INSERT INTO notification_channels (id, kind, name, enabled, config, secret)
        VALUES ('nch_inbox', 'inbox', 'In-app inbox', 1, '{}', '')
        ON CONFLICT (id) DO NOTHING
    """))


def downgrade():
    op.drop_index("ix_notification_inbox_user_state", table_name="notification_inbox")
    op.drop_table("notification_inbox")
    op.execute(sa.text("""
        DELETE FROM notification_channels WHERE id = 'nch_inbox'
        AND NOT EXISTS (SELECT 1 FROM notification_rules WHERE channel_id = 'nch_inbox')
    """))
