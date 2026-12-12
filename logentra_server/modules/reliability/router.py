"""Endpoints for the failure-code library."""

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError, create_model, model_validator

from logentra_server import authz
from logentra_server.pagination import page_result

from . import failures, reports, service, starter
from .models import Dimension

Group = Literal["equipment", "category", "area", "site", "month"]


class Patch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    @model_validator(mode="after")
    def nonnullable_fields(self):
        if not self.model_fields_set:
            raise ValueError("Provide at least one field")
        for key in self.model_fields_set - {"parent_id", "equipment_category", *failures.REPEAT_DEFAULTS}:
            if getattr(self, key) is None:
                raise ValueError(f"{key} cannot be null")
        return self


class DimensionChange(Patch):
    label: str | None = None
    required: bool | None = None
    active: bool | None = None
    sort_order: int | None = Field(None, ge=0, le=9999)


class CodeChange(Patch):
    label: str | None = None
    equipment_category: str | None = None
    active: bool | None = None
    sort_order: int | None = Field(None, ge=0, le=9999)
    parent_id: str | None = None


class CodeCreate(CodeChange):
    label: str
    dimension_key: str
    code: str


class FailureReplace(BaseModel):
    model_config = ConfigDict(extra="forbid")

    is_failure: bool | None = None
    failed_at: str | None = None
    restored_at: str | None = None
    codes: dict[str, str | None] = Field(default_factory=dict)
    note: str | None = Field(None, max_length=2000)


SettingsChange = create_model(
    "ReliabilitySettingsChange", __base__=Patch,
    **{key: (Any if key in failures.REPEAT_DEFAULTS else str | None, None)
       for key in failures.SETTING_VALIDATORS},
)


def build_router(get_db, get_principal, settings, storage):
    router = APIRouter()
    session, principal = Depends(get_db), Depends(get_principal)

    def report(
        first: str | None = Query(None, alias="from"), last: str | None = Query(None, alias="to"),
        site_id: str | None = None, area_id: str | None = None, category: str | None = None,
        equipment_id: str | None = None, db=session, identity=principal,
    ):
        return reports.load(db, identity, first, last, site_id, area_id, category, equipment_id)

    data = Depends(report)

    @router.get("/metrics")
    def metrics(group_by: Group = "equipment", selected=data):
        return selected.measures(group_by)

    @router.get("/pareto")
    def pareto(dimension: str = "problem", by: Literal["count", "downtime"] = "count", selected=data, db=session):
        if db.get(Dimension, dimension) is None:
            raise HTTPException(400, "Unknown failure dimension")
        return reports.pareto(selected, dimension, by)

    @router.get("/failures")
    def failure_list(page: int = Query(1, ge=1), page_size: int = Query(50, ge=1, le=200), selected=data):
        start = (page - 1) * page_size
        items = [item.view() for item in selected.events[start:start + page_size]]
        return {"period": selected.period.view(), "counters": selected.counters,
                **page_result(items, len(selected.events), page, page_size)}

    @router.get("/failures.csv")
    def failures_csv(selected=data):
        return reports.failures_csv(selected)

    @router.get("/metrics.csv")
    def metrics_csv(group_by: Group = "equipment", selected=data):
        return reports.metrics_csv(selected, group_by)

    @router.get("/dimensions")
    def dimensions(db=session):
        return {"dimensions": service.dimensions(db)}

    @router.patch("/dimensions/{key}")
    def patch_dimension(key: str, body: DimensionChange, db=session, identity=principal):
        result = service.update_dimension(db, key, body.model_dump(exclude_unset=True), identity.actor, identity.user_id)
        db.commit()
        return result

    @router.get("/codes")
    def codes(dimension: str | None = None, category: str | None = None, active: str | None = None, db=session):
        try:
            active_filter = TypeAdapter(bool).validate_python(active) if active else None
        except ValidationError:
            raise HTTPException(422, "Active must be true or false") from None
        return {"codes": service.list_codes(db, dimension, category, active_filter)}

    @router.post("/codes", status_code=201)
    def create_code(body: CodeCreate, db=session, identity=principal):
        result = service.create_code(db, body.model_dump(exclude_unset=True), identity.actor, identity.user_id)
        db.commit()
        return result

    @router.patch("/codes/{id}")
    def patch_code(id: str, body: CodeChange, db=session, identity=principal):
        result = service.update_code(db, id, body.model_dump(exclude_unset=True), identity.actor, identity.user_id)
        db.commit()
        return result

    @router.delete("/codes/{id}")
    def delete_code(id: str, db=session, identity=principal):
        service.delete_code(db, id, identity.actor, identity.user_id)
        db.commit()
        return {"ok": True}

    @router.post("/codes/starter")
    def load_starter(db=session, identity=principal):
        result = starter.load_starter(db, identity.actor, identity.user_id)
        db.commit()
        return result

    @router.get("/work-orders/{wid}")
    def get_failure(wid: str, db=session, identity=principal):
        order = authz.require_object(db, identity, "work_order", wid, "access")
        return failures.detail(db, order)

    @router.put("/work-orders/{wid}")
    def put_failure(wid: str, body: FailureReplace, db=session, identity=principal):
        order = authz.require_object(db, identity, "work_order", wid, "edit")
        authz.require_work_order_edit(identity)
        result = failures.save(db, order, body.model_dump(), identity.actor, identity.user_id, principal=identity)
        db.commit()
        return result

    @router.get("/settings")
    def get_settings(db=session):
        return failures.settings(db)

    @router.patch("/settings")
    def patch_settings(body: SettingsChange, db=session, identity=principal):
        result = failures.update_settings(db, body.model_dump(exclude_unset=True), identity.actor, identity.user_id)
        db.commit()
        return result

    return router
