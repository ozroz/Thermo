"""SQLite access layer.

The host service is the SOLE writer to SQLite. A single module-level connection
is guarded by a lock so concurrent FastAPI requests serialize their writes while
WAL mode keeps reads non-blocking.
"""
from __future__ import annotations

import json
import math
import os
import sqlite3
import threading
from datetime import datetime, timezone
from typing import Iterator, List, Optional, Tuple

from .models import IngestSample

DB_PATH = os.environ.get("DB_PATH", os.path.join("data", "thermo.db"))
DB_MAX_BYTES = int(os.environ.get("DB_MAX_BYTES", str(5 * 1024 * 1024 * 1024)))
GAP_THRESHOLD_S = float(os.environ.get("GAP_THRESHOLD_S", "5"))

# Delete this many rows per pruning pass once the cap is hit.
_PRUNE_BATCH = 50_000
# Only re-check the on-disk size every N inserts to keep ingest cheap.
_SIZE_CHECK_EVERY = 200

# Each thread (uvicorn runs sync endpoints in a threadpool) gets its OWN
# sqlite3 connection. Sharing one Connection across threads risks "recursive
# use of cursors" and other interleaving errors; WAL allows concurrent readers
# alongside the single writer. The lock below serialises writers only.
_local = threading.local()
_lock = threading.Lock()
_insert_counter = 0
_initialized = False


def _conn() -> sqlite3.Connection:
    conn = getattr(_local, "conn", None)
    if conn is None:
        directory = os.path.dirname(DB_PATH)
        if directory:
            os.makedirs(directory, exist_ok=True)
        conn = sqlite3.connect(DB_PATH, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        conn.execute("PRAGMA busy_timeout=5000;")
        _local.conn = conn
    return conn


def init_db() -> None:
    global _initialized
    with _lock:
        conn = _conn()
        # INCREMENTAL auto-vacuum (set on a fresh DB before tables exist) lets
        # retention reclaim space cheaply without a full-file VACUUM.
        conn.execute("PRAGMA auto_vacuum=INCREMENTAL;")
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS readings (
                id      INTEGER PRIMARY KEY AUTOINCREMENT,
                ts      TEXT    NOT NULL,
                channel INTEGER NOT NULL,
                tc_type TEXT    NOT NULL,
                temp_c  REAL,
                cj_c    REAL
            );
            CREATE INDEX IF NOT EXISTS idx_readings_channel_ts
                ON readings (channel, ts);
            CREATE INDEX IF NOT EXISTS idx_readings_ts ON readings (ts);

            CREATE TABLE IF NOT EXISTS channel_names (
                channel INTEGER PRIMARY KEY,
                name    TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS settings (
                key   TEXT PRIMARY KEY,
                value TEXT
            );
            """
        )
        conn.commit()


CAPTURE_KEY = "capture_start_ts"


def get_setting(key: str) -> Optional[str]:
    conn = _conn()
    row = conn.execute(
        "SELECT value FROM settings WHERE key = ?", (key,)
    ).fetchone()
    return row["value"] if row else None


def set_setting(key: str, value: Optional[str]) -> None:
    with _lock:
        conn = _conn()
        if value is None:
            conn.execute("DELETE FROM settings WHERE key = ?", (key,))
        else:
            conn.execute(
                "INSERT INTO settings (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, value),
            )
        conn.commit()


def get_capture_start() -> Optional[str]:
    """ISO-8601 timestamp marking the capture origin, or None if unset."""
    return get_setting(CAPTURE_KEY)


def set_capture_start(ts: str) -> None:
    set_setting(CAPTURE_KEY, ts)


def ensure_capture_start() -> str:
    """Return the capture origin, initializing it once (to now) if unset.

    A persistent origin means the chart/CSV timeline is stable across page
    refreshes and host restarts; only the Capture button moves it.
    """
    ts = get_setting(CAPTURE_KEY)
    if ts is None:
        ts = datetime.now(timezone.utc).isoformat()
        set_setting(CAPTURE_KEY, ts)
    return ts


def close_db() -> None:
    conn = getattr(_local, "conn", None)
    if conn is not None:
        conn.close()
        _local.conn = None


def get_channel_names() -> dict:
    """Return {channel: name} for channels with a custom name set."""
    conn = _conn()
    rows = conn.execute(
        "SELECT channel, name FROM channel_names ORDER BY channel"
    ).fetchall()
    return {r["channel"]: r["name"] for r in rows}


def set_channel_name(channel: int, name: str) -> None:
    """Upsert a channel name. An empty name clears it (back to default)."""
    name = (name or "").strip()
    with _lock:
        conn = _conn()
        if name:
            conn.execute(
                "INSERT INTO channel_names (channel, name) VALUES (?, ?) "
                "ON CONFLICT(channel) DO UPDATE SET name=excluded.name",
                (channel, name),
            )
        else:
            conn.execute(
                "DELETE FROM channel_names WHERE channel = ?", (channel,)
            )
        conn.commit()


# Default max-temperature alarm (°C) applied to every channel unless overridden.
DEFAULT_HIGH_C = float(os.environ.get("DEFAULT_HIGH_C", "80"))
# New key (old "thresholds" low/high data is intentionally ignored).
_HIGH_KEY = "high_thresholds"


def get_high_overrides() -> dict:
    """Return {channel: max_alarm_c} for channels with a custom max."""
    raw = get_setting(_HIGH_KEY)
    if not raw:
        return {}
    try:
        data = json.loads(raw)
    except (ValueError, TypeError):
        return {}
    out: dict = {}
    for k, v in data.items():
        # Tolerate the legacy {"low":.., "high":..} shape.
        if isinstance(v, dict):
            v = v.get("high")
        if v is not None:
            out[int(k)] = v
    return out


def get_effective_high(channel: int) -> float:
    return get_high_overrides().get(channel, DEFAULT_HIGH_C)


def set_high_threshold(channel: int, high: Optional[float]) -> None:
    """Set a channel's max-alarm override. None clears it (back to default)."""
    data = get_high_overrides()
    if high is None:
        data.pop(channel, None)
    else:
        data[channel] = high
    set_setting(_HIGH_KEY, json.dumps({str(k): v for k, v in data.items()}))


def _safe(value) -> Optional[float]:
    """Reject NaN/inf so they never reach storage, CSV, or the dashboard JSON."""
    if value is None:
        return None
    try:
        f = float(value)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def insert_sample(sample: IngestSample) -> int:
    """Insert one combined sample as one row per channel. Returns row count."""
    global _insert_counter
    cj = _safe(sample.cj_c)
    rows = [
        (sample.ts, ch.channel, ch.tc_type, _safe(ch.temp_c), cj)
        for ch in sample.channels
    ]
    if not rows:
        return 0
    with _lock:
        conn = _conn()
        conn.executemany(
            "INSERT INTO readings (ts, channel, tc_type, temp_c, cj_c) "
            "VALUES (?, ?, ?, ?, ?)",
            rows,
        )
        conn.commit()
        _insert_counter += 1
        if _insert_counter % _SIZE_CHECK_EVERY == 0:
            _enforce_retention(conn)
    return len(rows)


def clear_readings() -> int:
    """Delete ALL readings and reclaim disk. Returns the row count removed."""
    with _lock:
        conn = _conn()
        n = conn.execute("SELECT COUNT(*) AS c FROM readings").fetchone()["c"]
        conn.execute("DELETE FROM readings")
        conn.commit()
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
        conn.execute("PRAGMA incremental_vacuum;")
        conn.commit()
    return n


def _enforce_retention(conn: sqlite3.Connection) -> None:
    """Delete oldest rows while the DB file exceeds DB_MAX_BYTES.

    Uses incremental_vacuum (cheap) rather than a full VACUUM, which would
    rewrite the entire file under the write lock and stall ingest.
    """
    if _db_size_bytes() <= DB_MAX_BYTES:
        return
    while _db_size_bytes() > DB_MAX_BYTES:
        cur = conn.execute(
            "DELETE FROM readings WHERE id IN ("
            "SELECT id FROM readings ORDER BY id ASC LIMIT ?)",
            (_PRUNE_BATCH,),
        )
        conn.commit()
        if cur.rowcount == 0:
            break
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
        conn.execute("PRAGMA incremental_vacuum;")
        conn.commit()


def _db_size_bytes() -> int:
    total = 0
    for suffix in ("", "-wal", "-shm"):
        try:
            total += os.path.getsize(DB_PATH + suffix)
        except OSError:
            pass
    return total


def get_latest() -> Tuple[Optional[str], Optional[float], List[sqlite3.Row]]:
    """Return (latest_ts, latest_cj_c, [latest row per channel])."""
    conn = _conn()
    rows = conn.execute(
        "SELECT channel, tc_type, temp_c, cj_c, ts FROM readings "
        "WHERE id IN (SELECT MAX(id) FROM readings GROUP BY channel) "
        "ORDER BY channel"
    ).fetchall()
    latest_ts: Optional[str] = None
    latest_cj: Optional[float] = None
    overall = conn.execute(
        "SELECT ts, cj_c FROM readings ORDER BY id DESC LIMIT 1"
    ).fetchone()
    if overall is not None:
        latest_ts = overall["ts"]
        latest_cj = overall["cj_c"]
    return latest_ts, latest_cj, rows


def get_history(
    channel: int,
    frm: Optional[str],
    to: Optional[str],
    limit: int = 5000,
) -> List[dict]:
    """Time-series for a channel.

    If the range holds more than ``limit`` rows, it is DECIMATED by averaging
    into ``limit`` time-ordered buckets (NULL/None samples excluded) rather than
    truncated, so a wide range keeps its overall shape instead of returning only
    the earliest slice.
    """
    conn = _conn()
    clauses = ["channel = ?"]
    params: List[object] = [channel]
    if frm:
        clauses.append("ts >= ?")
        params.append(frm)
    if to:
        clauses.append("ts <= ?")
        params.append(to)
    where = " AND ".join(clauses)

    total = conn.execute(
        f"SELECT COUNT(*) AS c FROM readings WHERE {where}", params
    ).fetchone()["c"]

    if total <= limit:
        rows = conn.execute(
            f"SELECT ts, temp_c FROM readings WHERE {where} ORDER BY ts ASC",
            params,
        ).fetchall()
        return [{"ts": r["ts"], "temp_c": r["temp_c"]} for r in rows]

    # Decimate: average bucket_size consecutive rows into one point.
    # NOTE: the bucket `?` precedes the WHERE `?`s in the SQL, so it must come
    # first in the parameter list.
    bucket = math.ceil(total / limit)
    rows = conn.execute(
        f"SELECT ts, temp_c, "
        f"(ROW_NUMBER() OVER (ORDER BY ts ASC) - 1) / ? AS bkt "
        f"FROM readings WHERE {where} ORDER BY ts ASC",
        [bucket] + params,
    ).fetchall()

    out: List[dict] = []
    cur_bkt = None
    ts_first = None
    vals: List[float] = []

    def flush():
        if ts_first is not None:
            avg = sum(vals) / len(vals) if vals else None
            out.append({"ts": ts_first, "temp_c": avg})

    for r in rows:
        if r["bkt"] != cur_bkt:
            flush()
            cur_bkt = r["bkt"]
            ts_first = r["ts"]
            vals = []
        if r["temp_c"] is not None:
            vals.append(r["temp_c"])
    flush()
    return out


def get_channels_in_range(
    frm: Optional[str], to: Optional[str]
) -> List[int]:
    """Distinct channels that have data in the range (for CSV columns)."""
    conn = _conn()
    clauses = []
    params: List[object] = []
    if frm:
        clauses.append("ts >= ?")
        params.append(frm)
    if to:
        clauses.append("ts <= ?")
        params.append(to)
    where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    rows = conn.execute(
        f"SELECT DISTINCT channel FROM readings{where} ORDER BY channel",
        params,
    ).fetchall()
    return [r["channel"] for r in rows]


def iter_rows_for_csv(
    frm: Optional[str], to: Optional[str]
) -> Iterator[sqlite3.Row]:
    conn = _conn()
    clauses = []
    params: List[object] = []
    if frm:
        clauses.append("ts >= ?")
        params.append(frm)
    if to:
        clauses.append("ts <= ?")
        params.append(to)
    where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    cursor = conn.execute(
        f"SELECT ts, channel, tc_type, temp_c, cj_c FROM readings{where} "
        f"ORDER BY ts ASC, channel ASC",
        params,
    )
    while True:
        batch = cursor.fetchmany(1000)
        if not batch:
            break
        for row in batch:
            yield row


def get_status() -> dict:
    conn = _conn()
    count = conn.execute("SELECT COUNT(*) AS c FROM readings").fetchone()["c"]
    last = conn.execute(
        "SELECT ts FROM readings ORDER BY id DESC LIMIT 1"
    ).fetchone()
    active = [
        r["channel"]
        for r in conn.execute(
            "SELECT DISTINCT channel FROM readings "
            "WHERE id IN (SELECT MAX(id) FROM readings GROUP BY channel) "
            "ORDER BY channel"
        ).fetchall()
    ]

    last_ts = last["ts"] if last else None
    seconds_since: Optional[float] = None
    connected = False
    if last_ts:
        seconds_since = _seconds_since(last_ts)
        if seconds_since is not None:
            connected = seconds_since <= GAP_THRESHOLD_S

    return {
        "connected": connected,
        "last_reading_ts": last_ts,
        "seconds_since_last": seconds_since,
        "sample_count": count,
        "active_channels": active,
        "max_recent_gap_s": _max_recent_gap(conn),
        "capture_start_ts": get_setting(CAPTURE_KEY),
    }


def _seconds_since(ts: str) -> Optional[float]:
    parsed = _parse_ts(ts)
    if parsed is None:
        return None
    return (datetime.now(timezone.utc) - parsed).total_seconds()


def _max_recent_gap(conn: sqlite3.Connection, window: int = 120) -> Optional[float]:
    """Largest gap (seconds) between the last `window` distinct sample times."""
    rows = conn.execute(
        "SELECT DISTINCT ts FROM readings ORDER BY ts DESC LIMIT ?",
        (window,),
    ).fetchall()
    times = [t for t in (_parse_ts(r["ts"]) for r in rows) if t is not None]
    if len(times) < 2:
        return None
    times.sort()
    return max(
        (b - a).total_seconds() for a, b in zip(times, times[1:])
    )


def _parse_ts(ts: str) -> Optional[datetime]:
    try:
        parsed = datetime.fromisoformat(ts)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed
