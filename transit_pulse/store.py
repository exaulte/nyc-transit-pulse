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
