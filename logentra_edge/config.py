"""Strict point maps and environment-only connection settings."""
import ipaddress
import json
import math
import os
import re
import ssl
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

import yaml

from .errors import EdgeError, redact

COUNTS = {
    "bool": 1, "int16": 1, "uint16": 1, "int32": 2, "uint32": 2,
    "float32": 2, "int64": 4, "uint64": 4, "float64": 4,
}
FUNCTIONS = {"coil", "discrete", "holding", "input"}


@dataclass(frozen=True)
class Point:
    id: str
    target_key: str
    target: str
    parameter: str
    unit: str | None
    function: str
    address: int
    type: str
    word_order: str
    scale: float
    offset: float
    interval_s: float

    @property
    def count(self):
        return COUNTS[self.type]


@dataclass(frozen=True)
class Device:
    id: str
    host: str
    port: int
    unit_id: int
    timeout_s: float
    request_gap_ms: int
    points: tuple[Point, ...]


@dataclass(frozen=True)
class Config:
    edge_id: str
    buffer_path: Path
    max_rows: int
    max_age_days: float
    batch_size: int
    flush_interval_s: float
    clock_skew_warn_s: float
    devices: tuple[Device, ...]


@dataclass(frozen=True)
class Connection:
    url: str
    token: str = field(repr=False)
    verify: ssl.SSLContext | bool
    timeout: float
    allow_broad: bool
    cleartext: bool


def fail(path, problem):
    raise EdgeError(redact(f"{path}: {problem}", os.environ.get("LOGENTRA_TOKEN", "")))


def mapping(value, path, keys):
    if not isinstance(value, dict):
        fail(path, "expected an object")
    for key in value:
        if key not in keys.split():
            suffix = key if isinstance(key, str) and key.isidentifier() else "<unknown key>"
            fail(f"{path}.{suffix}", "unknown key")
    return value


def sequence(value, path, maximum):
    if not isinstance(value, list) or not 1 <= len(value) <= maximum:
        fail(path, f"expected 1 to {maximum} items")
    return value


def string(value, path, *, identifier=False):
    if not isinstance(value, str) or not value.strip() or not value.isprintable():
        fail(path, "expected nonempty text")
    if identifier and not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", value):
        fail(path, "expected 1 to 64 letters, digits, underscores, dots or hyphens")
    return value


def number(value, path, lower=-math.inf, upper=math.inf, *, integer=False):
    if type(value) not in ((int,) if integer else (int, float)):
        fail(path, "expected an integer" if integer else "expected a number")
    try:
        valid = math.isfinite(value) and lower <= value <= upper
    except OverflowError:
        valid = False
    if not valid:
        fail(path, f"expected a finite number between {lower} and {upper}")
    return value


def choice(value, path, allowed):
    if not isinstance(value, str) or value not in allowed:
        fail(path, f"expected one of {', '.join(sorted(allowed))}")
    return value


def point_config(value, path):
    point = mapping(value, path, "id tag equipment_id parameter unit function address type word_order scale offset interval_s")
    get = point.get
    targets = {"tag", "equipment_id"} & point.keys()
    if len(targets) != 1:
        fail(path, "specify exactly one of tag or equipment_id")
    target_key = targets.pop()
    function = choice(get("function"), f"{path}.function", FUNCTIONS)
    types = {"bool"} if function in {"coil", "discrete"} else COUNTS.keys() - {"bool"}
    kind = choice(get("type"), f"{path}.type", types)
    address = number(get("address"), f"{path}.address", 0, 65536 - COUNTS[kind], integer=True)
    if "word_order" in point and COUNTS[kind] == 1:
        fail(f"{path}.word_order", "only applies to multi-register types")
    return Point(
        string(get("id"), f"{path}.id", identifier=True),
        target_key, string(get(target_key), f"{path}.{target_key}"),
        string(get("parameter"), f"{path}.parameter"),
        string(get("unit"), f"{path}.unit") if "unit" in point else None,
        function, address, kind, choice(get("word_order", "big"), f"{path}.word_order", {"big", "little"}),
        number(get("scale", 1), f"{path}.scale"), number(get("offset", 0), f"{path}.offset"),
        number(get("interval_s"), f"{path}.interval_s", 5, 86400),
    )


def load_config(filename):
    path = Path(filename)
    extension = path.suffix.lower()
    if extension not in {".yaml", ".yml", ".json"}:
        fail("config", "expected a .yaml, .yml or .json file")
    try:
        content = path.read_text(encoding="utf-8")
        value = json.loads(content) if extension == ".json" else yaml.safe_load(content)
    except (OSError, ValueError, RecursionError, yaml.YAMLError):
        raise EdgeError("config: could not read or parse the point map") from None

    config = mapping(value, "config", "edge_id buffer push clock_skew_warn_s devices")
    buffer = mapping(config.get("buffer", {}), "buffer", "path max_rows max_age_days")
    push = mapping(config.get("push", {}), "push", "batch_size flush_interval_s")
    devices, device_ids, point_ids, destinations = [], set(), set(), set()
    for index, value in enumerate(sequence(config.get("devices"), "devices", 50)):
        at = f"devices[{index}]"
        device = mapping(value, at, "id host transport port unit_id timeout_s request_gap_ms points")
        get = device.get
        if get("transport") == "rtu":
            fail(f"{at}.transport", "RTU is not supported in this alpha")
        choice(get("transport", "tcp"), f"{at}.transport", {"tcp"})
        identifier = string(get("id"), f"{at}.id", identifier=True)
        if identifier in device_ids:
            fail(f"{at}.id", "duplicate device ID")
        device_ids.add(identifier)
        points = []
        for point_index, item in enumerate(sequence(get("points"), f"{at}.points", 500)):
            point_at = f"{at}.points[{point_index}]"
            point = point_config(item, point_at)
            if point.id in point_ids:
                fail(f"{point_at}.id", "duplicate point ID")
            if len(point_ids) == 500:
                fail(point_at, "the map can contain at most 500 points")
            destination = (point.target_key, point.target, point.parameter)
            if destination in destinations:
                fail(point_at, "duplicate equipment and parameter mapping")
            point_ids.add(point.id)
            destinations.add(destination)
            points.append(point)
        host = string(get("host"), f"{at}.host")
        if any(char.isspace() or char in "/?#@" for char in host):
            fail(f"{at}.host", "expected a host name or address")
        devices.append(Device(
            identifier, host, number(get("port", 502), f"{at}.port", 1, 65535, integer=True),
            number(get("unit_id", 1), f"{at}.unit_id", 0, 255, integer=True),
            number(get("timeout_s", 3), f"{at}.timeout_s", 0.5, 30),
            number(get("request_gap_ms", 50), f"{at}.request_gap_ms", 0, 1000, integer=True), tuple(points),
        ))
    buffer_path = string(buffer.get("path", "./logentra-edge.db"), "buffer.path")
    return Config(
        string(config.get("edge_id"), "edge_id", identifier=True), path.parent / buffer_path,
        number(buffer.get("max_rows", 100000), "buffer.max_rows", 1, 2**63 - 1, integer=True),
        number(buffer.get("max_age_days", 7), "buffer.max_age_days", 1 / 86400),
        number(push.get("batch_size", 100), "push.batch_size", 1, 500, integer=True),
        number(push.get("flush_interval_s", 5), "push.flush_interval_s", 1, 60),
        number(config.get("clock_skew_warn_s", 60), "clock_skew_warn_s", 0), tuple(devices),
    )


def loopback(host):
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def load_connection(env=None):
    env = os.environ if env is None else env
    url = env.get("LOGENTRA_URL", "")
    token = env.get("LOGENTRA_TOKEN", "")
    try:
        parsed = urlsplit(url)
        port = parsed.port
        valid = (
            parsed.scheme in {"https", "http"} and parsed.hostname and (port is None or port > 0)
            and not any(char in url for char in "@?#\\")
            and not any(char.isspace() or not char.isprintable() for char in url)
        )
    except ValueError:
        valid = False
    if not valid:
        fail("LOGENTRA_URL", "expected a server URL without credentials, query or fragment")
    cleartext = parsed.scheme == "http" and not loopback(parsed.hostname)
    if cleartext and env.get("LOGENTRA_EDGE_ALLOW_HTTP") != "1":
        fail("LOGENTRA_URL", "HTTPS is required outside loopback")
    if not re.fullmatch(r"[A-Za-z0-9._~+/-]+=*", token):
        fail("LOGENTRA_TOKEN", "provide a valid bearer token")
    if parsed.path and token in parsed.path:
        fail("LOGENTRA_URL", "the server URL must not contain the token")
    try:
        timeout = float(env.get("LOGENTRA_EDGE_TIMEOUT", "15"))
    except ValueError:
        raise EdgeError("LOGENTRA_EDGE_TIMEOUT: expected a number") from None
    number(timeout, "LOGENTRA_EDGE_TIMEOUT", 0.001, 60)
    verify = True
    if cafile := env.get("LOGENTRA_CA_BUNDLE"):
        try:
            verify = ssl.create_default_context(cafile=cafile)
        except (OSError, ValueError):
            raise EdgeError("LOGENTRA_CA_BUNDLE: could not load the PEM trust bundle") from None
    return Connection(url.rstrip("/"), token, verify, timeout, env.get("LOGENTRA_EDGE_ALLOW_BROAD_TOKEN") == "1", cleartext)
