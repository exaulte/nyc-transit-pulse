"""SQLite storage for trip observations.

Upserts on (trip_id, stop_id) make re-ingesting the same file idempotent,
which matters once ingestion runs on a schedule.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime
from pathlib import Path

from .ingest import Observation

SCHEMA = """
CREATE TABLE IF NOT EXISTS observations (
    trip_id TEXT NOT NULL,
    route TEXT NOT NULL,
    stop_id TEXT NOT NULL,
    scheduled_at TEXT NOT NULL,
    actual_at TEXT NOT NULL,
    incident TEXT,
    PRIMARY KEY (trip_id, stop_id)
);
CREATE INDEX IF NOT EXISTS idx_observations_route ON observations (route);
"""


def connect(db_path: str | Path) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path)
    conn.executescript(SCHEMA)
    return conn


def upsert(conn: sqlite3.Connection, observations: list[Observation]) -> int:
    conn.executemany(
        """
        INSERT INTO observations (trip_id, route, stop_id, scheduled_at, actual_at, incident)
        VALUES (?, ?, ?, ?, ?, ?)
        ON CONFLICT (trip_id, stop_id) DO UPDATE SET
            route = excluded.route,
            scheduled_at = excluded.scheduled_at,
            actual_at = excluded.actual_at,
            incident = excluded.incident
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
    conn.commit()
    return len(observations)


def fetch_all(conn: sqlite3.Connection, route: str | None = None) -> list[Observation]:
    if route is None:
        rows = conn.execute(
            "SELECT trip_id, route, stop_id, scheduled_at, actual_at, incident FROM observations"
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT trip_id, route, stop_id, scheduled_at, actual_at, incident "
            "FROM observations WHERE route = ?",
            (route,),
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
# snapshot is a no-op via INSERT OR IGNORE.

LIVE_SCHEMA = """
CREATE TABLE IF NOT EXISTS live_predictions (
    feed TEXT NOT NULL,
    route TEXT NOT NULL,
    trip_id TEXT NOT NULL,
    stop_id TEXT NOT NULL,
    predicted_at INTEGER NOT NULL,
    feed_timestamp INTEGER NOT NULL,
    PRIMARY KEY (feed, trip_id, stop_id, feed_timestamp)
);
CREATE INDEX IF NOT EXISTS idx_live_route ON live_predictions (route);
"""


def _ensure_live(conn: sqlite3.Connection) -> None:
    conn.executescript(LIVE_SCHEMA)


def store_live(conn: sqlite3.Connection, predictions: list) -> int:
    _ensure_live(conn)
    before = conn.total_changes
    conn.executemany(
        "INSERT OR IGNORE INTO live_predictions "
        "(feed, route, trip_id, stop_id, predicted_at, feed_timestamp) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        [
            (p.feed, p.route, p.trip_id, p.stop_id, p.predicted_at, p.feed_timestamp)
            for p in predictions
        ],
    )
    conn.commit()
    return conn.total_changes - before


def fetch_latest_live(conn: sqlite3.Connection) -> list:
    """Predictions from the newest snapshot of each feed."""
    from .gtfs_rt import LivePrediction

    _ensure_live(conn)
    rows = conn.execute(
        """
        SELECT feed, route, trip_id, stop_id, predicted_at, feed_timestamp
        FROM live_predictions
        WHERE (feed, feed_timestamp) IN (
            SELECT feed, MAX(feed_timestamp) FROM live_predictions GROUP BY feed
        )
        """
    ).fetchall()
    return [LivePrediction(*row) for row in rows]


def fetch_all_live(conn: sqlite3.Connection) -> list:
    from .gtfs_rt import LivePrediction

    _ensure_live(conn)
    rows = conn.execute(
        "SELECT feed, route, trip_id, stop_id, predicted_at, feed_timestamp "
        "FROM live_predictions ORDER BY feed_timestamp"
    ).fetchall()
    return [LivePrediction(*row) for row in rows]
