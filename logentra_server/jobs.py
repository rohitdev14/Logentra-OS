"""Ordered startup and cleanup for process jobs."""
from __future__ import annotations

from collections.abc import Callable
from contextlib import ExitStack
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from sqlalchemy.orm import Session, sessionmaker

    from logentra_server.config import Settings


class Job(Protocol):
    def start(self) -> None: ...
    def stop(self) -> None: ...


JobFactory = Callable[["sessionmaker[Session]", "Settings"], Job]


class JobRegistry:
    def __init__(self) -> None:
        self._factories: dict[str, JobFactory] = {}

    def register(self, name: str, factory: JobFactory) -> None:
        if name in self._factories:
            raise ValueError(f"Duplicate job: {name}")
        self._factories[name] = factory

    def start(self, cleanup: ExitStack, session_factory, settings: Settings) -> dict[str, Job]:
        running = {}
        for name, factory in self._factories.items():
            job = factory(session_factory, settings)
            job.start()
            cleanup.callback(job.stop)
            running[name] = job
        return running
