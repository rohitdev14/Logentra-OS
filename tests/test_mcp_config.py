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


@pytest.mark.parametrize("tls", [True, False])
def test_tls_detection_walks_context_and_terminates_on_cycles(tls):
    config = Config.from_env()

    def transport(request):
        if tls:
            try:
                raise ssl.SSLCertVerificationError(TOKEN)
            except ssl.SSLError:
                raise httpx.ConnectError(TOKEN)
        outer, inner = httpx.ConnectError(TOKEN), OSError(TOKEN)
        outer.__cause__ = inner
        inner.__context__ = outer
        raise outer

    with httpx.Client(base_url=config.url, transport=httpx.MockTransport(transport)) as http:
        message = "TLS verification failed" if tls else "Could not connect"
        with pytest.raises(LogentraError, match=message) as failure:
            LogentraClient(config, http).get("/api/auth/me")
        assert TOKEN not in str(failure.value)


def test_real_self_signed_tls_handshake(tmp_path, monkeypatch):
    import ipaddress
    import threading
    from datetime import datetime, timedelta, timezone
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            payload = b'{"version":"test"}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *args):
            pass

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    subject = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "localhost")])
    now = datetime.now(timezone.utc)
    certificate = (
        x509.CertificateBuilder().subject_name(subject).issuer_name(subject).public_key(key.public_key())
        .serial_number(x509.random_serial_number()).not_valid_before(now - timedelta(days=1))
        .not_valid_after(now + timedelta(days=1))
        .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]), critical=False)
        .sign(key, hashes.SHA256())
    )
    pem = tmp_path / "server.pem"
    pem.write_bytes(certificate.public_bytes(serialization.Encoding.PEM))
    private = tmp_path / "server.key"
    private.write_bytes(key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption(),
    ))
    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        context = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        context.load_cert_chain(pem, private)
        server.socket = context.wrap_socket(server.socket, server_side=True)
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02})
        thread.start()
        try:
            monkeypatch.setenv("LOGENTRA_URL", f"https://127.0.0.1:{server.server_port}")
            with LogentraClient(Config.from_env()) as client:
                with pytest.raises(LogentraError, match="TLS verification failed"):
                    client.get("/api/health")
            monkeypatch.setenv("LOGENTRA_CA_BUNDLE", str(pem))
            with LogentraClient(Config.from_env()) as client:
                assert client.get("/api/health") == {"version": "test"}
        finally:
            server.shutdown()
            thread.join()
