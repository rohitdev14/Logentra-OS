import socket
import ssl

import httpx
import pytest

from logentra_server.outbound_http import NetPolicy, OutboundError, PostResult, post_json


URL = "https://relay.northbrook.example/northbrook-placeholder"


class UnreadBody(httpx.SyncByteStream):
    def __iter__(self):
        pytest.fail("The provider response body must stay unread")


def dns_answer(address, port):
    return [(socket.AF_INET6 if ":" in address else socket.AF_INET, socket.SOCK_STREAM,
             0, "", (address, port))]


@pytest.mark.parametrize("private", ["10.0.0.1", "127.0.0.1", "169.254.0.1", "224.0.0.1",
                                      "240.0.0.1", "::ffff:127.0.0.1"])
@pytest.mark.parametrize("use_bundle", [False, True])
def test_pinned_post_rechecks_dns_and_verifies_tls(monkeypatch, private, use_bundle, caplog, request):
    ca_bundle = request.getfixturevalue("portable_ca_bundle") if use_bundle else ""
    answers = iter(("1.1.1.1", private))
    monkeypatch.setattr(socket, "getaddrinfo", lambda host, port, **_: dns_answer(next(answers), port))

    def send(request):
        assert request.url.host == "1.1.1.1"
        assert request.headers["Host"] == "relay.northbrook.example"
        assert request.extensions["sni_hostname"] == "relay.northbrook.example"
        assert request.extensions["timeout"]["connect"] == 5
        return httpx.Response(302, headers={"Location": "https://other.northbrook.example/",
                                           "Retry-After": "4200"}, stream=UnreadBody())

    def transport(*, verify, trust_env):
        assert verify.verify_mode == ssl.CERT_REQUIRED and verify.check_hostname
        assert trust_env is False
        return httpx.MockTransport(send)

    monkeypatch.setattr(httpx, "HTTPTransport", transport)
    policy = NetPolicy(ca_bundle=ca_bundle)
    assert post_json(URL, b"{}", {}, policy) == PostResult(302, 4200)
    with pytest.raises(OutboundError, match="^not_allowed$"):
        post_json(URL, b"{}", {}, policy)
    assert "northbrook" not in caplog.text


def test_explicit_host_port_and_dns_error(monkeypatch):
    url = "https://relay.northbrook.example:8443/northbrook-placeholder"
    allow = NetPolicy(allowed_hosts=("relay.northbrook.example",))
    monkeypatch.setattr(socket, "getaddrinfo", lambda host, port, **_: dns_answer("127.0.0.1", port))

    def send(request):
        assert request.url.host == "127.0.0.1"
        assert request.url.port == 8443
        assert request.headers["Host"] == "relay.northbrook.example:8443"
        return httpx.Response(429, headers={"Retry-After": "Wed, 21 Oct 2026 07:28:00 GMT"}, stream=UnreadBody())

    monkeypatch.setattr(httpx, "HTTPTransport", lambda **_: httpx.MockTransport(send))
    assert post_json(url, b"{}", {}, allow) == PostResult(429)
    for bad_url in (url, URL.replace("https:", "http:"), URL + "#secret"):
        with pytest.raises(OutboundError, match="^not_allowed$"):
            post_json(bad_url, b"{}", {}, NetPolicy())

    def dns_failure(*args, **kwargs):
        raise socket.gaierror("private relay address")

    monkeypatch.setattr(socket, "getaddrinfo", dns_failure)
    with pytest.raises(OutboundError, match="^connection$"):
        post_json(url, b"{}", {}, allow)


def test_legacy_webhook_uses_shared_transport_with_existing_headers(monkeypatch):
    from types import SimpleNamespace
    from logentra_server import events

    monkeypatch.setattr(socket, "getaddrinfo", lambda _host, port, **_: dns_answer("127.0.0.1", port))
    body = b'{"equipment":"P-101"}'

    def send(request):
        assert request.url == "http://127.0.0.1:8080/northbrook-placeholder"
        assert request.headers["Host"] == "relay.northbrook.example:8080"
        assert request.headers["X-Logentra-Event"] == request.headers["X-Logbook-Event"] == "out_of_range"
        assert request.headers["X-Logentra-Event-ID"] == "whd_northbrook"
        expected = "sha256=" + events.sign_payload("northbrook-example", body)
        assert request.headers["X-Logentra-Signature"] == request.headers["X-Logbook-Signature"] == expected
        assert request.content == body
        return httpx.Response(202, stream=UnreadBody())

    monkeypatch.setattr(httpx, "HTTPTransport", lambda **_: httpx.MockTransport(send))
    url = URL.replace("https:", "http:").replace(".example/", ".example:8080/")
    assert events.send_webhook(url, "out_of_range", "whd_northbrook", body, "northbrook-example",
                               SimpleNamespace(webhook_private_destinations=True)) == 202
