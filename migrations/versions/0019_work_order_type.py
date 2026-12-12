"""Classify work orders and backfill preventive orders created by PM."""

import sqlalchemy as sa
from alembic import op

revision = "0019_work_order_type"
down_revision = "0018_notification_presets"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("work_orders") as batch:
        batch.add_column(sa.Column("work_type", sa.Text(), nullable=False, server_default="corrective"))
        batch.create_index("ix_work_orders_type_status", ["work_type", "status"])
    op.execute("UPDATE work_orders SET work_type = 'preventive' WHERE source = 'pm'")


def downgrade():
    with op.batch_alter_table("work_orders") as batch:
        batch.drop_index("ix_work_orders_type_status")
        batch.drop_column("work_type")
