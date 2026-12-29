"""Per-route transit reliability metrics.

Pure functions over Observation records so the metric logic is testable
without a database or web framework.
"""

from __future__ import annotations

import math
import statistics
from collections import defaultdict

from .ingest import Observation

# On-time window: no more than 5 minutes late, no more than 1 minute early.
ON_TIME_LATE_SECONDS = 300
ON_TIME_EARLY_SECONDS = -60


def percentile(values: list[float], pct: float) -> float:
    """Nearest-rank percentile. pct is in [0, 100]."""
    if not values:
        raise ValueError("percentile of empty list")
    ordered = sorted(values)
    rank = math.ceil(pct / 100 * len(ordered))
    index = min(max(rank, 1), len(ordered)) - 1
    return ordered[index]


def _headway_cv(observations: list[Observation]) -> float | None:
    """Coefficient of variation of scheduled gaps, per route+stop.

    Returns None when there are not enough consecutive trips to measure.
    """
    by_stop: dict[tuple[str, str], list[Observation]] = defaultdict(list)
    for obs in observations:
        by_stop[(obs.route, obs.stop_id)].append(obs)

    gaps: list[float] = []
    for group in by_stop.values():
        ordered = sorted(group, key=lambda o: o.scheduled_at)
        gaps.extend(
            (later.scheduled_at - earlier.scheduled_at).total_seconds()
            for earlier, later in zip(ordered, ordered[1:])
        )
    if len(gaps) < 2 or statistics.mean(gaps) == 0:
        return None
    return round(statistics.pstdev(gaps) / statistics.mean(gaps), 3)


def summarize_route(route: str, observations: list[Observation]) -> dict:
    delays = [obs.delay_seconds for obs in observations]
    on_time = sum(
        1 for d in delays if ON_TIME_EARLY_SECONDS <= d <= ON_TIME_LATE_SECONDS
    )
    incidents = sum(1 for obs in observations if obs.incident)
    return {
        "route": route,
        "observations": len(observations),
        "on_time_pct": round(100 * on_time / len(observations), 1),
        "median_delay_seconds": percentile(delays, 50),
        "p95_delay_seconds": percentile(delays, 95),
        "headway_cv": _headway_cv(observations),
        "incident_rate_per_100": round(100 * incidents / len(observations), 1),
    }


def summarize(observations: list[Observation]) -> list[dict]:
    """Reliability summary per route, worst on-time % first."""
    by_route: dict[str, list[Observation]] = defaultdict(list)
    for obs in observations:
        by_route[obs.route].append(obs)
    summaries = [summarize_route(route, group) for route, group in by_route.items()]
    return sorted(summaries, key=lambda s: s["on_time_pct"])
