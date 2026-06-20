"""Logger loop: read the TC-08 and POST one combined sample per tick.

The logger is a pure producer. It stamps the timestamp at read time, builds a
single payload containing all active channels, and POSTs it to the host's
``/ingest`` endpoint with retry/backoff. On read errors (e.g. USB
re-enumeration after firmware upload) it closes and reopens the reader.
"""
from __future__ import annotations

import logging
import signal
import sys
import time
from datetime import datetime, timedelta, timezone

import requests

from .config import Config
from .reader import TC08Reader, make_reader

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
)
log = logging.getLogger("logger")

_running = True


def _handle_signal(signum, _frame) -> None:
    global _running
    log.info("received signal %s, shutting down", signum)
    _running = False


def _post_sample(session: requests.Session, url: str, payload: dict) -> bool:
    """POST one sample with bounded retry/backoff. Returns success."""
    delay = 0.5
    for attempt in range(1, 5):
        try:
            resp = session.post(url, json=payload, timeout=5)
            resp.raise_for_status()
            return True
        except requests.RequestException as exc:
            log.warning("POST attempt %d failed: %s", attempt, exc)
            if not _running:
                return False
            time.sleep(delay)
            delay = min(delay * 2, 5.0)
    return False


def _open_with_retry(reader: TC08Reader) -> bool:
    delay = 1.0
    while _running:
        try:
            reader.open()
            log.info("reader opened")
            return True
        except Exception as exc:  # noqa: BLE001 - want to keep retrying
            log.error("reader open failed: %s (retrying in %.1fs)", exc, delay)
            time.sleep(delay)
            delay = min(delay * 2, 10.0)
    return False


def run() -> int:
    config = Config()
    log.info("starting logger: %s", config)

    signal.signal(signal.SIGINT, _handle_signal)
    signal.signal(signal.SIGTERM, _handle_signal)

    reader = make_reader(config)
    session = requests.Session()

    if not _open_with_retry(reader):
        return 0

    # Monotonic-anchored wall clock: timestamps advance with a steady monotonic
    # clock so a small NTP step on a headless Pi can't jump/rewind the series.
    # Large divergences (>30 s) mean a real discontinuity (e.g. the machine
    # slept, or a big time correction) -> re-anchor so timestamps track reality
    # again instead of drifting permanently behind.
    REANCHOR_THRESHOLD_S = 30.0
    anchor = {"wall": datetime.now(timezone.utc), "mono": time.monotonic()}

    def now_ts() -> str:
        mono_now = time.monotonic()
        projected = anchor["wall"] + timedelta(seconds=mono_now - anchor["mono"])
        real = datetime.now(timezone.utc)
        if abs((real - projected).total_seconds()) > REANCHOR_THRESHOLD_S:
            anchor["wall"] = real
            anchor["mono"] = mono_now
            return real.isoformat()
        return projected.isoformat()

    try:
        while _running:
            cycle_start = time.monotonic()
            try:
                result = reader.read_all()
            except Exception as exc:  # noqa: BLE001 - reconnect on any read error
                log.error("read failed: %s; reopening reader", exc)
                try:
                    reader.close()
                except Exception:  # noqa: BLE001
                    pass
                if not _open_with_retry(reader):
                    break
                continue

            payload = {
                "ts": now_ts(),
                "cj_c": result.cj_c,
                "channels": [
                    {"channel": c.channel, "tc_type": c.tc_type, "temp_c": c.temp_c}
                    for c in result.channels
                ],
            }
            if _post_sample(session, config.ingest_url, payload):
                log.debug("posted %d channels", len(result.channels))
            else:
                log.warning("dropping sample after failed POST retries")

            elapsed = time.monotonic() - cycle_start
            sleep_for = config.sample_interval_s - elapsed
            if sleep_for > 0:
                time.sleep(sleep_for)
    finally:
        # Guarantee the unit is released on every exit path (signal, error,
        # unexpected exception) so the device isn't wedged until replug.
        try:
            reader.close()
        except Exception:  # noqa: BLE001
            pass
        log.info("logger stopped")
    return 0


if __name__ == "__main__":
    sys.exit(run())
