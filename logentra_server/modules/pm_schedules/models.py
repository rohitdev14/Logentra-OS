"""Tables owned by the preventive-maintenance module."""

from sqlalchemy import CheckConstraint, ForeignKey, Index, Integer, Text, UniqueConstraint
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

from logentra_server.models import Equipment, Template, User, WorkOrder


class PMBase(DeclarativeBase):
    pass


class Plan(PMBase):
    __tablename__ = "pm_plans"
    __table_args__ = (
        CheckConstraint("interval_count >= 1", name="ck_pm_plan_interval_count"),
        CheckConstraint("interval_unit IN ('day', 'week', 'month')", name="ck_pm_plan_interval_unit"),
        CheckConstraint("recurrence IN ('fixed', 'floating')", name="ck_pm_plan_recurrence"),
        CheckConstraint("priority IN ('low', 'medium', 'high', 'urgent')", name="ck_pm_plan_priority"),
        CheckConstraint("lead_days >= 0", name="ck_pm_plan_lead_days"),
        CheckConstraint("active IN (0, 1)", name="ck_pm_plan_active"),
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
    interval_count: Mapped[int] = mapped_column(Integer)
    interval_unit: Mapped[str] = mapped_column(Text)
    recurrence: Mapped[str] = mapped_column(Text)
    lead_days: Mapped[int] = mapped_column(Integer)
    next_due_at: Mapped[str] = mapped_column(Text)
    anchor_local: Mapped[str] = mapped_column(Text)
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
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    plan_id: Mapped[str] = mapped_column(ForeignKey(Plan.id, ondelete="CASCADE"))
    due_at: Mapped[str] = mapped_column(Text)
    work_order_id: Mapped[str | None] = mapped_column(ForeignKey(WorkOrder.id, ondelete="SET NULL"))
    status: Mapped[str] = mapped_column(Text)
