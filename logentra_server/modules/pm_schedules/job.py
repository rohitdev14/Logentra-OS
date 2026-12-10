"""Run the calendar generator in the configured background worker."""

import logging
from threading import Event, Thread

from .service import generate, notify_overdue


class PMWorker:
    def __init__(self, session_factory, settings, interval=60):
        self.session_factory = session_factory
        self.interval = interval
        self.demo_mode = settings.demo_mode
        self.stop_event = Event()
        self.thread = Thread(target=self.run, name="pm-schedules", daemon=True)

    def start(self):
        self.thread.start()

    def stop(self):
        self.stop_event.set()
        self.thread.join(timeout=5)

    def run(self):
        # Wait one tick so startup and demo seeding can complete first.
        while not self.stop_event.wait(self.interval):
            try:
                generate(self.session_factory)
            except Exception:
                logging.getLogger(__name__).exception("PM schedule generation failed")
            if not self.demo_mode:
                try:
                    notify_overdue(self.session_factory)
                except Exception:
                    logging.getLogger(__name__).exception("PM overdue notification check failed")
