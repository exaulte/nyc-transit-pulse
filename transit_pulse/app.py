"""Flask API + dashboard over stored observations and live predictions.

Storage resolution, in order: an explicit ``db_path`` argument, an explicit
``database_url`` argument, the ``DATABASE_URL`` environment variable
(PostgreSQL, e.g. Neon in production), then a local SQLite file. When no
stored live snapshot exists — or storage is unreachable — /api/live falls
back to fetching the MTA feeds on demand (stateless mode) and reports drift
honestly as zero comparisons.
"""

from __future__ import annotations

import os
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from flask import Flask, jsonify

from . import metrics, store
from .dashboard import DASHBOARD_HTML

# Drift compares successive snapshots; a 2-hour window covers several
# 30-minute ingestion cycles without hauling days of rows per request.
DRIFT_WINDOW_SECONDS = int(os.environ.get("DRIFT_WINDOW_SECONDS", 2 * 3600))

# Ingestion is scheduled every 30 minutes, but GitHub Actions cron can be
# delayed or dropped for hours. A stored snapshot older than this is stale:
# /api/live then fetches the feeds on demand for the route table instead of
# presenting hours-old data as live. Drift still comes from stored snapshots.
STALE_AFTER_SECONDS = int(os.environ.get("STALE_AFTER_SECONDS", 3600))


def create_app(
    db_path: str | None = None, database_url: str | None = None
) -> Flask:
    app = Flask(__name__)
    # On Vercel the project filesystem is read-only; /tmp is the writable area.
    default_db = "/tmp/transit.db" if os.environ.get("VERCEL") else "transit.db"
    app.config["DB_PATH"] = db_path or os.environ.get("TRANSIT_DB", default_db)
    # An explicit db_path (tests, local dev) wins over any DATABASE_URL.
    app.config["DATABASE_URL"] = (
        None if db_path else (database_url or store.database_url_from_env())
    )

    def connect() -> store.Store:
        return store.connect(app.config["DATABASE_URL"] or app.config["DB_PATH"])

    @app.get("/")
    def dashboard():
        return DASHBOARD_HTML

    @app.get("/health")
    def health():
        return jsonify(status="ok")

    @app.get("/api/routes")
    def routes():
        observations = []
        try:
            with connect() as conn:
                observations = store.fetch_all(conn)
        except Exception:
            observations = []  # fall through to the bundled sample below
        if not observations:
            # Stateless deployments (e.g. Vercel without a database) have no
            # pre-ingested observations: compute the sample metrics straight
            # from the bundled CSV. This is synthetic sample data, labeled
            # as such on the dashboard.
            from .ingest import parse_csv

            sample = Path(__file__).resolve().parent.parent / "data" / "sample_trips.csv"
            if sample.exists():
                observations, _ = parse_csv(sample)
        return jsonify(metrics.summarize(observations))

    @app.get("/api/routes/<route>")
    def route_detail(route: str):
        try:
            with connect() as conn:
                observations = store.fetch_all(conn, route=route)
        except Exception:
            observations = []
        if not observations:
            return jsonify(error=f"no observations for route {route}"), 404
        return jsonify(metrics.summarize_route(route, observations))

    @app.get("/api/live")
    def live():
        from .gtfs_rt import (
            BUS_FEED_NAME,
            FEEDS,
            bus_api_key_from_env,
            bus_feed_status,
            fetch_feed,
            ingest_bus,
            parse_feed,
        )

        latest: list = []
        drift = {"comparisons": 0, "mean_abs_drift_seconds": None,
                 "p95_abs_drift_seconds": None}
        stored = False
        stale = False
        snapshot_age_seconds = None
        try:
            with connect() as conn:
                latest = store.fetch_latest_live(conn)
                if latest:
                    stored = True
                    since = (
                        max(p.feed_timestamp for p in latest) - DRIFT_WINDOW_SECONDS
                    )
                    drift = metrics.prediction_drift(
                        store.fetch_all_live(conn, since=since)
                    )
                    snapshot_age_seconds = int(time.time()) - max(
                        p.feed_timestamp for p in latest
                    )
                    stale = snapshot_age_seconds > STALE_AFTER_SECONDS
        except Exception:
            latest = []  # storage unreachable: use the stateless fallback
        if not latest or stale:
            # Stateless mode (no stored snapshot), or the stored snapshot is
            # stale because scheduled ingestion has not fired recently:
            # fetch the feeds on demand for the route table. Drift still
            # comes from stored snapshots above; with none stored it
            # honestly reports zero comparisons. If the on-demand fetch
            # fails entirely, keep the stale stored snapshot rather than
            # showing nothing, and report stale=True so the UI can say so.
            def _one(name: str):
                try:
                    return parse_feed(fetch_feed(name, timeout=10), name)
                except Exception:
                    return []

            fresh: list = []
            with ThreadPoolExecutor(max_workers=len(FEEDS)) as pool:
                for predictions in pool.map(_one, FEEDS):
                    fresh.extend(predictions)
            if fresh:
                latest = fresh
                stored = False
        # Bus is a separate keyed feed: merge an on-demand bus snapshot when
        # no stored bus rows exist yet (stateless mode, or before the first
        # scheduled bus ingestion). Without a key it stays absent, honestly
        # reported via bus_feed; a bus fetch failure never breaks subway.
        bus_fetch_failed = False
        if not any(p.feed == BUS_FEED_NAME for p in latest):
            if bus_api_key_from_env():
                try:
                    latest.extend(ingest_bus(timeout=10))
                except Exception:
                    bus_fetch_failed = True
        return jsonify(
            {
                "source": "live MTA GTFS-realtime (predicted arrivals; feed carries no delay field)",
                "storage": "stored snapshots" if stored else "stateless on-demand fetch",
                "bus_feed": bus_feed_status(
                    has_bus_rows=any(p.feed == BUS_FEED_NAME for p in latest),
                    key_configured=bus_api_key_from_env() is not None,
                    fetch_failed=bus_fetch_failed,
                ),
                "latest_feed_timestamp": max(
                    (p.feed_timestamp for p in latest), default=None
                ),
                "routes": metrics.summarize_live(latest),
                "prediction_drift": drift,
                "stale_snapshot": stale,
                "stored_snapshot_age_seconds": snapshot_age_seconds,
            }
        )

    return app


app = create_app()
