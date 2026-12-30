"""Live MTA GTFS-realtime ingestion.

The MTA subway GTFS-realtime feeds are public protobuf feeds grouped by line
division and (as of 2026) require no API key:
https://api-endpoint.mta.info/Dataservice/mtagtfsfeeds/nyct%2Fgtfs-ace etc.

Important honesty note: NYCT trip updates provide *predicted* arrival times
but do not populate the GTFS-RT `delay` field, and they do not carry the
scheduled time. So live data alone cannot produce on-time % — that needs a
join against the static GTFS schedule (tracked as a roadmap issue). What the
live feed does support directly: active trips per route, predicted-arrival
headway regularity, and prediction drift across successive snapshots.

Bus realtime is a separate MTA system (Bus Time): GTFS-RT trip updates at
gtfsrt.prod.obanyc.com, gated on a free developer API key
(``MTA_BUS_API_KEY``, register at register.developer.obanyc.com). Without a
key the bus routes simply don't appear; nothing else changes. The key is
only ever read from the environment and is never logged or returned.
"""

from __future__ import annotations

import os
import re
import urllib.parse
import urllib.request
from dataclasses import dataclass, replace

from google.transit import gtfs_realtime_pb2

BASE_URL = "https://api-endpoint.mta.info/Dataservice/mtagtfsfeeds"

# Feed name -> (url suffix, routes served)
FEEDS: dict[str, tuple[str, str]] = {
    "numbered": ("nyct%2Fgtfs", "1 2 3 4 5 6 7 GS"),
    "ace": ("nyct%2Fgtfs-ace", "A C E H FS"),
    "bdfm": ("nyct%2Fgtfs-bdfm", "B D F M"),
    "g": ("nyct%2Fgtfs-g", "G"),
    "jz": ("nyct%2Fgtfs-jz", "J Z"),
    "l": ("nyct%2Fgtfs-l", "L"),
    "nqrw": ("nyct%2Fgtfs-nqrw", "N Q R W"),
    "si": ("nyct%2Fgtfs-si", "SIR"),
}


@dataclass(frozen=True)
class LivePrediction:
    feed: str
    route: str
    trip_id: str
    stop_id: str
    predicted_at: int  # epoch seconds
    feed_timestamp: int  # epoch seconds, from the feed header


def fetch_feed(feed_name: str, timeout: int = 30) -> bytes:
    suffix, _routes = FEEDS[feed_name]
    request = urllib.request.Request(
        f"{BASE_URL}/{suffix}",
        headers={"User-Agent": "nyc-transit-pulse/0.2 (+https://github.com/exaulte/nyc-transit-pulse)"},
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read()


def parse_feed(data: bytes, feed_name: str) -> list[LivePrediction]:
    """Parse one GTFS-RT protobuf payload into validated predictions."""
    feed = gtfs_realtime_pb2.FeedMessage()
    feed.ParseFromString(data)
    feed_timestamp = int(feed.header.timestamp)
    predictions: list[LivePrediction] = []
    for entity in feed.entity:
        if not entity.HasField("trip_update"):
            continue
        trip = entity.trip_update.trip
        if not trip.trip_id or not trip.route_id:
            continue
        for stop_time in entity.trip_update.stop_time_update:
            if not stop_time.stop_id or not stop_time.HasField("arrival"):
                continue
            if not stop_time.arrival.HasField("time"):
                continue
            predictions.append(
                LivePrediction(
                    feed=feed_name,
                    route=trip.route_id,
                    trip_id=trip.trip_id,
                    stop_id=stop_time.stop_id,
                    predicted_at=int(stop_time.arrival.time),
                    feed_timestamp=feed_timestamp,
                )
            )
    return predictions


def ingest_live(feed_names: list[str] | None = None) -> dict[str, list[LivePrediction]]:
    """Fetch and parse the named feeds (default: all subway feeds)."""
    names = feed_names or list(FEEDS)
    return {name: parse_feed(fetch_feed(name), name) for name in names}


# --- Bus (MTA Bus Time) -------------------------------------------------------
# Only Daniel's six bus routes are kept: the full citywide bus feed would
# dwarf the subway snapshot and blow the free-tier storage budget, and the
# dashboard only displays these routes anyway.

BUS_FEED_NAME = "bus"
BUS_TRIP_UPDATES_URL = "https://gtfsrt.prod.obanyc.com/tripUpdates"
BUS_ROUTES = ("M86+", "Bx12", "Bx12+", "Bx9", "Bx22", "Bx36")


def bus_api_key_from_env() -> str | None:
    key = os.environ.get("MTA_BUS_API_KEY", "").strip()
    return key or None


def normalize_bus_route(route_id: str) -> str | None:
    """Map a bus GTFS-RT route_id to its display name, or None if not ours.

    Exact route_id spellings still need verifying against the real feed
    once a Bus Time key exists, so this is deliberately tolerant: agency
    prefixes (``MTA NYCT_BX12``), case, separators, and SBS spellings
    (``Bx12+``, ``BX12-SBS``, ``BX12_SBS``) all normalize. SBS variants map
    to the ``+`` display route; plain ``Bx12`` stays ``Bx12`` (they are
    distinct services). ``M86`` without a suffix maps to ``M86+`` because
    the M86 only runs as Select Bus Service.
    """
    if not route_id:
        return None
    core = route_id.strip().upper()
    # Agency-prefixed ids look like "MTA NYCT_BX12-SBS": keep the segment
    # after the last underscore when it looks like a route.
    if "_" in core:
        tail = core.rsplit("_", 1)[-1]
        if re.match(r"^(M86|BX\d+)", tail):
            core = tail
    core = re.sub(r"[\s_-]+", "", core)  # BX12-SBS / BX12 SBS -> BX12SBS
    match = re.fullmatch(r"(M86|BX12|BX9|BX22|BX36)(\+|SBS)?", core)
    if not match:
        return None
    base, sbs = match.groups()
    if base == "M86":
        return "M86+"
    if base == "BX12":
        return "Bx12+" if sbs else "Bx12"
    if sbs:
        return None  # no SBS variant of Bx9/Bx22/Bx36; don't guess
    return "Bx" + base[2:]


def fetch_bus_feed(api_key: str | None = None, timeout: int = 30) -> bytes:
    """Fetch the bus trip-updates protobuf. The key never appears in errors."""
    key = api_key or bus_api_key_from_env()
    if not key:
        raise ValueError("MTA_BUS_API_KEY is not set")
    url = f"{BUS_TRIP_UPDATES_URL}?{urllib.parse.urlencode({'key': key})}"
    request = urllib.request.Request(
        url,
        headers={"User-Agent": "nyc-transit-pulse/0.2 (+https://github.com/exaulte/nyc-transit-pulse)"},
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.read()
    except Exception:
        pass
    # Raised outside the except block so no exception context survives:
    # urllib errors carry the request URL, which contains the API key.
    raise RuntimeError("MTA bus feed request failed")


def parse_bus_feed(data: bytes) -> list[LivePrediction]:
    """Parse bus trip updates, keeping only the six dashboard bus routes."""
    predictions = []
    for pred in parse_feed(data, BUS_FEED_NAME):
        route = normalize_bus_route(pred.route)
        if route is not None:
            predictions.append(replace(pred, route=route))
    return predictions


def ingest_bus(api_key: str | None = None, timeout: int = 30) -> list[LivePrediction]:
    """Fetch + parse the bus snapshot. Returns [] when no key is configured."""
    if not (api_key or bus_api_key_from_env()):
        return []
    return parse_bus_feed(fetch_bus_feed(api_key, timeout=timeout))


def bus_feed_status(
    *, has_bus_rows: bool, key_configured: bool, fetch_failed: bool = False
) -> str:
    """Honest bus-feed state for API/CLI reporting."""
    if has_bus_rows:
        return "live"
    if fetch_failed:
        return "unavailable"
    if key_configured:
        return "configured, awaiting first bus snapshot"
    return "not configured"
