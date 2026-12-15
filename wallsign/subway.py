"""N/W arrivals at 30 Av from the MTA GTFS-realtime feed.

Stop IDs are not hardcoded here. config.yaml lists them after a lookup in the
MTA static stops.txt. The realtime feed uses the platform id (R04S),
not the parent station id (R04).
"""

from __future__ import annotations

from datetime import datetime

import requests
from google.transit import gtfs_realtime_pb2

from wallsign.clock import NY, format_clock
from wallsign.config import Config

USER_AGENT = "astoria-wall-sign/1.0 (personal kiosk)"

# Official subway bullet colors. Yellow and light gray use dark text.
_LINE_COLORS = {
    "1": ("#EE352E", "#FFFFFF"),
    "2": ("#EE352E", "#FFFFFF"),
    "3": ("#EE352E", "#FFFFFF"),
    "4": ("#00933C", "#FFFFFF"),
    "5": ("#00933C", "#FFFFFF"),
    "6": ("#00933C", "#FFFFFF"),
    "7": ("#B933AD", "#FFFFFF"),
    "A": ("#2850AD", "#FFFFFF"),
    "C": ("#2850AD", "#FFFFFF"),
    "E": ("#2850AD", "#FFFFFF"),
    "B": ("#FF6319", "#FFFFFF"),
    "D": ("#FF6319", "#FFFFFF"),
    "F": ("#FF6319", "#FFFFFF"),
    "M": ("#FF6319", "#FFFFFF"),
    "G": ("#6CBE45", "#FFFFFF"),
    "J": ("#996633", "#FFFFFF"),
    "Z": ("#996633", "#FFFFFF"),
    "L": ("#A7A9AC", "#111111"),
    "N": ("#FCCC0A", "#111111"),
    "Q": ("#FCCC0A", "#111111"),
    "R": ("#FCCC0A", "#111111"),
    "W": ("#FCCC0A", "#111111"),
    "S": ("#808183", "#FFFFFF"),
    "SI": ("#0039A6", "#FFFFFF"),
}
_DEFAULT_COLOR = ("#4C545C", "#FFFFFF")

# Stable GTFS-realtime enum values, so a protobuf binding quirk cannot change them.
_TRIP_CANCELED = 3
_STOP_SKIPPED = 1


def bullet(route: str) -> dict:
    color, text_color = _LINE_COLORS.get(route, _DEFAULT_COLOR)
    return {"route": route, "color": color, "text_color": text_color}


def fetch_feed(url: str, timeout: float = 12, session=None) -> bytes:
    client = session or requests
    response = client.get(
        url,
        timeout=timeout,
        headers={"User-Agent": USER_AGENT},
    )
    response.raise_for_status()
    if not response.content:
        raise ValueError("MTA feed was empty")
    return response.content


def parse_feed(payload: bytes):
    feed = gtfs_realtime_pb2.FeedMessage()
    feed.ParseFromString(payload)
    return feed


def _canceled(trip) -> bool:
    return int(trip.schedule_relationship) == _TRIP_CANCELED


def _skipped(update) -> bool:
    return int(update.schedule_relationship) == _STOP_SKIPPED


def _positive_time(update, field: str) -> int | None:
    if not update.HasField(field):
        return None
    value = int(getattr(update, field).time)
    if value <= 0:
        return None
    return value


def _choose_event(update, now: float) -> int | None:
    arrival = _positive_time(update, "arrival")
    departure = _positive_time(update, "departure")
    for candidate in (arrival, departure):
        if candidate is not None and candidate >= now - 30:
            return candidate
    return None


def _train(route: str, delta: float) -> dict:
    paint = bullet(route)
    if delta < 45:
        text, unit, minutes = "Now", "", 0
    else:
        minutes = int(delta / 60.0 + 0.5)
        minutes = max(1, minutes)
        text, unit = str(minutes), "min"
    return {
        "route": route,
        "minutes": minutes,
        "text": text,
        "unit": unit,
        "color": paint["color"],
        "text_color": paint["text_color"],
        "_seconds": delta,
    }


def empty_directions(config: Config) -> list[dict]:
    return [
        {
            "id": direction.id,
            "label": direction.label,
            "stop_ids": list(direction.stop_ids),
            "trains": [],
        }
        for direction in config.directions
    ]


def error_snapshot(config: Config, message: str, pending: bool = False) -> dict:
    return {
        "ok": False,
        "pending": pending,
        "stale": False,
        "error": None if pending else message,
        "updated_at": None,
        "directions": empty_directions(config),
    }


def build_snapshot(config: Config, payload: bytes, now: float) -> dict:
    feed = parse_feed(payload)
    return collect_arrivals(config, feed, now)


def collect_arrivals(config: Config, feed, now: float) -> dict:
    stop_to_direction = {}
    for direction in config.directions:
        for stop_id in direction.stop_ids:
            stop_to_direction[stop_id] = direction.id

    best: dict[tuple[str, str], dict] = {}
    horizon = config.horizon_minutes * 60

    for entity in feed.entity:
        if not entity.HasField("trip_update"):
            continue
        trip_update = entity.trip_update
        trip = trip_update.trip
        if _canceled(trip):
            continue
        route = (trip.route_id or "").strip() or "?"
        trip_id = (trip.trip_id or entity.id or "").strip() or route
        for update in trip_update.stop_time_update:
            if _skipped(update):
                continue
            direction_id = stop_to_direction.get(update.stop_id)
            if direction_id is None:
                continue
            event = _choose_event(update, now)
            if event is None:
                continue
            delta = event - now
            if delta > horizon:
                continue
            train = _train(route, delta)
            key = (direction_id, trip_id)
            previous = best.get(key)
            if previous is None or train["_seconds"] < previous["_seconds"]:
                best[key] = train

    grouped = {direction.id: [] for direction in config.directions}
    for (direction_id, _trip_id), train in best.items():
        grouped[direction_id].append(train)

    directions = []
    for direction in config.directions:
        trains = sorted(grouped[direction.id], key=lambda item: (item["_seconds"], item["route"]))
        public = []
        for train in trains[: config.max_trains]:
            public.append({key: value for key, value in train.items() if key != "_seconds"})
        directions.append(
            {
                "id": direction.id,
                "label": direction.label,
                "stop_ids": list(direction.stop_ids),
                "trains": public,
            }
        )

    return {
        "ok": True,
        "pending": False,
        "stale": False,
        "error": None,
        "updated_at": format_clock(datetime.fromtimestamp(now, NY)),
        "directions": directions,
    }


def sample_stop_chains(feed, stop_ids: list[str], limit: int = 4) -> dict:
    """One live trip per stop, from that stop forward. Used to check direction."""
    chains = {stop_id: None for stop_id in stop_ids}
    for entity in feed.entity:
        if not entity.HasField("trip_update"):
            continue
        trip_update = entity.trip_update
        if _canceled(trip_update.trip):
            continue
        ids = [update.stop_id for update in trip_update.stop_time_update if update.stop_id]
        for stop_id in stop_ids:
            if chains[stop_id] is not None or stop_id not in ids:
                continue
            index = ids.index(stop_id)
            chains[stop_id] = {
                "route": (trip_update.trip.route_id or "").strip(),
                "trip_id": trip_update.trip.trip_id,
                "stops": ids[index : index + limit],
            }
        if all(chains[stop_id] is not None for stop_id in stop_ids):
            break
    return chains


def format_report(config: Config, snapshot: dict, chains: dict) -> str:
    lines = [f"{config.station_name}"]
    if not snapshot.get("ok"):
        lines.append(snapshot.get("error") or "Subway unavailable")
    for direction in snapshot.get("directions") or []:
        stops = ", ".join(direction.get("stop_ids") or [])
        lines.append("")
        lines.append(f"{direction['label']}-bound  stops {stops}")
        trains = direction.get("trains") or []
        if not trains:
            lines.append("  (none)")
            continue
        for train in trains:
            unit = f" {train['unit']}" if train.get("unit") else ""
            lines.append(f"  {train['route']:>2}  {train['text']}{unit}")
    lines.append("")
    lines.append("Direction check (one live trip, this stop and the stops after it):")
    for stop_id, chain in chains.items():
        if not chain:
            lines.append(f"  {stop_id}: no trip in this feed includes it")
            continue
        lines.append(
            f"  {chain['route'] or '?'} {chain['trip_id']}: " + " -> ".join(chain["stops"])
        )
    return "\n".join(lines)
