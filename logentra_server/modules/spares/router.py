"""HTTP routes for the spare parts catalog."""

from typing import Any, ClassVar

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, TypeAdapter, ValidationError, model_validator

from . import catalog


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid")
    nullable: ClassVar[frozenset[str]] = frozenset()
    patch: ClassVar[bool] = False

    @model_validator(mode="after")
    def validate_fields(self):
        if self.patch and not self.model_fields_set:
            raise ValueError("Provide at least one field")
        for name in self.model_fields_set - self.nullable:
            if getattr(self, name) is None:
                raise ValueError(f"{name} cannot be null")
        return self


class UnitChange(Body):
    patch = True
    label: str | None = None
    decimals: Any = None
    sort_order: Any = None
    active: bool | None = None


class UnitCreate(UnitChange):
    patch = False
    code: str
    label: str


class PartChange(Body):
    patch = True
    nullable = frozenset({"category", "description", "manufacturer", "manufacturer_part_number"})
    part_number: str | None = None
    name: str | None = None
    unit_code: str | None = None
    category: str | None = None
    description: str | None = None
    manufacturer: str | None = None
    manufacturer_part_number: str | None = None
    active: bool | None = None


class PartCreate(PartChange):
    patch = False
    part_number: str
    name: str
    unit_code: str


class StoreroomChange(Body):
    patch = True
    nullable = frozenset({"note", "site_id", "area_id"})
    name: str | None = None
    site_id: str | None = None
    area_id: str | None = None
    note: str | None = None
    active: bool | None = None


class StoreroomCreate(StoreroomChange):
    patch = False
    code: str
    name: str


def _active(value):
    if not value or not value.strip():
        return None
    try:
        return TypeAdapter(bool).validate_python(value.strip())
    except ValidationError:
        raise HTTPException(400, "Active must be true or false") from None


def build_router(get_db, get_principal, settings, storage):
    router = APIRouter()
    session, principal = Depends(get_db), Depends(get_principal)

    @router.get("/units")
    def units(db=session):
        return {"units": catalog.units(db)}

    @router.post("/units", status_code=201)
    def create_unit(body: UnitCreate, db=session, identity=principal):
        result = catalog.save_unit(db, body.model_dump(exclude_unset=True), identity)
        db.commit()
        return result

    @router.patch("/units/{code}")
    def patch_unit(code: str, body: UnitChange, db=session, identity=principal):
        result = catalog.save_unit(db, body.model_dump(exclude_unset=True), identity, code)
        db.commit()
        return result

    @router.get("/parts")
    def parts(q: str = "", category: str = "", unit: str = "", active: str | None = None,
              page: str = "", page_size: str = "", db=session):
        try:
            number = int(page.strip()) if page.strip() else 1
            size = int(page_size.strip()) if page_size.strip() else 50
        except ValueError:
            raise HTTPException(400, "Page and page size must be integers") from None
        return catalog.parts(db, q=q.strip(), category=category.strip(), unit=unit.strip(),
                             active=_active(active), page=number, page_size=size)

    @router.post("/parts", status_code=201)
    def create_part(body: PartCreate, db=session, identity=principal):
        result = catalog.save_part(db, body.model_dump(exclude_unset=True), identity)
        db.commit()
        return result

    @router.get("/parts/{id}")
    def get_part(id: str, db=session):
        return catalog.get_part(db, id)

    @router.patch("/parts/{id}")
    def patch_part(id: str, body: PartChange, db=session, identity=principal):
        result = catalog.save_part(db, body.model_dump(exclude_unset=True), identity, id)
        db.commit()
        return result

    @router.delete("/parts/{id}")
    def delete_part(id: str, db=session, identity=principal):
        catalog.delete_part(db, id, identity)
        db.commit()
        return {"ok": True}

    @router.get("/storerooms")
    def storerooms(active: str | None = None, db=session, identity=principal):
        return {"storerooms": catalog.storerooms(db, identity, _active(active))}

    @router.post("/storerooms", status_code=201)
    def create_storeroom(body: StoreroomCreate, db=session, identity=principal):
        result = catalog.save_storeroom(db, body.model_dump(exclude_unset=True), identity)
        db.commit()
        return result

    @router.patch("/storerooms/{id}")
    def patch_storeroom(id: str, body: StoreroomChange, db=session, identity=principal):
        result = catalog.save_storeroom(db, body.model_dump(exclude_unset=True), identity, id)
        db.commit()
        return result

    return router
