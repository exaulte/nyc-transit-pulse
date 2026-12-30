"""Flask API + dashboard over stored observations and live predictions."""

from __future__ import annotations

import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from flask import Flask, jsonify

from . import metrics, store
from .dashboard import DASHBOARD_HTML


def create_app(db_path: str | None = None) -> Flask:
    app = Flask(__name__)
    # On Vercel the project filesystem is read-only; /tmp is the writable area.
    default_db = "/tmp/transit.db" if os.environ.get("VERCEL") else "transit.db"
    app.config["DB_PATH"] = db_path or os.environ.get("TRANSIT_DB", default_db)

    @app.get("/")
    def dashboard():
        return DASHBOARD_HTML

    @app.get("/health")
    def health():
        return jsonify(status="ok")

    @app.get("/api/routes")
    def routes():
        conn = store.connect(app.config["DB_PATH"])
        observations = store.fetch_all(conn)
        if not observations:
            # Stateless deployments (e.g. Vercel) have no pre-ingested DB:
            # compute the sample metrics straight from the bundled CSV.
            from .ingest import parse_csv

            sample = Path(__file__).resolve().parent.parent / "data" / "sample_trips.csv"
            if sample.exists():
                observations, _ = parse_csv(sample)
        return jsonify(metrics.summarize(observations))

    @app.get("/api/routes/<route>")
    def route_detail(route: str):
        conn = store.connect(app.config["DB_PATH"])
        observations = store.fetch_all(conn, route=route)
        if not observations:
            return jsonify(error=f"no observations for route {route}"), 404
        return jsonify(metrics.summarize_route(route, observations))

    @app.get("/api/live")
    def live():
        conn = store.connect(app.config["DB_PATH"])
        latest = store.fetch_latest_live(conn)
        drift = metrics.prediction_drift(store.fetch_all_live(conn))
        if not latest:
            # Stateless mode: fetch the feeds on demand instead of reading a
            # pre-ingested snapshot. Drift needs stored snapshots, so it
            # honestly reports zero comparisons here.
            from .gtfs_rt import FEEDS, fetch_feed, parse_feed

            def _one(name: str):
                try:
                    return parse_feed(fetch_feed(name, timeout=10), name)
                except Exception:
                    return []

            with ThreadPoolExecutor(max_workers=len(FEEDS)) as pool:
                for predictions in pool.map(_one, FEEDS):
                    latest.extend(predictions)
        return jsonify(
            {
                "source": "live MTA GTFS-realtime (predicted arrivals; feed carries no delay field)",
                "latest_feed_timestamp": max(
                    (p.feed_timestamp for p in latest), default=None
                ),
                "routes": metrics.summarize_live(latest),
                "prediction_drift": drift,
            }
        )

    return app


app = create_app()
