"""Built-in notification channel persisted inside the fan-out transaction."""

from urllib.parse import urlsplit

from sqlalchemy import Float, ForeignKey, Index, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from logentra_server.models import Base

from .models import Delivery
from .types import NotificationChannel

CHANNEL_ID = "nch_inbox"


class InboxItem(Base):
    __tablename__ = "notification_inbox"
    __table_args__ = (Index("ix_notification_inbox_user_state", "user_id", "archived_at", "read_at", "created_at"),)

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    user_id: Mapped[str] = mapped_column(Text, ForeignKey("users.id", ondelete="CASCADE"))
    delivery_id: Mapped[str | None] = mapped_column(Text, ForeignKey("notification_deliveries.id", ondelete="SET NULL"))
    type_key: Mapped[str] = mapped_column(Text)
    severity: Mapped[str] = mapped_column(Text, server_default="info")
    title: Mapped[str] = mapped_column(Text)
    body: Mapped[str] = mapped_column(Text)
    link_path: Mapped[str] = mapped_column(Text)
    site_id: Mapped[str | None] = mapped_column(Text)
    area_id: Mapped[str | None] = mapped_column(Text)
    dedupe_key: Mapped[str] = mapped_column(Text)
    created_at: Mapped[float] = mapped_column(Float)
    read_at: Mapped[float | None] = mapped_column(Float)
    archived_at: Mapped[float | None] = mapped_column(Float)
    delivery: Mapped[Delivery | None] = relationship()


def add_item(db, delivery, user, draft, message):
    path = draft.link_path
    # Keep only local links. The browser separately checks the view and permission.
    if not path.startswith("/") or path.startswith("//") or "\\" in path or urlsplit(path).netloc:
        path = ""
    db.add(InboxItem(id=delivery.id, user_id=user.id, delivery=delivery, type_key=delivery.type_key,
                     severity=draft.severity, title=message.subject, body="\n".join(draft.facts), link_path=path,
                     site_id=draft.site_id, area_id=draft.area_id, dedupe_key=draft.dedupe_key,
                     created_at=delivery.created_at))


def no_send(_config, _secret, _target, _message):
    """Inline deliveries are already complete."""


INBOX = NotificationChannel("inbox", "In-app inbox", (), dict, lambda user: f"inbox:{user.id}", no_send,
                            inline=add_item)
