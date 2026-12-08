"""Tables owned by the preventive-maintenance module."""

from sqlalchemy import CheckConstraint, Float, ForeignKey, Index, Integer, Text, UniqueConstraint, text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

from logentra_server.models import Equipment, Reading, Template, User, WorkOrder


class PMBase(DeclarativeBase):
    pass


CALENDAR_FIELDS = ("interval_count", "interval_unit", "recurrence", "lead_days", "next_due_at", "anchor_local")
METER_FIELDS = ("meter_parameter", "meter_interval", "meter_next_due", "meter_lead", "meter_rollover", "meter_last")
TRIGGER_CHECK = (
    "(trigger = 'calendar' AND " + " AND ".join(f"{key} IS NOT NULL" for key in CALENDAR_FIELDS)
    + " AND " + " AND ".join(f"{key} IS NULL" for key in METER_FIELDS)
    + ") OR (trigger = 'meter' AND " + " AND ".join(f"{key} IS NULL" for key in CALENDAR_FIELDS)
    + " AND meter_parameter IS NOT NULL AND meter_interval IS NOT NULL AND meter_interval > 0"
    + " AND meter_next_due IS NOT NULL AND meter_lead IS NOT NULL AND meter_lead >= 0"
    + " AND (meter_rollover IS NULL OR meter_rollover > 0))"
)


class Plan(PMBase):
    __tablename__ = "pm_plans"
    __table_args__ = (
        CheckConstraint("interval_count >= 1", name="ck_pm_plan_interval_count"),
        CheckConstraint("interval_unit IN ('day', 'week', 'month')", name="ck_pm_plan_interval_unit"),
        CheckConstraint("recurrence IN ('fixed', 'floating')", name="ck_pm_plan_recurrence"),
        CheckConstraint("priority IN ('low', 'medium', 'high', 'urgent')", name="ck_pm_plan_priority"),
        CheckConstraint("lead_days >= 0", name="ck_pm_plan_lead_days"),
        CheckConstraint("active IN (0, 1)", name="ck_pm_plan_active"),
        CheckConstraint(TRIGGER_CHECK, name="ck_pm_plan_trigger"),
        Index("ix_pm_plans_active_due", "active", "next_due_at"),
        Index("ix_pm_plans_equipment", "equipment_id"),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    equipment_id: Mapped[str | None] = mapped_column(ForeignKey(Equipment.id, ondelete="SET NULL"))
    title: Mapped[str] = mapped_column(Text)
    instructions: Mapped[str] = mapped_column(Text)
    template_id: Mapped[str | None] = mapped_column(ForeignKey(Template.id, ondelete="SET NULL"))
    priority: Mapped[str] = mapped_column(Text)
    assignee_id: Mapped[str | None] = mapped_column(ForeignKey(User.id, ondelete="SET NULL"))
    interval_count: Mapped[int | None] = mapped_column(Integer)
    interval_unit: Mapped[str | None] = mapped_column(Text)
    recurrence: Mapped[str | None] = mapped_column(Text)
    lead_days: Mapped[int | None] = mapped_column(Integer)
    next_due_at: Mapped[str | None] = mapped_column(Text)
    anchor_local: Mapped[str | None] = mapped_column(Text)
    trigger: Mapped[str] = mapped_column(Text, server_default="calendar")
    meter_parameter: Mapped[str | None] = mapped_column(Text)
    meter_interval: Mapped[float | None] = mapped_column(Float)
    meter_next_due: Mapped[float | None] = mapped_column(Float)
    meter_lead: Mapped[float | None] = mapped_column(Float)
    meter_rollover: Mapped[float | None] = mapped_column(Float)
    meter_last: Mapped[float | None] = mapped_column(Float)
    active: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[str] = mapped_column(Text)
    updated_at: Mapped[str] = mapped_column(Text)
    equipment: Mapped[Equipment | None] = relationship(Equipment)


class Occurrence(PMBase):
    __tablename__ = "pm_occurrences"
    __table_args__ = (
        UniqueConstraint("plan_id", "due_at", name="uq_pm_occurrence_plan_due"),
        UniqueConstraint("work_order_id", name="uq_pm_occurrence_work_order"),
        CheckConstraint("status IN ('scheduled', 'open', 'done', 'skipped')", name="ck_pm_occurrence_status"),
        Index("ix_pm_occurrences_due", "due_at"),
        Index("ix_pm_occurrences_overdue_unnotified", "due_at",
              sqlite_where=text("status = 'open' AND overdue_notified_at IS NULL"),
              postgresql_where=text("status = 'open' AND overdue_notified_at IS NULL")),
        Index("uq_pm_occurrence_plan_meter", "plan_id", "due_meter", unique=True,
              sqlite_where=text("due_meter IS NOT NULL"), postgresql_where=text("due_meter IS NOT NULL")),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    plan_id: Mapped[str] = mapped_column(ForeignKey(Plan.id, ondelete="CASCADE"))
    due_at: Mapped[str] = mapped_column(Text)
    due_meter: Mapped[float | None] = mapped_column(Float)
    reading_id: Mapped[str | None] = mapped_column(ForeignKey(Reading.id, ondelete="SET NULL"))
    overdue_notified_at: Mapped[str | None] = mapped_column(Text)
    work_order_id: Mapped[str | None] = mapped_column(ForeignKey(WorkOrder.id, ondelete="SET NULL"))
    status: Mapped[str] = mapped_column(Text)
