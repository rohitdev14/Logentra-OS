import ast
import json
import logging
import ssl
import tomllib
from dataclasses import replace
from pathlib import Path

import pytest
import yaml

import logentra_edge
from logentra_edge.__main__ import main
from logentra_edge.config import load_config, load_connection
from logentra_edge.decode import decode
from logentra_edge.errors import EdgeError, install_redaction, is_tls_error
from logentra_edge.modbus import ReadOnlyModbus

EXAMPLE = Path("examples/edge/northbrook-point-map.yaml")


@pytest.fixture
def point_map():
    return yaml.safe_load(EXAMPLE.read_text())


@pytest.fixture
def config(tmp_path, point_map, monkeypatch):
    # Alembic's logging configuration can disable loggers imported during collection.
    for name in ("poller", "sender", "outbox"):
        monkeypatch.setattr(logging.getLogger(f"logentra_edge.{name}"), "disabled", False)
    path = tmp_path / "test.json"
    path.write_text(json.dumps(point_map))
    return load_config(path)


def test_maps_and_cli(config, capsys):
    example = load_config(EXAMPLE)
    assert config.devices == example.devices
    assert main(["validate", "--config", str(EXAMPLE)]) == 0
    assert "valid" in capsys.readouterr().out
    assert main(["status", "--config", str(EXAMPLE)]) == 2


@pytest.mark.parametrize(("section", "key", "value"), [
    ("root", "edge_id", "." * 65), ("root", "token", "example"), ("root", "clock_skew_warn_s", -1),
    ("root", "devices", []), ("buffer", "max_rows", 0), ("buffer", "max_age_days", 0),
    ("buffer", "path", 12), ("push", "batch_size", 501), ("push", "flush_interval_s", 61),
    ("device", "transport", "rtu"), ("device", "transport", "udp"), ("device", "port", 65536),
    ("device", "unit_id", 256), ("device", "timeout_s", 0.49), ("device", "request_gap_ms", 1001),
    ("device", "points", []), ("point", "address", 65535), ("point", "address", True),
    ("point", "interval_s", 4), ("point", "interval_s", 86401), ("point", "scale", float("inf")),
    ("point", "offset", "1"), ("point", "type", "bool"), ("point", "function", "coil"),
    ("point", "word_order", "middle"), ("point", "equipment_id", "some-id"),
    ("point", "unit", 14), ("point", "unknown", "value"),
    *[("point", "function", value) for value in ("write", "write_coil", 6, 16, 15, 5, 22, 23)],
])
def test_strict_fields(tmp_path, point_map, section, key, value):
    device = point_map["devices"][0]
    sections = {**point_map, "root": point_map, "device": device, "point": device["points"][0]}
    sections[section][key] = value
    path = tmp_path / "invalid.yaml"
    path.write_text(yaml.safe_dump(point_map))
    with pytest.raises(EdgeError, match="type" if value == "coil" else key) as error:
        load_config(path)
    if value == "rtu":
        assert "RTU is not supported in this alpha" in str(error.value)


@pytest.mark.parametrize("kind", ["device", "point", "destination", "device limit", "point limit"])
def test_duplicate_and_count_limits(tmp_path, point_map, kind):
    device = point_map["devices"][0]
    point = device["points"][0]
    if kind == "device":
        point_map["devices"].append(device.copy())
    elif kind == "point":
        device["points"].append(point.copy())
    elif kind == "destination":
        device["points"].append({**point, "id": "second"})
    elif kind == "device limit":
        point_map["devices"] = [device] * 51
    else:
        device["points"] = [point] * 501
    path = tmp_path / "invalid.json"
    path.write_text(json.dumps(point_map))
    with pytest.raises(EdgeError, match="duplicate|expected 1 to"):
        load_config(path)


@pytest.mark.parametrize("url", [
    "http://192.0.2.5", "https://example.invalid/?", "https://example.invalid/#",
    "https://user:pw@example.invalid", "https://example.invalid:65536", "ftp://localhost",
])
def test_bad_url(url):
    with pytest.raises(EdgeError, match="LOGENTRA_URL"):
        load_connection({"LOGENTRA_URL": url, "LOGENTRA_TOKEN": "fixture"})


@pytest.mark.parametrize("host", ["localhost", "127.0.0.2", "[::1]"])
def test_url_and_ca(host, tmp_path):
    import certifi

    env = {"LOGENTRA_URL": f"http://{host}", "LOGENTRA_TOKEN": "fixture", "LOGENTRA_CA_BUNDLE": certifi.where()}
    connection = load_connection(env)
    assert not connection.cleartext
    assert connection.verify.verify_mode == ssl.CERT_REQUIRED and connection.verify.check_hostname
    assert "fixture" not in repr(connection)
    env.update(LOGENTRA_URL="http://192.0.2.1", LOGENTRA_EDGE_ALLOW_HTTP="1", LOGENTRA_EDGE_TIMEOUT="60")
    assert load_connection(env).cleartext
    with pytest.raises(EdgeError, match="TIMEOUT"):
        load_connection({**env, "LOGENTRA_EDGE_TIMEOUT": "inf"})
    with pytest.raises(EdgeError, match="CA_BUNDLE"):
        load_connection({**env, "LOGENTRA_CA_BUNDLE": str(tmp_path / "missing")})


@pytest.mark.parametrize(("kind", "words", "raw"), [
    ("bool", [True], 1), ("int16", [65534], -2), ("uint16", [65534], 65534),
    ("int32", [65535, 65534], -2), ("uint32", [1, 2], 65538),
    ("float32", [0xc020, 0], -2.5), ("int64", [65535, 65535, 65535, 65534], -2),
    ("uint64", [0, 1, 2, 3], 4295098371), ("float64", [0x4004, 0, 0, 0], 2.5),
])
@pytest.mark.parametrize("order", ["big", "little"])
def test_decode_vectors(config, kind, words, raw, order):
    point = replace(config.devices[0].points[0], type=kind, word_order=order, scale=2, offset=-3)
    assert decode(point, words if order == "big" else words[::-1]) == (raw, raw * 2 - 3)


@pytest.mark.parametrize("word", [0x7fc0, 0x7f80, 0xff80])
def test_nonfinite(config, word):
    with pytest.raises(EdgeError, match="finite"):
        decode(config.devices[0].points[0], [word, 0])


def test_package_boundaries_and_version(monkeypatch):
    def missing(_name):
        raise logentra_edge.PackageNotFoundError

    # Exercise the fallback without mutating the process's imported package.
    import importlib.metadata
    monkeypatch.setattr(importlib.metadata, "version", missing)
    namespace = {}
    exec(compile(Path(logentra_edge.__file__).read_text(), logentra_edge.__file__, "exec"), namespace)
    assert namespace["__version__"] == tomllib.loads(Path("pyproject.toml").read_text())["project"]["version"]
    denied = {"logentra_edge": {"logentra_server", "logentra_mcp", "sqlalchemy", "fastapi"},
              "logentra_server": {"logentra_edge"}, "logentra_mcp": {"logentra_edge"}}
    for package, blocked in denied.items():
        for path in Path(package).rglob("*.py"):
            for node in ast.walk(ast.parse(path.read_text())):
                if isinstance(node, ast.Import):
                    assert not {alias.name.split(".")[0] for alias in node.names} & blocked, path
                elif isinstance(node, ast.ImportFrom) and node.level == 0:
                    assert node.module.split(".")[0] not in blocked, path
                elif package == "logentra_edge" and isinstance(node, ast.Attribute):
                    assert not node.attr.startswith(("write_", "mask_write", "readwrite", "diag_", "report_slave"))
                    assert node.attr not in {"execute", "send", "client"} or path.name == "outbox.py"
    assert {name for name in vars(ReadOnlyModbus) if not name.startswith("_")} == {"read", "close", "connect"}


def test_implicit_tls_chain_and_log_redaction(caplog):
    token = "fixture-secret"
    old = install_redaction(token)
    try:
        try:
            try:
                raise ssl.SSLCertVerificationError("Authorization: Bearer lbk_fixture")
            except ssl.SSLError:
                raise OSError(token)
        except OSError as error:
            assert is_tls_error(error)
            logging.getLogger("thirdparty.child").exception("request %s", token)
        first, second = OSError(), OSError()
        first.__context__ = second
        second.__cause__ = first
        assert not is_tls_error(first)
    finally:
        logging.setLogRecordFactory(old)
    assert caplog.records
    for record in caplog.records:
        assert token not in repr(record.__dict__)
        assert "lbk_fixture" not in repr(record.__dict__)
        assert "Authorization" not in repr(record.__dict__)
