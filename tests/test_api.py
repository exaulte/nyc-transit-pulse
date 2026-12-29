import pytest

flask = pytest.importorskip("flask")

from transit_pulse import store  # noqa: E402
from transit_pulse.app import create_app  # noqa: E402
from transit_pulse.ingest import parse_csv  # noqa: E402


def test_routes_endpoint(tmp_path):
    csv_path = tmp_path / "trips.csv"
    csv_path.write_text(
        "trip_id,route,stop_id,scheduled_at,actual_at,incident\n"
        "A-1,A,A27,2026-12-29T08:00:00,2026-12-29T08:03:00,\n"
    )
    db_path = tmp_path / "test.db"
    observations, _ = parse_csv(csv_path)
    store.upsert(store.connect(db_path), observations)

    client = create_app(str(db_path)).test_client()
    assert client.get("/health").json == {"status": "ok"}
    [route] = client.get("/api/routes").json
    assert route["route"] == "A"
    assert route["on_time_pct"] == 100.0
    assert client.get("/api/routes/Z").status_code == 404
