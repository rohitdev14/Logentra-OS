"""SQLite storage for exact wire payloads and delivery metadata."""
import json
import logging
import os
import sqlite3
import time
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import sha256
from threading import Lock

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Row:
    seq: int
    point_id: str
    idem_key: str
    payload: str
    attempts: int


def reading(edge_id, point, value, epoch_ms):
    timestamp = datetime.fromtimestamp(epoch_ms / 1000, timezone.utc)
    identity = f"{edge_id}|{point.target}|{epoch_ms // 1000}"
    payload = {
        point.target_key: point.target, "parameter": point.parameter, "value": value,
        "ts": timestamp.isoformat(timespec="milliseconds").replace("+00:00", "Z"),
        "quality": "good", "source": "modbus", "entered_by": f"edge:{edge_id}",
        "idempotency_key": f"edge:{edge_id}:{point.id}:{epoch_ms}",
        "entry_id": f"edge-{sha256(identity.encode()).hexdigest()[:20]}",
    }
    if point.unit is not None:
        payload["unit"] = point.unit
    return payload


class Outbox:
    def __init__(self, config, *, readonly=False, now=time.time, monotonic=time.monotonic):
        path = config.buffer_path
        self._lock = Lock()
        self._now = now
        self._monotonic = monotonic
        self._max_rows = config.max_rows
        self._max_age = config.max_age_days * 86400
        self._drop_warning_at = float("-inf")
        self._pending_drops = 0
        self._duplicate_warning_at = float("-inf")
        if readonly:
            self._db = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, check_same_thread=False)
            return
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT, 0o600)
        os.close(descriptor)
        self._db = sqlite3.connect(path, check_same_thread=False)
        try:
            with self.transaction() as db:
                db.executescript("""
                    PRAGMA journal_mode=WAL;
                    PRAGMA synchronous=NORMAL;
                    CREATE TABLE IF NOT EXISTS outbox(
                        seq INTEGER PRIMARY KEY AUTOINCREMENT, point_id TEXT, idem_key TEXT UNIQUE,
                        payload TEXT, attempts INTEGER DEFAULT 0, next_try_at REAL DEFAULT 0, created_at REAL
                    );
                    CREATE TABLE IF NOT EXISTS dead(
                        seq INTEGER PRIMARY KEY, point_id TEXT, idem_key TEXT, payload TEXT,
                        reason TEXT, http_status INTEGER, detail TEXT, failed_at REAL
                    );
                    CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value);
                    CREATE TABLE IF NOT EXISTS sampled(point_id TEXT PRIMARY KEY, latest_ms INTEGER);
                    DELETE FROM meta WHERE key LIKE 'point:%';
                """)
                self._prune(db)
        except Exception:
            self._db.close()
            raise

    def close(self):
        with self._lock:
            self._db.close()

    @contextmanager
    def transaction(self):
        with self._lock, self._db:
            yield self._db

    @staticmethod
    def _set(db, key, value):
        db.execute("INSERT OR REPLACE INTO meta VALUES (?, ?)", (key, value))

    @staticmethod
    def _increment(db, key, amount=1):
        db.execute(
            "INSERT INTO meta VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=value+excluded.value",
            (key, amount),
        )

    def _prune(self, db):
        now = self._now()
        count = db.execute("DELETE FROM outbox WHERE created_at < ?", (now - self._max_age,)).rowcount
        excess = db.execute("SELECT MAX(COUNT(*) - ?, 0) FROM outbox", (self._max_rows,)).fetchone()[0]
        if excess:
            count += db.execute(
                "DELETE FROM outbox WHERE seq IN (SELECT seq FROM outbox ORDER BY seq LIMIT ?)", (excess,),
            ).rowcount
        if count:
            self._increment(db, "dropped_total", count)
            self._pending_drops += count
        if self._pending_drops and now - self._drop_warning_at >= 60:
            log.warning("Dropped %d oldest buffered readings", self._pending_drops)
            self._pending_drops = 0
            self._drop_warning_at = now

    def enqueue(self, edge_id, point, value, epoch_ms):
        payload = reading(edge_id, point, value, epoch_ms)
        wire = json.dumps(payload, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
        with self.transaction() as db:
            result = db.execute("""
                INSERT INTO sampled VALUES (?, ?)
                ON CONFLICT(point_id) DO UPDATE SET latest_ms=excluded.latest_ms
                WHERE sampled.latest_ms < excluded.latest_ms
            """, (f"{edge_id}:{point.id}", epoch_ms))
            if not result.rowcount:
                self._increment(db, "duplicate_total")
                now = self._monotonic()
                if now - self._duplicate_warning_at >= 60:
                    log.warning(
                        "Dropped reading for point %s: timestamp was not newer than its last queued sample",
                        point.id,
                    )
                    self._duplicate_warning_at = now
                return
            db.execute("INSERT INTO outbox(point_id, idem_key, payload, created_at) VALUES (?, ?, ?, ?)",
                       (point.id, payload["idempotency_key"], wire, self._now()))
            self._prune(db)

    def due(self, limit):
        with self.transaction() as db:
            self._prune(db)
            return [Row(*row) for row in db.execute(
                "SELECT seq, point_id, idem_key, payload, attempts FROM outbox "
                "WHERE next_try_at <= ? ORDER BY seq LIMIT ?", (self._now(), limit),
            )]

    def ready(self, limit):
        with self.transaction() as db:
            return db.execute(
                "SELECT COUNT(*) FROM (SELECT 1 FROM outbox WHERE next_try_at <= ? LIMIT ?)",
                (self._now(), limit),
            ).fetchone()[0] >= limit

    def defer(self, rows, delay):
        with self.transaction() as db:
            db.executemany("UPDATE outbox SET attempts=attempts+1, next_try_at=? WHERE seq=?",
                           [(self._now() + delay, row.seq) for row in rows])

    def acknowledge(self, rows):
        if not rows:
            return
        with self.transaction() as db:
            db.executemany("DELETE FROM outbox WHERE seq=?", [(row.seq,) for row in rows])
            self._set(db, "last_push_at", self._now())

    def dead_letter(self, row, reason, status, detail):
        with self.transaction() as db:
            removed = db.execute("DELETE FROM outbox WHERE seq=?", (row.seq,)).rowcount
            if removed:
                db.execute("INSERT INTO dead VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                           (row.seq, row.point_id, row.idem_key, row.payload, reason, status, detail, self._now()))
                db.execute("DELETE FROM dead WHERE seq IN ("
                           "SELECT seq FROM dead ORDER BY failed_at DESC, seq DESC LIMIT -1 OFFSET 1000)")

    def set_meta(self, key, value):
        with self.transaction() as db:
            self._set(db, key, value)

    def status(self):
        with self.transaction() as db:
            depth, oldest = db.execute("SELECT COUNT(*), MIN(created_at) FROM outbox").fetchone()
            dead = db.execute("SELECT COUNT(*) FROM dead").fetchone()[0]
            meta = dict(db.execute("SELECT key, value FROM meta"))
        return {
            "depth": depth, "oldest_age_s": None if oldest is None else max(0, self._now() - oldest),
            "dead_letter_count": dead, "dropped_total": meta.get("dropped_total", 0),
            "duplicate_total": meta.get("duplicate_total", 0), "last_push_at": meta.get("last_push_at"),
            "last_skew_s": meta.get("last_skew_s"),
            "suspended_points": sorted(key[6:] for key in meta if key.startswith("point:")),
        }
