"""Flask API over the stored observations."""

from __future__ import annotations

import os

from flask import Flask, jsonify

from . import metrics, store


def create_app(db_path: str | None = None) -> Flask:
    app = Flask(__name__)
    app.config["DB_PATH"] = db_path or os.environ.get("TRANSIT_DB", "transit.db")

    @app.get("/health")
    def health():
        return jsonify(status="ok")

    @app.get("/api/routes")
    def routes():
        conn = store.connect(app.config["DB_PATH"])
        return jsonify(metrics.summarize(store.fetch_all(conn)))

    @app.get("/api/routes/<route>")
    def route_detail(route: str):
        conn = store.connect(app.config["DB_PATH"])
        observations = store.fetch_all(conn, route=route)
        if not observations:
            return jsonify(error=f"no observations for route {route}"), 404
        return jsonify(metrics.summarize_route(route, observations))

    return app


app = create_app()
