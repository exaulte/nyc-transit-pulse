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
"""

from __future__ import annotations

import urllib.request
from dataclasses import dataclass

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
