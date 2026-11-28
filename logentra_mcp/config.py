"""Environment settings for the local bridge."""

import ipaddress
import os
import ssl
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from .errors import LogentraError


@dataclass(frozen=True)
class Config:
    url: str
    token: str = field(repr=False)
    timeout: float = 15
    verify: ssl.SSLContext | bool = True
    allow_broad_token: bool = False

    @classmethod
    def from_env(cls) -> "Config":
        url = os.getenv("LOGENTRA_URL", "").strip()
        token = os.getenv("LOGENTRA_TOKEN", "").strip()
        if not url or not token:
            raise LogentraError("Set both LOGENTRA_URL and LOGENTRA_TOKEN.")
        if not token.isascii() or any(not 33 <= ord(char) <= 126 for char in token):
            raise LogentraError("LOGENTRA_TOKEN must be a valid bearer token.")
        try:
            parts = urlsplit(url)
            port = parts.port
        except ValueError:
            raise LogentraError("LOGENTRA_URL is invalid.") from None
        if (parts.scheme not in {"http", "https"} or not parts.hostname
                or parts.username is not None or "?" in url or "#" in url
                or any(char.isspace() or char == "\\" or ord(char) < 32 for char in url)
                or port == 0 or token in url):
            raise LogentraError("LOGENTRA_URL must be an HTTP or HTTPS base URL without credentials, query or fragment.")
        try:
            timeout = float(os.getenv("LOGENTRA_MCP_TIMEOUT", "15"))
        except ValueError:
            raise LogentraError("LOGENTRA_MCP_TIMEOUT must be a number between 0 and 60 seconds.") from None
        if not 0 < timeout <= 60:
            raise LogentraError("LOGENTRA_MCP_TIMEOUT must be greater than 0 and at most 60 seconds.")
        bundle = os.getenv("LOGENTRA_CA_BUNDLE")
        try:
            verify = ssl.create_default_context(cafile=bundle) if bundle else True
        except (OSError, ValueError):
            raise LogentraError("LOGENTRA_CA_BUNDLE could not be loaded as a CA bundle.") from None
        return cls(url.rstrip("/"), token, timeout, verify, os.getenv("LOGENTRA_MCP_ALLOW_BROAD_TOKEN") == "1")

    @property
    def uses_cleartext(self) -> bool:
        parts = urlsplit(self.url)
        if parts.scheme != "http" or parts.hostname == "localhost":
            return False
        try:
            return not ipaddress.ip_address(parts.hostname).is_loopback
        except ValueError:
            return True
