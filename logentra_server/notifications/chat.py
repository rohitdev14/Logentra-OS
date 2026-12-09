"""Room destinations and provider payloads."""

import ipaddress
import json
import re
from datetime import datetime, timezone
from urllib.parse import urlsplit

from logentra_server.outbound_http import NetPolicy, OutboundError, post_json, sign_payload, validate_destination

from .types import SECRET_ENV, NotificationChannel

BODY_LIMIT = 20_000
SECRET_ENV_FIELD = {"key": "secret_env", "label": "Secret environment variable"}


def _hostname(value):
    host = value.encode("idna").decode("ascii").lower()
    try:
        ipaddress.ip_address(host)
    except ValueError:
        if len(host) > 253 or not all(
            re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label) for label in host.split(".")
        ):
            raise ValueError from None
    return host


def _destination(url, hosts, policy):
    try:
        if not isinstance(url, str) or len(url) > 4096:
            raise ValueError
        parts = validate_destination(url)
        host = _hostname(parts.hostname)
        listed = host in policy.allowed_hosts
        if parts.scheme != "https" or host.endswith(".") or "#" in url:
            raise ValueError
        if parts.port == 0 or (parts.port not in (None, 443) and not listed):
            raise ValueError
        matches = any(host.endswith(pattern[1:]) if pattern.startswith("*.") else host == pattern
                      for pattern in hosts)
        if not listed and hosts and not matches:
            raise ValueError
        try:
            literal = ipaddress.ip_address(host)
        except ValueError:
            literal = None
        if not listed and literal is not None and (
            not literal.is_global or literal.is_multicast or literal.is_reserved
            or (getattr(literal, "ipv4_mapped", None) and not literal.ipv4_mapped.is_global)
        ):
            raise ValueError
    except (ValueError, TypeError, AttributeError):
        raise OutboundError("not_allowed") from None
    return host


def _short(text, limit):
    return text if len(text) <= limit else text[:limit - 1] + "…"


def _lines(title, facts, link, severity):
    return [title, f"Severity: {severity}", *facts, *([link] if link else [])]


def slack_payload(message, facts, link):
    def escape(text):
        return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")

    lines = _lines(message.subject, facts, link, message.severity)
    return {
        "text": escape(_short("\n".join(lines), 700)),
        "blocks": [{"type": "section", "text": {"type": "plain_text", "text": escape(line)}}
                   for line in lines if line],
    }


def teams_payload(message, facts, link):
    # Escape Markdown syntax that can turn facts into links or formatting.
    special = frozenset("\\`*_{}[]()#+!<>")
    blocks = [{"type": "TextBlock", "wrap": True,
               "text": "".join("\\" + char if char in special else char for char in line)}
              for line in _lines(message.subject, facts, link, message.severity)]
    return {"type": "message", "attachments": [{"contentType": "application/vnd.microsoft.card.adaptive",
             "content": {"type": "AdaptiveCard", "version": "1.4", "body": blocks}}]}


def google_payload(message, facts, link):
    return {"text": "\n".join(_lines(message.subject, facts, link, message.severity))}


def webhook_payload(message, facts, link):
    return {"id": message.delivery_id, "type": message.type_key, "severity": message.severity,
            "title": message.subject, "facts": facts, "link": link,
            "created_at": datetime.fromtimestamp(message.created_at, timezone.utc).isoformat()}


def _body(formatter, message):
    link = message.link if len(message.link) <= 500 else ""
    for count in range(min(20, len(message.facts)), -1, -1):
        remaining = len(message.facts) - count
        shown = min(count, 19) if remaining else count
        facts = [_short(line, 500) for line in message.facts[:shown]]
        if shown < len(message.facts):
            facts.append(f"and {len(message.facts) - shown} more")
        body = json.dumps(formatter(message, facts, link), ensure_ascii=False, separators=(",", ":")).encode()
        if len(body) <= BODY_LIMIT:
            return body
    raise OutboundError("body_limit")


class ProviderStatus(Exception):
    def __init__(self, status, retry_after):
        self.status = status
        self.retry_after = retry_after


def classify(exc):
    if isinstance(exc, ProviderStatus):
        status = exc.status
        return (status in (408, 425, 429) or 500 <= status < 600,
                f"Provider rejected the request (HTTP {status})", exc.retry_after if status == 429 else None)
    reason = exc.reason if isinstance(exc, OutboundError) else None
    if reason == "not_allowed":
        return False, "Destination not allowed"
    if reason == "missing_address":
        return False, "Channel is missing its address"
    if reason == "connection" or isinstance(exc, OSError):
        return True, "Connection to the notification provider failed"
    return False, "Notification provider could not send the message"


def build_channel(key, title, formatter, *, url_in_secret, hosts=(), description):
    fields = (SECRET_ENV_FIELD,) if url_in_secret else (
        {"key": "url", "label": "Endpoint URL", "write_only": True}, SECRET_ENV_FIELD,
    )

    def validate(config):
        env = config.get("secret_env", "")
        if not isinstance(env, str) or (env and not SECRET_ENV.fullmatch(env)):
            raise ValueError
        return config

    def address(config, secret):
        return secret if url_in_secret else config.get("url", "")

    def validate_secret(config, secret, *, policy=NetPolicy()):
        _destination(address(config, secret), hosts, policy)

    def describe(config, secret):
        try:
            return _hostname(urlsplit(address(config, secret)).hostname or "")
        except (ValueError, TypeError, AttributeError):
            return ""

    def send(config, secret, target, message, policy):
        url = address(config, secret)
        if not url:
            raise OutboundError("missing_address")
        _destination(url, hosts, policy)
        body = _body(formatter, message)
        headers = {}
        if not url_in_secret:
            headers = {"X-Logentra-Delivery-ID": message.delivery_id, "X-Logentra-Event": message.type_key}
            if secret:
                headers["X-Logentra-Signature"] = "sha256=" + sign_payload(secret, body)
        result = post_json(url, body, headers, policy)
        if not 200 <= result.status < 300:
            raise ProviderStatus(result.status, result.retry_after)

    return NotificationChannel(key, title, fields, validate, lambda _user: None, send,
                               scope="room", net=True, classify=classify, describe=describe,
                               validate_secret=validate_secret,
                               secret_label="Webhook URL" if url_in_secret else "Signing key", description=description)


SLACK = build_channel("slack", "Slack", slack_payload, url_in_secret=True, hosts=("hooks.slack.com",),
                      description="Use a Slack incoming webhook.")
TEAMS = build_channel("teams", "Microsoft Teams", teams_payload, url_in_secret=True,
                      hosts=("*.logic.azure.com", "*.powerplatform.com"),
                      description="Use a Teams Workflows webhook. Office 365 connector webhooks are retired.")
GOOGLE_CHAT = build_channel("google_chat", "Google Chat", google_payload, url_in_secret=True,
                            hosts=("chat.googleapis.com",), description="Use a Google Chat space webhook.")
WEBHOOK = build_channel("webhook", "JSON webhook", webhook_payload, url_in_secret=False,
                         description="Use an HTTPS endpoint that accepts JSON.")
CHAT_CHANNELS = (SLACK, TEAMS, GOOGLE_CHAT, WEBHOOK)
