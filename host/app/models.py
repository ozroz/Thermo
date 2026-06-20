"""Pydantic schemas for the ingest payload and API responses."""
from __future__ import annotations

from typing import List, Optional

from pydantic import BaseModel, Field


class ChannelReading(BaseModel):
    channel: int = Field(..., ge=1, le=8)
    tc_type: str = Field(..., min_length=1, max_length=2)
    temp_c: Optional[float] = None


class IngestSample(BaseModel):
    """One combined sample (all active channels for a single tick).

    ``ts`` is stamped by the logger at read time (UTC ISO-8601).
    """

    ts: str
    cj_c: Optional[float] = None
    channels: List[ChannelReading]


class IngestResponse(BaseModel):
    inserted: int


class LatestChannel(BaseModel):
    channel: int
    tc_type: str
    temp_c: Optional[float]
    ts: str
    name: Optional[str] = None
    high: Optional[float] = None  # effective max-alarm temperature (°C)


class LatestResponse(BaseModel):
    ts: Optional[str] = None
    cj_c: Optional[float] = None
    channels: List[LatestChannel] = []


class HistoryPoint(BaseModel):
    ts: str
    temp_c: Optional[float]


class HistoryResponse(BaseModel):
    channel: int
    points: List[HistoryPoint]


class StatusResponse(BaseModel):
    connected: bool
    last_reading_ts: Optional[str] = None
    seconds_since_last: Optional[float] = None
    sample_count: int = 0
    active_channels: List[int] = []
    max_recent_gap_s: Optional[float] = None
    capture_start_ts: Optional[str] = None


class CaptureResponse(BaseModel):
    capture_start_ts: Optional[str] = None


class ClearResponse(BaseModel):
    deleted: int
    capture_start_ts: str


class ChannelNameItem(BaseModel):
    channel: int
    name: Optional[str] = None
    high: Optional[float] = None  # effective max-alarm temperature (°C)


class ChannelNamesResponse(BaseModel):
    channels: List[ChannelNameItem] = []


class ChannelNameUpdate(BaseModel):
    # Empty string clears the custom name (reverts to default "Channel N").
    name: str = Field("", max_length=40)
    # Max-alarm override (°C); null reverts to the default max.
    high: Optional[float] = None
