"""Bus (MTA Bus Time) feed tests: synthetic protobuf, no network, no key.

Exact bus route_id spellings still need verifying against the real feed
once a developer key exists, so normalization tests cover the plausible
variants (agency prefixes, case, SBS spellings).
"""

import pytest

gtfs_realtime_pb2 = pytest.importorskip("google.transit.gtfs_realtime_pb2")

from transit_pulse import metrics, store  # noqa: E402
from transit_pulse.gtfs_rt import (  # noqa: E402
    BUS_ROUTES,
    fetch_bus_feed,
    ingest_bus,
    normalize_bus_route,
    parse_bus_feed,
)


@pytest.mark.parametrize(
    "route_id,expected",
    [
        ("M86+", "M86+"),
        ("M86", "M86+"),  # M86 only runs as Select Bus Service
        ("M86-SBS", "M86+"),
        ("MTA NYCT_M86+", "M86+"),
        ("Bx12", "Bx12"),
        ("BX12", "Bx12"),
        ("MTA NYCT_BX12", "Bx12"),
        ("Bx12+", "Bx12+"),
        ("BX12-SBS", "Bx12+"),
        ("Bx12_SBS", "Bx12+"),
        ("MTA NYCT_BX12-SBS", "Bx12+"),
        ("Bx9", "Bx9"),
        ("BX22", "Bx22"),
        ("bx36", "Bx36"),
        # Not Daniel's routes / no such SBS variant: excluded, not guessed.
        ("M15+", None),
        ("Bx1", None),
        ("Bx9-SBS", None),
        ("A", None),
        ("", None),
    ],
)
def test_normalize_bus_route(route_id, expected):
    assert normalize_bus_route(route_id) == expected


def build_bus_feed_bytes() -> bytes:
    feed = gtfs_realtime_pb2.FeedMessage()
    feed.header.gtfs_realtime_version = "2.0"
    feed.header.timestamp = 1_700_000_000
    trips = [
        ("bus-1", "MTA NYCT_M86+", [("401001", 1_700_000_300), ("401002", 1_700_000_600)]),
        ("bus-2", "BX12", [("402001", 1_700_000_300)]),
        ("bus-3", "BX12-SBS", [("402001", 1_700_000_360)]),
        ("bus-4", "Bx36", [("403001", 1_700_000_300)]),
        ("bus-5", "M15+", [("404001", 1_700_000_300)]),  # not a dashboard route
    ]
    for trip_id, route_id, arrivals in trips:
        entity = feed.entity.add()
        entity.id = trip_id
        entity.trip_update.trip.trip_id = trip_id
        entity.trip_update.trip.route_id = route_id
        for stop_id, when in arrivals:
            stu = entity.trip_update.stop_time_update.add()
            stu.stop_id = stop_id
            stu.arrival.time = when
    return feed.SerializeToString()


def test_parse_bus_feed_normalizes_and_filters():
    predictions = parse_bus_feed(build_bus_feed_bytes())
    assert {p.route for p in predictions} == {"M86+", "Bx12", "Bx12+", "Bx36"}
    assert len(predictions) == 5  # M15+ dropped
    assert all(p.feed == "bus" for p in predictions)


def test_bus_routes_in_display_scope_and_summary():
    assert set(BUS_ROUTES) == set(metrics.BUS_DISPLAY_ROUTES)
    summaries = metrics.summarize_live(parse_bus_feed(build_bus_feed_bytes()))
    assert [s["route"] for s in summaries] == ["M86+", "Bx12", "Bx12+", "Bx36"]
    assert all(s["mode"] == "bus" for s in summaries)


def test_bus_snapshot_stores_alongside_subway(tmp_path):
    conn = store.connect(tmp_path / "live.db")
    predictions = parse_bus_feed(build_bus_feed_bytes())
    assert store.store_live(conn, predictions) == 5
    assert store.store_live(conn, predictions) == 0  # same snapshot: no-op
    assert {p.route for p in store.fetch_latest_live(conn)} == {
        "M86+", "Bx12", "Bx12+", "Bx36",
    }
    conn.close()


def test_no_key_means_no_bus_and_no_breakage(monkeypatch):
    monkeypatch.delenv("MTA_BUS_API_KEY", raising=False)
    assert ingest_bus() == []
    with pytest.raises(ValueError, match="MTA_BUS_API_KEY"):
        fetch_bus_feed()


def test_fetch_failure_never_leaks_key(monkeypatch):
    import urllib.error
    import urllib.request

    secret = "test-key-that-must-not-leak"

    def boom(request, timeout=None):
        raise urllib.error.URLError(f"failed for {request.full_url}")

    monkeypatch.setattr(urllib.request, "urlopen", boom)
    with pytest.raises(RuntimeError) as excinfo:
        fetch_bus_feed(api_key=secret)
    assert secret not in str(excinfo.value)
    assert excinfo.value.__cause__ is None
    assert excinfo.value.__context__ is None


def test_api_live_reports_bus_not_configured(tmp_path, monkeypatch):
    flask = pytest.importorskip("flask")  # noqa: F841
    from transit_pulse.app import create_app
    from transit_pulse.gtfs_rt import LivePrediction

    import time

    monkeypatch.delenv("MTA_BUS_API_KEY", raising=False)
    now = int(time.time())
    db_path = tmp_path / "test.db"
    seed = store.connect(db_path)
    store.store_live(seed, [LivePrediction(
        "ace", "A", "trip-1", "A27S", now + 600, now,
    )])
    seed.close()

    payload = create_app(str(db_path)).test_client().get("/api/live").json
    assert payload["bus_feed"] == "not configured"
    assert [r["route"] for r in payload["routes"]] == ["A"]


def test_api_live_merges_bus_when_key_configured(tmp_path, monkeypatch):
    flask = pytest.importorskip("flask")  # noqa: F841
    import transit_pulse.gtfs_rt as gtfs_rt
    from transit_pulse.app import create_app
    from transit_pulse.gtfs_rt import LivePrediction

    import time

    now = int(time.time())
    monkeypatch.setenv("MTA_BUS_API_KEY", "test-key")
    monkeypatch.setattr(
        gtfs_rt, "ingest_bus",
        lambda timeout=30: parse_bus_feed(build_bus_feed_bytes()),
    )
    db_path = tmp_path / "test.db"
    seed = store.connect(db_path)
    store.store_live(seed, [LivePrediction(
        "ace", "A", "trip-1", "A27S", now + 600, now,
    )])
    seed.close()

    payload = create_app(str(db_path)).test_client().get("/api/live").json
    assert payload["bus_feed"] == "live"
    assert [r["route"] for r in payload["routes"]] == [
        "A", "M86+", "Bx12", "Bx12+", "Bx36",
    ]
    assert "test-key" not in str(payload)
