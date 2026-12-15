"""Load config.yaml. Destinations and stop IDs live there, not in code."""

from dataclasses import dataclass
from datetime import time
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_PATH = ROOT / "config.yaml"


class ConfigError(Exception):
    """The config file is missing something the sign needs."""


def _as_str(value, label: str) -> str:
    # YAML 1.1 reads bare N, Y, yes, no, on, and off as booleans.
    if isinstance(value, bool) or value is None:
        raise ConfigError(
            f"{label} must be a quoted string. "
            "In YAML, N, Y, yes, no, on, and off are booleans unless quoted."
        )
    text = str(value).strip()
    if not text:
        raise ConfigError(f"{label} is empty.")
    return text


@dataclass(frozen=True)
class Direction:
    id: str
    label: str
    stop_ids: tuple[str, ...]


@dataclass(frozen=True)
class Destination:
    id: str
    label: str
    detail: str
    address: str
    mode: str  # TRANSIT or DRIVE
    refresh_seconds: int = 300


@dataclass(frozen=True)
class Config:
    place_title: str
    place_subtitle: str
    home_address: str
    station_name: str
    feed_url: str
    service_lines: tuple[str, ...]
    directions: tuple[Direction, ...]
    max_trains: int
    horizon_minutes: int
    destinations: tuple[Destination, ...]
    page_seconds: int
    subway_seconds: int
    routes_seconds: int
    quiet_start: time
    quiet_end: time
    host: str
    port: int

    def direction_ids(self) -> dict[str, Direction]:
        return {direction.id: direction for direction in self.directions}


def _parse_clock_time(value, label: str) -> time:
    """Accept 9, \"09:00\", or the minute-count PyYAML makes from an unquoted 9:00."""
    if isinstance(value, bool) or value is None:
        raise ConfigError(f"{label} must be an hour from 0 to 23 or a time like \"09:00\".")
    if isinstance(value, int):
        if 0 <= value <= 23:
            return time(value, 0)
        # PyYAML reads an unquoted 9:00 as 540 (9 * 60 + 0).
        if 60 <= value < 24 * 60:
            hour, minute = divmod(value, 60)
            return time(hour, minute)
        raise ConfigError(
            f"{label} must be an hour from 0 to 23 or a time like \"09:00\". Got {value}."
        )
    if isinstance(value, str):
        text = value.strip()
        parts = text.split(":")
        if len(parts) == 2 and all(part.isdigit() for part in parts):
            hour, minute = int(parts[0]), int(parts[1])
            if 0 <= hour <= 23 and 0 <= minute <= 59:
                return time(hour, minute)
        raise ConfigError(
            f"{label} must be an hour from 0 to 23 or a time like \"09:00\". Got {value!r}."
        )
    raise ConfigError(f"{label} must be an hour from 0 to 23 or a time like \"09:00\".")


def _quiet_time(refresh: dict, key: str, default: time) -> time:
    if key not in refresh or refresh.get(key) is None:
        return default
    return _parse_clock_time(refresh.get(key), key.replace("_", " "))


def _destination_refresh(item: dict, default: int, dest_id: str) -> int:
    if "refresh_seconds" not in item or item.get("refresh_seconds") is None:
        return default
    value = item.get("refresh_seconds")
    if isinstance(value, bool):
        raise ConfigError(f"{dest_id} refresh_seconds must be a number of seconds.")
    try:
        seconds = int(value)
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"{dest_id} refresh_seconds must be a number of seconds.") from exc
    return max(60, seconds)


def load_config(path: Path | None = None) -> Config:
    path = Path(path) if path else DEFAULT_PATH
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ConfigError(f"Config file not found: {path}") from exc
    except yaml.YAMLError as exc:
        raise ConfigError(f"Could not read {path}: {exc}") from exc
    if not isinstance(raw, dict):
        raise ConfigError(f"{path} should be a YAML mapping.")

    place = raw.get("place") or {}
    home = raw.get("home") or {}
    subway = raw.get("subway") or {}
    refresh = raw.get("refresh") or {}
    server = raw.get("server") or {}

    directions = []
    for item in subway.get("directions") or []:
        if not isinstance(item, dict):
            raise ConfigError("Each subway direction must be a mapping.")
        stop_ids = tuple(
            _as_str(stop_id, "stop id") for stop_id in (item.get("stop_ids") or [])
        )
        if not stop_ids:
            raise ConfigError(f"Direction {item.get('id')!r} needs at least one stop id.")
        directions.append(
            Direction(
                id=_as_str(item.get("id"), "direction id"),
                label=_as_str(item.get("label"), "direction label"),
                stop_ids=stop_ids,
            )
        )
    if not directions:
        raise ConfigError("Configure at least one subway direction in config.yaml.")

    routes_seconds = max(60, int(refresh.get("routes_seconds") or 300))
    destinations = []
    seen = set()
    for item in raw.get("destinations") or []:
        if not isinstance(item, dict):
            raise ConfigError("Each destination must be a mapping.")
        mode = _as_str(item.get("mode"), "destination mode").upper()
        if mode not in {"TRANSIT", "DRIVE"}:
            raise ConfigError(
                f"Destination {item.get('id')!r} mode must be transit or drive."
            )
        dest_id = _as_str(item.get("id"), "destination id")
        if dest_id in seen:
            raise ConfigError(f"Duplicate destination id {dest_id!r}.")
        seen.add(dest_id)
        destinations.append(
            Destination(
                id=dest_id,
                label=_as_str(item.get("label"), f"{dest_id} label"),
                detail=_as_str(item.get("detail"), f"{dest_id} detail"),
                address=_as_str(item.get("address"), f"{dest_id} address"),
                mode=mode,
                refresh_seconds=_destination_refresh(item, routes_seconds, dest_id),
            )
        )
    if not destinations:
        raise ConfigError("Add at least one destination in config.yaml.")

    lines = tuple(
        _as_str(line, "service line") for line in (subway.get("service_lines") or [])
    )
    return Config(
        place_title=_as_str(place.get("title"), "place title"),
        place_subtitle=_as_str(place.get("subtitle"), "place subtitle"),
        home_address=_as_str(home.get("address"), "home address"),
        station_name=_as_str(subway.get("station_name"), "station name"),
        feed_url=_as_str(subway.get("feed_url"), "feed url"),
        service_lines=lines or ("N", "W"),
        directions=tuple(directions),
        max_trains=max(1, int(subway.get("max_trains") or 4)),
        horizon_minutes=max(15, int(subway.get("horizon_minutes") or 180)),
        destinations=tuple(destinations),
        page_seconds=max(15, int(refresh.get("page_seconds") or 30)),
        subway_seconds=max(10, int(refresh.get("subway_seconds") or 20)),
        routes_seconds=routes_seconds,
        quiet_start=_quiet_time(refresh, "quiet_start", time(0, 0)),
        quiet_end=_quiet_time(refresh, "quiet_end", time(9, 0)),
        host=_as_str(server.get("host") or "0.0.0.0", "server host"),
        port=int(server.get("port") or 8080),
    )
