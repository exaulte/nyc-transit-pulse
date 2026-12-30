"""Storage for trip observations and live GTFS-RT predictions.

Two backends behind one interface:

- SQLite (default): a local file, used for development and tests.
- PostgreSQL: used when ``DATABASE_URL`` is a ``postgres://`` /
  ``postgresql://`` URL (e.g. Neon in production). The connection string is
  only ever read from the environment / passed in by the caller; it is never
  hard-coded or logged.

Upserts on (trip_id, stop_id) make re-ingesting the same file idempotent,
which matters once ingestion runs on a schedule. Live predictions keep one
row per (feed, trip, stop, snapshot) so successive snapshots accumulate for
prediction-drift analysis; re-ingesting the same snapshot is a no-op.
"""

from __future__ import annotations

import os
import sqlite3
import time
from datetime import datetime
from pathlib import Path

from .ingest import Observation

POSTGRES_SCHEMES = ("postgres://", "postgresql://")

# Live snapshots are bulky (~18k rows per full snapshot at peak), so old
# snapshots are pruned during ingestion. 3 days at a 30-minute interval is
# ~144 snapshots / ~2.6M rows worst case, sized to stay inside a free-tier
# Postgres quota; see the retention math in the README. Override with
# LIVE_RETENTION_DAYS or the ingest-live --retention-days flag (0 disables).
DEFAULT_RETENTION_DAYS = 3.0
SECONDS_PER_DAY = 86_400


def is_postgres_url(value: object) -> bool:
    return isinstance(value, str) and value.lower().startswith(POSTGRES_SCHEMES)


def database_url_from_env() -> str | None:
    url = os.environ.get("DATABASE_URL", "").strip()
    return url or None


def retention_days_from_env() -> float:
    raw = os.environ.get("LIVE_RETENTION_DAYS", "").strip()
    if not raw:
        return DEFAULT_RETENTION_DAYS
    try:
        return float(raw)
    except ValueError:
        return DEFAULT_RETENTION_DAYS


def _schema(dialect: str) -> list[str]:
    epoch = "BIGINT" if dialect == "postgres" else "INTEGER"
    return [
        """
        CREATE TABLE IF NOT EXISTS observations (
            trip_id TEXT NOT NULL,
            route TEXT NOT NULL,
            stop_id TEXT NOT NULL,
            scheduled_at TEXT NOT NULL,
            actual_at TEXT NOT NULL,
            incident TEXT,
            PRIMARY KEY (trip_id, stop_id)
        )
        """,
        "CREATE INDEX IF NOT EXISTS idx_observations_route ON observations (route)",
        f"""
        CREATE TABLE IF NOT EXISTS live_predictions (
            feed TEXT NOT NULL,
            route TEXT NOT NULL,
            trip_id TEXT NOT NULL,
            stop_id TEXT NOT NULL,
            predicted_at {epoch} NOT NULL,
            feed_timestamp {epoch} NOT NULL,
            PRIMARY KEY (feed, trip_id, stop_id, feed_timestamp)
        )
        """,
        # Latest-snapshot and retention/prune queries filter on feed +
        # timestamp; the PK already covers (feed, trip, stop, timestamp)
        # lookups for drift. No route index: it would cost storage on every
        # row for a query pattern nothing uses.
        "CREATE INDEX IF NOT EXISTS idx_live_feed_ts "
        "ON live_predictions (feed, feed_timestamp)",
    ]


class Store:
    """A connected storage backend (SQLite file or PostgreSQL database)."""

    def __init__(self, dialect: str, conn) -> None:
        self.dialect = dialect  # "sqlite" | "postgres"
        self.conn = conn

    @property
    def placeholder(self) -> str:
        return "%s" if self.dialect == "postgres" else "?"

    def execute(self, sql: str, params: tuple = ()):
        return self.conn.execute(sql, params)

    def executemany(self, sql: str, rows: list[tuple]):
        if self.dialect == "postgres":
            with self.conn.cursor() as cur:
                cur.executemany(sql, rows)
                return cur
        return self.conn.executemany(sql, rows)

    def commit(self) -> None:
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    def __enter__(self) -> "Store":
        return self

    def __exit__(self, *exc) -> None:
        self.close()


def _ensure_schema(store: Store) -> None:
    for statement in _schema(store.dialect):
        store.execute(statement)
    store.commit()


def connect(target: str | Path | None = None) -> Store:
    """Connect to storage.

    ``target`` may be a PostgreSQL URL, a SQLite file path, or None — in
    which case ``DATABASE_URL`` from the environment wins if set, otherwise
    a local ``transit.db`` SQLite file is used.
    """
    if target is None:
        target = database_url_from_env() or "transit.db"
    if is_postgres_url(target):
        # Imported lazily so SQLite-only environments don't need psycopg.
        import psycopg

        # prepare_threshold=None: Neon's pooled endpoint runs PgBouncer in
        # transaction mode, which breaks psycopg's automatic prepared
        # statements. Disabling them is the documented-safe setting there
        # and harmless on a direct connection.
        conn = psycopg.connect(
            str(target), connect_timeout=10, prepare_threshold=None
        )
        store = Store("postgres", conn)
    else:
        store = Store("sqlite", sqlite3.connect(target))
    _ensure_schema(store)
    return store


def _as_store(conn) -> Store:
    """Accept a Store, or a raw sqlite3 connection (back-compat)."""
    if isinstance(conn, Store):
        return conn
    if isinstance(conn, sqlite3.Connection):
        store = Store("sqlite", conn)
        _ensure_schema(store)
        return store
    raise TypeError(f"expected Store or sqlite3.Connection, got {type(conn).__name__}")


# --- Trip observations --------------------------------------------------------


def upsert(conn, observations: list[Observation]) -> int:
    store = _as_store(conn)
    ph = store.placeholder
    store.executemany(
        f"""
        INSERT INTO observations (trip_id, route, stop_id, scheduled_at, actual_at, incident)
        VALUES ({ph}, {ph}, {ph}, {ph}, {ph}, {ph})
        ON CONFLICT (trip_id, stop_id) DO UPDATE SET
            route = EXCLUDED.route,
            scheduled_at = EXCLUDED.scheduled_at,
            actual_at = EXCLUDED.actual_at,
            incident = EXCLUDED.incident
        """,
        [
            (
                o.trip_id,
                o.route,
                o.stop_id,
                o.scheduled_at.isoformat(),
                o.actual_at.isoformat(),
                o.incident,
            )
            for o in observations
        ],
    )
    store.commit()
    return len(observations)


def fetch_all(conn, route: str | None = None) -> list[Observation]:
    store = _as_store(conn)
    sql = (
        "SELECT trip_id, route, stop_id, scheduled_at, actual_at, incident "
        "FROM observations"
    )
    if route is None:
        rows = store.execute(sql).fetchall()
    else:
        rows = store.execute(
            sql + f" WHERE route = {store.placeholder}", (route,)
        ).fetchall()
    return [
        Observation(
            trip_id=row[0],
            route=row[1],
            stop_id=row[2],
            scheduled_at=datetime.fromisoformat(row[3]),
            actual_at=datetime.fromisoformat(row[4]),
            incident=row[5],
        )
        for row in rows
    ]


# --- Live GTFS-RT predictions -------------------------------------------------
# One row per (feed, trip, stop, snapshot). Keeping successive snapshots is
# what makes prediction-drift analysis possible; re-ingesting the same
# snapshot is a no-op via ON CONFLICT DO NOTHING.


def _insert_live_postgres(store: Store, rows: list[tuple]) -> int:
    """Chunked multi-row insert; RETURNING gives an exact inserted count."""
    inserted = 0
    chunk_size = 1000
    with store.conn.cursor() as cur:
        for start in range(0, len(rows), chunk_size):
            chunk = rows[start : start + chunk_size]
            values = ", ".join("(%s, %s, %s, %s, %s, %s)" for _ in chunk)
            cur.execute(
                "INSERT INTO live_predictions "
                "(feed, route, trip_id, stop_id, predicted_at, feed_timestamp) "
                f"VALUES {values} "
                "ON CONFLICT (feed, trip_id, stop_id, feed_timestamp) DO NOTHING "
                "RETURNING 1",
                [value for row in chunk for value in row],
            )
            inserted += len(cur.fetchall())
    return inserted


def store_live(conn, predictions: list) -> int:
    """Store one snapshot's predictions; returns the number of new rows."""
    store = _as_store(conn)
    rows = [
        (p.feed, p.route, p.trip_id, p.stop_id, p.predicted_at, p.feed_timestamp)
        for p in predictions
    ]
    if not rows:
        return 0
    if store.dialect == "postgres":
        inserted = _insert_live_postgres(store, rows)
    else:
        before = store.conn.total_changes
        store.executemany(
            "INSERT OR IGNORE INTO live_predictions "
            "(feed, route, trip_id, stop_id, predicted_at, feed_timestamp) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            rows,
        )
        inserted = store.conn.total_changes - before
    store.commit()
    return inserted


def fetch_latest_live(conn) -> list:
    """Predictions from the newest snapshot of each feed."""
    from .gtfs_rt import LivePrediction

    store = _as_store(conn)
    rows = store.execute(
        """
        SELECT feed, route, trip_id, stop_id, predicted_at, feed_timestamp
        FROM live_predictions
        WHERE (feed, feed_timestamp) IN (
            SELECT feed, MAX(feed_timestamp) FROM live_predictions GROUP BY feed
        )
        """
    ).fetchall()
    return [LivePrediction(*row) for row in rows]


def fetch_all_live(conn, since: int | None = None) -> list:
    """Stored predictions ordered by snapshot time.

    ``since`` (epoch seconds) bounds the window — drift only needs recent
    snapshots, and shipping days of rows to a serverless function on every
    request would be wasteful.
    """
    from .gtfs_rt import LivePrediction

    store = _as_store(conn)
    sql = (
        "SELECT feed, route, trip_id, stop_id, predicted_at, feed_timestamp "
        "FROM live_predictions"
    )
    if since is None:
        rows = store.execute(sql + " ORDER BY feed_timestamp").fetchall()
    else:
        rows = store.execute(
            sql + f" WHERE feed_timestamp >= {store.placeholder} ORDER BY feed_timestamp",
            (since,),
        ).fetchall()
    return [LivePrediction(*row) for row in rows]


def prune_live(
    conn,
    retention_days: float | None = None,
    now: int | None = None,
) -> int:
    """Delete live predictions older than the retention window.

    Returns the number of rows deleted. A retention of 0 (or negative)
    disables pruning. Called during ingestion so storage stays bounded
    without a separate cron job.
    """
    store = _as_store(conn)
    if retention_days is None:
        retention_days = retention_days_from_env()
    if retention_days <= 0:
        return 0
    cutoff = int((now if now is not None else time.time()) - retention_days * SECONDS_PER_DAY)
    cur = store.execute(
        f"DELETE FROM live_predictions WHERE feed_timestamp < {store.placeholder}",
        (cutoff,),
    )
    deleted = cur.rowcount if cur.rowcount is not None and cur.rowcount > 0 else 0
    store.commit()
    return deleted
