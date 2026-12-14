"""Persistence owned by the spare parts catalog."""

from sqlalchemy import CheckConstraint, ForeignKey, Index, Integer, Text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from logentra_server.models import Area, Site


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
