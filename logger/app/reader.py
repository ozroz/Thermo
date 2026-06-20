"""TC-08 reader abstraction.

One interface (`open` / `read_all` / `close`) with two implementations:

- ``RealTC08Reader``  -> talks to the Pico USB TC-08 via the ``picosdk``
  ``usbtc08`` module (Pi-only; needs libusbtc08 + USB passthrough).
- ``FakeTC08Reader``  -> synthetic sine + noise, pure-Python (Mac dev).

Select via the ``TC08_DRIVER`` env var (see config). The reader returns the
cold-junction temperature plus a per-channel reading; the caller (main loop)
stamps the timestamp at read time.
"""
from __future__ import annotations

import logging
import math
import random
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import List

from .config import Config

log = logging.getLogger("logger.reader")


def _finite_or_none(value: float) -> float | None:
    """Map NaN/inf (open-circuit/over-range sentinels) to None."""
    return value if math.isfinite(value) else None


@dataclass
class ChannelReading:
    channel: int
    tc_type: str
    temp_c: float | None


@dataclass
class ReadResult:
    cj_c: float | None
    channels: List[ChannelReading]


class TC08Reader(ABC):
    def __init__(self, config: Config) -> None:
        self.config = config

    @abstractmethod
    def open(self) -> None: ...

    @abstractmethod
    def read_all(self) -> ReadResult: ...

    @abstractmethod
    def close(self) -> None: ...


class FakeTC08Reader(TC08Reader):
    """Synthetic data generator (no hardware, no numpy)."""

    def __init__(self, config: Config) -> None:
        super().__init__(config)
        self._t0 = time.time()
        # Per-channel baseline / amplitude / period so lines look distinct.
        self._params = {
            ch: (
                20.0 + 8.0 * idx,          # baseline degrees C
                3.0 + 1.5 * idx,           # amplitude
                30.0 + 10.0 * idx,         # period seconds
            )
            for idx, ch in enumerate(config.channels)
        }

    def open(self) -> None:
        self._t0 = time.time()

    def read_all(self) -> ReadResult:
        elapsed = time.time() - self._t0
        readings: List[ChannelReading] = []
        for ch in self.config.channels:
            baseline, amplitude, period = self._params[ch]
            value = (
                baseline
                + amplitude * math.sin(2 * math.pi * elapsed / period)
                + random.gauss(0.0, 0.15)
            )
            readings.append(
                ChannelReading(channel=ch, tc_type=self.config.tc_type, temp_c=round(value, 3))
            )
        cj = round(25.0 + random.gauss(0.0, 0.05), 3)
        return ReadResult(cj_c=cj, channels=readings)

    def close(self) -> None:
        pass


class RealTC08Reader(TC08Reader):
    """Pico USB TC-08 via picosdk.usbtc08 (Pi-only)."""

    # Channel 0 is the cold junction; channels 1..8 are thermocouples.
    UNITS_CENTIGRADE = 0

    def __init__(self, config: Config) -> None:
        super().__init__(config)
        self._handle: int = 0
        self._tc08 = None
        self._ctypes = None

    def open(self) -> None:
        import ctypes

        from picosdk.usbtc08 import usbtc08 as tc08
        from picosdk.functions import assert_pico2000_ok

        self._ctypes = ctypes
        self._tc08 = tc08

        handle = tc08.usb_tc08_open_unit()
        if handle <= 0:
            raise RuntimeError(f"usb_tc08_open_unit failed (returned {handle})")
        self._handle = handle

        # Mains rejection: 0 => 50 Hz, 1 => 60 Hz.
        sixty = 1 if self.config.mains_hz == 60 else 0
        assert_pico2000_ok(tc08.usb_tc08_set_mains(handle, sixty))

        # Channel 0 is the cold junction; it is always returned at temp[0] and
        # must NOT be configured (matches Pico's reference example). Configuring
        # it with ' ' would disable its reporting.
        #
        # All thermocouple channels use one type (default K); mixed per-channel
        # types are intentionally not supported.
        tc_char = ord(self.config.tc_type[:1])
        for ch in self.config.channels:
            assert_pico2000_ok(
                tc08.usb_tc08_set_channel(handle, ch, tc_char)
            )
        # Disable channels not in use. ' ' (space) is the SDK's disable code;
        # check the return like every other configuration call.
        for ch in range(1, 9):
            if ch not in self.config.channels:
                assert_pico2000_ok(
                    tc08.usb_tc08_set_channel(handle, ch, ord(" "))
                )

        # Warn if the configured sample interval is faster than the device can
        # deliver (single-shot blocks, so this is a floor, not data loss).
        try:
            min_ms = tc08.usb_tc08_get_minimum_interval_ms(handle)
            if min_ms and self.config.sample_interval_s * 1000 < min_ms:
                log.warning(
                    "SAMPLE_INTERVAL_S=%.2fs is below the device minimum "
                    "(%d ms for %d channels @ %d Hz rejection); actual cadence "
                    "will be slower.",
                    self.config.sample_interval_s,
                    min_ms,
                    len(self.config.channels),
                    self.config.mains_hz,
                )
            else:
                log.info("device minimum interval: %d ms", min_ms)
        except Exception as exc:  # noqa: BLE001 - non-fatal diagnostic
            log.debug("could not query minimum interval: %s", exc)

    def read_all(self) -> ReadResult:
        if self._handle <= 0 or self._tc08 is None or self._ctypes is None:
            raise RuntimeError("Reader not open")
        ctypes = self._ctypes
        tc08 = self._tc08

        temp = (ctypes.c_float * 9)()
        overflow = ctypes.c_int16()
        rc = tc08.usb_tc08_get_single(
            self._handle, ctypes.byref(temp), ctypes.byref(overflow),
            self.UNITS_CENTIGRADE,
        )
        if rc == 0:
            last_error = tc08.usb_tc08_get_last_error(self._handle)
            raise RuntimeError(
                f"usb_tc08_get_single failed (last_error={last_error})"
            )

        # overflow is a bitmask: bit N set => channel N is over-range.
        of = overflow.value
        cj = _finite_or_none(float(temp[0]))
        readings: List[ChannelReading] = []
        for ch in self.config.channels:
            over_range = bool(of & (1 << ch))
            # Over-range or non-finite (open thermocouple) => report None, never
            # a fake number that would be plotted/averaged as a real reading.
            value = None if over_range else _finite_or_none(float(temp[ch]))
            readings.append(
                ChannelReading(
                    channel=ch,
                    tc_type=self.config.tc_type,
                    temp_c=value,
                )
            )
        return ReadResult(cj_c=cj, channels=readings)

    def close(self) -> None:
        if self._handle > 0 and self._tc08 is not None:
            try:
                self._tc08.usb_tc08_close_unit(self._handle)
            finally:
                self._handle = 0


def make_reader(config: Config) -> TC08Reader:
    if config.driver == "real":
        return RealTC08Reader(config)
    return FakeTC08Reader(config)
