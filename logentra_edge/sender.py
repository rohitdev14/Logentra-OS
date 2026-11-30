"""Deliver stored readings and classify Logentra responses."""
import json
import logging
import random
import ssl
import time
from email.utils import parsedate_to_datetime

import httpx

from . import INGEST_PERMISSIONS, __version__
from .errors import EdgeError, is_tls_error, redact

log = logging.getLogger(__name__)
MAX_BODY = 2 * 1024 * 1024
BULK = "/api/readings/bulk"
SINGLE = "/api/readings"
AUTH = "/api/auth/me"


class RetryLater(EdgeError):
    def __init__(self, message, *, authentication=False):
        super().__init__(message)
        self.authentication = authentication


class Sender:
    def __init__(self, connection, config, outbox=None, client=None, *, monotonic=time.monotonic):
        self.connection = connection
        self._outbox = outbox
        self._http = client if client is not None else httpx.Client(
            base_url=connection.url, verify=connection.verify, follow_redirects=False,
            timeout=connection.timeout, trust_env=False,
        )
        self._owns_http = client is None
        self._headers = {
            "Authorization": f"Bearer {connection.token}", "Accept": "application/json",
            "Accept-Encoding": "identity", "Content-Type": "application/json",
            "User-Agent": f"logentra-edge/{__version__}",
        }
        self._skew_limit = config.clock_skew_warn_s
        self._last_skew = None
        self.batch_size = config.batch_size
        self._monotonic = monotonic
        self._resume_at = float("-inf")
        self._last_error_at = {}
        self._failures = 0
        self._rejections = {}
        self._deadline = None

    def attach_outbox(self, outbox):
        self._outbox = outbox
        if self._last_skew is not None:
            outbox.set_meta("last_skew_s", self._last_skew)

    def close(self):
        if self._owns_http:
            self._http.close()

    def suspended(self, point_id):
        return self._rejections.get(point_id, 0) >= 5

    def ready(self):
        return self._monotonic() >= self._resume_at and self._outbox.ready(self.batch_size)

    def _timeout(self):
        if self._deadline is None:
            return self.connection.timeout
        remaining = self._deadline - self._monotonic()
        if remaining <= 0:
            raise RetryLater("Final flush time expired")
        return min(remaining, self.connection.timeout)

    def _request(self, path, content=None):
        try:
            with self._http.stream(
                "GET" if content is None else "POST", path, headers=self._headers,
                content=content, follow_redirects=False, timeout=self._timeout(),
            ) as response:
                status = response.status_code
                date = response.headers.get("date")
                if 300 <= status < 400:
                    raise RetryLater("Logentra returned an unexpected redirect")
                # Even a gateway-generated HTML response must halt on 401.
                if status in {408, 429} or status >= 500:
                    raise RetryLater(f"Logentra returned HTTP {status}")
                if response.headers.get("content-encoding", "identity").lower() != "identity":
                    if status in {401, 403}:
                        return status, {}
                    raise RetryLater("Logentra returned an unexpected content encoding")
                body = bytearray()
                for chunk in response.iter_bytes():
                    self._timeout()
                    if len(body) + len(chunk) > MAX_BODY:
                        if status in {401, 403}:
                            return status, {}
                        raise RetryLater("Logentra's response exceeds 2 MiB")
                    body.extend(chunk)
                try:
                    data = json.loads(body)
                    if not isinstance(data, dict):
                        raise ValueError
                except (ValueError, RecursionError):
                    if status in {401, 403}:
                        return status, {}
                    raise RetryLater("Logentra returned an invalid JSON response") from None
        except httpx.TimeoutException:
            raise RetryLater("The request to Logentra timed out") from None
        except (httpx.HTTPError, ssl.SSLError, httpx.InvalidURL) as error:
            if is_tls_error(error):
                raise RetryLater("TLS verification failed when connecting to Logentra.") from None
            raise RetryLater("Could not complete the HTTP request to Logentra") from None
        if 200 <= status < 300 and date:
            self._record_skew(date)
        return status, data

    def _record_skew(self, date):
        try:
            skew = round(parsedate_to_datetime(date).timestamp() - time.time(), 2)
        except (ValueError, OverflowError, OSError):
            return
        self._last_skew = skew
        if self._outbox is not None:
            self._outbox.set_meta("last_skew_s", skew)
        if abs(skew) > self._skew_limit:
            log.warning("Logentra's Date header differs from the edge clock by %.2f seconds", skew)

    def _detail(self, data):
        detail = data.get("detail")
        if isinstance(detail, (str, dict, list)):
            text = detail if isinstance(detail, str) else json.dumps(detail, ensure_ascii=True)
            return " ".join(redact(text, self.connection.token).split())[:400] or "No details provided"
        return "No details provided"

    def _auth_failure(self, status, data):
        return RetryLater(
            f"Logentra rejected the token ({status}): {self._detail(data).rstrip('.')}. "
            "It may be revoked or expired; create a new key and restart.",
            authentication=True,
        )

    @staticmethod
    def _permissions(data):
        permissions = data.get("permissions")
        if not isinstance(permissions, list) or any(not isinstance(item, str) for item in permissions):
            raise RetryLater("Logentra returned invalid token permissions")
        return set(permissions)

    def startup(self):
        if self.connection.cleartext:
            log.warning("HTTP override enabled: readings and the token travel in clear text")
        status, data = self._request(AUTH)
        if status in {401, 403}:
            raise self._auth_failure(status, data)
        if status != 200:
            raise EdgeError(f"Could not verify Logentra token permissions (HTTP {status})")
        permissions = self._permissions(data)
        extras = permissions - INGEST_PERMISSIONS
        if extras or data.get("mode") in {"open", "legacy_key"}:
            extra_text = redact(", ".join(sorted(extras)), self.connection.token)[:1024]
            message = (
                f"This token can do more than write readings (extra: {extra_text or 'server authentication mode'}). "
                "Create a key with role ingest for a dedicated service user and use that."
            )
            if not self.connection.allow_broad:
                raise EdgeError(message)
            log.warning("Broad token override enabled. %s", message)
        if not INGEST_PERMISSIONS <= permissions:
            raise EdgeError("The Logentra token needs readings.write")
        status, data = self._request("/api/health")
        if status == 200:
            version = data.get("version")
            display = redact(version, self.connection.token)[:100] if isinstance(version, str) else "unknown"
            log.info("Logentra server version %s", display)
        else:
            raise EdgeError(f"Could not check Logentra health (HTTP {status})")

    def _classify_auth(self, status, data):
        if status == 401:
            raise self._auth_failure(status, data)
        if status == 403:
            me_status, me = self._request(AUTH)
            if me_status in {401, 403} or me_status == 200 and not INGEST_PERMISSIONS <= self._permissions(me):
                raise self._auth_failure(status, data)
            if me_status != 200:
                raise RetryLater(f"Could not recheck Logentra token permissions (HTTP {me_status})")

    def _accepted(self, row):
        if not self.suspended(row.point_id):
            self._rejections.pop(row.point_id, None)

    def _reject(self, row, status, data):
        reason = f"http_{status}"
        detail = data.get("detail")
        if status == 400 and isinstance(detail, dict):
            skipped = detail.get("skipped_items")
            if isinstance(skipped, list) and skipped and isinstance(skipped[0], dict):
                supplied = skipped[0].get("reason")
                if supplied in ("unknown_equipment", "missing_parameter", "invalid_value", "invalid_timestamp"):
                    reason = supplied
        self._outbox.dead_letter(row, reason, status, self._detail(data))
        count = self._rejections.get(row.point_id, 0) + 1
        self._rejections[row.point_id] = count
        if count == 5:
            self._outbox.set_meta(f"point:{row.point_id}", 1)
            log.error("Point %s suspended until restart after five consecutive rejections", row.point_id)

    def _single(self, row):
        status, data = self._request(SINGLE, row.payload.encode())
        self._classify_auth(status, data)
        if status in {200, 201}:
            self._outbox.acknowledge([row])
            self._accepted(row)
        elif 400 <= status < 500:
            self._reject(row, status, data)
        else:
            raise RetryLater(f"Unexpected response to a reading (HTTP {status})")

    def _bulk(self, rows):
        body = b'{"readings":[' + b",".join(row.payload.encode() for row in rows) + b"]}"
        status, data = self._request(BULK, body)
        self._classify_auth(status, data)
        if status == 200:
            results = data.get("results", [])
            if not isinstance(results, list):
                raise RetryLater("Logentra returned invalid bulk results")
            keys = set()
            for result in results:
                reading = result.get("reading") if isinstance(result, dict) else None
                key = reading.get("idempotency_key") if isinstance(reading, dict) else None
                if not isinstance(key, str):
                    raise RetryLater("Logentra returned an invalid bulk result")
                keys.add(key)
            self._outbox.acknowledge([row for row in rows if row.idem_key in keys])
            remaining = iter(rows)
            try:
                for row in remaining:
                    if row.idem_key in keys:
                        self._accepted(row)
                    else:
                        self._single(row)
            finally:
                # A transient single-row failure does not undo the bulk acknowledgments.
                for row in remaining:
                    if row.idem_key in keys:
                        self._accepted(row)
        elif 400 <= status < 500:
            if status == 413:
                self.batch_size = max(1, self.batch_size // 2)
            if len(rows) == 1:
                self._reject(rows[0], status, data)
            else:
                middle = len(rows) // 2
                self._bulk(rows[:middle])
                self._bulk(rows[middle:])
        else:
            raise RetryLater(f"Unexpected bulk response (HTTP {status})")

    def flush(self, *, final_timeout=None):
        if self._monotonic() < self._resume_at:
            return
        rows = self._outbox.due(self.batch_size)
        if not rows:
            return
        self._deadline = None if final_timeout is None else self._monotonic() + final_timeout
        try:
            self._bulk(rows)
        except RetryLater as error:
            self._failures += 1
            now = self._monotonic()
            exponent = min(9, max(self._failures - 1, *(row.attempts for row in rows)))
            jitter = random.uniform(0.8, 1.2)  # noqa: S311 - retry jitter is not security-sensitive
            delay = 300 if error.authentication else min(300, max(1, 2**exponent * jitter))
            self._resume_at = now + delay
            self._outbox.defer(rows, delay)
            if now - self._last_error_at.get(error.authentication, float("-inf")) >= 60:
                report = log.error if error.authentication else log.warning
                report("%s", error)
                self._last_error_at[error.authentication] = now
        else:
            self._failures = 0
            self._last_error_at.clear()
        finally:
            self._deadline = None
