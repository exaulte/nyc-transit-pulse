"""Command-line interface: ingest CSV observations, print reliability report."""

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

    args = parser.parse_args(argv)

    if args.command == "ingest":
        observations, rejections = parse_csv(args.csv_path)
        conn = store.connect(args.db)
        stored = store.upsert(conn, observations)
        print(f"Stored {stored} observations; rejected {len(rejections)} rows.")
        for rejection in rejections:
            print(f"  line {rejection.line}: {rejection.reason}", file=sys.stderr)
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
