"""Persistence owned by the spare parts catalog."""

from sqlalchemy import false, BigInteger, CheckConstraint, ForeignKey, Index, Integer, Text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from logentra_server.models import Area, Equipment, Site, User, WorkOrder


class SparesBase(DeclarativeBase):
    pass


class Unit(SparesBase):
    __tablename__ = "spares_units"
    __table_args__ = (
        CheckConstraint("decimals BETWEEN 0 AND 3", name="ck_spares_units_decimals"),
        CheckConstraint("active IN (0, 1)", name="ck_spares_units_active"),
    )
    code: Mapped[str] = mapped_column(Text, primary_key=True)
    label: Mapped[str] = mapped_column(Text)
    decimals: Mapped[int] = mapped_column(Integer)
    active: Mapped[int] = mapped_column(Integer)
    sort_order: Mapped[int] = mapped_column(Integer)
    updated_at: Mapped[str] = mapped_column(Text)


class Part(SparesBase):
    __tablename__ = "spares_parts"
    __table_args__ = (
        CheckConstraint("active IN (0, 1)", name="ck_spares_parts_active"),
        Index("ix_spares_parts_category", "category"),
        Index("ix_spares_parts_active", "active"),
    )
    id: Mapped[str] = mapped_column(Text, primary_key=True)
    part_number: Mapped[str] = mapped_column(Text)
    part_key: Mapped[str] = mapped_column(Text, unique=True)
    name: Mapped[str] = mapped_column(Text)
    description: Mapped[str | None] = mapped_column(Text)
    category: Mapped[str | None] = mapped_column(Text)
    unit_code: Mapped[str] = mapped_column(Text, ForeignKey("spares_units.code", ondelete="RESTRICT"))
    manufacturer: Mapped[str | None] = mapped_column(Text)
    manufacturer_part_number: Mapped[str | None] = mapped_column(Text)
    active: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[str] = mapped_column(Text)
    updated_at: Mapped[str] = mapped_column(Text)


class Storeroom(SparesBase):
    __tablename__ = "spares_storerooms"
    __table_args__ = (
        CheckConstraint("active IN (0, 1)", name="ck_spares_storerooms_active"),
        Index("ix_spares_storerooms_site_id", "site_id"),
    )
    id: Mapped[str] = mapped_column(Text, primary_key=True)
    code: Mapped[str] = mapped_column(Text, unique=True)
    name: Mapped[str] = mapped_column(Text)
    site_id: Mapped[str | None] = mapped_column(Text, ForeignKey(Site.id, ondelete="SET NULL"))
    area_id: Mapped[str | None] = mapped_column(Text, ForeignKey(Area.id, ondelete="SET NULL"))
    active: Mapped[int] = mapped_column(Integer)
    note: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[str] = mapped_column(Text)
    updated_at: Mapped[str] = mapped_column(Text)


class Setting(SparesBase):
    __tablename__ = "spares_settings"
    key: Mapped[str] = mapped_column(Text, primary_key=True)
    value: Mapped[str] = mapped_column(Text)
    updated_at: Mapped[str] = mapped_column(Text)


class StockLevel(SparesBase):
    __tablename__ = "spares_stock_levels"
    __table_args__ = (
        CheckConstraint("min_milli >= 0", name="ck_spares_min"),
        CheckConstraint("reorder_milli >= 0", name="ck_spares_reorder"),
        Index("ix_spares_levels_room", "storeroom_id"),
    )
    part_id: Mapped[str] = mapped_column(ForeignKey(Part.id, ondelete="RESTRICT"), primary_key=True)
    storeroom_id: Mapped[str] = mapped_column(ForeignKey(Storeroom.id, ondelete="RESTRICT"), primary_key=True)
    on_hand_milli: Mapped[int] = mapped_column(BigInteger, server_default="0")
    min_milli: Mapped[int | None]
    reorder_milli: Mapped[int | None]
    updated_at: Mapped[str] = mapped_column(Text)


class Movement(SparesBase):
    __tablename__ = "spares_movements"
    __table_args__ = (
        CheckConstraint(
            "quantity_milli <> 0 AND (kind = 'adjustment' OR "
            "(kind IN ('receipt','return','transfer_in') AND quantity_milli > 0) OR "
            "(kind IN ('issue','transfer_out') AND quantity_milli < 0))",
            name="ck_spares_sign",
        ),
        Index("ix_spares_running", "part_id", "storeroom_id", "id"),
        Index("ix_spares_work_order", "work_order_id"),
        Index("ix_spares_created", "created_at"),
        Index("ix_spares_transfer", "transfer_id"),
        {"sqlite_autoincrement": True},
    )
    id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True
    )
    part_id: Mapped[str] = mapped_column(ForeignKey(Part.id, ondelete="RESTRICT"))
    storeroom_id: Mapped[str] = mapped_column(ForeignKey(Storeroom.id, ondelete="RESTRICT"))
    kind: Mapped[str] = mapped_column(Text)
    quantity_milli: Mapped[int] = mapped_column(BigInteger)
    balance_after_milli: Mapped[int] = mapped_column(BigInteger)
    reason: Mapped[str | None] = mapped_column(Text)
    reference: Mapped[str | None] = mapped_column(Text)
    note: Mapped[str | None] = mapped_column(Text)
    work_order_id: Mapped[str | None] = mapped_column(ForeignKey(WorkOrder.id, ondelete="SET NULL"))
    transfer_id: Mapped[str | None] = mapped_column(Text)
    idempotency_key: Mapped[str | None] = mapped_column(Text, unique=True)
    demo_opening: Mapped[bool] = mapped_column(server_default=false())
    # Distinguish absolute counts from signed adjustments with reason count.
    is_count: Mapped[bool] = mapped_column(server_default=false())
    actor: Mapped[str] = mapped_column(Text)
    user_id: Mapped[str | None] = mapped_column(ForeignKey(User.id, ondelete="SET NULL"))
    created_at: Mapped[str] = mapped_column(Text)


class EquipmentPart(SparesBase):
    __tablename__ = "spares_equipment_parts"
    __table_args__ = (Index("ix_spares_equipment_parts_part_id", "part_id"),)

    equipment_id: Mapped[str] = mapped_column(
        Text, ForeignKey(Equipment.id, ondelete="CASCADE"), primary_key=True
    )
    part_id: Mapped[str] = mapped_column(
        Text, ForeignKey(Part.id, ondelete="RESTRICT"), primary_key=True
    )
    note: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[str] = mapped_column(Text)
    updated_at: Mapped[str] = mapped_column(Text)
