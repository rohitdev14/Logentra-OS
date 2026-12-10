"""Persistence for notification settings and the independent delivery queue."""

from sqlalchemy import Float, ForeignKey, Index, Integer, Text
from sqlalchemy.orm import Mapped, mapped_column

from logentra_server.models import Base


class Channel(Base):
    __tablename__ = "notification_channels"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    name: Mapped[str] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(Text)
    enabled: Mapped[int] = mapped_column(Integer, default=1)
    config: Mapped[str] = mapped_column(Text)
    secret: Mapped[str] = mapped_column(Text, default="")
    last_test_at: Mapped[float | None] = mapped_column(Float)


class Rule(Base):
    __tablename__ = "notification_rules"
    __table_args__ = (Index("ix_notification_rules_preset", "preset_key"),)

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    type_key: Mapped[str] = mapped_column(Text)
    channel_id: Mapped[str] = mapped_column(Text, ForeignKey("notification_channels.id", ondelete="RESTRICT"), index=True)
    audience: Mapped[str] = mapped_column(Text)
    target: Mapped[str] = mapped_column(Text)
    site_id: Mapped[str | None] = mapped_column(Text, ForeignKey("sites.id", ondelete="RESTRICT"))
    area_id: Mapped[str | None] = mapped_column(Text, ForeignKey("areas.id", ondelete="RESTRICT"))
    enabled: Mapped[int] = mapped_column(Integer, default=1)
    throttle_seconds: Mapped[int | None] = mapped_column(Integer)
    mode: Mapped[str] = mapped_column(Text, server_default="immediate")
    preset_key: Mapped[str | None] = mapped_column(Text)


class Preference(Base):
    __tablename__ = "notification_prefs"

    user_id: Mapped[str] = mapped_column(Text, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    type_key: Mapped[str] = mapped_column(Text, primary_key=True)
    disabled: Mapped[int] = mapped_column(Integer)
    mode: Mapped[str | None] = mapped_column(Text)


class Delivery(Base):
    __tablename__ = "notification_deliveries"
    __table_args__ = (
        Index("ix_notification_deliveries_digest", "state", "digest_slot"),
        Index("ix_notification_deliveries_queue", "state", "available_at"),
        Index("ix_notification_deliveries_dedupe", "dedupe_key", "created_at"),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    rule_id: Mapped[str | None] = mapped_column(Text, ForeignKey("notification_rules.id", ondelete="SET NULL"))
    channel_id: Mapped[str | None] = mapped_column(Text, ForeignKey("notification_channels.id", ondelete="SET NULL"))
    user_id: Mapped[str | None] = mapped_column(Text, ForeignKey("users.id", ondelete="SET NULL"))
    site_id: Mapped[str | None] = mapped_column(Text)
    area_id: Mapped[str | None] = mapped_column(Text)
    type_key: Mapped[str] = mapped_column(Text)
    target: Mapped[str] = mapped_column(Text)
    subject: Mapped[str] = mapped_column(Text)
    body: Mapped[str] = mapped_column(Text)
    html: Mapped[str] = mapped_column(Text)
    meta: Mapped[str | None] = mapped_column(Text)
    dedupe_key: Mapped[str] = mapped_column(Text)
    state: Mapped[str] = mapped_column(Text)
    error: Mapped[str | None] = mapped_column(Text)
    claim_token: Mapped[str | None] = mapped_column(Text)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    replays: Mapped[int] = mapped_column(Integer, default=0)
    suppressed_count: Mapped[int] = mapped_column(Integer, default=0)
    available_at: Mapped[float | None] = mapped_column(Float)
    created_at: Mapped[float] = mapped_column(Float)
    digest_slot: Mapped[float | None] = mapped_column(Float)
    finished_at: Mapped[float | None] = mapped_column(Float)
