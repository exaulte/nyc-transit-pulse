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


# --- Live-feed metrics --------------------------------------------------------
# NYCT GTFS-RT gives predicted arrival times, not delays, so live metrics are
# about service regularity: how evenly predicted arrivals are spaced
# (headway CV) and how much predictions drift between snapshots.

# Dashboard scope: routes serving Manhattan or the Bronx. Ingestion still
# stores every feed; this only filters what the live summary shows, so
# Staten Island Railway (SI), the G (Brooklyn-Queens), and the Brooklyn /
# Rockaway shuttles (FS, FX, H, SS) stay out of the table.
DISPLAY_ROUTES = frozenset(
    "1 2 3 4 5 6 6X 7 7X A B C D E F J L M N Q R W Z GS".split()
)


def summarize_live(predictions: list) -> list[dict]:
    """Per-route live summary from the latest snapshot predictions."""
    by_route: dict[str, list] = defaultdict(list)
    for pred in predictions:
        if pred.route in DISPLAY_ROUTES:
            by_route[pred.route].append(pred)

    summaries = []
    for route, group in by_route.items():
        feed_ts = max(p.feed_timestamp for p in group)
        future = [p for p in group if p.predicted_at >= feed_ts]
        by_stop: dict[str, list[int]] = defaultdict(list)
        for pred in future:
            by_stop[pred.stop_id].append(pred.predicted_at)
        gaps: list[float] = []
        for times in by_stop.values():
            ordered = sorted(times)
            gaps.extend(float(b - a) for a, b in zip(ordered, ordered[1:]) if b > a)
        headway_cv = None
        mean_headway = None
        if len(gaps) >= 2 and statistics.mean(gaps) > 0:
            mean_headway = round(statistics.mean(gaps))
            headway_cv = round(statistics.pstdev(gaps) / statistics.mean(gaps), 3)
        summaries.append(
            {
                "route": route,
                "active_trips": len({p.trip_id for p in group}),
                "predicted_arrivals": len(future),
                "mean_headway_seconds": mean_headway,
                "headway_cv": headway_cv,
                "feed_timestamp": feed_ts,
            }
        )
    return sorted(summaries, key=lambda s: s["route"])


def prediction_drift(predictions: list) -> dict:
    """How much predicted arrivals move between successive snapshots.

    For each (trip, stop) seen in 2+ snapshots, drift is the absolute change
    in predicted arrival between consecutive snapshots. Lower is a more
    trustworthy feed. Returns counts so a single-snapshot database reports
    honestly that drift is not measurable yet.
    """
    by_key: dict[tuple[str, str], list] = defaultdict(list)
    for pred in predictions:
        by_key[(pred.trip_id, pred.stop_id)].append(pred)
    changes: list[float] = []
    for group in by_key.values():
        ordered = sorted(group, key=lambda p: p.feed_timestamp)
        changes.extend(
            abs(float(b.predicted_at - a.predicted_at))
            for a, b in zip(ordered, ordered[1:])
            if b.feed_timestamp > a.feed_timestamp
        )
    if not changes:
        return {"comparisons": 0, "mean_abs_drift_seconds": None, "p95_abs_drift_seconds": None}
    return {
        "comparisons": len(changes),
        "mean_abs_drift_seconds": round(statistics.mean(changes), 1),
        "p95_abs_drift_seconds": percentile(changes, 95),
    }
