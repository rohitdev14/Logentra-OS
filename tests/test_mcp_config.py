import builtins
import ssl

import httpx
import pytest

from logentra_mcp.__main__ import main
from logentra_mcp.client import LogentraClient
from logentra_mcp.config import Config
from logentra_mcp.errors import LogentraError

TOKEN = "lbk_config_fixture_only"


@pytest.fixture(autouse=True)
def environment(monkeypatch):
    monkeypatch.setenv("LOGENTRA_URL", "https://logbook.northbrook.example/")
    monkeypatch.setenv("LOGENTRA_TOKEN", TOKEN)
    for var in ("LOGENTRA_MCP_TIMEOUT", "LOGENTRA_CA_BUNDLE", "LOGENTRA_MCP_ALLOW_BROAD_TOKEN"):
        monkeypatch.delenv(var, raising=False)


def test_config_defaults():
    config = Config.from_env()
    assert config.url == "https://logbook.northbrook.example"
    assert config.timeout == 15 and config.verify is True
    assert not config.allow_broad_token and not config.uses_cleartext
    assert TOKEN not in repr(config)


@pytest.mark.parametrize(("var", "value", "message"), [
    ("LOGENTRA_URL", "", "Set both"),
    ("LOGENTRA_TOKEN", "", "Set both"),
    ("LOGENTRA_TOKEN", "bad token", "valid bearer token"),
    ("LOGENTRA_URL", "ftp://logbook.northbrook.example", "HTTP or HTTPS"),
    ("LOGENTRA_URL", f"https://user:{TOKEN}@logbook.northbrook.example", "without credentials"),
    ("LOGENTRA_URL", "https://logbook.northbrook.example?x=1", "without credentials"),
    ("LOGENTRA_URL", "https://logbook.northbrook.example#fragment", "without credentials"),
    ("LOGENTRA_URL", "https://logbook.northbrook.example:nan", "invalid"),
    ("LOGENTRA_MCP_TIMEOUT", "invalid", "must be a number"),
    ("LOGENTRA_MCP_TIMEOUT", "61", "at most 60"),
    ("LOGENTRA_MCP_TIMEOUT", "0", "greater than 0"),
    ("LOGENTRA_MCP_TIMEOUT", "nan", "greater than 0"),
    ("LOGENTRA_CA_BUNDLE", "/missing-ca.pem", "could not be loaded"),
])
def test_invalid_config_exits_cleanly(var, value, message, monkeypatch, capsys):
    monkeypatch.setenv(var, value)
    assert main(["--check"]) == 2
    out, err = capsys.readouterr()
    assert not out and message in err and TOKEN not in err


def test_ca_bundle_enforces_verification(monkeypatch):
    monkeypatch.setenv("LOGENTRA_CA_BUNDLE", str(ssl.get_default_verify_paths().cafile))
    config = Config.from_env()
    assert config.verify.verify_mode == ssl.CERT_REQUIRED and config.verify.check_hostname


@pytest.mark.parametrize(("host", "cleartext"), [
    ("127.0.0.1", False), ("[::1]", False), ("localhost", False),
    ("192.0.2.1", True), ("logbook.northbrook.example", True),
])
def test_http_warning(host, cleartext, monkeypatch, capsys):
    monkeypatch.setenv("LOGENTRA_URL", f"http://{host}")
    config = Config.from_env()
    assert config.uses_cleartext is cleartext

    def transport(request):
        return httpx.Response(401)

    http = httpx.Client(base_url=config.url, transport=httpx.MockTransport(transport))
    monkeypatch.setattr("logentra_mcp.__main__.LogentraClient", lambda config: LogentraClient(config, http))
    assert main([]) == 2
    out, err = capsys.readouterr()
    assert ("travels in clear text" in err) is cleartext
    assert "rejected the token" in err and TOKEN not in err and not out


def test_missing_sdk_and_help(monkeypatch, capsys):
    original_import = builtins.__import__

    def without_sdk(name, *args, **kwargs):
        if name == "server":
            raise ImportError("mcp unavailable")
        return original_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", without_sdk)
    with pytest.raises(SystemExit) as help_exit:
        main(["--help"])
    assert help_exit.value.code == 0
    assert "--check" in capsys.readouterr().out
    assert main([]) == 2
    assert 'pip install "logentra-os[mcp]"' in capsys.readouterr().err


def test_tls_error_is_sanitized():
    config = Config.from_env()

    def transport(request):
        raise httpx.ConnectError(TOKEN) from ssl.SSLCertVerificationError(TOKEN)

    with httpx.Client(base_url=config.url, transport=httpx.MockTransport(transport)) as http:
        with pytest.raises(LogentraError, match="TLS verification failed") as failure:
            LogentraClient(config, http).get("/api/auth/me")
    assert TOKEN not in str(failure.value)
