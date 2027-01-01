"""Dashboard page served by Flask at `/`.

Deliberately a single dependency-free page for v0.2: it ships and demos well
today, and the Next.js rebuild stays on the roadmap (issue #3) for when
there is more UI to justify it. Live and sample data are labeled separately
and never mixed.
"""

DASHBOARD_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>NYC Transit Pulse</title>
<style>
  body { font-family: system-ui, sans-serif; margin: 2rem auto; max-width: 960px; padding: 0 1rem; }
  h1 { margin-bottom: 0.2rem; }
  .sub { color: #555; margin-top: 0; }
  table { border-collapse: collapse; width: 100%; margin: 1rem 0 2rem; }
  th, td { border-bottom: 1px solid #ddd; padding: 0.45rem 0.6rem; text-align: right; }
  th:first-child, td:first-child { text-align: left; }
  .badge { display: inline-block; padding: 0.1rem 0.5rem; border-radius: 999px; font-size: 0.8rem; }
  .live { background: #e6f4ea; color: #137333; }
  .sample { background: #fef7e0; color: #b06000; }
  .note { color: #555; font-size: 0.9rem; }
</style>
</head>
<body>
<h1>NYC Transit Pulse</h1>
<p class="sub">Transit reliability analytics &middot; <a href="https://github.com/exaulte/nyc-transit-pulse">github.com/exaulte/nyc-transit-pulse</a></p>

<h2>Live service <span class="badge live">LIVE &middot; MTA GTFS-realtime</span></h2>
<p class="note" id="live-meta">Loading live snapshot&hellip;</p>
<table>
  <thead><tr>
    <th>Route</th><th>Active trips</th><th>Predicted arrivals</th>
    <th>Mean headway</th><th>Headway CV (lower = more regular)</th>
  </tr></thead>
  <tbody id="live-body"><tr><td colspan="5">Loading&hellip;</td></tr></tbody>
</table>
<p class="note" id="drift"></p>
<p class="note">The MTA feed publishes predicted arrival times, not delays, so live
on-time % needs a join against the static schedule (roadmap). Headway CV here is
computed from predicted arrivals in the latest snapshot.</p>

<h2>Reliability metrics <span class="badge sample">SAMPLE DATA</span></h2>
<p class="note">From the bundled synthetic sample CSV, demonstrating the metric
pipeline (on-time %, median/p95 delay, incident rate). Not real MTA performance.</p>
<table>
  <thead><tr>
    <th>Route</th><th>Observations</th><th>On-time %</th>
    <th>Median delay</th><th>p95 delay</th><th>Incidents / 100</th>
  </tr></thead>
  <tbody id="sample-body"><tr><td colspan="6">Loading&hellip;</td></tr></tbody>
</table>

<script>
const fmtMin = s => s == null ? "—" : (s / 60).toFixed(1) + " min";
fetch("/api/live").then(r => r.json()).then(data => {
  const meta = document.getElementById("live-meta");
  const body = document.getElementById("live-body");
  if (!data.routes.length) {
    meta.textContent = "No live snapshot stored yet — run: python -m transit_pulse ingest-live";
    body.innerHTML = '<tr><td colspan="5">No live data</td></tr>';
    return;
  }
  const ageMin = Math.max(0, Math.round((Date.now() / 1000 - data.latest_feed_timestamp) / 60));
  meta.textContent = "Latest feed snapshot: " + new Date(data.latest_feed_timestamp * 1000).toLocaleString()
    + ` (${ageMin} min ago${data.stale_snapshot ? " · scheduled ingestion delayed, showing on-demand fetch" : ""})`
    + (data.bus_feed === "not configured"
        ? " · Bus routes (M86+, Bx12, Bx12+, Bx9, Bx22, Bx36) awaiting an MTA Bus Time API key."
        : data.bus_feed && data.bus_feed !== "live" ? ` · Bus feed: ${data.bus_feed}.` : "");
  body.innerHTML = data.routes.map(r => `<tr>
    <td><strong>${r.route}</strong>${r.mode === "bus" ? ' <span class="note">bus</span>' : ""}</td><td>${r.active_trips}</td>
    <td>${r.predicted_arrivals}</td><td>${fmtMin(r.mean_headway_seconds)}</td>
    <td>${r.headway_cv ?? "—"}</td></tr>`).join("");
  const d = data.prediction_drift;
  document.getElementById("drift").textContent = d.comparisons
    ? `Prediction drift across snapshots: mean |change| ${d.mean_abs_drift_seconds}s, p95 ${d.p95_abs_drift_seconds}s (${d.comparisons} comparisons).`
    : "Prediction drift: ingest another snapshot in a few minutes to measure how much predictions move.";
});
fetch("/api/routes").then(r => r.json()).then(rows => {
  document.getElementById("sample-body").innerHTML = rows.length ? rows.map(r => `<tr>
    <td><strong>${r.route}</strong></td><td>${r.observations}</td>
    <td>${r.on_time_pct}%</td><td>${fmtMin(r.median_delay_seconds)}</td>
    <td>${fmtMin(r.p95_delay_seconds)}</td><td>${r.incident_rate_per_100}</td></tr>`).join("")
    : '<tr><td colspan="6">No sample data ingested</td></tr>';
});
</script>
</body>
</html>
"""
