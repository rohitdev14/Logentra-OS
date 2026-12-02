"""Scoped HTTP endpoints for calendar PM."""

from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator
from sqlalchemy import func, or_

from logentra_server import authz, sitetime
from logentra_server.models import Equipment, Template, User, WorkOrder
from logentra_server.utils import uid

from . import schedule, service
from .models import Occurrence, Plan

Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Units = Literal["day", "week", "month"]
Recurrence = Literal["fixed", "floating"]
Priority = Literal["low", "medium", "high", "urgent"]
Interval = Annotated[int, Field(ge=1, le=3650)]
Lead = Annotated[int, Field(ge=0, le=3650)]


class PlanInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    equipment_id: str = Field(min_length=1)
    title: Title
    instructions: str = Field(default="", max_length=10000)
    template_id: str | None = None
    priority: Priority = "medium"
    assignee_id: str | None = None
    interval_count: Interval
    interval_unit: Units
    recurrence: Recurrence
    lead_days: Lead = 0
    next_due_at: str
    active: bool = True


class PlanPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: Title | None = None
    instructions: str | None = Field(default=None, max_length=10000)
    template_id: str | None = None
    priority: Priority | None = None
    assignee_id: str | None = None
    interval_count: Interval | None = None
    interval_unit: Units | None = None
    recurrence: Recurrence | None = None
    lead_days: Lead | None = None
    next_due_at: str | None = None
    active: bool | None = None

    @model_validator(mode="after")
    def reject_nulls(self):
        for key in self.model_fields_set - {"template_id", "assignee_id"}:
            if getattr(self, key) is None:
                raise ValueError(f"{key} cannot be null")
        return self


def plan_dict(db, plan, pending_due, now):
    zone = sitetime.zone_for_equipment(db, plan.equipment)
    return {
        **{key: getattr(plan, key) for key in (
            "id", "equipment_id", "title", "instructions", "template_id", "priority", "assignee_id",
            "interval_count", "interval_unit", "recurrence", "lead_days", "next_due_at", "created_at", "updated_at",
        )},
        "equipment_tag": plan.equipment.tag if plan.equipment else None,
        "next_due_local": schedule.in_zone(plan.next_due_at, zone).isoformat(timespec="seconds"),
        "active": bool(plan.active and plan.equipment_id),
        **service.flags(db, plan, pending_due, now),
    }


def pending_due_query(db):
    return db.query(
        Occurrence.plan_id.label("plan_id"), func.min(Occurrence.due_at).label("due_at"),
    ).filter(Occurrence.status.in_(service.PENDING)).group_by(Occurrence.plan_id).subquery()


def plan_response(db, plan, now):
    pending = db.query(func.min(Occurrence.due_at)).filter(
        Occurrence.plan_id == plan.id, Occurrence.status.in_(service.PENDING),
    ).scalar()
    return plan_dict(db, plan, pending, now)


def build_router(get_db, get_principal, settings, storage):
    router = APIRouter()
    session = Depends(get_db)
    identity = Depends(get_principal)

    @router.get("/plans")
    def list_plans(equipment_id: str | None = None, active: bool | None = None,
                   due: bool | None = None, overdue: bool | None = None, db=session, principal=identity):
        pending = pending_due_query(db)
        query = service.scoped_plans(db, principal).outerjoin(pending, Plan.id == pending.c.plan_id)
        if equipment_id is not None:
            query = query.filter(Plan.equipment_id == equipment_id)
        if active is True:
            query = query.filter(Plan.active == 1, Plan.equipment_id.is_not(None))
        if active is False:
            query = query.filter(or_(Plan.active == 0, Plan.equipment_id.is_(None)))
        now = service.clock()
        rows = (plan_dict(db, plan, earliest, now) for plan, earliest in
                query.add_columns(pending.c.due_at).order_by(Plan.next_due_at, Plan.id))
        return {"plans": [row for row in rows if (due is None or row["due"] == due)
                          and (overdue is None or row["overdue"] == overdue)]}

    @router.get("/options")
    def options(db=session, principal=identity):
        equipment = authz.scope_query(db.query(Equipment), Equipment, principal).order_by(Equipment.tag, Equipment.id)
        users = authz.scope_query(db.query(User).filter(User.is_active == 1), User, principal).order_by(User.username)
        templates = db.query(Template).order_by(Template.name, Template.id)
        return {
            "equipment": [{"id": row.id, "label": row.tag} for row in equipment],
            "templates": [{"id": row.id, "label": row.name} for row in templates],
            "assignees": [{"id": row.id, "label": row.display_name or row.username} for row in users],
        }

    @router.post("/plans", status_code=201)
    def create_plan(body: PlanInput, db=session, principal=identity):
        equipment = authz.require_object(db, principal, "equipment", body.equipment_id, "access")
        now = service.clock()
        plan = Plan(id=uid("pm"), created_at=schedule.utc_text(now))
        service.save_plan(db, plan, body.model_dump(), equipment, principal, now)
        db.commit()
        return plan_response(db, plan, now)

    @router.get("/plans/{plan_id}")
    def get_plan(plan_id: str, db=session, principal=identity):
        return plan_response(db, service.visible_plan(db, principal, plan_id), service.clock())

    @router.patch("/plans/{plan_id}")
    def patch_plan(plan_id: str, body: PlanPatch, db=session, principal=identity):
        service.visible_plan(db, principal, plan_id)
        service.lock_plan(db, plan_id)
        plan = service.visible_plan(db, principal, plan_id)
        now = service.clock()
        if plan.equipment is None and (body.active or body.assignee_id):
            raise HTTPException(409, "This plan has no equipment")
        service.save_plan(db, plan, body.model_dump(exclude_unset=True), plan.equipment, principal, now)
        db.commit()
        return plan_response(db, plan, now)

    @router.delete("/plans/{plan_id}", status_code=204)
    def delete_plan(plan_id: str, db=session, principal=identity):
        service.visible_plan(db, principal, plan_id)
        service.lock_plan(db, plan_id)
        plan = service.visible_plan(db, principal, plan_id)
        if service.open_order_exists(db, plan_id):
            raise HTTPException(409, "Close the plan's work orders or deactivate the plan")
        db.delete(plan)
        db.commit()
        return Response(status_code=204)

    @router.get("/calendar")
    def calendar(from_date: Annotated[date, Query(alias="from")],
                 to_date: Annotated[date, Query(alias="to")], db=session, principal=identity):
        if to_date <= from_date or (to_date - from_date).days > 366:
            raise HTTPException(422, "Choose a date range of 1 to 366 days")
        # Include possible UTC offsets at both edges, then compare exact local dates.
        lower = date.fromordinal(max(from_date.toordinal() - 1, date.min.toordinal())).isoformat()
        upper = date.fromordinal(min(to_date.toordinal() + 1, date.max.toordinal())).isoformat()
        visible_orders = authz.scope_evidence(db, db.query(WorkOrder), WorkOrder, principal).subquery()
        query = service.scoped_plans(db, principal).join(Occurrence, Plan.id == Occurrence.plan_id).outerjoin(
            visible_orders, visible_orders.c.id == Occurrence.work_order_id,
        ).filter(Occurrence.due_at >= lower, Occurrence.due_at < upper, or_(
            Occurrence.status != "scheduled", (Plan.active == 1) & Plan.equipment_id.is_not(None),
        )).add_entity(Occurrence).add_columns(visible_orders.c.id, visible_orders.c.status)
        now = service.clock()
        occurrences = []
        for plan, row, order_id, order_status in query:
            zone = sitetime.zone_for_equipment(db, plan.equipment)
            local_due = schedule.in_zone(row.due_at, zone).date()
            if from_date <= local_due < to_date:
                today = now.astimezone(zone).date()
                occurrences.append({
                    "id": row.id, "plan_id": plan.id, "plan_title": plan.title,
                    "equipment_tag": plan.equipment.tag if plan.equipment else None,
                    "due_at": row.due_at, "due_date": local_due.isoformat(), "status": row.status,
                    "due": local_due <= today, "overdue": local_due < today and row.status in service.PENDING,
                    "work_order_id": order_id, "work_order_status": order_status,
                })
        return {"occurrences": sorted(occurrences, key=lambda row: (row["due_date"], row["due_at"], row["id"]))}

    return router
