# NYC Transit Pulse

**Live demo:** https://nyc-transit-pulse-mocha.vercel.app

A transit reliability analytics project: ingest trip observations, validate them,
store them in SQLite, and compute per-route reliability metrics (on-time %,
median and p95 delay, headway regularity, incident rate) behind a small
Flask API and CLI.

Built to practice the data work behind transit operations — data quality,
metric definitions, and honest reporting of tail delays (p95), not just averages.

## Status

**v0.2 — live MTA GTFS-realtime ingestion + dashboard, actively in progress.**

Working today:

- **Live ingestion of all 8 MTA subway GTFS-realtime feeds** (public protobuf,
  no API key required): `python -m transit_pulse ingest-live` stores a snapshot
  of predicted arrivals per route/trip/stop. Verified end-to-end 2026-12-29:
  5,609 predictions across 22 routes in one snapshot.
- **Dashboard** at `/` (Flask-served): live per-route active trips, predicted
  arrivals, mean headway and headway CV, prediction drift across snapshots,
  plus the sample-data reliability table — live and sample data are labeled
  separately and never mixed.
- CSV ingestion with row-level validation and a rejection report
  (bad timestamps, missing fields, duplicate trip/stop observations)
- SQLite storage with upserts, so re-ingesting a file is idempotent
- Per-route reliability metrics (see definitions below)
- CLI: `ingest`, `report`, `ingest-live`, `report-live`
- Flask API: `/health`, `/api/routes`, `/api/routes/<route>`, `/api/live`
- Unit tests (10 passing, including a synthetic protobuf fixture so tests
  never depend on the live feed); GitHub Actions workflow prepared in
  `.github/workflows/ci.yml`, pending enablement

An honest limitation: NYCT trip updates publish *predicted* arrival times but
do not populate the GTFS-RT `delay` field or carry scheduled times, so live
on-time % is not computable from the realtime feed alone. Live metrics are
therefore service-regularity metrics (headway CV from predicted arrivals,
prediction drift between snapshots). Joining against the static GTFS schedule
to recover true delay is the next roadmap item. The bundled
`data/sample_trips.csv` remains a small **synthetic** sample for the
delay-metric pipeline, not real MTA data.

Not built yet (see Roadmap / Issues):

- Static GTFS schedule join for true live delay / on-time %
- Next.js dashboard (v0.2 dashboard is a dependency-free Flask page)
- PostgreSQL storage and scheduled ingestion
- Delay anomaly detection

## Quickstart

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

# Ingest the synthetic sample and print a reliability report
python -m transit_pulse ingest data/sample_trips.csv --db transit.db
python -m transit_pulse report --db transit.db

# Ingest a live snapshot from all 8 MTA subway GTFS-realtime feeds (no key needed)
python -m transit_pulse ingest-live --db transit.db
python -m transit_pulse report-live --db transit.db

# Run the dashboard + API, then open http://localhost:5000
TRANSIT_DB=transit.db FLASK_APP=transit_pulse.app flask run
curl localhost:5000/api/live
```

## Input format

One row per observed trip at a stop:

```csv
trip_id,route,stop_id,scheduled_at,actual_at,incident
A-1001,A,A27,2026-12-29T08:00:00,2026-12-29T08:03:00,
A-1002,A,A27,2026-12-29T08:10:00,2026-12-29T08:22:00,signal
```

`incident` is optional free text (e.g. `signal`, `track`, `medical`).
Delay is derived as `actual_at - scheduled_at`, never trusted from input.

## Metric definitions

| Metric | Definition |
| --- | --- |
| On-time % | Share of observations arriving no more than 5 minutes late and no more than 1 minute early |
| Median delay | 50th percentile of delay in seconds |
| p95 delay | 95th percentile of delay — the bad-day experience averages hide |
| Headway CV | Coefficient of variation (stdev / mean) of scheduled gaps between consecutive trips at the same route+stop; lower is more regular |
| Incident rate | Observations with an incident tag, per 100 observations |

## Project layout

```
transit_pulse/
  ingest.py    CSV parsing + validation
  gtfs_rt.py   Live MTA GTFS-realtime fetch + protobuf parsing
  store.py     SQLite storage (idempotent upserts, live snapshots)
  metrics.py   Reliability + live regularity metrics (pure functions)
  cli.py       ingest / report / ingest-live / report-live commands
  app.py       Flask API
  dashboard.py Dashboard page served at /
tests/         pytest suite for ingest, metrics, store, API
data/          Synthetic sample data for development
```

## Tests

```bash
pip install -r requirements-dev.txt
pytest
```

## Roadmap

1. ~~Ingest live MTA GTFS-realtime trip updates~~ ✅ v0.2 (service alerts still to do)
2. Join live predictions against the static GTFS schedule for true delay / on-time %
3. Move storage to PostgreSQL; scheduled ingestion with run logs
4. Next.js dashboard: route scorecards, delay distributions, incident breakdown
5. Anomaly detection: flag routes whose p95 delay breaks from their baseline
6. Deploy API + dashboard (Vercel / Fly.io) with a public demo link

## Why this project

I'm a Fordham CS student (cybersecurity minor) interested in data analytics,
security engineering, and software engineering roles in NYC. This project is
where I practice production habits on a real-world dataset shape: validation
at the boundary, tested metric logic, CI, and documenting what isn't built yet.
