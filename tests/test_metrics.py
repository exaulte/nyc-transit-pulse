from datetime import datetime, timedelta

import pytest

from transit_pulse.ingest import Observation
from types import SimpleNamespace

from transit_pulse.metrics import percentile, summarize, summarize_live


def obs(trip, route, delay_seconds, minute=0, incident=None):
    scheduled = datetime(2026, 12, 29, 8, minute)
    return Observation(
        trip_id=trip,
        route=route,
        stop_id="S1",
        scheduled_at=scheduled,
        actual_at=scheduled + timedelta(seconds=delay_seconds),
        incident=incident,
    )


def test_percentile_nearest_rank():
    assert percentile([10, 20, 30, 40], 50) == 20
    assert percentile([10, 20, 30, 40], 95) == 40
    with pytest.raises(ValueError):
        percentile([], 50)


def test_on_time_window_and_tail_delay():
    observations = [
        obs("t1", "A", 60, minute=0),
        obs("t2", "A", 300, minute=10),   # exactly 5 min late: on time
        obs("t3", "A", 900, minute=20, incident="signal"),  # 15 min late
        obs("t4", "A", -120, minute=30),  # 2 min early: not on time
    ]
    [summary] = summarize(observations)
    assert summary["observations"] == 4
    assert summary["on_time_pct"] == 50.0
    assert summary["p95_delay_seconds"] == 900
    assert summary["incident_rate_per_100"] == 25.0


def test_summarize_sorts_worst_route_first():
    observations = [
        obs("a1", "A", 60, minute=0),
        obs("b1", "B", 1800, minute=0),
    ]
    assert [s["route"] for s in summarize(observations)] == ["B", "A"]


def test_live_summary_scoped_to_daniels_routes():
    def pred(route):
        return SimpleNamespace(
            route=route, trip_id=f"{route}-1", stop_id="S1",
            predicted_at=1_700_000_600, feed_timestamp=1_700_000_000,
        )

    routes = [s["route"] for s in summarize_live(
        [pred(r) for r in ("A", "B", "C", "D", "4", "5", "6", "N", "Q",
                           "M86+", "Bx12", "Bx12+", "Bx9", "Bx22", "Bx36",
                           "1", "F", "SI", "G", "M15+")]
    )]
    assert routes == ["A", "B", "C", "D", "4", "5", "6", "N", "Q",
                      "M86+", "Bx12", "Bx12+", "Bx9", "Bx22", "Bx36"]
