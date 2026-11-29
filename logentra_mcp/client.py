"""Bounded GET requests to Logentra's HTTP API."""

import json
import re
import ssl
from collections import deque
from urllib.parse import quote, unquote

import httpx

from . import __version__
from .config import Config
from .errors import LogentraError

MAX_BODY = 2 * 1024 * 1024
_KEY = re.compile(r"lbk_[A-Za-z0-9_-]+")


def _is_tls_error(error):
    pending = deque([(error, 0)])
    seen = set()
    while pending:
        current, depth = pending.popleft()
        if current is None or id(current) in seen or depth > 10:
            continue
        seen.add(id(current))
        if isinstance(current, ssl.SSLError):
            return True
        pending.extend(((current.__cause__, depth + 1), (current.__context__, depth + 1)))
    return False


def path_segment(value: str, *, reserved: tuple[str, ...] = ()) -> str:
    # Reject ambiguous segments even if a proxy decodes them before routing.
    candidate = value
    while candidate and len(value) <= 100:
        if candidate in reserved:
            raise LogentraError("Use the equipment ID for this tag.")
        if candidate in {".", ".."} or any(char in "/\\?#" or not char.isprintable() for char in candidate):
            break
        decoded = unquote(candidate)
        if decoded == candidate:
            return quote(value, safe="")
        candidate = decoded
    raise LogentraError("Use a valid equipment tag or ID of 1 to 100 characters.")


class LogentraClient:
    def __init__(self, config: Config, client: httpx.Client | None = None):
        self._token = config.token
        self._headers = {
            "Authorization": f"Bearer {config.token}",
            "Accept": "application/json",
            "Accept-Encoding": "identity",
            "User-Agent": f"logentra-mcp/{__version__}",
        }
        try:
            self._client = client if client is not None else httpx.Client(
                base_url=config.url, verify=config.verify, follow_redirects=False, timeout=config.timeout,
            )
        except httpx.InvalidURL:
            raise LogentraError("LOGENTRA_URL is invalid.") from None
        except OSError:
            raise LogentraError("Could not initialize TLS verification.") from None
        self._owns_client = client is None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        if self._owns_client:
            self._client.close()

    def _redact(self, value):
        if isinstance(value, str):
            return _KEY.sub("[redacted]", value.replace(self._token, "[redacted]"))
        if isinstance(value, list):
            return [self._redact(item) for item in value]
        if isinstance(value, dict):
            return {self._redact(key): self._redact(item) for key, item in value.items()}
        return value

    def get(self, path: str, params: dict | None = None) -> dict | list:
        params = {key: value for key, value in (params or {}).items() if value is not None}
        if quote(self._token, safe="") in path or any(self._token in str(value) for value in params.values()):
            raise LogentraError("A request argument contains the access token.")
        try:
            with self._client.stream("GET", path, params=params, headers=self._headers,
                                     follow_redirects=False) as response:
                status = response.status_code
                if status >= 500:
                    raise LogentraError("Logentra could not complete the request.")
                if 300 <= status < 400:
                    raise LogentraError("Logentra returned an unexpected redirect.")
                if status == 404:
                    raise LogentraError("Logentra could not find the requested item (404).", status=status)
                content_type = response.headers.get("content-type", "").split(";", 1)[0].lower()
                payload = None
                if content_type == "application/json" or content_type.endswith("+json"):
                    if response.headers.get("content-encoding", "identity").lower() != "identity":
                        raise LogentraError("Logentra returned an unexpected content encoding.")
                    body = bytearray()
                    for chunk in response.iter_bytes():
                        if len(body) + len(chunk) > MAX_BODY:
                            raise LogentraError("Logentra's response exceeds 2 MiB.")
                        body.extend(chunk)
                    try:
                        payload = self._redact(json.loads(body))
                    except (ValueError, RecursionError):
                        raise LogentraError("Logentra returned an invalid JSON response.") from None
                detail = payload.get("detail") if isinstance(payload, dict) else None
                self._check_status(status, detail)
                if not isinstance(payload, (dict, list)):
                    raise LogentraError("Logentra returned an invalid JSON response.")
                return payload
        except httpx.TimeoutException:
            raise LogentraError("The request to Logentra timed out.") from None
        except (httpx.ConnectError, ssl.SSLError) as exc:
            if _is_tls_error(exc):
                raise LogentraError("TLS verification failed when connecting to Logentra.") from None
            raise LogentraError("Could not connect to Logentra.") from None
        except (httpx.HTTPError, httpx.InvalidURL):
            raise LogentraError("The HTTP request to Logentra failed.") from None

    @staticmethod
    def _check_status(status: int, detail):
        detail = " ".join(detail.split())[:400].rstrip(".") if isinstance(detail, str) else "No details provided"
        if status == 401:
            raise LogentraError(
                f"Logentra rejected the token (401): {detail}. It may be revoked or expired; create a new read-only key.",
                status=status,
            )
        if status == 403:
            raise LogentraError(f"The token's role is not allowed to read this (403): {detail}.", status=status)
        if status in {400, 422}:
            raise LogentraError(f"Logentra rejected the request ({status}): {detail}.", status=status)
        if not 200 <= status < 300:
            raise LogentraError("Logentra rejected the HTTP request.", status=status)
