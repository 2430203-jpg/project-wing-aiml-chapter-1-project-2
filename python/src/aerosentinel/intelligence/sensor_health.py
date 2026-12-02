"""Capture accounting and quality gates for measured mission channels."""
from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime

from aerosentinel_schemas import Observation, SensorType
from aerosentinel_schemas.experiments import SensorConfiguration, SensorHealth

from aerosentinel.geosim.scenario import CHANNELS


@dataclass
class SensorMonitor:
    sensor: SensorType
    config: SensorConfiguration
    expected: int = 0
    received: int = 0
    dropout: int = 0
    invalid: int = 0
    last_capture_at: datetime | None = None
    last_good_s: float | None = None
    last_value: float | None = None
    repeated: int = 0
    reason: str = "Awaiting first valid capture"
    channels: dict[str, tuple[float, float, float]] | None = None

    def record(self, seconds: float, obs: Observation, *, missing_reason: str | None = None) -> bool:
        self.expected += 1
        if not obs.readings and not obs.image_uri:
            self.dropout += int(missing_reason is None)
            self.reason = missing_reason or "Scheduled capture missing (dropout)"
            return False
        self.received += 1
        self.last_capture_at = obs.timestamp
        channels = self.channels if self.channels is not None else CHANNELS[self.sensor]
        if obs.image_uri and not obs.readings:
            self.reason, self.last_good_s = "", seconds
            return True
        for key, (minimum, maximum, _) in channels.items():
            value = obs.readings.get(key)
            if value is not None and (not math.isfinite(value) or not minimum <= value <= maximum):
                self.invalid += 1
                self.reason = f"{key} outside [{minimum}, {maximum}]"
                return False
        primary = next(iter(channels))
        value = obs.readings.get(primary)
        if value is None:
            self.invalid += 1
            self.reason = f"Missing {primary}"
            return False
        previous = self.last_value
        self.last_value = value
        self.repeated = self.repeated + 1 if previous == value else 1
        if previous is not None and abs(value - previous) > (self.config.jump_limit or channels[primary][2]):
            self.invalid += 1
            self.reason = f"Implausible jump in {primary}"
            return False
        self.last_good_s = seconds
        self.reason = (
            f"Possible stuck reading for {primary} ({self.repeated} equal captures)"
            if self.repeated >= self.config.stuck_samples else ""
        )
        return True

    def snapshot(self, seconds: float) -> SensorHealth:
        if self.last_good_s is None:
            status, reason = "unavailable", self.reason
        elif seconds - self.last_good_s >= self.config.interval_s * self.config.stale_intervals:
            status, reason = "stale", f"No usable sample for {seconds - self.last_good_s:g} simulated s"
        elif self.reason:
            status, reason = "degraded", self.reason
        else:
            status, reason = "good", "Valid capture within expected cadence"
        return SensorHealth(
            sensor=self.sensor, status=status, reason=reason, expected_interval_s=self.config.interval_s,
            last_capture_at=self.last_capture_at, expected=self.expected, received=self.received,
            missing=self.expected - self.received, dropout=self.dropout, invalid=self.invalid,
        )
