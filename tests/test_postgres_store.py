"""Postgres code paths, tested without a real Postgres server.

A fake psycopg-shaped connection records the SQL/params the store layer
generates, so dialect details (``%s`` placeholders, ``ON CONFLICT``,
chunked ``RETURNING`` inserts, retention cutoff) are verified in CI.
SQLite tests cover the shared behavior end-to-end.
"""

import sys
import types

import pytest

from transit_pulse import cli, store
from transit_pulse.gtfs_rt import LivePrediction
from transit_pulse.ingest import Observation
from datetime import datetime


class FakeCursor:
    def __init__(self, conn):
        self.conn = conn
        self.rowcount = conn.next_rowcount
        self._rows = []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql, params=()):
        self.conn.executed.append((sql, tuple(params)))
        if "RETURNING" in sql:
            # Simulate every row being newly inserted.
            self._rows = [(1,)] * (len(params) // 6)
        return self

    def executemany(self, sql, rows):
        rows = list(rows)
        self.conn.executed.append((sql, rows))
        self.rowcount = len(rows)
        return self

    def fetchall(self):
        return self._rows


class FakePostgresConnection:
    def __init__(self):
        self.executed = []
        self.commits = 0
        self.closed = False
        self.next_rowcount = 0

    def cursor(self):
        return FakeCursor(self)

    def execute(self, sql, params=()):
        cur = FakeCursor(self)
        cur.execute(sql, params)
        return cur

    def commit(self):
        self.commits += 1

    def close(self):
        self.closed = True


def fake_pg_store():
    conn = FakePostgresConnection()
    return store.Store("postgres", conn), conn


def prediction(feed_timestamp=1_700_000_000, predicted_at=1_700_000_600, trip="T1"):
    return LivePrediction(
        feed="ace",
        route="A",
        trip_id=trip,
        stop_id="A27",
        predicted_at=predicted_at,
        feed_timestamp=feed_timestamp,
    )


def test_is_postgres_url():
    assert store.is_postgres_url("postgres://u:p@host/db")
    assert store.is_postgres_url("postgresql://u:p@host/db?sslmode=require")
    assert store.is_postgres_url("POSTGRESQL://u:p@host/db")
    assert not store.is_postgres_url("transit.db")
    assert not store.is_postgres_url(None)
    assert not store.is_postgres_url("")


def test_connect_uses_database_url_env(monkeypatch):
    fake_conn = FakePostgresConnection()
    seen = {}

    def fake_connect(url, connect_timeout=None, prepare_threshold="unset"):
        seen["url"] = url
        seen["timeout"] = connect_timeout
        seen["prepare_threshold"] = prepare_threshold
        return fake_conn

    monkeypatch.setitem(sys.modules, "psycopg", types.SimpleNamespace(connect=fake_connect))
    monkeypatch.setenv("DATABASE_URL", "postgresql://u:p@host/db?sslmode=require")

    connected = store.connect()
    assert connected.dialect == "postgres"
    assert seen == {
        "url": "postgresql://u:p@host/db?sslmode=require",
        "timeout": 10,
        # Disabled for PgBouncer transaction pooling (Neon pooled endpoint).
        "prepare_threshold": None,
    }
    schema_sql = " ".join(sql for sql, _ in fake_conn.executed)
    assert "CREATE TABLE IF NOT EXISTS live_predictions" in schema_sql
    assert "BIGINT" in schema_sql  # epoch seconds don't fit in int4 forever
    assert "PRIMARY KEY (feed, trip_id, stop_id, feed_timestamp)" in schema_sql


def test_connect_sqlite_path_ignores_database_url(monkeypatch, tmp_path):
    monkeypatch.setenv("DATABASE_URL", "postgresql://u:p@host/db")
    connected = store.connect(tmp_path / "local.db")
    assert connected.dialect == "sqlite"
    connected.close()


def test_postgres_upsert_sql():
    pg, conn = fake_pg_store()
    obs = Observation(
        trip_id="A-1",
        route="A",
        stop_id="A27",
        scheduled_at=datetime(2026, 12, 29, 8, 0),
        actual_at=datetime(2026, 12, 29, 8, 3),
        incident=None,
    )
    assert store.upsert(pg, [obs]) == 1
    sql, rows = conn.executed[-1]
    assert "%s" in sql and "?" not in sql
    assert "ON CONFLICT (trip_id, stop_id) DO UPDATE" in sql
    assert "EXCLUDED.route" in sql
    assert rows == [("A-1", "A", "A27", "2026-12-29T08:00:00", "2026-12-29T08:03:00", None)]
    assert conn.commits == 1


def test_postgres_store_live_chunks_and_counts():
    pg, conn = fake_pg_store()
    predictions = [prediction(trip=f"T{i}") for i in range(2500)]
    assert store.store_live(pg, predictions) == 2500
    inserts = [(sql, params) for sql, params in conn.executed if "INSERT INTO live_predictions" in sql]
    assert len(inserts) == 3  # 1000 + 1000 + 500
    for sql, params in inserts:
        assert "ON CONFLICT (feed, trip_id, stop_id, feed_timestamp) DO NOTHING" in sql
        assert "RETURNING 1" in sql
        assert len(params) % 6 == 0
    assert store.store_live(pg, []) == 0


def test_postgres_fetch_and_prune_sql():
    pg, conn = fake_pg_store()
    conn.next_rowcount = 42
    store.fetch_all(pg, route="A")
    sql, params = conn.executed[-1]
    assert "WHERE route = %s" in sql and params == ("A",)

    store.fetch_all_live(pg, since=1_700_000_000)
    sql, params = conn.executed[-1]
    assert "feed_timestamp >= %s" in sql and params == (1_700_000_000,)

    deleted = store.prune_live(pg, retention_days=3, now=1_700_000_000 + 4 * 86_400)
    sql, params = conn.executed[-1]
    assert deleted == 42
    assert "DELETE FROM live_predictions WHERE feed_timestamp < %s" in sql
    assert params == (1_700_000_000 + 86_400,)  # now - 3 days

    # Retention 0 disables pruning entirely.
    before = len(conn.executed)
    assert store.prune_live(pg, retention_days=0) == 0
    assert len(conn.executed) == before


def test_retention_days_from_env(monkeypatch):
    monkeypatch.delenv("LIVE_RETENTION_DAYS", raising=False)
    assert store.retention_days_from_env() == store.DEFAULT_RETENTION_DAYS
    monkeypatch.setenv("LIVE_RETENTION_DAYS", "7")
    assert store.retention_days_from_env() == 7.0
    monkeypatch.setenv("LIVE_RETENTION_DAYS", "not-a-number")
    assert store.retention_days_from_env() == store.DEFAULT_RETENTION_DAYS


def test_sqlite_live_snapshots_dedupe_and_prune(tmp_path):
    conn = store.connect(tmp_path / "test.db")
    old = prediction(feed_timestamp=1_000_000, predicted_at=1_000_600)
    newer = prediction(feed_timestamp=1_001_800, predicted_at=1_000_660)
    assert store.store_live(conn, [old]) == 1
    assert store.store_live(conn, [old]) == 0  # same snapshot again: no-op
    assert store.store_live(conn, [newer]) == 1  # successive snapshot kept
    assert len(store.fetch_all_live(conn)) == 2
    assert store.fetch_latest_live(conn) == [newer]
    assert len(store.fetch_all_live(conn, since=1_001_000)) == 1

    deleted = store.prune_live(conn, retention_days=1, now=1_001_800 + 86_400)
    assert deleted == 1
    assert store.fetch_all_live(conn) == [newer]
    conn.close()


def test_api_live_reads_stored_snapshots_with_drift(tmp_path, monkeypatch):
    flask = pytest.importorskip("flask")  # noqa: F841
    from transit_pulse.app import create_app

    import time

    now = int(time.time())
    db_path = tmp_path / "test.db"
    seed = store.connect(db_path)
    store.store_live(seed, [prediction(feed_timestamp=now - 1800, predicted_at=now - 1200)])
    store.store_live(seed, [prediction(feed_timestamp=now, predicted_at=now - 1140)])
    seed.close()

    real_connect = store.connect
    # Simulate DATABASE_URL being set: the app must read stored snapshots
    # (here backed by the seeded SQLite file) instead of fetching feeds.
    monkeypatch.setattr(store, "connect", lambda target=None: real_connect(db_path))
    client = create_app(database_url="postgresql://u:p@host/db").test_client()
    payload = client.get("/api/live").json
    assert payload["storage"] == "stored snapshots"
    assert payload["latest_feed_timestamp"] == now
    assert payload["stale_snapshot"] is False
    assert payload["prediction_drift"]["comparisons"] == 1
    assert payload["prediction_drift"]["mean_abs_drift_seconds"] == 60.0


def test_api_live_stale_snapshot_falls_back_to_on_demand_fetch(tmp_path, monkeypatch):
    pytest.importorskip("flask")
    import time

    import transit_pulse.gtfs_rt as gtfs_rt
    from transit_pulse.app import create_app

    now = int(time.time())
    old_ts = now - 7 * 3600  # scheduled ingestion has not fired for 7 hours
    db_path = tmp_path / "test.db"
    seed = store.connect(db_path)
    store.store_live(seed, [prediction(feed_timestamp=old_ts, predicted_at=old_ts + 600)])
    seed.close()

    real_connect = store.connect
    monkeypatch.setattr(store, "connect", lambda target=None: real_connect(db_path))
    fresh = prediction(feed_timestamp=now, predicted_at=now + 600)
    monkeypatch.setattr(gtfs_rt, "fetch_feed", lambda name, timeout=10: b"")
    monkeypatch.setattr(
        gtfs_rt, "parse_feed", lambda raw, name: [fresh] if name == "ace" else []
    )
    monkeypatch.setattr(gtfs_rt, "bus_api_key_from_env", lambda: None)

    payload = create_app(database_url="postgresql://unused").test_client().get("/api/live").json
    assert payload["stale_snapshot"] is True
    assert payload["stored_snapshot_age_seconds"] >= 7 * 3600 - 5
    assert payload["latest_feed_timestamp"] == now  # fresh fetch, not the stale row
    assert payload["storage"] == "stateless on-demand fetch"


def test_api_live_stale_snapshot_kept_when_fetch_fails(tmp_path, monkeypatch):
    pytest.importorskip("flask")
    import time

    import transit_pulse.gtfs_rt as gtfs_rt
    from transit_pulse.app import create_app

    now = int(time.time())
    old_ts = now - 7 * 3600
    db_path = tmp_path / "test.db"
    seed = store.connect(db_path)
    store.store_live(seed, [prediction(feed_timestamp=old_ts, predicted_at=old_ts + 600)])
    seed.close()

    real_connect = store.connect
    monkeypatch.setattr(store, "connect", lambda target=None: real_connect(db_path))

    def boom(name, timeout=10):
        raise RuntimeError("feed down")

    monkeypatch.setattr(gtfs_rt, "fetch_feed", boom)
    monkeypatch.setattr(gtfs_rt, "bus_api_key_from_env", lambda: None)

    payload = create_app(database_url="postgresql://unused").test_client().get("/api/live").json
    assert payload["stale_snapshot"] is True
    assert payload["latest_feed_timestamp"] == old_ts  # stale data beats no data
    assert payload["storage"] == "stored snapshots"


def test_cli_ingest_live_uses_database_url_and_prunes(tmp_path, monkeypatch, capsys):
    db_path = tmp_path / "test.db"
    real_connect = store.connect
    targets = []
    monkeypatch.setattr(
        store, "connect", lambda target=None: (targets.append(target), real_connect(db_path))[1]
    )
    monkeypatch.setenv("DATABASE_URL", "postgresql://u:p@host/db")
    import transit_pulse.gtfs_rt as gtfs_rt

    import time

    now = int(time.time())
    monkeypatch.setattr(
        gtfs_rt,
        "ingest_live",
        lambda feeds=None: {
            "ace": [prediction(feed_timestamp=now, predicted_at=now + 600)]
        },
    )

    assert cli.main(["ingest-live"]) == 0
    assert targets == [None]  # no --db: DATABASE_URL resolution is store's job
    out = capsys.readouterr().out
    assert "Storage backend: sqlite" in out  # fake backend in this test
    assert "Stored 1 new live predictions; pruned 0 expired rows." in out

    # Explicit --db overrides and is passed through untouched.
    targets.clear()
    assert cli.main(["ingest-live", "--db", "somewhere.db", "--retention-days", "0"]) == 0
    assert targets == ["somewhere.db"]
