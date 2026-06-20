"""HTTP API routes for ingest, querying, CSV download, and status."""
from __future__ import annotations

import csv
import io
from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, Path, Query
from fastapi.responses import StreamingResponse

from . import db
from .models import (
    CaptureResponse,
    ChannelNameItem,
    ChannelNamesResponse,
    ChannelNameUpdate,
    ClearResponse,
    HistoryPoint,
    HistoryResponse,
    IngestResponse,
    IngestSample,
    LatestChannel,
    LatestResponse,
    StatusResponse,
)

router = APIRouter()


def _parse_iso(ts: str) -> Optional[datetime]:
    try:
        parsed = datetime.fromisoformat(ts)
    except (ValueError, TypeError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


@router.post("/ingest", response_model=IngestResponse)
def ingest(sample: IngestSample) -> IngestResponse:
    inserted = db.insert_sample(sample)
    return IngestResponse(inserted=inserted)


@router.get("/api/latest", response_model=LatestResponse)
def latest() -> LatestResponse:
    latest_ts, latest_cj, rows = db.get_latest()
    names = db.get_channel_names()
    overrides = db.get_high_overrides()
    channels = [
        LatestChannel(
            channel=r["channel"],
            tc_type=r["tc_type"],
            temp_c=r["temp_c"],
            ts=r["ts"],
            name=names.get(r["channel"]),
            high=overrides.get(r["channel"], db.DEFAULT_HIGH_C),
        )
        for r in rows
    ]
    return LatestResponse(ts=latest_ts, cj_c=latest_cj, channels=channels)


@router.get("/api/channels", response_model=ChannelNamesResponse)
def get_channels() -> ChannelNamesResponse:
    names = db.get_channel_names()
    overrides = db.get_high_overrides()
    channels = sorted(set(names) | set(overrides))
    return ChannelNamesResponse(
        channels=[
            ChannelNameItem(
                channel=ch,
                name=names.get(ch),
                high=overrides.get(ch, db.DEFAULT_HIGH_C),
            )
            for ch in channels
        ]
    )


@router.put("/api/channels/{channel}", response_model=ChannelNamesResponse)
def update_channel(
    update: ChannelNameUpdate,
    channel: int = Path(..., ge=1, le=8),
) -> ChannelNamesResponse:
    db.set_channel_name(channel, update.name)
    db.set_high_threshold(channel, update.high)
    return get_channels()


@router.get("/api/capture", response_model=CaptureResponse)
def get_capture() -> CaptureResponse:
    return CaptureResponse(capture_start_ts=db.get_capture_start())


@router.post("/api/capture", response_model=CaptureResponse)
def start_capture() -> CaptureResponse:
    # Capture origin = the moment the button was clicked (server "now").
    ts = datetime.now(timezone.utc).isoformat()
    db.set_capture_start(ts)
    return CaptureResponse(capture_start_ts=ts)


@router.delete("/api/history", response_model=ClearResponse)
def clear_history() -> ClearResponse:
    """Delete all logged readings and reset the timeline origin to now."""
    deleted = db.clear_readings()
    ts = datetime.now(timezone.utc).isoformat()
    db.set_capture_start(ts)
    return ClearResponse(deleted=deleted, capture_start_ts=ts)


@router.get("/api/history", response_model=HistoryResponse)
def history(
    channel: int = Query(..., ge=1, le=8),
    frm: Optional[str] = Query(None, alias="from"),
    to: Optional[str] = Query(None),
    limit: int = Query(5000, ge=1, le=100_000),
) -> HistoryResponse:
    rows = db.get_history(channel, frm, to, limit)
    points = [HistoryPoint(ts=r["ts"], temp_c=r["temp_c"]) for r in rows]
    return HistoryResponse(channel=channel, points=points)


@router.get("/api/download")
def download(
    frm: Optional[str] = Query(None, alias="from"),
    to: Optional[str] = Query(None),
) -> StreamingResponse:
    # Wide format: one row per timestamp, one column per channel.
    #   ts, elapsed_s, cj_c, ch1 (Name), ch2, ...
    # elapsed_s = seconds since the capture origin. If capture was never set,
    # the origin defaults to the earliest sample so the column starts at zero.
    channels = db.get_channels_in_range(frm, to)
    names = db.get_channel_names()
    capture = db.get_capture_start()
    origin = {"t0": _parse_iso(capture) if capture else None}

    def column_label(ch: int) -> str:
        name = names.get(ch)
        return f"ch{ch} ({name})" if name else f"ch{ch}"

    def generate():
        buffer = io.StringIO()
        writer = csv.writer(buffer)

        def flush():
            value = buffer.getvalue()
            buffer.seek(0)
            buffer.truncate(0)
            return value

        writer.writerow(
            ["ts", "elapsed_s", "cj_c"] + [column_label(ch) for ch in channels]
        )
        yield flush()

        cur_ts: Optional[str] = None
        cur_cj = None
        per_channel: dict = {}

        def elapsed_for(ts: str):
            parsed = _parse_iso(ts)
            if parsed is None or origin["t0"] is None:
                return ""
            return round((parsed - origin["t0"]).total_seconds(), 3)

        def emit_row():
            row = [cur_ts, elapsed_for(cur_ts), cur_cj] + [
                per_channel.get(ch, "") for ch in channels
            ]
            writer.writerow(row)
            return flush()

        # Rows arrive ordered by (ts, channel), so a single sample's channels
        # are adjacent; emit one combined row each time the timestamp changes.
        for row in db.iter_rows_for_csv(frm, to):
            ts = row["ts"]
            # No capture set => origin is the earliest (first) sample.
            if origin["t0"] is None:
                origin["t0"] = _parse_iso(ts)
            if cur_ts is not None and ts != cur_ts:
                yield emit_row()
                per_channel = {}
            cur_ts = ts
            cur_cj = row["cj_c"]
            temp = row["temp_c"]
            per_channel[row["channel"]] = "" if temp is None else temp
        if cur_ts is not None:
            yield emit_row()

    filename = "thermo_export.csv"
    return StreamingResponse(
        generate(),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/api/status", response_model=StatusResponse)
def status() -> StatusResponse:
    return StatusResponse(**db.get_status())
