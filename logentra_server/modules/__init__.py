"""Manifests for trusted modules configured at process startup."""
from __future__ import annotations

import sys
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from hashlib import sha256
from importlib import import_module
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from re import fullmatch
from threading import RLock
from types import MappingProxyType
from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from fastapi import APIRouter
    from sqlalchemy import MetaData
    from sqlalchemy.orm import Session

    from logentra_server.bus import EventBus
    from logentra_server.config import Settings
    from logentra_server.jobs import JobFactory
    from logentra_server.notifications import DigestSection, NotificationChannel, NotificationPreset, NotificationType
    from logentra_server.route_policies import RoutePolicy
    from logentra_server.storage import Storage
    from logentra_server.work_order_extensions import WorkOrderExtension


@dataclass(frozen=True, slots=True)
class NavSlot:
    slot: Literal["operations", "admin"]
    view: str
    label: str
    permission: str


@dataclass(frozen=True, slots=True)
class DemoContext:
    db: Session
    storage: Storage
    actor: str
    user_id: str | None
    equipment_ids: tuple[str, ...]
    demo_mode: bool = False


@dataclass(frozen=True, slots=True)
class ModuleManifest:
    name: str
    title: str = ""
    permissions: tuple[str, ...] = ()
    role_grants: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    router_factory: Callable[..., APIRouter] | None = None
    route_policies: Mapping[tuple[str, str], RoutePolicy] = field(default_factory=dict)
    register_subscribers: Callable[[EventBus], None] | None = None
    jobs: Mapping[str, JobFactory] = field(default_factory=dict)
    metadata: MetaData | None = None
    versions_path: Path | None = None
    seed_demo: Callable[[DemoContext], None] | None = None
    guide_pages: tuple[Path, ...] = ()
    nav: tuple[NavSlot, ...] = ()
    assets_path: Path | None = None
    script: str | None = None
    notification_types: tuple[NotificationType, ...] = ()
    notification_channels: tuple[NotificationChannel, ...] = ()
    digest_sections: tuple[DigestSection, ...] = ()
    notification_presets: tuple[NotificationPreset, ...] = ()
    work_order_extensions: tuple[WorkOrderExtension, ...] = ()

    @property
    def api_prefix(self) -> str:
        return f"/api/{self.name}"

    @property
    def assets_prefix(self) -> str:
        return f"/modules/{self.name}"

    def __post_init__(self) -> None:
        if not fullmatch(r"[a-z][a-z0-9_]*", self.name):
            raise ValueError(f"Invalid module name: {self.name!r}")
        for field_name in ("permissions", "guide_pages", "nav", "digest_sections", "notification_presets", "work_order_extensions"):
            object.__setattr__(self, field_name, tuple(getattr(self, field_name)))
        grants = {role: tuple(permissions) for role, permissions in self.role_grants.items()}
        object.__setattr__(self, "role_grants", MappingProxyType(grants))
        for field_name in ("route_policies", "jobs"):
            object.__setattr__(self, field_name, MappingProxyType(dict(getattr(self, field_name))))


_lock = RLock()
_loaded: tuple[ModuleManifest, ...] | None = None
_config_key: tuple | None = None


def _external_package(path: Path):
    # Give each configured package its own import namespace for relative imports.
    key = "_logentra_module_" + sha256(str(path).encode()).hexdigest()
    if key in sys.modules:
        return sys.modules[key]
    spec = spec_from_file_location(key, path, submodule_search_locations=[str(path.parent)])
    if spec is None or spec.loader is None:
        raise ImportError(f"Cannot import module package at {path}")
    package = module_from_spec(spec)
    sys.modules[key] = package
    try:
        spec.loader.exec_module(package)
    except BaseException:
        for name in tuple(sys.modules):
            if name == key or name.startswith(key + "."):
                del sys.modules[name]
        raise
    return package


def _discover(name: str, roots: tuple[Path, ...]) -> ModuleManifest:
    if not fullmatch(r"[a-z][a-z0-9_]*", name):
        raise ValueError(f"Invalid enabled module name: {name!r}")
    builtin = Path(__file__).parent / name / "__init__.py"
    candidates = tuple(dict.fromkeys((builtin, *(root / name / "__init__.py" for root in roots))))
    matches = [path for path in candidates if path.is_file()]
    if not matches:
        raise ValueError(f"Unknown enabled module: {name}")
    if len(matches) > 1:
        raise ValueError(f"Multiple packages found for enabled module: {name}")
    path = matches[0]
    package = import_module(f"{__name__}.{name}") if path == builtin else _external_package(path)
    manifest = getattr(package, "MANIFEST", None)
    if not isinstance(manifest, ModuleManifest) or manifest.name != name:
        raise ValueError(f"Module {name} must export a matching ModuleManifest as MANIFEST")
    return manifest


def _validate(manifests: tuple[ModuleManifest, ...]) -> None:
    from logentra_server.auth import ALL_PERMISSIONS, BUILTIN_ROLES
    from logentra_server.route_policies import ROUTE_POLICIES

    known = set(ALL_PERMISSIONS)
    for manifest in manifests:
        permissions = set(manifest.permissions)
        if any(not permission or any(char.isspace() for char in permission) for permission in permissions):
            raise ValueError(f"Invalid permission in module {manifest.name}")
        if len(permissions) != len(manifest.permissions) or permissions & known:
            raise ValueError(f"Duplicate permissions in module {manifest.name}")
        known.update(permissions)
    extension_keys = set()
    for manifest in manifests:
        if any(path == manifest.api_prefix or path.startswith(manifest.api_prefix + "/")
               for _, path in ROUTE_POLICIES):
            raise ValueError(f"Module {manifest.name} conflicts with a core route prefix")
        for role, grants in manifest.role_grants.items():
            if role not in BUILTIN_ROLES or not set(grants) <= set(manifest.permissions):
                raise ValueError(f"Invalid grants for {role} in module {manifest.name}")
        for (method, path), policy in manifest.route_policies.items():
            if (not path.startswith(manifest.api_prefix + "/") or (method, path) in ROUTE_POLICIES
                    or policy.kind == "public" or not set((*policy.permissions, *policy.any_of)) <= known):
                raise ValueError(f"Invalid route policy for {method} {path} in module {manifest.name}")
        if manifest.versions_path is not None and not manifest.versions_path.is_dir():
            raise ValueError(f"Missing migrations directory for {manifest.name}")
        if manifest.assets_path is not None and not manifest.assets_path.is_dir():
            raise ValueError(f"Missing assets directory for {manifest.name}")
        if manifest.script is not None:
            base = manifest.assets_path
            asset = (base / manifest.script).resolve() if base is not None else None
            if (asset is None or not asset.is_relative_to(base.resolve()) or not asset.is_file()
                    or not fullmatch(r"[a-zA-Z0-9_-]+(?:/[a-zA-Z0-9_-]+)*\.js", manifest.script)):
                raise ValueError(f"Invalid UI script for module {manifest.name}")
        for extension in manifest.work_order_extensions:
            if not isinstance(extension.key, str):
                raise ValueError(f"Invalid work order extension key for {manifest.name}")
            if extension.key in extension_keys:
                raise ValueError(f"Duplicate work order extension key: {extension.key}")
            if not fullmatch(rf"{manifest.name}\.[a-z][a-z0-9_]*", extension.key):
                raise ValueError(f"Invalid work order extension key for {manifest.name}: {extension.key}")
            if extension.permission not in known:
                raise ValueError(f"Unknown work order extension permission: {extension.permission}")
            if extension.host != "work_order" or not isinstance(extension.title, str) or not extension.title.strip():
                raise ValueError(f"Invalid work order extension host or title: {extension.key}")
            if any(hook is not None and not callable(hook)
                   for hook in (extension.applies, extension.guard, extension.payload)):
                raise ValueError(f"Invalid work order extension hook: {extension.key}")
            if extension.panel and not manifest.script:
                raise ValueError(f"Work order extension panel requires a script: {extension.key}")
            extension_keys.add(extension.key)
        views = set()
        for nav in manifest.nav:
            if (nav.slot not in ("operations", "admin") or nav.permission not in known
                    or not fullmatch(rf"{manifest.name}\.[a-z][a-z0-9_]*", nav.view) or nav.view in views):
                raise ValueError(f"Invalid navigation item for module {manifest.name}: {nav.view}")
            views.add(nav.view)


def load(settings: Settings) -> tuple[ModuleManifest, ...]:
    """Replace the process registry from an explicit settings snapshot."""
    global _config_key, _loaded
    enabled = tuple(dict.fromkeys(settings.modules.enabled))
    roots = tuple(path.resolve() for path in settings.modules.search_paths) if enabled else ()
    key = (enabled, roots)
    with _lock:
        if _loaded is not None and key == _config_key:
            return _loaded
        manifests = tuple(_discover(name, roots) for name in enabled)
        if manifests:
            _validate(manifests)
        _loaded, _config_key = manifests, key
        return manifests


def current() -> tuple[ModuleManifest, ...]:
    with _lock:
        if _loaded is None:
            from logentra_server.config import load_settings

            return load(load_settings())
        return _loaded


@contextmanager
def use_modules(settings: Settings) -> Iterator[tuple[ModuleManifest, ...]]:
    """Temporarily replace module configuration for a test."""
    global _loaded, _config_key
    with _lock:
        previous = _loaded, _config_key
        manifests = load(settings)
    try:
        yield manifests
    finally:
        with _lock:
            _loaded, _config_key = previous


def navigation(principal) -> list[dict]:
    slots = []
    for manifest in current():
        for nav in manifest.nav:
            if principal.can(nav.permission):
                item = {
                    "name": manifest.name, "slot": nav.slot, "view": nav.view,
                    "label": nav.label, "permission": nav.permission,
                }
                if manifest.script:
                    item["script"] = f"{manifest.assets_prefix}/{manifest.script}"
                slots.append(item)
    return slots
