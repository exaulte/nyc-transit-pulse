from transit_pulse import store
from transit_pulse.ingest import parse_csv

CSV = """trip_id,route,stop_id,scheduled_at,actual_at,incident
A-1,A,A27,2026-12-29T08:00:00,2026-12-29T08:03:00,
A-1,A,A27,2026-12-29T08:00:00,2026-12-29T08:03:00,
A-2,A,A27,not-a-time,2026-12-29T08:03:00,
,A,A27,2026-12-29T08:10:00,2026-12-29T08:12:00,
"""


def test_parse_csv_reports_rejections(tmp_path):
    path = tmp_path / "trips.csv"
    path.write_text(CSV)
    observations, rejections = parse_csv(path)
    assert len(observations) == 1
    assert observations[0].delay_seconds == 180
    assert len(rejections) == 3
    reasons = " ".join(r.reason for r in rejections)
    assert "duplicate" in reasons
    assert "timestamp" in reasons
    assert "missing value" in reasons


def test_upsert_is_idempotent(tmp_path):
    path = tmp_path / "trips.csv"
    path.write_text(CSV)
    observations, _ = parse_csv(path)
    conn = store.connect(tmp_path / "test.db")
    store.upsert(conn, observations)
    store.upsert(conn, observations)  # re-ingesting must not duplicate rows
    assert len(store.fetch_all(conn)) == 1
    assert len(store.fetch_all(conn, route="A")) == 1
    assert store.fetch_all(conn, route="Z") == []
