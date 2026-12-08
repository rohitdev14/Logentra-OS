"""Remember the first calendar overdue notice and silence existing overdue work."""

from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import sqlalchemy as sa
from alembic import op

from logentra_server.modules.pm_schedules import schedule
from logentra_server.workorders import OPENISH

revision = "pm_0003_overdue_notice"
down_revision = "pm_0002"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("pm_occurrences", sa.Column("overdue_notified_at", sa.Text()))
    connection = op.get_bind()
    now = datetime.now(UTC)
    timezone = op.get_context().config.attributes.get("install_timezone") or "UTC"
    candidates = connection.execute(sa.text("""
        SELECT o.id, o.due_at, s.timezone
        FROM pm_occurrences AS o
        JOIN pm_plans AS p ON p.id = o.plan_id
        JOIN work_orders AS w ON w.id = o.work_order_id
        JOIN equipment AS e ON e.id = p.equipment_id
        LEFT JOIN sites AS s ON s.id = e.site_id
        WHERE o.status = 'open' AND p.trigger = 'calendar' AND w.status IN :openish
    """).bindparams(sa.bindparam("openish", expanding=True)), {"openish": OPENISH})
    updates = [{"id": row.id, "at": schedule.utc_text(now)} for row in candidates
               if schedule.date_passed(row.due_at, now, ZoneInfo(row.timezone or timezone))]
    if updates:
        connection.execute(sa.text("""
            UPDATE pm_occurrences SET overdue_notified_at = :at WHERE id = :id
        """), updates)
    pending = sa.text("status = 'open' AND overdue_notified_at IS NULL")
    op.create_index("ix_pm_occurrences_overdue_unnotified", "pm_occurrences", ["due_at"],
                    sqlite_where=pending, postgresql_where=pending)


def downgrade():
    op.drop_index("ix_pm_occurrences_overdue_unnotified", table_name="pm_occurrences")
    with op.batch_alter_table("pm_occurrences") as batch:
        batch.drop_column("overdue_notified_at")
