"""Safe diagnostics shared by the connector's entry points."""
import logging
import re
import ssl
from collections import deque

_KEY = re.compile(r"lbk_[A-Za-z0-9_-]+")
_AUTH = re.compile(r"(?i)authorization[^\r\n]*")


def redact(message, token=""):
    if token:
        message = message.replace(token, "[redacted]")
    return _AUTH.sub("[redacted]", _KEY.sub("[redacted]", message))


class EdgeError(Exception):
    def __init__(self, message):
        super().__init__(redact(message))


def install_redaction(token):
    previous = logging.getLogRecordFactory()

    def safe_record(*args, **kwargs):
        record = previous(*args, **kwargs)
        record.msg = redact(record.getMessage(), token)
        record.args = ()
        if record.exc_info:
            record.exc_text = redact(logging.Formatter().formatException(record.exc_info), token)
            record.exc_info = None
        if record.stack_info:
            record.stack_info = redact(record.stack_info, token)
        return record

    logging.setLogRecordFactory(safe_record)
    logging.getLogger("pymodbus").setLevel(logging.WARNING)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    return previous


def is_tls_error(error):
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
