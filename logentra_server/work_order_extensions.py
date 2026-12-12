"""Contracts for module-owned work-order data and transition requirements."""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal, TYPE_CHECKING

if TYPE_CHECKING:
    from sqlalchemy.orm import Session

    from logentra_server.auth import Principal
    from logentra_server.models import WorkOrder


@dataclass(frozen=True, slots=True)
class Requirement:
    code: str
    message: str
    panel: str | None = None


@dataclass(frozen=True, slots=True)
class Transition:
    from_status: str
    to_status: str
    forced: bool = False


@dataclass(frozen=True, slots=True)
class WorkOrderExtension:
    key: str
    title: str
    permission: str
    host: Literal["work_order"] = "work_order"
    panel: bool = True
    applies: Callable[[WorkOrder], bool] | None = None
    guard: Callable[[Session, WorkOrder, Transition, Principal | None], Sequence[Requirement]] | None = None
    payload: Callable[[Session, Sequence[WorkOrder]], Mapping[str, Any]] | None = None


class WorkOrderBlocked(Exception):
    def __init__(self, status: str, requirements: Sequence[Requirement]):
        super().__init__(f"This work order cannot move to {status} yet.")
        self.requirements = tuple(requirements)


def registered():
    from logentra_server import modules

    return tuple((manifest.name, ext) for manifest in modules.current() for ext in manifest.work_order_extensions)


def check_guards(db, order, transition, principal=None):
    requirements = {}
    for _, ext in registered():
        if ext.guard is not None and (ext.applies is None or ext.applies(order)):
            for requirement in ext.guard(db, order, transition, principal):
                requirements.setdefault(requirement.code, requirement)
    if requirements:
        raise WorkOrderBlocked(transition.to_status, tuple(requirements.values()))


def payloads(db, orders, principal=None):
    orders = tuple(orders)
    result = {order.id: {} for order in orders}
    for _, ext in registered():
        if (principal is not None and not principal.can(ext.permission)) or (not ext.panel and ext.payload is None):
            continue
        applicable = [order for order in orders if ext.applies is None or ext.applies(order)]
        if not applicable:
            continue
        values = ext.payload(db, applicable) if ext.payload is not None else {}
        if not isinstance(values, Mapping):
            raise TypeError("Work order extension payload must be a mapping")
        for order in applicable:
            value = values.get(order.id, {})
            try:
                json.dumps(value, allow_nan=False)
            except (TypeError, ValueError) as exc:
                raise TypeError("Work order extension payload must be JSON-serializable") from exc
            result[order.id][ext.key] = value
    return result


def panels(principal):
    from logentra_server import modules

    return [
        {"name": manifest.name, "key": ext.key, "title": ext.title, "permission": ext.permission,
         "script": f"{manifest.assets_prefix}/{manifest.script}"}
        for manifest in modules.current() for ext in manifest.work_order_extensions
        if ext.panel and principal.can(ext.permission)
    ]
