"""Live-feed parsing/metrics tests using a synthetic protobuf fixture.

No network: the fixture is built with the same GTFS-RT bindings the parser
uses, shaped like a real NYCT payload (predicted arrival times, no delay).
"""

import pytest

gtfs_realtime_pb2 = pytest.importorskip("google.transit.gtfs_realtime_pb2")

from transit_pulse import metrics, store  # noqa: E402
from transit_pulse.gtfs_rt import LivePrediction, parse_feed  # noqa: E402


def build_feed_bytes() -> bytes:
    feed = gtfs_realtime_pb2.FeedMessage()
    feed.header.gtfs_realtime_version = "2.0"
    feed.header.timestamp = 1_700_000_000
    for trip_id, arrivals in [
        ("trip-1", [("A27S", 1_700_000_300), ("A28S", 1_700_000_600)]),
        ("trip-2", [("A27S", 1_700_000_900), ("A28S", 1_700_001_200)]),
    ]:
        entity = feed.entity.add()
        entity.id = trip_id
        entity.trip_update.trip.trip_id = trip_id
        entity.trip_update.trip.route_id = "A"
        for stop_id, when in arrivals:
            stu = entity.trip_update.stop_time_update.add()
            stu.stop_id = stop_id
            stu.arrival.time = when
    # An entity without a trip update must be skipped, not crash parsing.
    feed.entity.add().id = "vehicle-1"
    return feed.SerializeToString()


def test_parse_feed_extracts_predictions():
    predictions = parse_feed(build_feed_bytes(), "ace")
    assert len(predictions) == 4
    assert {p.route for p in predictions} == {"A"}
    assert all(p.feed_timestamp == 1_700_000_000 for p in predictions)


def test_live_store_is_idempotent_and_latest_wins(tmp_path):
    conn = store.connect(tmp_path / "live.db")
    predictions = parse_feed(build_feed_bytes(), "ace")
    assert store.store_live(conn, predictions) == 4
    assert store.store_live(conn, predictions) == 0  # same snapshot again
    assert len(store.fetch_latest_live(conn)) == 4


def test_summarize_live_headway():
    predictions = parse_feed(build_feed_bytes(), "ace")
    [summary] = metrics.summarize_live(predictions)
    assert summary["route"] == "A"
    assert summary["active_trips"] == 2
    assert summary["mean_headway_seconds"] == 600
    assert summary["headway_cv"] == 0.0  # perfectly regular 10-minute gaps


def test_prediction_drift():
    base = LivePrediction("ace", "A", "trip-1", "A27S", 1_700_000_300, 1_700_000_000)
    assert metrics.prediction_drift([base])["comparisons"] == 0
    later = LivePrediction("ace", "A", "trip-1", "A27S", 1_700_000_420, 1_700_000_180)
    drift = metrics.prediction_drift([base, later])
    assert drift["comparisons"] == 1
    assert drift["mean_abs_drift_seconds"] == 120.0
