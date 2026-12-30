# NYC Transit Pulse

**Live demo:** https://nyc-transit-pulse-mocha.vercel.app

A transit reliability analytics project: ingest trip observations, validate them,
store them in SQLite (local) or PostgreSQL (production), and compute per-route
reliability metrics (on-time %, median and p95 delay, headway regularity,
incident rate) behind a small Flask API and CLI.

Built to practice the data work behind transit operations — data quality,
metric definitions, and honest reporting of tail delays (p95), not just averages.

## Status

**v0.2 — live MTA GTFS-realtime ingestion + dashboard, actively in progress.**

Working today:

- **Live ingestion of all 8 MTA subway GTFS-realtime feeds** (public protobuf,
  no API key required): `python -m transit_pulse ingest-live` stores a snapshot
  of predicted arrivals per route/trip/stop. Verified end-to-end 2026-12-29:
  5,609 predictions across 22 routes in one snapshot.
- **Bus realtime support (code ready, awaiting API key):** M86+, Bx12, Bx12+,
  Bx9, Bx22, Bx36 from the MTA Bus Time GTFS-RT trip-updates feed
  (`gtfsrt.prod.obanyc.com`), which unlike the subway feeds requires a free
  developer key (`MTA_BUS_API_KEY`; register at
  register.developer.obanyc.com). Without a key the bus routes simply don't
  appear and `/api/live` reports `"bus_feed": "not configured"`; subway
  behavior is unchanged. Only the six dashboard bus routes are stored, so
  the citywide bus feed can't blow the storage budget. Route-ID spellings
  are normalized tolerantly (agency prefixes, `Bx12-SBS` → `Bx12+`, plain
  `Bx12` stays distinct) but still need verifying against the real feed
  once a key exists.
- **Dashboard** at `/` (Flask-served): live per-route active trips, predicted
  arrivals, mean headway and headway CV, prediction drift across snapshots,
  plus the sample-data reliability table — live and sample data are labeled
  separately and never mixed. Live scope: subway A, B, C, D, 4, 5, 6, N, Q
  plus the six bus routes above (labeled "bus").
- CSV ingestion with row-level validation and a rejection report
  (bad timestamps, missing fields, duplicate trip/stop observations)
- SQLite storage with upserts, so re-ingesting a file is idempotent;
  PostgreSQL storage (via `DATABASE_URL`) behind the same interface —
  see "Production architecture" below
- Per-route reliability metrics (see definitions below)
- CLI: `ingest`, `report`, `ingest-live`, `report-live`
- Flask API: `/health`, `/api/routes`, `/api/routes/<route>`, `/api/live`
- Unit tests (47 passing, including synthetic protobuf fixtures for subway
  and bus so tests never depend on the live feeds or a bus API key, and
  fake-connection tests for the Postgres SQL paths); GitHub Actions
  workflows prepared in `.github/workflows/` (`ci.yml`, `ingest.yml`),
  pending enablement

An honest limitation: NYCT trip updates publish *predicted* arrival times but
do not populate the GTFS-RT `delay` field or carry scheduled times, so live
on-time % is not computable from the realtime feed alone. Live metrics are
therefore service-regularity metrics (headway CV from predicted arrivals,
prediction drift between snapshots). Joining against the static GTFS schedule
to recover true delay is the next roadmap item. The bundled
`data/sample_trips.csv` remains a small **synthetic** sample for the
delay-metric pipeline, not real MTA data.

In progress:

- PostgreSQL (Neon) storage + GitHub Actions scheduled ingestion: the free
  Neon database is provisioned through Vercel Storage and connected to the
  demo (`DATABASE_URL` set for Production/Preview); drift/history go live
  once the scheduled ingestion workflow is enabled with its
  `DATABASE_URL` GitHub Actions secret
- Bus routes on the live dashboard: code ready (above); needs a free MTA
  Bus Time developer key set as `MTA_BUS_API_KEY` in Vercel env vars and
  as a GitHub Actions secret, then route-ID spellings verified against
  the real feed

Not built yet (see Roadmap / Issues):

- Static GTFS schedule join for true live delay / on-time %
- Next.js dashboard (v0.2 dashboard is a dependency-free Flask page)
- Delay anomaly detection

## Quickstart

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

# Ingest the synthetic sample and print a reliability report
python -m transit_pulse ingest data/sample_trips.csv --db transit.db
python -m transit_pulse report --db transit.db

# Ingest a live snapshot from all 8 MTA subway GTFS-realtime feeds (no key needed).
# With MTA_BUS_API_KEY set, the six dashboard bus routes are ingested too.
python -m transit_pulse ingest-live --db transit.db
python -m transit_pulse report-live --db transit.db

# Run the dashboard + API, then open http://localhost:5000
TRANSIT_DB=transit.db FLASK_APP=transit_pulse.app flask run
curl localhost:5000/api/live
```

## Production architecture (free tier)

The deployed demo runs stateless on Vercel today: `/api/live` fetches the MTA
feeds on demand, so prediction drift honestly reports zero comparisons —
there are no stored snapshots to compare. The design to fix that, at $0:

- **Vercel** serves the dashboard/API. When `DATABASE_URL` is set, `/api/live`
  reads the latest stored snapshot plus drift over a recent window from
  Postgres; the on-demand fetch remains as a fallback if no snapshot is
  stored or the database is unreachable.
- **Neon Postgres** (free tier) stores successive live snapshots — one row
  per (feed, trip, stop, snapshot) — so drift and short history become real
  numbers once snapshots accumulate.
- **GitHub Actions** (`.github/workflows/ingest.yml`) runs
  `python -m transit_pulse ingest-live` every 30 minutes, writing snapshots
  to Neon. Each run also prunes snapshots older than the retention window.

Local development is unchanged: with no `DATABASE_URL`, everything uses a
local SQLite file (`--db` forces SQLite even when `DATABASE_URL` is set).

### Setup (once Neon is provisioned)

1. Create a free Neon project/database and copy its connection string
   (use the pooled connection string; keep `sslmode=require`).
2. Add it as `DATABASE_URL` in **two** places — never commit it to the repo:
   - Vercel project → Settings → Environment Variables → `DATABASE_URL`
   - GitHub repo → Settings → Secrets and variables → Actions →
     `DATABASE_URL`
3. Enable `.github/workflows/ingest.yml` in the repo (and `ci.yml`).
4. Trigger the ingest workflow once manually (workflow_dispatch), then check
   `/api/live` on the demo: `"storage": "stored snapshots"`, and drift
   comparisons become non-zero from the second snapshot onward.
5. For bus routes: register for a free MTA Bus Time developer key at
   register.developer.obanyc.com, then add it as `MTA_BUS_API_KEY` in the
   same two places (Vercel env vars + GitHub Actions secret) — never commit
   it. Redeploy/trigger ingestion and check `/api/live`:
   `"bus_feed": "live"` with M86+, Bx12, Bx12+, Bx9, Bx22, Bx36 in the
   routes list. Until then it honestly reports `"bus_feed": "not configured"`.

### Retention math

A full snapshot is up to ~18k rows (18,263 predicted arrivals observed
2026-12-30). Bus ingestion stores only the six dashboard routes, so it adds
a small fraction on top. At a 30-minute interval that's ~877k rows/day. Measured
storage is ~128 bytes/row in SQLite including indexes; Postgres will be
somewhat more, so budget ~150–220 bytes/row:

| Retention | Rows (worst case) | Est. storage |
| --- | --- | --- |
| 1 day | ~0.88M | ~0.13–0.19 GB |
| **3 days (default)** | **~2.6M** | **~0.4–0.6 GB** |
| 7 days | ~6.1M | ~0.9–1.3 GB |

The default retention is therefore **3 days** (`LIVE_RETENTION_DAYS` env var
or `ingest-live --retention-days`; `0` disables pruning) — 7 days would risk
exceeding a free-tier Postgres storage quota at peak snapshot size. Drift
only needs successive snapshots, so 3 days is plenty for the demo; watch
actual Neon usage after provisioning and shorten to 1–2 days if snapshots
run larger than estimated.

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
  store.py     SQLite/PostgreSQL storage (idempotent upserts, live snapshots, retention pruning)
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
   (Neon provisioned via Vercel Storage; scheduled workflow enablement pending)
4. Next.js dashboard: route scorecards, delay distributions, incident breakdown
5. Anomaly detection: flag routes whose p95 delay breaks from their baseline
6. ~~Deploy API + dashboard with a public demo link~~ ✅ Vercel (see top)

## Why this project

I'm a Fordham CS student (cybersecurity minor) interested in data analytics,
security engineering, and software engineering roles in NYC. This project is
where I practice production habits on a real-world dataset shape: validation
at the boundary, tested metric logic, CI, and documenting what isn't built yet.
