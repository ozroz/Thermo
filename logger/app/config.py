"""Logger configuration from environment variables."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import List


def _parse_channels(raw: str) -> List[int]:
    channels: List[int] = []
    for part in raw.split(","):
        part = part.strip()
        if not part:
            continue
        n = int(part)
        if 1 <= n <= 8:
            channels.append(n)
    return channels or [1, 2, 3, 4, 5, 6, 7, 8]


@dataclass
class Config:
    driver: str = field(
        default_factory=lambda: os.environ.get("TC08_DRIVER", "fake").lower()
    )
    sample_interval_s: float = field(
        default_factory=lambda: float(os.environ.get("SAMPLE_INTERVAL_S", "1"))
    )
    mains_hz: int = field(
        default_factory=lambda: int(os.environ.get("MAINS_HZ", "50"))
    )
    channels: List[int] = field(
        default_factory=lambda: _parse_channels(
            os.environ.get("CHANNELS", "1,2,3,4,5,6,7,8")
        )
    )
    tc_type: str = field(
        default_factory=lambda: os.environ.get("TC_TYPE", "K").upper()
    )
    ingest_url: str = field(
        default_factory=lambda: os.environ.get(
            "HOST_INGEST_URL", "http://host:8000/ingest"
        )
    )

    def __str__(self) -> str:  # pragma: no cover - logging convenience
        return (
            f"driver={self.driver} interval={self.sample_interval_s}s "
            f"mains={self.mains_hz}Hz channels={self.channels} "
            f"tc_type={self.tc_type} ingest_url={self.ingest_url}"
        )
