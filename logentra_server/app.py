from __future__ import annotations

import csv
import io
import json
import logging
from contextlib import ExitStack, asynccontextmanager, contextmanager
from dataclasses import asdict
from datetime import date, timedelta
from pathlib import Path
from secrets import token_urlsafe
from typing import Any

from fastapi import Depends, FastAPI, File, Header, HTTPException, Query, Request, Response, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from logentra_server.auth import Principal, make_auth_dependency, permission_names
from logentra_server.branding import PRODUCT_NAME, RELEASE_LABEL
from logentra_server.schemas import ReplayIn, SyncBody, WebhookIn, WebhookPatch
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload
from sqlalchemy.orm.exc import StaleDataError
from logentra_server.export_safety import safe_cell
from logentra_server.http_security import HTTPSecurity, read_request_body, read_upload

from logentra_server import authz, modules, records as record_service
from logentra_server import __version__, demo, events, handovers as handover_service, migrate, mqtt_worker, seed, service
from logentra_server.routers import auth_users, documents, handovers, qr, readings, shift_log, shifts, work_orders
from logentra_server.config import Settings, load_settings
from logentra_server.bus import get_bus
from logentra_server.database import make_engine, make_session_factory, prepare_database
from logentra_server.domain_events import WEBHOOK_EVENT_NAMES
from logentra_server.jobs import JobRegistry
from logentra_server import work_order_extensions
from logentra_server.notifications import router as notification_routes
from logentra_server.notifications.digest import last_run as notification_digest_last_run
from logentra_server.notifications.models import Delivery as NotificationDelivery
from logentra_server.notifications.outbox import NotificationWorker
from logentra_server.pagination import clamp_page, count_rows, page_result
from logentra_server.models import (
    AuditLog,
    Document,
    Equipment,
    QREntry,
    Setting,
    Signoff,
    FieldDefinition,
    OutboundWebhook,
    Record,
    Template,
    WebhookDelivery,
)
from logentra_server.storage import LocalStorage
from logentra_server.upload_safety import load_json_upload
from logentra_server.utils import dumps, loads, uid, utcnow_iso

log = logging.getLogger("logentra")
ROOT = Path(__file__).resolve().parent.parent
UI_DIR = ROOT / "ui"
UI_HTML = next((p for p in (UI_DIR / "Logentra.html", UI_DIR / "index.html", UI_DIR / "Logbook.html") if p.is_file()), UI_DIR / "Logentra.html")


def _backend_name(url: str) -> str:
    if url.startswith("postgres"):
        return "postgresql"
    if url.startswith("sqlite"):
        return "sqlite"
    return url.split(":", 1)[0]


@contextmanager
def background_jobs(settings: Settings, session_factory):
    session_factory.configure(info={**session_factory.kw["info"], "notification_settings": settings})
    registry = JobRegistry()
    registry.register("webhook_delivery", lambda sessions, config: events.DeliveryWorker(sessions, config))
    registry.register("notification_delivery", NotificationWorker)
    registry.register("handover_escalation", lambda sessions, config: handover_service.EscalationWorker(sessions))
    for manifest in modules.load(settings):
        for name, factory in manifest.jobs.items():
            registry.register(f"{manifest.name}.{name}", factory)
    with ExitStack() as cleanup:
        running = registry.start(cleanup, session_factory, settings)
        mqtt_client, mqtt_connected = mqtt_worker.start_mqtt(settings, session_factory)
        if mqtt_client is not None:
            cleanup.callback(mqtt_client.loop_stop)
            cleanup.callback(mqtt_client.disconnect)
        yield running["webhook_delivery"], mqtt_connected, running["notification_delivery"]


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or load_settings()
    enabled_modules = modules.load(settings)
    get_bus()
    attachment_storage = LocalStorage(settings.attachments_dir)
    attachment_storage.initialize()
    engine = make_engine(
        settings.sqlalchemy_url,
        pool_size=None if settings.sqlalchemy_url.startswith("sqlite") else settings.db_pool_size,
        max_overflow=None if settings.sqlalchemy_url.startswith("sqlite") else settings.db_max_overflow,
        pool_timeout=settings.db_pool_timeout,
    )
    SessionLocal = make_session_factory(engine, timezone=settings.timezone)
    SessionLocal.configure(info={**SessionLocal.kw["info"], "notification_settings": settings})
    try:
        prepare_database(engine, settings)
    except Exception:
        engine.dispose()
        raise
    # seed roles, optional first admin, default fields, startup webhooks
    with SessionLocal() as db:
        service.ensure_default_fields(db)
        if not db.get(Setting, "catalog_revision"):
            service.set_setting(db, "catalog_revision", uid("catalog"))
        seed.ensure_builtin_roles(db)
        seed.ensure_default_routes(db)
        seed.maybe_bootstrap_admin(db, settings)
        for wh in settings.outbound_webhooks:
            events.validate_destination(wh.url)
        if settings.outbound_webhooks and db.query(OutboundWebhook).count() == 0:
            for wh in settings.outbound_webhooks:
                db.add(OutboundWebhook(
                    id=uid("wh"), url=wh.url, secret=wh.secret or "",
                    events=dumps(wh.events or ["out_of_range"]),
                    enabled=1, created_at=utcnow_iso(),
                ))
        db.commit()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        with ExitStack() as cleanup:
            cleanup.callback(engine.dispose)
            if settings.role == "all":
                app.state.delivery_worker, app.state.mqtt_connected, app.state.notification_worker = cleanup.enter_context(
                    background_jobs(settings, SessionLocal)
                )
            try:
                import anyio
                anyio.to_thread.current_default_thread_limiter().total_tokens = settings.threadpool_size
            except (ImportError, AttributeError):
                pass
            yield

    app = FastAPI(
        title=f"{PRODUCT_NAME} API",
        version=__version__,
        description=(
            f"On-prem open-source backend for {PRODUCT_NAME} {RELEASE_LABEL} — equipment, "
            "record templates, time-series readings, users/roles, work orders, and document approvals. "
            "SQLite by default; set LOGBOOK_DATABASE_URL to a PostgreSQL connection string to switch. "
            "Set LOGBOOK_AUTH_MODE=users to require login."
        ),
        lifespan=lifespan,
        docs_url="/docs" if settings.api_docs == "on" else None,
        redoc_url="/redoc" if settings.api_docs == "on" else None,
        openapi_url="/openapi.json" if settings.api_docs == "on" else None,
    )
    @app.exception_handler(RequestValidationError)
    async def invalid_input(_request, error):
        details = [{name: item[name] for name in ("loc", "msg", "type")} for item in error.errors()]
        return JSONResponse({"detail": details}, status_code=422)

    @app.exception_handler(work_order_extensions.WorkOrderBlocked)
    async def work_order_blocked(_request, error):
        return JSONResponse({"detail": str(error), "requirements": [asdict(item) for item in error.requirements]},
                            status_code=409)

    @app.exception_handler(IntegrityError)
    async def duplicate_write(_request, error):
        # Safety net for any create path without its own pre-check. The session is
        # closed (and rolled back) by get_db; the constraint detail stays in the log.
        log.warning("Rejected conflicting write: %s", getattr(error, "orig", error))
        return JSONResponse(
            {"detail": "This item already exists or conflicts with another record."}, status_code=409
        )

    @app.exception_handler(StaleDataError)
    async def stale_write(_request, _error):
        return JSONResponse({"detail": record_service.REVISION_CONFLICT}, status_code=409)

    app.state.settings = settings
    app.state.storage = attachment_storage
    app.state.engine = engine
    app.state.SessionLocal = SessionLocal

    app.add_middleware(HTTPSecurity, settings=settings)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    def get_db() -> Session:
        db = SessionLocal()
        try:
            yield db
        finally:
            db.close()

    get_principal = make_auth_dependency(settings, SessionLocal)

    def perm(*names: str, scoped: bool = False):
        def _dep(request: Request, principal: Principal = Depends(get_principal)) -> Principal:
            return authz.require_route(principal, request.method, request.scope["route"].path, *names, scoped=scoped)
        return [Depends(_dep)]

    def actor_name(request: Request) -> str:
        p = getattr(request.state, "principal", None)
        if p is not None:
            return p.actor
        return request.headers.get("X-Logentra-Actor") or request.headers.get("X-Logbook-Actor") or "api"

    def actor_user_id(request: Request) -> str | None:
        p = getattr(request.state, "principal", None)
        return p.user_id if p is not None else None

    # -------------- public / UI --------------
    @app.get("/api/health", tags=["system"], summary="Liveness and backend info")
    def health():
        auth_label = (settings.auth_mode or "open").lower()
        if auth_label == "open" and settings.api_key:
            auth_label = "api_key"
        return {
            "ok": True,
            "version": __version__,
            "product": PRODUCT_NAME,
            "backend": _backend_name(settings.database_url),
            "demo": settings.demo_mode,
            "mqtt": bool(settings.mqtt.enabled),
            "auth": auth_label,
            "auth_mode": (settings.auth_mode or "open").lower(),
        }

    @app.get("/api/ready", tags=["system"])
    def readiness():
        from sqlalchemy.exc import SQLAlchemyError
        try:
            with engine.connect() as conn:
                conn.execute(text("SELECT 1"))
        except SQLAlchemyError:
            raise HTTPException(503, "Database unavailable") from None
        return {"ok": True}

    @app.get("/favicon.ico", include_in_schema=False)
    def favicon():
        icon = UI_DIR / "static" / "favicon.ico"
        if icon.is_file():
            return FileResponse(icon, media_type="image/x-icon")
        return PlainTextResponse("", status_code=204)

    @app.get("/apple-touch-icon.png", include_in_schema=False)
    def apple_touch_icon():
        icon = UI_DIR / "static" / "apple-touch-icon.png"
        if icon.is_file():
            return FileResponse(icon, media_type="image/png")
        return PlainTextResponse("", status_code=404)

    @app.get("/", include_in_schema=False)
    def index():
        if UI_HTML.is_file():
            return FileResponse(UI_HTML, media_type="text/html")
        return PlainTextResponse("Logentra OS UI is not built yet. Run ui/build.py or see docs/README.md.", status_code=503)

    if (UI_DIR / "static").is_dir():
        app.mount("/static", StaticFiles(directory=UI_DIR / "static"), name="static")

    # Authenticated API routes (open mode still grants every permission)
    read_eq = perm("equipment.read")
    write_tpl = perm("templates.write")
    read_rd = perm("readings.read")
    manage_settings = perm("settings.manage")
    manage_hooks = perm("webhooks.manage")

    module_principal = Depends(get_principal)
    auth_router = auth_users.build_router(get_db, get_principal, settings)
    if enabled_modules:
        # Extend the catalogue at composition time while preserving the core router.
        catalogue_path = "/api/auth/permissions"
        auth_router.routes[:] = [route for route in auth_router.routes if route.path != catalogue_path]

        @auth_router.get(catalogue_path, tags=["auth"], summary="Catalogue of permission strings")
        def list_permissions(principal: Principal = module_principal):
            return {"permissions": list(permission_names())}

    app.include_router(auth_router)
    app.include_router(notification_routes.build_router(get_db, get_principal, settings))
    app.include_router(qr.build_router(get_db, get_principal, settings, attachment_storage))
    app.include_router(shifts.build_router(get_db, get_principal))
    app.include_router(shift_log.build_router(get_db, get_principal, settings, attachment_storage))
    app.include_router(handovers.build_router(get_db, get_principal))
    app.include_router(work_orders.build_router(get_db, get_principal, settings, attachment_storage))
    app.include_router(readings.build_router(get_db, perm, settings, actor_name))
    app.include_router(documents.build_router(get_db, get_principal, settings, attachment_storage))

    def module_dependency(prefix, policies):
        def check(request: Request, principal: Principal = module_principal):
            path = prefix + request.scope["route"].path
            policy = policies.get((request.method, path))
            if policy is None:
                raise HTTPException(403, "No module route policy")
            authz.require_route(principal, request.method, path, *policy.permissions, scoped=policy.scoped)
            if policy.any_of:
                authz.require_any(principal, *policy.any_of)

        return Depends(check)

    for manifest in enabled_modules:
        if manifest.router_factory:
            router = manifest.router_factory(get_db, get_principal, settings, attachment_storage)
            mounted = {
                (method, manifest.api_prefix + route.path)
                for route in router.routes for method in route.methods
            }
            if mounted != manifest.route_policies.keys():
                raise ValueError(f"Mounted routes do not match policies for {manifest.name}")
            app.include_router(router, prefix=manifest.api_prefix,
                               dependencies=[module_dependency(manifest.api_prefix, manifest.route_policies)])
        elif manifest.route_policies:
            raise ValueError(f"Module {manifest.name} declares policies without a router")
        if manifest.assets_path:
            app.mount(manifest.assets_prefix, StaticFiles(directory=manifest.assets_path),
                      name=f"module-assets-{manifest.name}")

    # -------------- bootstrap / catalog --------------
    @app.get("/api/bootstrap", tags=["catalog"], summary="Full app state (UI-compatible)", dependencies=perm("equipment.read", scoped=True))
    def get_bootstrap(request: Request, db: Session = Depends(get_db)):
        principal = request.state.principal
        state = service.bootstrap(
            db,
            backend=_backend_name(settings.database_url),
            equipment_cap=settings.bootstrap_equipment_cap,
            principal=getattr(request.state, "principal", None),
        )
        for permission, keys, total in (
            ("templates.read", ("templates",), None),
            ("records.read", ("records",), "recordTotal"),
            ("readings.read", ("logs",), "readingsTotal"),
        ):
            if not principal.can(permission):
                for key in keys:
                    state[key] = []
                if total:
                    state["meta"][total] = 0
        state["me"] = principal.to_public()
        state["modules"] = modules.navigation(principal)
        state["workOrderPanels"] = work_order_extensions.panels(principal)
        state["auth_mode"] = (settings.auth_mode or "open").lower()
        return state



    @app.put("/api/sync", tags=["catalog"], summary="Upsert catalog (fields, equipment, templates, records). Does not delete readings.", dependencies=perm(scoped=True))
    def put_sync(body: SyncBody, request: Request, db: Session = Depends(get_db),
                 catalog_revision: str | None = Header(None, alias="If-Match")):
        principal = request.state.principal
        state = body.model_dump(exclude_none=True)
        for key, permission in {
            "equipment": "equipment.write", "templates": "templates.write", "records": "records.write",
            "equipmentFields": "settings.manage", "paramPresets": "settings.manage",
        }.items():
            if key in state:
                principal.require(permission)
        if settings.profile == "production" and catalog_revision is None:
            raise HTTPException(428, "If-Match catalog revision is required")
        return service.sync_catalog(db, state, actor=actor_name(request), user_id=actor_user_id(request),
                                    expected=catalog_revision, principal=principal)

    @app.post("/api/demo", tags=["catalog"], summary="Replace catalog+readings with the fictional generic-plant demo", dependencies=manage_settings)
    def post_demo(request: Request, db: Session = Depends(get_db)):
        return demo.load_demo(db, storage=attachment_storage, actor=actor_name(request),
                              user_id=actor_user_id(request), demo_mode=settings.demo_mode)

    @app.delete("/api/data", tags=["catalog"], summary="Clear all user data (keeps empty default columns, users, and roles)", dependencies=manage_settings)
    def delete_data(request: Request, db: Session = Depends(get_db)):
        service.clear_all(db, actor=actor_name(request))
        return {"ok": True}

    @app.post("/api/migrate/v2", tags=["catalog"], summary="Import a v0.2 JSON backup (JSON body) into the database", dependencies=manage_settings)
    async def post_migrate_v2(
        request: Request,
        db: Session = Depends(get_db),
        replace: bool = Query(True),
    ):
        try:
            data = json.loads(await read_request_body(request, settings.upload_limit_bytes))
            return migrate.migrate_v2(db, data, replace=replace, actor=actor_name(request), user_id=actor_user_id(request))
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.post("/api/migrate/v2/file", tags=["catalog"], summary="Import a v0.2 JSON backup from an uploaded file", dependencies=manage_settings)
    async def post_migrate_v2_file(
        request: Request,
        db: Session = Depends(get_db),
        replace: bool = Query(True),
        file: UploadFile = File(...),
    ):
        raw = await read_upload(file, settings.upload_limit_bytes)
        data = load_json_upload(file.filename, raw, settings.backup_import_extensions)
        try:
            return migrate.migrate_v2(db, data, replace=replace, actor=actor_name(request), user_id=actor_user_id(request))
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    # -------------- equipment & fields --------------
    @app.get("/api/fields", tags=["equipment"], dependencies=perm("equipment.read", scoped=True))
    def list_fields(db: Session = Depends(get_db)):
        return [service.field_to_ui(f) for f in db.query(FieldDefinition).order_by(FieldDefinition.sort_order).all()]

    @app.get("/api/equipment", tags=["equipment"], dependencies=perm("equipment.read", scoped=True))
    def list_equipment(
        request: Request,
        db: Session = Depends(get_db),
        q: str | None = None,
        site_id: str | None = None,
        area_id: str | None = None,
        category: str | None = None,
        page: int | None = None,
        page_size: int | None = None,
    ):
        return service.list_equipment(
            db, q=q, site_id=site_id, area_id=area_id, category=category,
            page=page, page_size=page_size,
            principal=getattr(request.state, "principal", None),
            paginate=page is not None,
        )

    @app.post("/api/equipment/bulk", tags=["equipment"], dependencies=perm("equipment.write", scoped=True), status_code=201)
    def bulk_equipment(body: dict[str, Any], request: Request, db: Session = Depends(get_db)):
        service.advance_catalog(db)
        items = body.get("equipment") if isinstance(body, dict) and "equipment" in body else body.get("items") if isinstance(body, dict) else body
        if items is None:
            items = body if isinstance(body, list) else []
        if isinstance(items, dict):
            items = [items]
        if not isinstance(items, list) or any(not isinstance(item, dict) for item in items):
            raise HTTPException(422, "Equipment must contain objects")
        rows = service.upsert_equipment_list(db, [service.scoped_equipment_input(db, request.state.principal, item)
                                                  for item in items])
        service.audit(db, "create", actor=actor_name(request), user_id=actor_user_id(request), entity_type="equipment", detail={"count": len(rows)})
        db.commit()
        return {"added": len(rows), "ids": [r.id for r in rows], "items": [service.equipment_to_ui(r) for r in rows]}

    @app.get("/api/equipment/{eid}", tags=["equipment"], dependencies=perm("equipment.read", scoped=True))
    def get_equipment(eid: str, request: Request, db: Session = Depends(get_db)):
        eq = service.get_equipment(db, equipment_id=eid, tag=eid)
        authz.require_object(db, request.state.principal, "equipment", eq, "access")
        return service.equipment_to_ui(eq)

    @app.post("/api/equipment", tags=["equipment"], dependencies=perm("equipment.write", scoped=True), status_code=201)
    def create_equipment(body: dict[str, Any], request: Request, db: Session = Depends(get_db)):
        service.advance_catalog(db)
        rows = service.upsert_equipment_list(db, [service.scoped_equipment_input(db, request.state.principal, body)])
        service.audit(db, "create", actor=actor_name(request), entity_type="equipment", entity_id=rows[0].id)
        db.commit()
        return service.equipment_to_ui(rows[0])

    @app.patch("/api/equipment/{eid}", tags=["equipment"], dependencies=perm("equipment.write", scoped=True))
    def patch_equipment(eid: str, body: dict[str, Any], request: Request, db: Session = Depends(get_db)):
        service.advance_catalog(db)
        eq = db.get(Equipment, eid)
        if not eq:
            raise HTTPException(404, "Equipment not found")
        body = dict(body)
        body["id"] = eid
        service.upsert_equipment_list(db, [service.scoped_equipment_input(db, request.state.principal, body)])
        service.audit(db, "update", actor=actor_name(request), entity_type="equipment", entity_id=eid)
        db.commit()
        return service.equipment_to_ui(db.get(Equipment, eid))

    @app.delete("/api/equipment/{eid}", tags=["equipment"], dependencies=perm("equipment.write", scoped=True))
    def delete_equipment(eid: str, request: Request, db: Session = Depends(get_db),
                         catalog_revision: str | None = Header(None, alias="If-Match")):
        service.advance_catalog(db, catalog_revision)
        eq = db.get(Equipment, eid) or service.get_equipment(db, tag=eid)
        authz.require_object(db, request.state.principal, "equipment", eq, "access")
        if db.query(Signoff).join(Record).filter(Record.equipment_id == eq.id).first():
            raise HTTPException(409, "Equipment is linked to signed evidence")
        if db.query(Record.id).filter(Record.equipment_id == eq.id, Record.status == "submitted").first():
            raise HTTPException(409, "Equipment is linked to a record waiting for approval")
        service.protect_document_links(db, Document.equipment_id, eq.id)
        db.delete(eq)
        service.audit(db, "delete", actor=actor_name(request), entity_type="equipment", entity_id=eq.id)
        db.commit()
        return {"ok": True}

    # -------------- templates & records --------------
    @app.get("/api/templates", tags=["records"], dependencies=perm("templates.read", scoped=True))
    def list_templates(
        db: Session = Depends(get_db),
        q: str | None = None,
        page: int | None = None,
        page_size: int | None = None,
    ):
        return service.list_templates(db, q=q, page=page, page_size=page_size, paginate=page is not None)

    @app.post("/api/templates", tags=["records"], dependencies=write_tpl, status_code=201)
    def create_template(body: dict[str, Any], request: Request, db: Session = Depends(get_db)):
        service.advance_catalog(db)
        service.upsert_templates(db, [body])
        tid = body.get("id")
        t = db.get(Template, tid) if tid else db.query(Template).order_by(Template.created_at.desc()).first()
        service.audit(db, "create", actor=actor_name(request), entity_type="template", entity_id=t.id if t else None)
        db.commit()
        return service.template_to_ui(t)

    @app.delete("/api/templates/{tid}", tags=["records"], dependencies=write_tpl)
    def delete_template(tid: str, request: Request, db: Session = Depends(get_db),
                         catalog_revision: str | None = Header(None, alias="If-Match")):
        service.advance_catalog(db, catalog_revision)
        t = db.get(Template, tid)
        if not t:
            raise HTTPException(404, "Template not found")
        if db.query(Signoff).join(Record).filter(Record.template_id == t.id).first():
            raise HTTPException(409, "Template is linked to signed evidence")
        if db.query(Record.id).filter(Record.template_id == t.id, Record.status == "submitted").first():
            raise HTTPException(409, "Template is linked to a record waiting for approval")
        db.delete(t)
        service.audit(db, "delete", actor=actor_name(request), entity_type="template", entity_id=tid)
        db.commit()
        return {"ok": True}

    @app.get("/api/records", tags=["records"], dependencies=perm("records.read", scoped=True))
    def list_records(
        request: Request,
        db: Session = Depends(get_db),
        q: str | None = None,
        equipment_id: str | None = None,
        status: str | None = None,
        page: int | None = None,
        page_size: int | None = None,
    ):
        return service.list_records(
            db, q=q, equipment_id=equipment_id, status=status, page=page, page_size=page_size,
            paginate=page is not None, principal=getattr(request.state, "principal", None),
        )

    @app.post("/api/records", tags=["records"], dependencies=perm("records.write", scoped=True), status_code=201)
    def create_record(body: dict[str, Any], request: Request, db: Session = Depends(get_db)):
        service.advance_catalog(db)
        service.require_record_scope(db, request.state.principal, body.get("id"), body.get("equipmentId"))
        rid = body.get("id") or uid("rec")
        service.upsert_records(db, [{**body, "id": rid}], actor=actor_name(request), user_id=actor_user_id(request),
                               principal=request.state.principal)
        db.commit()
        return service.record_to_ui(db.get(Record, rid))

    @app.get("/api/records/{rid}", tags=["records"], dependencies=perm("records.read", scoped=True))
    def get_record(rid: str, request: Request, db: Session = Depends(get_db)):
        return service.record_to_ui(record_service.get_scoped(db, rid, request.state.principal))

    @app.post("/api/records/{rid}/submit", tags=["records"], dependencies=perm("records.write", scoped=True))
    def submit_record(rid: str, body: record_service.ActionIn, request: Request, db: Session = Depends(get_db)):
        return record_service.submit_record(db, rid, request.state.principal, body.revision, body.comment)

    @app.post("/api/records/{rid}/approve", tags=["records"], dependencies=perm("records.approve", scoped=True))
    def approve_record(rid: str, body: record_service.ActionIn, request: Request, db: Session = Depends(get_db)):
        return record_service.approve_record(db, rid, request.state.principal, body.revision, body.comment)

    @app.post("/api/records/{rid}/return", tags=["records"], dependencies=perm("records.approve", scoped=True))
    def return_record(rid: str, body: record_service.ActionIn, request: Request, db: Session = Depends(get_db)):
        return record_service.return_record(db, rid, request.state.principal, body.revision, body.comment)

    @app.get("/api/records/{rid}/audit", tags=["records"], dependencies=perm("records.read", scoped=True))
    def record_audit(rid: str, request: Request, db: Session = Depends(get_db)):
        return record_service.list_audit(db, record_service.get_scoped(db, rid, request.state.principal))

    @app.delete("/api/records/{rid}", tags=["records"], dependencies=perm("records.write", scoped=True))
    def delete_record(rid: str, request: Request, db: Session = Depends(get_db),
                         catalog_revision: str | None = Header(None, alias="If-Match")):
        service.advance_catalog(db, catalog_revision)
        r = record_service.get_scoped(db, rid, request.state.principal)
        if r.status in record_service.LOCK_MESSAGES:
            raise HTTPException(409, record_service.LOCK_MESSAGES[r.status])
        service.protect_document_links(db, Document.record_id, r.id)
        db.delete(r)
        service.audit(db, "delete", actor=actor_name(request), user_id=actor_user_id(request), entity_type="record", entity_id=rid, detail=service.record_to_ui(r))
        db.commit()
        return {"ok": True}

    # -------------- export --------------
    @app.get("/api/export/json", tags=["export"], summary="Full JSON backup (v0.2-compatible shape)", dependencies=read_rd)
    def export_json(request: Request, db: Session = Depends(get_db)):
        state = service.bootstrap(db, backend=_backend_name(settings.database_url), equipment_cap=10**9)
        return JSONResponse(
            state,
            headers={"Content-Disposition": "attachment; filename=logbook-backup.json"},
        )

    @app.get("/api/export/readings.csv", tags=["export"], dependencies=perm("readings.read", scoped=True))
    def export_readings_csv(
        request: Request,
        db: Session = Depends(get_db),
        tag: str | None = None,
        parameter: str | None = None,
        ts_from: str | None = Query(default=None, alias="from"),
        ts_to: str | None = Query(default=None, alias="to"),
    ):
        rows = service.query_readings(db, tag=tag, parameter=parameter, ts_from=ts_from, ts_to=ts_to, limit=100000, principal=request.state.principal)
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(["tag", "equipment_id", "date", "time", "ts", "parameter", "value", "min", "max",
                    "out_of_range", "unacknowledged", "remarks", "entered_by", "source",
                    "annot_cause", "annot_action", "annot_by", "annot_at", "reading_id", "entry_id",
                    "unit", "quality", "idempotency_key"])
        for r in rows:
            an = r.get("annotation") or {}
            w.writerow(map(safe_cell, [
                r.get("tag"), r["equipment_id"], r["date"], r["time"], r["ts"], r["parameter"], r["value"],
                r.get("min"), r.get("max"), int(r["out_of_range"]), int(r["unacknowledged"]),
                r.get("remarks"), r.get("entered_by"), r.get("source"),
                an.get("cause"), an.get("action"), an.get("by"), an.get("at"),
                r["id"], r["entry_id"], r["unit"], r["quality"], r["idempotency_key"],
            ]))
        if not parameter:
            notes = service.note_log_query(db, request.state.principal, tag=tag, ts_from=ts_from, ts_to=ts_to)
            notes = notes.options(selectinload(QREntry.equipment).selectinload(Equipment.site))
            notes = notes.add_columns(Equipment.tag).order_by(QREntry.created_at, QREntry.id)
            for receipt, equipment_tag in notes:
                entry = service.note_log_entry(db, receipt)
                w.writerow(map(safe_cell, [equipment_tag, receipt.equipment_id, entry["date"], entry["time"], entry["ts"],
                            "Note", None, None, None, 0, 0, receipt.note, receipt.entered_by, "qr",
                            None, None, None, None, None, receipt.id, None, None, None]))
        data = buf.getvalue().encode("utf-8-sig")
        return StreamingResponse(
            io.BytesIO(data), media_type="text/csv",
            headers={"Content-Disposition": "attachment; filename=logbook-readings.csv"},
        )

    @app.get("/api/export/equipment.csv", tags=["export"], dependencies=perm("equipment.read", scoped=True))
    def export_equipment_csv(request: Request, db: Session = Depends(get_db)):
        fields = [service.field_to_ui(f) for f in db.query(FieldDefinition).order_by(FieldDefinition.sort_order)]
        equipment = service.list_equipment(db, principal=request.state.principal)
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(safe_cell(f["label"]) for f in fields)
        for e in equipment:
            w.writerow(safe_cell(e.get("values", {}).get(f["id"], "")) for f in fields)
        data = buf.getvalue().encode("utf-8-sig")
        return StreamingResponse(
            io.BytesIO(data), media_type="text/csv",
            headers={"Content-Disposition": "attachment; filename=logbook-equipment.csv"},
        )

    # -------------- outbound webhooks & audit --------------


    hook_events = (*WEBHOOK_EVENT_NAMES, "*")

    def webhook_data(row: OutboundWebhook) -> dict[str, Any]:
        return {"id": row.id, "url": row.url, "events": loads(row.events, []),
                "enabled": bool(row.enabled), "created_at": row.created_at, "has_secret": bool(row.secret)}

    def get_webhook(db: Session, wid: str) -> OutboundWebhook:
        row = db.get(OutboundWebhook, wid)
        if row is None:
            raise HTTPException(404, "Webhook not found")
        return row

    def validate_webhook(url: str | None, event_names: list[str] | None) -> None:
        if event_names is not None and set(event_names).difference(hook_events):
            raise HTTPException(422, "Choose events from the webhook event catalogue")
        if url is not None:
            try:
                destination = events.validate_destination(url)
                events.resolve_destination(destination, settings.webhook_private_destinations)
            except (ValueError, OSError):
                raise HTTPException(422, "Invalid or restricted webhook destination") from None

    def webhook_secret(body: WebhookIn | WebhookPatch) -> str | None:
        if body.generate_secret:
            if body.secret:
                raise HTTPException(422, "Enter a secret or generate one")
            return token_urlsafe(32)
        return body.secret or None

    def webhook_write_response(row: OutboundWebhook, response: Response, secret: str | None):
        data = webhook_data(row)
        if secret is not None:
            response.headers["Cache-Control"] = "no-store"
            data["secret"] = secret
        return data

    @app.get("/api/webhooks", tags=["integrations"], dependencies=manage_hooks)
    def list_webhooks(db: Session = Depends(get_db), page: int | None = None, page_size: int | None = None):
        query = db.query(OutboundWebhook).order_by(OutboundWebhook.created_at.desc(), OutboundWebhook.id.desc())
        if page is None:
            return [webhook_data(row) for row in query]
        page, page_size = clamp_page(page, page_size)
        rows = query.offset((page - 1) * page_size).limit(page_size)
        return {**page_result([webhook_data(row) for row in rows], count_rows(query, OutboundWebhook.id), page, page_size),
                "event_catalogue": hook_events}

    @app.post("/api/webhooks", tags=["integrations"], dependencies=manage_hooks, status_code=201)
    def create_webhook(body: WebhookIn, request: Request, response: Response, db: Session = Depends(get_db)):
        validate_webhook(body.url, body.events)
        secret = webhook_secret(body)
        row = OutboundWebhook(id=uid("wh"), url=body.url, secret=secret or "", events=dumps(body.events),
                              enabled=int(body.enabled), created_at=utcnow_iso())
        db.add(row)
        service.audit(db, "create", actor=actor_name(request), user_id=actor_user_id(request),
                      entity_type="webhook", entity_id=row.id)
        db.commit()
        return webhook_write_response(row, response, secret)

    @app.patch("/api/webhooks/{wid}", tags=["integrations"], dependencies=manage_hooks)
    def patch_webhook(wid: str, body: WebhookPatch, request: Request, response: Response, db: Session = Depends(get_db)):
        row = get_webhook(db, wid)
        url = body.url if body.url is not None else row.url if body.enabled and not row.enabled else None
        validate_webhook(url, body.events)
        secret = webhook_secret(body)
        changed = []
        for field, value in (("url", body.url), ("events", dumps(body.events) if body.events is not None else None),
                             ("enabled", int(body.enabled) if body.enabled is not None else None), ("secret", secret)):
            if value is not None and getattr(row, field) != value:
                setattr(row, field, value)
                changed.append(field)
        if changed:
            service.audit(db, "update", actor=actor_name(request), user_id=actor_user_id(request),
                          entity_type="webhook", entity_id=wid, detail={"fields": changed})
        db.commit()
        return webhook_write_response(row, response, secret)

    @app.delete("/api/webhooks/{wid}", tags=["integrations"], dependencies=manage_hooks)
    def delete_webhook(wid: str, request: Request, db: Session = Depends(get_db)):
        db.delete(get_webhook(db, wid))
        service.audit(db, "delete", actor=actor_name(request), user_id=actor_user_id(request),
                      entity_type="webhook", entity_id=wid)
        db.commit()
        return {"ok": True}

    @app.get("/api/webhooks/deliveries", tags=["integrations"], dependencies=manage_hooks)
    def list_deliveries(db: Session = Depends(get_db), limit: int = Query(50, ge=1, le=500),
                        page: int | None = None, page_size: int | None = None,
                        webhook_id: str | None = None, state: str | None = None):
        query = (db.query(WebhookDelivery, OutboundWebhook.enabled)
                 .outerjoin(OutboundWebhook, OutboundWebhook.id == WebhookDelivery.webhook_id)
                 .order_by(WebhookDelivery.created_at.desc(), WebhookDelivery.id.desc()))
        if webhook_id is not None:
            query = query.filter(WebhookDelivery.webhook_id == webhook_id)
        if state is not None:
            query = query.filter(WebhookDelivery.state == state)
        if page is None:
            rows = query.limit(limit)
        else:
            page, page_size = clamp_page(page, page_size)
            rows = query.offset((page - 1) * page_size).limit(page_size)
        items = [
            {"id": d.id, "webhook_id": d.webhook_id, "event": d.event, "ok": bool(d.ok),
             "status_code": d.status_code, "error": d.error, "created_at": d.created_at,
             "state": d.state, "attempts": d.attempts, "replays": d.replays,
             "can_replay": bool(enabled and d.state == "dead" and d.replays < 3)}
            for d, enabled in rows
        ]
        return items if page is None else page_result(items, count_rows(query, WebhookDelivery.id), page, page_size)

    @app.get("/api/webhooks/{wid}", tags=["integrations"], dependencies=manage_hooks)
    def get_webhook_detail(wid: str, db: Session = Depends(get_db)):
        return webhook_data(get_webhook(db, wid))

    @app.post("/api/webhooks/deliveries/{delivery_id}/replay", tags=["integrations"],
              dependencies=manage_hooks, status_code=202)
    def replay_delivery(delivery_id: str, body: ReplayIn, request: Request, db: Session = Depends(get_db)):
        if not db.get(WebhookDelivery, delivery_id):
            raise HTTPException(404, "Delivery not found")
        if not events.replay_dead_delivery(db, delivery_id):
            raise HTTPException(409, "Delivery is not eligible for replay")
        service.audit(db, "replay", actor=actor_name(request), user_id=actor_user_id(request),
                      entity_type="webhook_delivery", entity_id=delivery_id, detail={"reason": body.reason.strip()})
        db.commit()
        return {"id": delivery_id, "state": "pending"}

    @app.get("/api/integrations/health", tags=["integrations"], dependencies=manage_hooks)
    def integration_health(db: Session = Depends(get_db)):
        from sqlalchemy import func
        counts = dict(db.query(WebhookDelivery.state, func.count()).group_by(WebhookDelivery.state).all())
        mqtt_connected = getattr(app.state, "mqtt_connected", None)
        worker = getattr(app.state, "delivery_worker", None)
        notice_counts = dict(db.query(NotificationDelivery.state, func.count()).group_by(NotificationDelivery.state).all())
        notice_worker = getattr(app.state, "notification_worker", None)
        return {"notifications": {"deliveries": notice_counts, "worker_alive": bool(notice_worker and notice_worker.thread.is_alive()),
                                   "held": notice_counts.get("held", 0), "digest_last_run": notification_digest_last_run(db)},
                "mqtt_enabled": settings.mqtt.enabled, "mqtt_connected": bool(mqtt_connected and mqtt_connected.is_set()),
                "delivery_worker": bool(worker and worker.thread.is_alive()), "deliveries": counts}

    @app.get("/api/audit", tags=["system"], dependencies=perm("audit.read", scoped=True))
    def list_audit(
        db: Session = Depends(get_db),
        limit: int = 100,
        entity_type: str | None = None,
        page: int | None = None,
        page_size: int | None = None,
        actor: str | None = None,
        action: str | None = None,
        entity_id: str | None = None,
        since: date | None = None,
        until: date | None = None,
    ):
        """List audit entries with exact field filters and inclusive UTC dates."""
        q = db.query(AuditLog).order_by(AuditLog.ts.desc(), AuditLog.id.desc())
        for field, value in ((AuditLog.entity_type, entity_type), (AuditLog.actor, actor),
                             (AuditLog.action, action), (AuditLog.entity_id, entity_id)):
            if value:
                q = q.filter(field == value)
        if since and until and since > until:
            raise HTTPException(422, "The start date must be on or before the end date")
        if since:
            q = q.filter(AuditLog.ts >= since.isoformat())
        if until and until != date.max:
            q = q.filter(AuditLog.ts < (until + timedelta(days=1)).isoformat())
        total = count_rows(q, AuditLog.id) if page is not None else 0
        if page is not None:
            page, page_size = clamp_page(page, page_size)
            q = q.offset((page - 1) * page_size).limit(page_size)
        else:
            q = q.limit(limit)
        items = [
            {"id": a.id, "ts": a.ts, "actor": a.actor, "user_id": a.user_id, "action": a.action,
             "entity_type": a.entity_type, "entity_id": a.entity_id, "detail": loads(a.detail)}
            for a in q
        ]
        return items if page is None else page_result(items, total, page, page_size)

    return app


# Use the factory: uvicorn logentra_server.app:create_app --factory
