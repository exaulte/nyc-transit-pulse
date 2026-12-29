"""CSV ingestion with row-level validation.

Input rows are never trusted: delay is derived from timestamps, and every
rejected row is reported with a reason instead of being silently dropped.
"""

from __future__ import annotations

import csv
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

REQUIRED_FIELDS = ("trip_id", "route", "stop_id", "scheduled_at", "actual_at")


@dataclass(frozen=True)
class Observation:
    trip_id: str
    route: str
    stop_id: str
    scheduled_at: datetime
    actual_at: datetime
    incident: str | None = None

    @property
    def delay_seconds(self) -> int:
        return int((self.actual_at - self.scheduled_at).total_seconds())


@dataclass(frozen=True)
class Rejection:
    line: int
    reason: str


def parse_csv(path: str | Path) -> tuple[list[Observation], list[Rejection]]:
    """Parse a trip-observation CSV into (valid observations, rejections)."""
    observations: list[Observation] = []
    rejections: list[Rejection] = []
    seen: set[tuple[str, str]] = set()

    with open(path, newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames is None:
            return [], [Rejection(line=1, reason="empty file: no header row")]
        missing = [f for f in REQUIRED_FIELDS if f not in reader.fieldnames]
        if missing:
            return [], [Rejection(line=1, reason=f"missing columns: {', '.join(missing)}")]

        for line_number, row in enumerate(reader, start=2):
            values = {k: (v or "").strip() for k, v in row.items() if k}
            blank = [f for f in REQUIRED_FIELDS if not values.get(f)]
            if blank:
                rejections.append(Rejection(line_number, f"missing value: {', '.join(blank)}"))
                continue
            try:
                scheduled = datetime.fromisoformat(values["scheduled_at"])
                actual = datetime.fromisoformat(values["actual_at"])
            except ValueError:
                rejections.append(Rejection(line_number, "unparseable timestamp"))
                continue
            key = (values["trip_id"], values["stop_id"])
            if key in seen:
                rejections.append(Rejection(line_number, f"duplicate observation for {key}"))
                continue
            seen.add(key)
            observations.append(
                Observation(
                    trip_id=values["trip_id"],
                    route=values["route"],
                    stop_id=values["stop_id"],
                    scheduled_at=scheduled,
                    actual_at=actual,
                    incident=values.get("incident") or None,
                )
            )
    return observations, rejections
