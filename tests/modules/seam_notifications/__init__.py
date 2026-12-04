"""Test-only notification extension."""

from logentra_server.domain_events import ReadingsRecorded
from logentra_server.modules import ModuleManifest
from logentra_server.notifications import Draft, NotificationChannel, NotificationType


def build(_db, event):
    if not event.reading_ids:
        raise ValueError("Synthetic notification failure")
    return Draft("Northbrook reading", ("Equipment: P-101",), event.reading_ids[0])


def send(_config, _secret, _target, _message):
    return None


MANIFEST = ModuleManifest(
    name="seam_notifications",
    notification_types=(NotificationType("sample.notice", "Northbrook reading", "seam_notifications",
                                         (ReadingsRecorded,), "readings.read", build),),
    notification_channels=(NotificationChannel("fake", "Test channel", (), dict,
                                                lambda user: user.username, send),),
)
