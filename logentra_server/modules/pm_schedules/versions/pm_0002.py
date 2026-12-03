"""Add mutually exclusive calendar and meter PM schedules."""
import sqlalchemy as sa
from alembic import op

revision = "pm_0002"
down_revision = "pm_0001"
branch_labels = None
depends_on = None

CALENDAR = ("interval_count", "interval_unit", "recurrence", "lead_days", "next_due_at", "anchor_local")
METERS = ("meter_parameter", "meter_interval", "meter_next_due", "meter_lead", "meter_rollover", "meter_last")
TRIGGER_CHECK = (
    "(trigger = 'calendar' AND " + " AND ".join(f"{key} IS NOT NULL" for key in CALENDAR)
    + " AND " + " AND ".join(f"{key} IS NULL" for key in METERS)
    + ") OR (trigger = 'meter' AND " + " AND ".join(f"{key} IS NULL" for key in CALENDAR)
    + " AND meter_parameter IS NOT NULL AND meter_interval IS NOT NULL AND meter_interval > 0"
    + " AND meter_next_due IS NOT NULL AND meter_lead IS NOT NULL AND meter_lead >= 0"
    + " AND (meter_rollover IS NULL OR meter_rollover > 0))"
)


def upgrade():
    with op.batch_alter_table("pm_plans") as batch:
        batch.add_column(sa.Column("trigger", sa.Text(), nullable=False, server_default="calendar"))
        batch.add_column(sa.Column("meter_parameter", sa.Text()))
        for key in METERS[1:]:
            batch.add_column(sa.Column(key, sa.Float()))
        for key in CALENDAR:
            batch.alter_column(key, nullable=True)
        batch.create_check_constraint("ck_pm_plan_trigger", TRIGGER_CHECK)
    with op.batch_alter_table("pm_occurrences") as batch:
        batch.add_column(sa.Column("due_meter", sa.Float()))
        batch.add_column(sa.Column("reading_id", sa.Text()))
        batch.create_foreign_key("fk_pm_occurrences_reading", "readings", ["reading_id"], ["id"], ondelete="SET NULL")
    present = sa.text("due_meter IS NOT NULL")
    op.create_index("uq_pm_occurrence_plan_meter", "pm_occurrences", ["plan_id", "due_meter"],
                    unique=True, sqlite_where=present, postgresql_where=present)


def downgrade():
    op.execute("DELETE FROM pm_occurrences WHERE plan_id IN (SELECT id FROM pm_plans WHERE trigger = 'meter')")
    op.execute("DELETE FROM pm_plans WHERE trigger = 'meter'")
    op.drop_index("uq_pm_occurrence_plan_meter", table_name="pm_occurrences")
    with op.batch_alter_table("pm_occurrences") as batch:
        batch.drop_constraint("fk_pm_occurrences_reading", type_="foreignkey")
        batch.drop_column("reading_id")
        batch.drop_column("due_meter")
    with op.batch_alter_table("pm_plans") as batch:
        batch.drop_constraint("ck_pm_plan_trigger", type_="check")
        for key in (*METERS, "trigger"):
            batch.drop_column(key)
        for key in CALENDAR:
            batch.alter_column(key, nullable=False)
