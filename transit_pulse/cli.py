"""Command-line interface: ingest CSV or live GTFS-RT, print reports.

Storage: ``--db PATH`` forces a local SQLite file; without it, a
``DATABASE_URL`` environment variable (PostgreSQL, e.g. Neon) is used when
set, otherwise a local ``transit.db`` SQLite file. The connection string is
never printed.
"""

from __future__ import annotations

import argparse
import json
import sys

from . import metrics, store
from .ingest import parse_csv


def _connect(args) -> store.Store:
    # Explicit --db wins; otherwise store.connect(None) resolves
    # DATABASE_URL from the environment, falling back to transit.db.
    return store.connect(args.db)


def _add_db_argument(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--db",
        default=None,
        help="SQLite file path. Default: DATABASE_URL (PostgreSQL) if set, "
        "else transit.db",
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="transit_pulse")
    subparsers = parser.add_subparsers(dest="command", required=True)

    ingest_parser = subparsers.add_parser("ingest", help="Ingest a CSV of trip observations")
    ingest_parser.add_argument("csv_path")
    _add_db_argument(ingest_parser)

    report_parser = subparsers.add_parser("report", help="Print per-route reliability metrics")
    _add_db_argument(report_parser)
    report_parser.add_argument("--route", default=None)

    live_parser = subparsers.add_parser(
        "ingest-live", help="Fetch live MTA GTFS-realtime feeds and store a snapshot"
    )
    _add_db_argument(live_parser)
    live_parser.add_argument(
        "--feed",
        action="append",
        dest="feeds",
        help="Feed name (repeatable): numbered, ace, bdfm, g, jz, l, nqrw, si. Default: all.",
    )
    live_parser.add_argument(
        "--retention-days",
        type=float,
        default=None,
        help="Prune live predictions older than this many days after "
        f"ingesting (default: LIVE_RETENTION_DAYS or {store.DEFAULT_RETENTION_DAYS:g}; "
        "0 disables pruning)",
    )

    live_report = subparsers.add_parser("report-live", help="Print live per-route summary")
    _add_db_argument(live_report)

    args = parser.parse_args(argv)

    if args.command == "ingest":
        observations, rejections = parse_csv(args.csv_path)
        with _connect(args) as conn:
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
        with _connect(args) as conn:
            print(f"Storage backend: {conn.dialect}")
            total_new = 0
            for feed_name, predictions in ingest_live(args.feeds).items():
                new_rows = store.store_live(conn, predictions)
                total_new += new_rows
                routes = sorted({p.route for p in predictions})
                print(f"{feed_name}: {len(predictions)} predictions ({new_rows} new), routes {' '.join(routes)}")
            pruned = store.prune_live(conn, retention_days=args.retention_days)
        print(f"Stored {total_new} new live predictions; pruned {pruned} expired rows.")
        return 0

    if args.command == "report-live":
        with _connect(args) as conn:
            latest = store.fetch_latest_live(conn)
            if not latest:
                print("No live predictions stored yet. Run ingest-live first.")
                return 1
            since = max(p.feed_timestamp for p in latest) - 2 * 3600
            drift = metrics.prediction_drift(store.fetch_all_live(conn, since=since))
        print(json.dumps(
            {
                "routes": metrics.summarize_live(latest),
                "prediction_drift": drift,
            },
            indent=2,
        ))
        return 0

    with _connect(args) as conn:
        observations = store.fetch_all(conn, route=args.route)
    if not observations:
        print("No observations stored yet. Run the ingest command first.")
        return 1
    print(json.dumps(metrics.summarize(observations), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
