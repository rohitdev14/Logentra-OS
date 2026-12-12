"""Endpoints for the failure-code library."""

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, TypeAdapter, ValidationError, model_validator

from . import service, starter


class Patch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    @model_validator(mode="after")
    def nonnullable_fields(self):
        for key in self.model_fields_set - {"parent_id", "equipment_category"}:
            if getattr(self, key) is None:
                raise ValueError(f"{key} cannot be null")
        return self


class DimensionChange(Patch):
    label: str | None = None
    required: bool | None = None
    active: bool | None = None
    sort_order: int | None = None


class CodeChange(Patch):
    label: str | None = None
    equipment_category: str | None = None
    active: bool | None = None
    sort_order: int | None = None
    parent_id: str | None = None


class CodeCreate(CodeChange):
    label: str
    dimension_key: str
    code: str


def build_router(get_db, get_principal, settings, storage):
    router = APIRouter()
    session, principal = Depends(get_db), Depends(get_principal)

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

    return router
