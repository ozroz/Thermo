# Data model & API contract

## SQLite schema

Single table, written only by the host service. WAL mode enabled for concurrent
reads while writing.

```sql
CREATE TABLE IF NOT EXISTS readings (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    ts      TEXT    NOT NULL,   -- logger read-time stamp, UTC ISO-8601
    channel INTEGER NOT NULL,   -- 1..8 thermocouple channel
    tc_type TEXT    NOT NULL,   -- e.g. 'K'
    temp_c  REAL,               -- NULL if channel read failed / disabled
    cj_c    REAL                -- cold-junction temp for this sample (channel 0)
);

CREATE INDEX IF NOT EXISTS idx_readings_channel_ts ON readings (channel, ts);
CREATE INDEX IF NOT EXISTS idx_readings_ts ON readings (ts);
```

One combined sample (all active channels for a single tick) expands to one row
per channel, all sharing the same `ts` and `cj_c`.

### Retention

A ~5 GB cap (`DB_MAX_BYTES`) is enforced by the host: when the DB file exceeds
the threshold, the oldest rows (by `ts`) are deleted in batches and space is
periodically reclaimed via `wal_checkpoint(TRUNCATE)` + `VACUUM`.

## Ingest payload (POST /ingest)

The logger stamps `ts` at read time and POSTs ONE combined sample per tick:

```json
{
  "ts": "2026-06-16T19:31:02.500000+00:00",
  "cj_c": 24.7,
  "channels": [
    { "channel": 1, "tc_type": "K", "temp_c": 23.4 },
    { "channel": 2, "tc_type": "K", "temp_c": 99.1 }
  ]
}
```

## HTTP API

| Method | Path             | Query                         | Returns                                  |
|--------|------------------|-------------------------------|------------------------------------------|
| POST   | `/ingest`        | -                             | `{ "inserted": N }`                      |
| GET    | `/api/latest`    | -                             | newest reading per channel + `cj_c`/`ts` |
| GET    | `/api/history`   | `channel`, `from`, `to`, `limit` | time-series for a channel             |
| GET    | `/api/download`  | `from`, `to`                  | streaming CSV                            |
| GET    | `/api/status`    | -                             | connected?, last reading, gap info       |

`from`/`to` are ISO-8601 timestamps (optional; default = full range).
