"""SMTP transport. Only the worker and explicit test-send call this code."""

import re
import smtplib
import ssl
from email.message import EmailMessage

from pydantic import BaseModel, Field
from typing import Literal

from .types import Message, NotificationChannel


def plausible_email(value: str | None) -> str | None:
    address = (value or "").strip()
    if len(address) > 254:
        return None
    local, separator, host = address.partition("@")
    if not separator or len(local) > 64 or not re.fullmatch(r"[a-zA-Z0-9.!#$%&'*+/=?^_`{|}~-]+", local):
        return None
    if local.startswith(".") or local.endswith(".") or ".." in local:
        return None
    labels = host.split(".")
    if len(labels) < 2 or not all(re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9-]{0,62}", label)
                                  and not label.endswith("-") for label in labels):
        return None
    return address


class EmailConfig(BaseModel):
    host: str = Field(min_length=1, max_length=253, pattern=r"^[a-zA-Z0-9.:-]+$")
    port: int = Field(default=587, ge=1, le=65535)
    tls: Literal["starttls", "ssl", "none"] = "starttls"
    username: str = Field(default="", max_length=254)
    from_address: str


def validate(config):
    result = EmailConfig.model_validate(config).model_dump()
    sender = plausible_email(result["from_address"])
    if not sender:
        raise ValueError("Enter a valid From address")
    result["from_address"] = sender
    return result


def send(config: dict, secret: str, target: str, message: Message) -> None:
    mail = EmailMessage()
    mail["Subject"] = message.subject
    mail["From"] = config["from_address"]
    mail["To"] = target
    mail.set_content(message.body)
    mail.add_alternative(message.html, subtype="html")
    context = ssl.create_default_context()
    host, port = config["host"], config["port"]
    smtp = (smtplib.SMTP_SSL(host, port, timeout=10, context=context)
            if config["tls"] == "ssl" else smtplib.SMTP(host, port, timeout=10))
    # Close without a QUIT round trip so a post-send disconnect doesn't cause a duplicate.
    try:
        if config["tls"] == "starttls":
            smtp.starttls(context=context)
        if config["username"]:
            smtp.login(config["username"], secret)
        smtp.send_message(mail)
    finally:
        smtp.close()


EMAIL = NotificationChannel(
    "email", "Email",
    (
        {"key": "host", "label": "SMTP host"},
        {"key": "port", "label": "SMTP port", "type": "number", "default": 587},
        {"key": "tls", "label": "TLS", "options": ["starttls", "ssl", "none"], "default": "starttls"},
        {"key": "username", "label": "SMTP username"},
        {"key": "from_address", "label": "From address", "type": "email"},
    ),
    validate, lambda user: plausible_email(user.email), send, "Missing or invalid email",
    ("LOGENTRA_SMTP_PASSWORD", "LOGBOOK_SMTP_PASSWORD"),
)
