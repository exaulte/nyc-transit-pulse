"""Command-line interface: ingest CSV or live GTFS-RT, print reports."""

from __future__ import annotations

import argparse
import json
import sys

from . import metrics, store
from .ingest import parse_csv


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="transit_pulse")
    subparsers = parser.add_subparsers(dest="command", required=True)

    ingest_parser = subparsers.add_parser("ingest", help="Ingest a CSV of trip observations")
    ingest_parser.add_argument("csv_path")
    ingest_parser.add_argument("--db", default="transit.db")

    report_parser = subparsers.add_parser("report", help="Print per-route reliability metrics")
    report_parser.add_argument("--db", default="transit.db")
    report_parser.add_argument("--route", default=None)

    live_parser = subparsers.add_parser(
        "ingest-live", help="Fetch live MTA GTFS-realtime feeds and store a snapshot"
    )
    live_parser.add_argument("--db", default="transit.db")
    live_parser.add_argument(
        "--feed",
        action="append",
        dest="feeds",
        help="Feed name (repeatable): numbered, ace, bdfm, g, jz, l, nqrw, si. Default: all.",
    )

    live_report = subparsers.add_parser("report-live", help="Print live per-route summary")
    live_report.add_argument("--db", default="transit.db")

    args = parser.parse_args(argv)

    if args.command == "ingest":
        observations, rejections = parse_csv(args.csv_path)
        conn = store.connect(args.db)
        stored = store.upsert(conn, observations)
        print(f"Stored {stored} observations; rejected {len(rejections)} rows.")
        for rejection in rejections:
            print(f"  line {rejection.line}: {rejection.reason}", file=sys.stderr)
        return 0

    if args.command == "ingest-live":
        from .gtfs_rt import FEEDS, ingest_live

        unknown = [name for name in (args.feeds or []) if name not in FEEDS]
        if unknown:
            print(f"Unknown feed(s): {', '.join(unknown)}. Valid: {', '.join(FEEDS)}", file=sys.stderr)
            return 2
        conn = store.connect(args.db)
        total_new = 0
        for feed_name, predictions in ingest_live(args.feeds).items():
            new_rows = store.store_live(conn, predictions)
            total_new += new_rows
            routes = sorted({p.route for p in predictions})
            print(f"{feed_name}: {len(predictions)} predictions ({new_rows} new), routes {' '.join(routes)}")
        print(f"Stored {total_new} new live predictions.")
        return 0

    if args.command == "report-live":
        conn = store.connect(args.db)
        latest = store.fetch_latest_live(conn)
        if not latest:
            print("No live predictions stored yet. Run ingest-live first.")
            return 1
        print(json.dumps(
            {
                "routes": metrics.summarize_live(latest),
                "prediction_drift": metrics.prediction_drift(store.fetch_all_live(conn)),
            },
            indent=2,
        ))
        return 0

    conn = store.connect(args.db)
    observations = store.fetch_all(conn, route=args.route)
    if not observations:
        print("No observations stored yet. Run the ingest command first.")
        return 1
    print(json.dumps(metrics.summarize(observations), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
