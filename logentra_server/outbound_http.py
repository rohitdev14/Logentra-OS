"""Pin outbound HTTP requests to a freshly validated DNS answer."""

import hashlib
import hmac
import ipaddress
import socket
import ssl
from dataclasses import dataclass
from urllib.parse import urlsplit

import httpx


@dataclass(frozen=True, slots=True)
class NetPolicy:
    allow_private: bool = False
    allowed_hosts: tuple[str, ...] = ()
    ca_bundle: str = ""
    timeout: float = 5.0


@dataclass(frozen=True, slots=True)
class PostResult:
    status: int
    retry_after: int | None = None


class OutboundError(ValueError):
    def __init__(self, reason: str):
        self.reason = reason
        super().__init__(reason)


def sign_payload(secret: str, body: bytes) -> str:
    return hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()


def validate_destination(url: str):
    parts = urlsplit(url)
    if (
        parts.scheme not in {"http", "https"} or not parts.hostname
        or parts.username is not None or parts.password is not None or parts.fragment
        or any(ord(char) <= 32 or char == "\\" for char in url)
    ):
        raise ValueError("Invalid webhook destination")
    _ = parts.port
    return parts


def resolve_destination(parts, allow_private: bool):
    host = parts.hostname.encode("idna").decode("ascii")
    port = parts.port or (443 if parts.scheme == "https" else 80)
    addresses = [ipaddress.ip_address(item[4][0]) for item in socket.getaddrinfo(
        host, port, type=socket.SOCK_STREAM
    )]
    if not addresses or (not allow_private and any(
        not address.is_global or address.is_multicast or address.is_reserved
        or (getattr(address, "ipv4_mapped", None) and not address.ipv4_mapped.is_global)
        for address in addresses
    )):
        raise ValueError("Webhook destination is outside the allowed address range")
    return host, str(addresses[0])


def send_webhook(url, event, event_id, body, secret, settings):
    parts = validate_destination(url)
    host, address = resolve_destination(parts, settings.webhook_private_destinations)
    destination = httpx.URL(url).copy_with(host=address)
    headers = {
        "Content-Type": "application/json",
        "X-Logentra-Event": event,
        "X-Logbook-Event": event,
        "X-Logentra-Event-ID": event_id,
        "Host": parts.netloc.encode("idna").decode("ascii"),
    }
    if secret:
        signature = "sha256=" + sign_payload(secret, body)
        headers["X-Logentra-Signature"] = signature
        headers["X-Logbook-Signature"] = signature
    with httpx.Client(timeout=5, trust_env=False, follow_redirects=False) as client:
        request = client.build_request("POST", destination, content=body, headers=headers,
                                       extensions={"sni_hostname": host})
    return _post(request).status


def _post(request, *, verify=True, read_retry_after=False):
    # The low-level transport follows no redirects and does not emit httpx's
    # request URL log. Provider paths and query strings can contain credentials.
    with httpx.HTTPTransport(verify=verify, trust_env=False) as transport:
        response = transport.handle_request(request)
        try:
            value = response.headers.get("Retry-After", "").strip() if read_retry_after else ""
            delay = None
            if value.isascii() and value.isdecimal():
                digits = value.lstrip("0")
                delay = int(digits or "0") if len(digits) <= 18 else 10 ** 18
            return PostResult(response.status_code, delay)
        finally:
            response.close()


def post_json(url, body: bytes, headers: dict, policy: NetPolicy, *, https_only=True) -> PostResult:
    try:
        parts = validate_destination(url)
        host = parts.hostname.encode("idna").decode("ascii").lower()
        listed = host in policy.allowed_hosts
        port = parts.port if parts.port is not None else (443 if parts.scheme == "https" else 80)
        if (https_only and parts.scheme != "https") or port == 0 or (port != 443 and not listed):
            raise ValueError
        _, address = resolve_destination(parts, policy.allow_private or listed)
        destination = httpx.URL(url).copy_with(host=address)
    except (ValueError, httpx.InvalidURL):
        raise OutboundError("not_allowed") from None
    except OSError:
        raise OutboundError("connection") from None
    authority = f"[{host}]" if ":" in host else host
    if parts.port is not None:
        authority += f":{port}"
    headers = {**headers, "Content-Type": "application/json", "Host": authority}
    try:
        verify = ssl.create_default_context(cafile=policy.ca_bundle or None)
        timeout = httpx.Timeout(policy.timeout).as_dict()
        request = httpx.Request("POST", destination, content=body, headers=headers,
                                extensions={"sni_hostname": host, "timeout": timeout})
        return _post(request, verify=verify, read_retry_after=True)
    except (httpx.HTTPError, OSError):
        raise OutboundError("connection") from None


def notification_policy(settings) -> NetPolicy:
    return NetPolicy(allowed_hosts=tuple(settings.notify_allowed_hosts), ca_bundle=settings.notify_ca_bundle)
