"""Persistence owned by the failure-code library."""

from sqlalchemy import CheckConstraint, ForeignKey, Index, Integer, Text, UniqueConstraint
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from logentra_server.models import User, WorkOrder


class RelBase(DeclarativeBase):
    pass


class Dimension(RelBase):
    __tablename__ = "rel_dimensions"
    __table_args__ = (
        CheckConstraint("required IN (0, 1)", name="ck_rel_dimensions_required"),
        CheckConstraint("active IN (0, 1)", name="ck_rel_dimensions_active"),
    )

    key: Mapped[str] = mapped_column(Text, primary_key=True)
    label: Mapped[str] = mapped_column(Text)
    required: Mapped[int] = mapped_column(Integer)
    sort_order: Mapped[int] = mapped_column(Integer)
    active: Mapped[int] = mapped_column(Integer)
    updated_at: Mapped[str] = mapped_column(Text)


class Code(RelBase):
    __tablename__ = "rel_codes"
    __table_args__ = (
        UniqueConstraint("dimension_key", "code", name="uq_rel_codes_dimension_code"),
        CheckConstraint("active IN (0, 1)", name="ck_rel_codes_active"),
        Index("ix_rel_codes_tree", "dimension_key", "parent_id", "sort_order"),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    dimension_key: Mapped[str] = mapped_column(ForeignKey("rel_dimensions.key", ondelete="RESTRICT"))
    parent_id: Mapped[str | None] = mapped_column(ForeignKey("rel_codes.id", ondelete="RESTRICT"))
    code: Mapped[str] = mapped_column(Text)
    label: Mapped[str] = mapped_column(Text)
    equipment_category: Mapped[str | None] = mapped_column(Text)
    active: Mapped[int] = mapped_column(Integer)
    sort_order: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[str] = mapped_column(Text)
    updated_at: Mapped[str] = mapped_column(Text)


class Setting(RelBase):
    __tablename__ = "rel_settings"

    key: Mapped[str] = mapped_column(Text, primary_key=True)
    value: Mapped[str] = mapped_column(Text)
    updated_at: Mapped[str] = mapped_column(Text)


class Failure(RelBase):
    __tablename__ = "rel_work_order_failures"
    __table_args__ = (
        CheckConstraint("is_failure IN (0, 1)", name="ck_rel_work_order_failures_answer"),
        CheckConstraint("kind IN ('failure', 'planned')", name="ck_rel_work_order_failures_kind"),
    )

    work_order_id: Mapped[str] = mapped_column(ForeignKey(WorkOrder.id, ondelete="CASCADE"), primary_key=True)
    is_failure: Mapped[int | None] = mapped_column(Integer)
    failed_at: Mapped[str | None] = mapped_column(Text, index=True)
    restored_at: Mapped[str | None] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(Text, server_default="failure")
    note: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[str] = mapped_column(Text)
    updated_at: Mapped[str] = mapped_column(Text)
    updated_by_id: Mapped[str | None] = mapped_column(ForeignKey(User.id, ondelete="SET NULL"))


class FailureCode(RelBase):
    __tablename__ = "rel_failure_codes"

    work_order_id: Mapped[str] = mapped_column(ForeignKey(Failure.work_order_id, ondelete="CASCADE"), primary_key=True)
    dimension_key: Mapped[str] = mapped_column(ForeignKey(Dimension.key, ondelete="RESTRICT"), primary_key=True)
    code_id: Mapped[str] = mapped_column(ForeignKey(Code.id, ondelete="RESTRICT"), index=True)
