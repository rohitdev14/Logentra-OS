"""Login, users, roles, sites, and API keys."""
from __future__ import annotations

from secrets import token_urlsafe
from typing import Any
from datetime import datetime, timedelta, timezone

from pydantic import BaseModel, ConfigDict, Field

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from sqlalchemy import or_, update
from sqlalchemy.orm import Session, selectinload

from logentra_server import authz
from logentra_server import seed, service, shifts
from logentra_server.auth import (
    known_permissions,
    permission_names,
    PBKDF2_ITERATIONS,
    PASSWORD_CHANGE_REQUIRED,
    Principal,
    create_session,
    hash_password,
    new_api_key,
    parse_bearer,
    principal_from_user,
    revoke_session,
    verify_password,
)
from logentra_server.models import ApiKey, Area, Document, Equipment, Role, SessionToken, Site, User, WorkOrder
from logentra_server.notifications.models import Rule
from logentra_server.shift_models import Handover, RosterEntry, Shift
from logentra_server.pagination import clamp_page, page_result, count_rows
from logentra_server.utils import dumps, loads, uid, utcnow_iso


def _require_new(db: Session, model, ident: Any, label: str) -> None:
    """Return a clear 409 when a caller-supplied ID is already taken."""
    if ident and db.get(model, ident) is not None:
        raise HTTPException(409, f"{label} with ID {ident!r} already exists")



def lock_manager_changes(db: Session) -> None:
    # Serialize removals through the built-in admin role on both databases.
    db.execute(update(Role).where(Role.name == "admin").values(description=Role.description))


def is_manager(user, role=None) -> bool:
    return bool(user.is_active and principal_from_user(user, role).can("users.manage"))


def require_other_manager(db: Session, *, excluded_user=None, excluded_role=None) -> None:
    others = db.query(User).filter(User.is_active == 1).options(selectinload(User.role))
    if excluded_user is not None:
        others = others.filter(User.id != excluded_user)
    if excluded_role is not None:
        others = others.filter(User.role_id != excluded_role)
    if not any(is_manager(user) for user in others):
        raise HTTPException(409, "Keep at least one active user with Users & roles access")


def set_temporary_password(db: Session, user: User, password: str) -> list[str]:
    user.password_hash = hash_password(password)
    changed = ["password"]
    if not user.must_change_password:
        user.must_change_password = 1
        changed.append("must_change_password")
    db.query(SessionToken).filter_by(user_id=user.id).delete()
    return changed


class PasswordResetIn(BaseModel):
    password: str | None = Field(default=None, min_length=8, max_length=1024)


class LoginIn(BaseModel):
    username: str = Field(max_length=256)
    password: str = Field(max_length=1024)


def _user_dict(u: User, *, include_role: bool = True) -> dict[str, Any]:
    out = {
        "id": u.id,
        "username": u.username,
        "display_name": u.display_name or u.username,
        "email": u.email or "",
        "role_id": u.role_id,
        "role": u.role.name if include_role and u.role else None,
        "site_id": u.site_id,
        "area_id": u.area_id,
        "is_active": bool(u.is_active),
        "must_change_password": bool(u.must_change_password),
        "created_at": u.created_at,
        "updated_at": u.updated_at,
        "last_login_at": u.last_login_at,
    }
    return out


def _role_dict(r: Role) -> dict[str, Any]:
    return {
        "id": r.id,
        "name": r.name,
        "description": r.description or "",
        "built_in": bool(r.built_in),
        "permissions": loads(r.permissions, []) or [],
        "created_at": r.created_at,
        "updated_at": r.updated_at,
    }


class AreaUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = None
    code: str | None = None


def area_data(area: Area) -> dict[str, Any]:
    return {"id": area.id, "site_id": area.site_id, "name": area.name,
            "code": area.code or "", "created_at": area.created_at}


class SiteUpdate(BaseModel):
    name: str | None = None
    timezone: str | None = None


def _site_timezone(value):
    if value is None or value == "":
        return None
    if not isinstance(value, str):
        raise HTTPException(422, "Timezone must be an IANA timezone name")
    return shifts.timezone_for(value.strip()).key if value.strip() else None


def _site_dict(s: Site) -> dict[str, Any]:
    return {
        "id": s.id,
        "name": s.name,
        "code": s.code or "",
        "timezone": s.timezone,
        "created_at": s.created_at,
        "areas": [
            {"id": a.id, "site_id": a.site_id, "name": a.name, "code": a.code or "", "created_at": a.created_at}
            for a in (s.areas or [])
        ],
    }


_DUMMY_LOGIN_HASH = hash_password("invalid-login-placeholder")


def verify_login(db, username, password, *, allow_password_change=False):
    username = username.strip()
    if not username or not password:
        raise HTTPException(400, "username and password are required")
    user = (
        db.query(User)
        .options(selectinload(User.role))
        .filter(User.username == username)
        .one_or_none()
    )
    valid = verify_password(password, user.password_hash if user else _DUMMY_LOGIN_HASH)
    if not user or not user.is_active or not valid:
        raise HTTPException(401, "Invalid username or password")
    if user.must_change_password and not allow_password_change:
        raise HTTPException(403, PASSWORD_CHANGE_REQUIRED)
    if int(user.password_hash.split("$")[1]) < PBKDF2_ITERATIONS:
        user.password_hash = hash_password(password)
    db.query(SessionToken).filter(
        SessionToken.user_id == user.id, SessionToken.expires_at <= utcnow_iso()
    ).delete()
    return user


def build_router(get_db, get_principal, settings) -> APIRouter:
    router = APIRouter()

    def current(principal: Principal = Depends(get_principal)) -> Principal:
        return principal

    # ---------- auth (login is public; /me requires a principal) ----------
    @router.post("/api/auth/login", tags=["auth"], summary="Exchange username and password for a session token")
    def login(body: LoginIn, db: Session = Depends(get_db)):
        user = verify_login(db, body.username, body.password, allow_password_change=True)
        raw, expires = create_session(db, user.id, days=getattr(settings, "session_days", 7) or 7)
        user.last_login_at = utcnow_iso()
        service.audit(db, "login", actor=user.username, user_id=user.id, entity_type="user", entity_id=user.id)
        db.commit()
        principal = principal_from_user(user)
        return {
            "token": raw,
            "token_type": "bearer",
            "expires_at": expires,
            "user": principal.to_public(),
        }

    @router.post("/api/auth/logout", tags=["auth"])
    def logout(request: Request, db: Session = Depends(get_db), principal: Principal = Depends(current)):
        raw = parse_bearer(request.headers.get("authorization")) or request.headers.get("X-API-Key") or ""
        if raw:
            revoke_session(db, raw)
            db.commit()
        return {"ok": True}

    @router.get("/api/auth/me", tags=["auth"])
    def me(principal: Principal = Depends(current)):
        return principal.to_public()

    @router.get("/api/auth/permissions", tags=["auth"], summary="Catalogue of permission strings")
    def list_permissions(principal: Principal = Depends(current)):
        return {"permissions": list(permission_names())}

    @router.post("/api/auth/change-password", tags=["auth"])
    def change_password(body: dict[str, Any], db: Session = Depends(get_db), principal: Principal = Depends(current)):
        if principal.mode != "user" or not principal.user_id:
            raise HTTPException(400, "Password change requires a user session")
        current_pw = body.get("current_password") or body.get("currentPassword") or ""
        new_pw = body.get("new_password") or body.get("newPassword") or ""
        if not isinstance(new_pw, str) or not 8 <= len(new_pw) <= 1024:
            raise HTTPException(400, "New password must be 8 to 1024 characters")
        if not isinstance(current_pw, str) or len(current_pw) > 1024:
            raise HTTPException(400, "Invalid current password")
        user = db.get(User, principal.user_id)
        if not user or not verify_password(current_pw, user.password_hash):
            raise HTTPException(401, "Current password is incorrect")
        changed = ["password"]
        if user.must_change_password:
            if current_pw == new_pw:
                raise HTTPException(400, "Choose a password different from the temporary password")
            user.must_change_password = 0
            changed.append("must_change_password")
        user.password_hash = hash_password(new_pw)
        db.query(SessionToken).filter_by(user_id=user.id).delete()
        user.updated_at = utcnow_iso()
        service.audit(db, "update", actor=principal.actor, user_id=principal.user_id, entity_type="user", entity_id=user.id, detail={"fields": changed})
        db.commit()
        return {"ok": True}

    # ---------- roles ----------
    @router.get("/api/roles", tags=["users"])
    def list_roles(db: Session = Depends(get_db), principal: Principal = Depends(current)):
        principal.require("users.manage")
        rows = db.query(Role).order_by(Role.built_in.desc(), Role.name).all()
        return [_role_dict(r) for r in rows]

    @router.post("/api/roles", tags=["users"], status_code=201)
    def create_role(body: dict[str, Any], db: Session = Depends(get_db), principal: Principal = Depends(current)):
        principal.require("users.manage")
        name = (body.get("name") or "").strip()
        if not name:
            raise HTTPException(400, "name is required")
        if db.query(Role).filter(Role.name == name).one_or_none():
            raise HTTPException(409, f"Role {name!r} already exists")
        _require_new(db, Role, body.get("id"), "A role")
        known = known_permissions()
        perms = [p for p in (body.get("permissions") or []) if p in known]
        now = utcnow_iso()
        row = Role(
            id=body.get("id") or uid("role"),
            name=name,
            description=body.get("description") or "",
            built_in=0,
            permissions=dumps(perms),
            created_at=now,
            updated_at=now,
        )
        db.add(row)
        service.audit(db, "create", actor=principal.actor, user_id=principal.user_id, entity_type="role", entity_id=row.id)
        db.commit()
        db.refresh(row)
        return _role_dict(row)

    @router.patch("/api/roles/{rid}", tags=["users"])
    def patch_role(rid: str, body: dict[str, Any], db: Session = Depends(get_db), principal: Principal = Depends(current)):
        principal.require("users.manage")
        lock_manager_changes(db)
        row = authz.require_object(db, principal, "role", rid, "manage")
        if row.built_in and "permissions" in body:
            raise HTTPException(400, "Built-in role permissions cannot be changed; clone a custom role instead")
        if "name" in body and body["name"] and not row.built_in:
            row.name = body["name"].strip()
        if "description" in body:
            row.description = body.get("description") or ""
        if "permissions" in body and not row.built_in:
            known = known_permissions()
            permissions = [p for p in (body.get("permissions") or []) if p in known]
            if "users.manage" in (loads(row.permissions, []) or []) and "users.manage" not in permissions:
                if db.query(User.id).filter_by(role_id=rid, is_active=1).first() is not None:
                    require_other_manager(db, excluded_role=rid)
            row.permissions = dumps(permissions)
        row.updated_at = utcnow_iso()
        service.audit(db, "update", actor=principal.actor, user_id=principal.user_id, entity_type="role", entity_id=row.id)
        db.commit()
        db.refresh(row)
        return _role_dict(row)

    @router.delete("/api/roles/{rid}", tags=["users"])
    def delete_role(rid: str, db: Session = Depends(get_db), principal: Principal = Depends(current)):
        principal.require("users.manage")
        row = authz.require_object(db, principal, "role", rid, "manage")
        if row.built_in:
            raise HTTPException(400, "Built-in roles cannot be deleted")
        row = db.get(Role, rid, with_for_update=True)
        if row is None:
            raise HTTPException(404, "Role not found")
        if db.query(User).filter(User.role_id == rid).count():
            raise HTTPException(400, "Role is still assigned to users")
        # The role foreign key uses SET NULL, which would otherwise broaden a live key.
        db.query(ApiKey).filter(ApiKey.role_id == rid, ApiKey.revoked == 0).update({ApiKey.revoked: 1})
        db.delete(row)
        service.audit(db, "delete", actor=principal.actor, user_id=principal.user_id, entity_type="role", entity_id=rid)
        db.commit()
        return {"ok": True}

    # ---------- users ----------
    @router.get("/api/users", tags=["users"])
    def list_users(
        db: Session = Depends(get_db),
        principal: Principal = Depends(current),
        q: str | None = None,
        page: int | None = Query(default=None),
        page_size: int | None = Query(default=None),
        site_id: str | None = None,
        area_id: str | None = None,
        role_id: str | None = None,
        active: bool | None = None,
    ):
        principal.require("users.manage")
        query = db.query(User).options(selectinload(User.role)).order_by(User.username)
        if q:
            like = f"%{q.strip()}%"
            from sqlalchemy import or_
            query = query.filter(or_(User.username.ilike(like), User.display_name.ilike(like), User.email.ilike(like)))
        for key, value in (("site_id", site_id), ("area_id", area_id), ("role_id", role_id), ("is_active", int(active) if active is not None else None)):
            if value is not None:
                query = query.filter(getattr(User, key) == value)
        if page is None:
            return [_user_dict(u) for u in query.all()]
        page, page_size = clamp_page(page, page_size)
        total = count_rows(query, User.id)
        rows = query.offset((page - 1) * page_size).limit(page_size).all()
        return page_result([_user_dict(u) for u in rows], total, page, page_size)

    @router.post("/api/users", tags=["users"], status_code=201)
    def create_user(body: dict[str, Any], db: Session = Depends(get_db), principal: Principal = Depends(current)):
        principal.require("users.manage")
        seed.ensure_builtin_roles(db)
        username = (body.get("username") or "").strip()
        password = body.get("password") or ""
        if not username or not password:
            raise HTTPException(400, "username and password are required")
        if len(password) < 8:
            raise HTTPException(400, "Password must be at least 8 characters")
        if db.query(User).filter(User.username == username).one_or_none():
            raise HTTPException(409, f"User {username!r} already exists")
        _require_new(db, User, body.get("id"), "A user")
        role = None
        if body.get("role_id"):
            role = db.get(Role, body["role_id"])
        elif body.get("role"):
            role = db.query(Role).filter(Role.name == body["role"]).one_or_none()
        if role is None:
            role = db.query(Role).filter(Role.name == "technician").one_or_none()
        if role is None:
            raise HTTPException(400, "No role available")
        now = utcnow_iso()
        user = User(
            id=body.get("id") or uid("usr"),
            username=username,
            display_name=body.get("display_name") or body.get("displayName") or username,
            email=body.get("email") or "",
            password_hash=hash_password(password),
            role_id=role.id,
            site_id=body.get("site_id") or None,
            area_id=body.get("area_id") or None,
            is_active=0 if body.get("is_active") in (False, 0, "0") else 1,
            created_at=now,
            updated_at=now,
        )
        service.validate_location(db, user.site_id, user.area_id)
        db.add(user)
        service.audit(db, "create", actor=principal.actor, user_id=principal.user_id, entity_type="user", entity_id=user.id)
        db.commit()
        user = db.query(User).options(selectinload(User.role)).filter(User.id == user.id).one()
        return _user_dict(user)

    @router.get("/api/users/{uid_}", tags=["users"])
    def get_user(uid_: str, db: Session = Depends(get_db), principal: Principal = Depends(current)):
        user = authz.require_object(db, principal, "user", uid_, "self_or_manage")
        return _user_dict(user)

    @router.patch("/api/users/{uid_}", tags=["users"])
    def patch_user(uid_: str, body: dict[str, Any], db: Session = Depends(get_db), principal: Principal = Depends(current)):
        principal.require("users.manage")
        lock_manager_changes(db)
        user = authz.require_object(db, principal, "user", uid_, "manage")
        fields = ("display_name", "email", "site_id", "area_id", "is_active", "role_id")
        before = {key: getattr(user, key) for key in fields}
        was_manager = is_manager(user)
        role = user.role
        if "display_name" in body or "displayName" in body:
            user.display_name = body.get("display_name") or body.get("displayName") or user.display_name
        if "email" in body:
            user.email = body.get("email") or ""
        for key in ("site_id", "area_id"):
            if key in body:
                setattr(user, key, body[key] or None)
        if "is_active" in body:
            user.is_active = 0 if body["is_active"] in (False, 0, "0", None, "") else 1
        if body.get("role_id") or body.get("role"):
            role = db.get(Role, body["role_id"]) if body.get("role_id") else db.query(Role).filter_by(name=body["role"]).one_or_none()
            if role is None:
                raise HTTPException(400, "Role not found")
            user.role_id = role.id
        if was_manager and not is_manager(user, role):
            require_other_manager(db, excluded_user=user.id)
        service.validate_location(db, user.site_id, user.area_id)
        changed = [key for key in fields if before[key] != getattr(user, key)]
        if body.get("password"):
            password = body["password"]
            if not isinstance(password, str) or not 8 <= len(password) <= 1024:
                raise HTTPException(400, "Password must be 8 to 1024 characters")
            changed.extend(set_temporary_password(db, user, password))
        if changed:
            user.updated_at = utcnow_iso()
            service.audit(db, "update", actor=principal.actor, user_id=principal.user_id,
                          entity_type="user", entity_id=user.id, detail={"fields": changed})
        db.commit()
        return _user_dict(user)

    @router.post("/api/users/{uid_}/reset-password", tags=["users"])
    def reset_password(uid_: str, response: Response, body: PasswordResetIn | None = None,
                       db: Session = Depends(get_db), principal: Principal = Depends(current)):
        user = authz.require_object(db, principal, "user", uid_, "manage")
        password = body.password if body and body.password else token_urlsafe(18)
        changed = set_temporary_password(db, user, password)
        user.updated_at = utcnow_iso()
        service.audit(db, "update", actor=principal.actor, user_id=principal.user_id,
                      entity_type="user", entity_id=uid_, detail={"fields": changed})
        db.commit()
        response.headers["Cache-Control"] = "no-store"
        return {"temporary_password": password, "must_change_password": True}

    @router.delete("/api/users/{uid_}", tags=["users"])
    def delete_user(uid_: str, db: Session = Depends(get_db), principal: Principal = Depends(current)):
        principal.require("users.manage")
        lock_manager_changes(db)
        user = authz.require_object(db, principal, "user", uid_, "manage")
        if principal.user_id == uid_:
            raise HTTPException(400, "You cannot delete your own account")
        if is_manager(user):
            require_other_manager(db, excluded_user=user.id)
        db.delete(user)
        service.audit(db, "delete", actor=principal.actor, user_id=principal.user_id, entity_type="user", entity_id=uid_)
        db.commit()
        return {"ok": True}

    @router.post("/api/users/{uid_}/api-keys", tags=["users"], status_code=201)
    def create_api_key(uid_: str, body: dict[str, Any] | None = None, db: Session = Depends(get_db), principal: Principal = Depends(current)):
        principal.require("users.manage")
        body = body or {}
        user = authz.require_object(db, principal, "user", uid_, "manage")
        role_id, role_name = body.get("role_id"), body.get("role")
        role = user.role
        selector = role_id if role_id is not None else role_name
        if selector is not None:
            if not isinstance(selector, str) or not selector.strip():
                raise HTTPException(400, "Role not found")
            lookup = db.query(Role).with_for_update()
            role = (lookup.filter_by(id=role_id) if role_id else lookup.filter_by(name=role_name)).one_or_none()
            if role is None:
                raise HTTPException(400, "Role not found")
            if principal_from_user(user, role).permissions - principal_from_user(user).permissions:
                raise HTTPException(400, "A key cannot have more access than its user")
        raw, key_hash, prefix = new_api_key()
        row = ApiKey(
            id=uid("key"),
            user_id=user.id,
            role_id=role.id if role else None,
            name=body.get("name") or "API key",
            key_hash=key_hash,
            prefix=prefix,
            created_at=utcnow_iso(),
            expires_at=(datetime.now(timezone.utc) + timedelta(days=settings.api_key_days)).strftime("%Y-%m-%dT%H:%M:%SZ"),
            revoked=0,
        )
        db.add(row)
        role_name = role.name if role else None
        service.audit(db, "create", actor=principal.actor, user_id=principal.user_id,
                      entity_type="api_key", entity_id=row.id,
                      detail={"name": row.name, "role": role_name, "expires_at": row.expires_at})
        db.commit()
        return {"id": row.id, "name": row.name, "role": role_name, "prefix": prefix, "key": raw,
                "created_at": row.created_at, "expires_at": row.expires_at}

    @router.get("/api/users/{uid_}/api-keys", tags=["users"])
    def list_api_keys(uid_: str, db: Session = Depends(get_db), principal: Principal = Depends(current)):
        authz.require_object(db, principal, "user", uid_, "self_or_manage")
        rows = (db.query(ApiKey, Role.name).outerjoin(Role, ApiKey.role_id == Role.id)
                .filter(ApiKey.user_id == uid_).order_by(ApiKey.created_at.desc()).all())
        return [
            {
                "id": k.id, "name": k.name, "role": role_name, "prefix": k.prefix, "created_at": k.created_at,
                "expires_at": k.expires_at, "last_used_at": k.last_used_at, "revoked": bool(k.revoked),
            }
            for k, role_name in rows
        ]

    @router.delete("/api/users/{uid_}/api-keys/{kid}", tags=["users"])
    def revoke_api_key(uid_: str, kid: str, db: Session = Depends(get_db), principal: Principal = Depends(current)):
        authz.require_object(db, principal, "user", uid_, "self_or_manage")
        row = db.get(ApiKey, kid)
        if not row or row.user_id != uid_:
            raise HTTPException(404, "API key not found")
        row.revoked = 1
        service.audit(db, "revoke", actor=principal.actor, user_id=principal.user_id,
                      entity_type="api_key", entity_id=kid)
        db.commit()
        return {"ok": True}

    # ---------- sites / areas (optional permission scope) ----------
    @router.get("/api/sites", tags=["users"])
    def list_sites(db: Session = Depends(get_db), principal: Principal = Depends(current)):
        authz.require_any(principal, "equipment.read", "users.manage")
        query = authz.scope_query(db.query(Site), Site, principal).options(selectinload(Site.areas)).order_by(Site.name)
        result = [_site_dict(site) for site in query]
        if principal.area_id:
            for site in result:
                site["areas"] = [area for area in site["areas"] if area["id"] == principal.area_id]
            result = [site for site in result if site["areas"]]
        return result

    @router.post("/api/sites", tags=["users"], status_code=201)
    def create_site(body: dict[str, Any], db: Session = Depends(get_db), principal: Principal = Depends(current)):
        principal.require("users.manage")
        name = (body.get("name") or "").strip()
        if not name:
            raise HTTPException(400, "name is required")
        code = (body.get("code") or "").strip() or None
        _require_new(db, Site, body.get("id"), "A site")
        if code and db.query(Site.id).filter(Site.code == code).first():
            raise HTTPException(409, f"A site with code {code!r} already exists")
        areas = body.get("areas") or []
        area_ids = [a.get("id") for a in areas if a.get("id")]
        if len(area_ids) != len(set(area_ids)):
            raise HTTPException(409, "Two areas in this request use the same ID")
        for area_id in area_ids:
            _require_new(db, Area, area_id, "An area")
        now = utcnow_iso()
        site = Site(id=body.get("id") or uid("site"), name=name, code=code, created_at=now,
                    timezone=_site_timezone(body.get("timezone")))
        db.add(site)
        db.flush()
        for area in areas:
            db.add(Area(
                id=area.get("id") or uid("area"),
                site_id=site.id,
                name=area.get("name") or "Area",
                code=area.get("code") or None,
                created_at=now,
            ))
        db.commit()
        site = db.query(Site).options(selectinload(Site.areas)).filter(Site.id == site.id).one()
        return _site_dict(site)

    @router.patch("/api/sites/{sid}", tags=["users"])
    def update_site(sid: str, body: SiteUpdate, db: Session = Depends(get_db), principal: Principal = Depends(current)):
        principal.require("users.manage")
        site = db.get(Site, sid, with_for_update=True)
        authz.require_object(db, principal, "site", site, "manage")
        if "name" in body.model_fields_set:
            name = (body.name or "").strip()
            if not name:
                raise HTTPException(422, "name is required")
            site.name = name
        if "timezone" in body.model_fields_set:
            zone = _site_timezone(body.timezone)
            if zone != site.timezone:
                service.audit(db, "site.timezone_changed", actor=principal.username, user_id=principal.user_id,
                              entity_type="site", entity_id=sid, detail={"old": site.timezone, "new": zone})
                site.timezone = zone
        db.commit()
        result = _site_dict(site)
        if principal.area_id:
            result["areas"] = [area for area in result["areas"] if area["id"] == principal.area_id]
        return result

    @router.post("/api/sites/{sid}/areas", tags=["users"], status_code=201)
    def create_area(sid: str, body: dict[str, Any], db: Session = Depends(get_db), principal: Principal = Depends(current)):
        principal.require("users.manage")
        authz.require_object(db, principal, "site", sid, "manage")
        name = (body.get("name") or "").strip()
        if not name:
            raise HTTPException(400, "name is required")
        _require_new(db, Area, body.get("id"), "An area")
        area = Area(id=body.get("id") or uid("area"), site_id=sid, name=name, code=body.get("code") or None, created_at=utcnow_iso())
        db.add(area)
        service.audit(db, "create", actor=principal.actor, user_id=principal.user_id, entity_type="area",
                      entity_id=area.id, detail={"site_id": sid})
        db.commit()
        return area_data(area)

    def area_for_edit(db: Session, principal: Principal, sid: str, aid: str, *, lock: bool = False) -> Area:
        principal.require("users.manage")
        authz.require_object(db, principal, "site", sid, "manage")
        query = db.query(Area).filter_by(site_id=sid, id=aid)
        if lock:
            # PostgreSQL blocks concurrent foreign-key references with FOR UPDATE.
            # SQLite instead needs the write lock before checking references.
            if db.get_bind().dialect.name == "sqlite":
                db.execute(update(Area).where(Area.id == aid, Area.site_id == sid).values(name=Area.name))
            query = query.with_for_update()
        area = query.one_or_none()
        if area is None:
            raise HTTPException(404, "Area not found in the selected site")
        return area

    @router.patch("/api/sites/{sid}/areas/{aid}", tags=["users"])
    def patch_area(sid: str, aid: str, body: AreaUpdate, db: Session = Depends(get_db),
                   principal: Principal = Depends(current)):
        area = area_for_edit(db, principal, sid, aid)
        fields = []
        if body.name is not None:
            name = body.name.strip()
            if not name:
                raise HTTPException(400, "Area name is required")
            if area.name != name:
                area.name = name
                fields.append("name")
        if "code" in body.model_fields_set:
            code = (body.code or "").strip() or None
            if area.code != code:
                area.code = code
                fields.append("code")
        if fields:
            service.audit(db, "update", actor=principal.actor, user_id=principal.user_id, entity_type="area",
                          entity_id=aid, detail={"site_id": sid, "fields": fields})
        db.commit()
        return area_data(area)

    @router.delete("/api/sites/{sid}/areas/{aid}", tags=["users"])
    def delete_area(sid: str, aid: str, db: Session = Depends(get_db), principal: Principal = Depends(current)):
        area = area_for_edit(db, principal, sid, aid, lock=True)
        references = ((Rule, "notification rules"), (Equipment, "equipment"), (User, "users"), (WorkOrder, "work orders"),
                      (Document, "documents"), (RosterEntry, "roster entries"), (Shift, "shifts"),
                      (Handover, "handovers"))
        for model, kind in references:
            if db.query(model.id).filter_by(area_id=aid).first() is not None:
                raise HTTPException(409, f"Area is still referenced by {kind}")
        db.delete(area)
        service.audit(db, "delete", actor=principal.actor, user_id=principal.user_id, entity_type="area",
                      entity_id=aid, detail={"site_id": sid})
        db.commit()
        return {"ok": True}

    @router.delete("/api/sites/{sid}", tags=["users"])
    def delete_site(sid: str, db: Session = Depends(get_db), principal: Principal = Depends(current)):
        principal.require("users.manage")
        site = authz.require_object(db, principal, "site", sid, "manage")
        areas = db.query(Area.id).filter_by(site_id=sid)
        if db.query(Rule.id).filter(or_(Rule.site_id == sid, Rule.area_id.in_(areas.statement))).first():
            raise HTTPException(409, "Site is still referenced by notification rules")
        if db.query(User.id).filter(User.site_id == sid).first() or db.query(User.id).filter(
            User.area_id.in_(areas.statement)
        ).first():
            raise HTTPException(409, "Site is assigned to users")
        db.delete(site)
        service.audit(db, "delete", actor=principal.actor, user_id=principal.user_id, entity_type="site", entity_id=sid)
        db.commit()
        return {"ok": True}

    return router
