"""HTTP routes for the spare parts catalog."""

from typing import Any, ClassVar, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, TypeAdapter, ValidationError, model_validator

from . import catalog, csvexport, ledger, whereused, workorders
from logentra_server import authz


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


class Levels(Body):
    nullable = frozenset({"minimum", "reorder_quantity"})
    part_id: str
    storeroom_id: str
    minimum: Any = None
    reorder_quantity: Any = None


class Move(Body):
    kind: Literal["receipt", "adjustment", "transfer", "count"]
    part_id: str
    storeroom_id: str
    to_storeroom_id: str | None = None
    quantity: Any
    reason: str | None = None
    reference: str | None = None
    note: str | None = None
    idempotency_key: str | None = None


class WorkOrderMovement(Body):
    part_id: str
    storeroom_id: str
    quantity: Any
    note: str | None = None
    idempotency_key: str | None = None


class Link(Body):
    nullable = frozenset({"note"})
    note: str | None = None


class Policy(Body):
    negative_stock: Literal["allow", "block"]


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

    def part_filters(
        q: str = "", category: str = "", unit: str = "", active: str | None = None,
        below_minimum: bool | None = None, storeroom_id: str = "", equipment_id: str = "",
    ):
        return dict(q=q.strip(), category=category.strip(), unit=unit.strip(), active=_active(active),
                    below_minimum=below_minimum, storeroom_id=storeroom_id, equipment_id=equipment_id.strip())

    @router.get("/parts")
    def parts(page: str = "", page_size: str = "", filters=Depends(part_filters), db=session, identity=principal):
        try:
            number = int(page.strip()) if page.strip() else 1
            size = int(page_size.strip()) if page_size.strip() else 50
        except ValueError:
            raise HTTPException(400, "Page and page size must be integers") from None
        return catalog.parts(db, principal=identity, page=number, page_size=size, **filters)

    @router.get("/parts.csv")
    def export_parts(filters=Depends(part_filters), db=session, identity=principal):
        return csvexport.parts(db, principal=identity, **filters)

    @router.get("/equipment/{eid}/parts")
    def equipment_parts(eid: str, db=session, identity=principal):
        return {"parts": whereused.parts(db, identity, eid)}

    @router.put("/equipment/{eid}/parts/{part_id}")
    def link_part(eid: str, part_id: str, body: Link, db=session, identity=principal):
        result = whereused.put(db, identity, eid, part_id, body.note)
        db.commit()
        return result

    @router.delete("/equipment/{eid}/parts/{part_id}")
    def unlink_part(eid: str, part_id: str, db=session, identity=principal):
        whereused.delete(db, identity, eid, part_id)
        db.commit()
        return {"ok": True}

    @router.get("/parts/{id}/equipment")
    def part_equipment(id: str, db=session, identity=principal):
        return {"equipment": whereused.equipment(db, identity, id)}

    @router.post("/parts", status_code=201)
    def create_part(body: PartCreate, db=session, identity=principal):
        result = catalog.save_part(db, body.model_dump(exclude_unset=True), identity)
        db.commit()
        return dict(result, stock=[])

    @router.get("/parts/{id}")
    def get_part(id: str, db=session, identity=principal):
        return dict(
            catalog.get_part(db, id),
            equipment=whereused.equipment(db, identity, id),
            stock=[ledger.stock_view(*r) for r in ledger.scoped(db, identity, ledger.StockLevel, id)],
        )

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

    def stock_filters(part_id: str = "", storeroom_id: str = "", q: str = "", below_minimum: bool | None = None):
        return part_id, storeroom_id, q, below_minimum

    @router.get("/stock")
    def stock(page: int = 1, page_size: int = 50, filters=Depends(stock_filters), db=session, identity=principal):
        return ledger.stock(db, identity, *filters, page, page_size)

    @router.get("/stock.csv")
    def export_stock(filters=Depends(stock_filters), db=session, identity=principal):
        return csvexport.stock(db, identity, *filters)

    @router.put("/stock/levels")
    def levels(body: Levels, db=session, identity=principal):
        result = ledger.levels(db, identity, **body.model_dump(exclude_unset=True))
        db.commit()
        return result

    @router.post("/movements", status_code=201)
    def move(body: Move, response: Response, db=session, identity=principal):
        result, response.status_code = ledger.move(db, identity, **body.model_dump())
        db.commit()
        return result

    def movement_filters(
        part_id: str = "", storeroom_id: str = "", kind: str = "", work_order_id: str = "",
        start: str = Query("", alias="from"), to: str = "",
    ):
        return part_id, storeroom_id, kind, start, to, work_order_id

    @router.get("/movements")
    def movements(page: int = 1, page_size: int = 50, filters=Depends(movement_filters),
                  db=session, identity=principal):
        part_id, storeroom_id, kind, start, to, work_order_id = filters
        return ledger.history(db, identity, part_id, storeroom_id, kind, start, to, page, page_size, work_order_id)

    @router.get("/movements.csv")
    def export_movements(filters=Depends(movement_filters), db=session, identity=principal):
        return csvexport.movements(db, identity, *filters)

    @router.get("/settings")
    def settings_view(db=session):
        return {"negative_stock": ledger.policy(db)}

    @router.patch("/settings")
    def configure(body: Policy, db=session, identity=principal):
        ledger.configure(db, identity, body.negative_stock)
        db.commit()
        return body

    @router.get("/integrity")
    def integrity(db=session):
        return ledger.integrity(db)

    @router.post("/integrity/rebuild")
    def rebuild(db=session, identity=principal):
        result = ledger.integrity(db, identity)
        db.commit()
        return result

    @router.get("/work-orders/{wid}/parts")
    def work_order_parts(wid: str, db=session, identity=principal):
        return workorders.detail(db, identity, wid)

    def post_work_order(kind, wid, body, response, db, identity):
        authz.require_object(db, identity, "work_order", wid, "edit")
        result, response.status_code = ledger.move(
            db, identity, kind=kind, work_order_id=wid, **body.model_dump()
        )
        db.commit()
        return result

    @router.post("/work-orders/{wid}/parts", status_code=201)
    def issue_part(wid: str, body: WorkOrderMovement, response: Response, db=session, identity=principal):
        return post_work_order("issue", wid, body, response, db, identity)

    @router.post("/work-orders/{wid}/parts/return", status_code=201)
    def return_part(wid: str, body: WorkOrderMovement, response: Response, db=session, identity=principal):
        return post_work_order("return", wid, body, response, db, identity)

    return router
