# NYC Transit Pulse

A transit reliability analytics project: ingest trip observations, validate them,
store them in SQLite, and compute per-route reliability metrics (on-time %,
median and p95 delay, headway regularity, incident rate) behind a small
Flask API and CLI.

Built to practice the data work behind transit operations — data quality,
metric definitions, and honest reporting of tail delays (p95), not just averages.

## Status

**v0.1 — working scaffold, actively in progress.**

Working today:

- CSV ingestion with row-level validation and a rejection report
  (bad timestamps, missing fields, duplicate trip/stop observations)
- SQLite storage with upserts, so re-ingesting a file is idempotent
- Per-route reliability metrics (see definitions below)
- CLI: `ingest` and `report`
- Flask API: `/health`, `/api/routes`, `/api/routes/<route>`
- Unit tests (6 passing locally); GitHub Actions workflow prepared in `.github/workflows/ci.yml`, pending enablement

Not built yet (see Roadmap / Issues):

- Live MTA GTFS-realtime ingestion (current input is CSV; the bundled
  `data/sample_trips.csv` is a small **synthetic** sample for development,
  not real MTA data)
- Next.js dashboard
- PostgreSQL storage and scheduled ingestion
- Delay anomaly detection

## Quickstart

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

# Ingest the synthetic sample and print a reliability report
python -m transit_pulse ingest data/sample_trips.csv --db transit.db
python -m transit_pulse report --db transit.db

# Or run the API
FLASK_APP=transit_pulse.app flask run
curl localhost:5000/api/routes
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
  store.py     SQLite storage (idempotent upserts)
  metrics.py   Reliability metric computation (pure functions)
  cli.py       ingest / report commands
  app.py       Flask API
tests/         pytest suite for ingest, metrics, store, API
data/          Synthetic sample data for development
```

## Tests

```bash
pip install -r requirements-dev.txt
pytest
```

## Roadmap

1. Ingest live MTA GTFS-realtime trip updates and service alerts
2. Move storage to PostgreSQL; scheduled ingestion with run logs
3. Next.js dashboard: route scorecards, delay distributions, incident breakdown
4. Anomaly detection: flag routes whose p95 delay breaks from their baseline
5. Deploy API + dashboard (Vercel / Fly.io) with a public demo link

## Why this project

I'm a Fordham CS student (cybersecurity minor) interested in data analytics,
security engineering, and software engineering roles in NYC. This project is
where I practice production habits on a real-world dataset shape: validation
at the boundary, tested metric logic, CI, and documenting what isn't built yet.
