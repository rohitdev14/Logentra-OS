"""Create calendar preventive-maintenance plans and occurrences."""
import sqlalchemy as sa
from alembic import op

revision = "pm_0001"
down_revision = None
branch_labels = ("pm_schedules",)
depends_on = "0012_reading_contract"


def upgrade():
    op.create_table(
        "pm_plans",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("equipment_id", sa.Text(), sa.ForeignKey("equipment.id", ondelete="SET NULL")),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("instructions", sa.Text(), nullable=False),
        sa.Column("template_id", sa.Text(), sa.ForeignKey("templates.id", ondelete="SET NULL")),
        sa.Column("priority", sa.Text(), nullable=False),
        sa.Column("assignee_id", sa.Text(), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("interval_count", sa.Integer(), nullable=False),
        sa.Column("interval_unit", sa.Text(), nullable=False),
        sa.Column("recurrence", sa.Text(), nullable=False),
        sa.Column("lead_days", sa.Integer(), nullable=False),
        sa.Column("next_due_at", sa.Text(), nullable=False),
        sa.Column("anchor_local", sa.Text(), nullable=False),
        sa.Column("active", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.Text(), nullable=False),
        sa.Column("updated_at", sa.Text(), nullable=False),
        sa.CheckConstraint("interval_count >= 1", name="ck_pm_plan_interval_count"),
        sa.CheckConstraint("interval_unit IN ('day', 'week', 'month')", name="ck_pm_plan_interval_unit"),
        sa.CheckConstraint("recurrence IN ('fixed', 'floating')", name="ck_pm_plan_recurrence"),
        sa.CheckConstraint("priority IN ('low', 'medium', 'high', 'urgent')", name="ck_pm_plan_priority"),
        sa.CheckConstraint("lead_days >= 0", name="ck_pm_plan_lead_days"),
        sa.CheckConstraint("active IN (0, 1)", name="ck_pm_plan_active"),
    )
    op.create_index("ix_pm_plans_active_due", "pm_plans", ["active", "next_due_at"])
    op.create_index("ix_pm_plans_equipment", "pm_plans", ["equipment_id"])
    op.create_table(
        "pm_occurrences",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("plan_id", sa.Text(), sa.ForeignKey("pm_plans.id", ondelete="CASCADE"), nullable=False),
        sa.Column("due_at", sa.Text(), nullable=False),
        sa.Column("work_order_id", sa.Text(), sa.ForeignKey("work_orders.id", ondelete="SET NULL")),
        sa.Column("status", sa.Text(), nullable=False),
        sa.UniqueConstraint("plan_id", "due_at", name="uq_pm_occurrence_plan_due"),
        sa.UniqueConstraint("work_order_id", name="uq_pm_occurrence_work_order"),
        sa.CheckConstraint("status IN ('scheduled', 'open', 'done', 'skipped')", name="ck_pm_occurrence_status"),
    )
    op.create_index("ix_pm_occurrences_due", "pm_occurrences", ["due_at"])


def downgrade():
    op.drop_table("pm_occurrences")
    op.drop_table("pm_plans")
