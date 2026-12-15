"""Google Maps Routes API (computeRoutes) client.

Transit calls omit routingPreference so they stay on Compute Routes Essentials.
The drive call sets TRAFFIC_AWARE, which is Compute Routes Pro.

The field masks ask only for the fields the sign displays. They do not ask for
polylines or turn-by-turn instructions. Response fields do not pick the SKU;
request features do. The masks still keep the payload small.
"""

from __future__ import annotations

import json
import logging
from datetime import timedelta, timezone
from pathlib import Path

import requests

from wallsign.clock import format_clock_rounded, round_minutes
from wallsign.config import Destination

log = logging.getLogger(__name__)

ROUTES_URL = "https://routes.googleapis.com/directions/v2:computeRoutes"
FIXTURES = Path(__file__).resolve().parent / "fixtures"

TRANSIT_FIELD_MASK = ",".join(
    [
        "routes.duration",
        "routes.legs.steps.travelMode",
        "routes.legs.steps.staticDuration",
        "routes.legs.steps.transitDetails.stopDetails.arrivalStop.name",
        "routes.legs.steps.transitDetails.transitLine.nameShort",
        "routes.legs.steps.transitDetails.transitLine.name",
        "routes.legs.steps.transitDetails.headsign",
    ]
)
DRIVE_FIELD_MASK = "routes.duration,routes.staticDuration,routes.distanceMeters"

MISSING_KEY = "Add GOOGLE_MAPS_API_KEY to the .env file on this Pi."
# Google's error JSON is one line in the journal. Keep it short and never
# include the request header that carries the API key.
ERROR_BODY_LIMIT = 500


def field_mask_for(mode: str) -> str:
    return DRIVE_FIELD_MASK if mode == "DRIVE" else TRANSIT_FIELD_MASK


def build_body(origin: str, destination: str, mode: str, when) -> dict:
    """Build a computeRoutes body.

    Transit keeps departureTime. Google allows a transit time in the past.

    DRIVE with TRAFFIC_AWARE does not. A timestamp taken before the other
    lookups, or even one taken just before this call, is already in the past
    when Google receives it, and that is an HTTP 400. Omitting departureTime
    makes the drive use the request time, which is live traffic. The short
    "LaGuardia Airport" address is not what produced that 400.
    """
    body = {
        "origin": {"address": origin},
        "destination": {"address": destination},
        "travelMode": mode,
        "languageCode": "en-US",
        "units": "IMPERIAL",
        "computeAlternativeRoutes": False,
    }
    if mode == "DRIVE":
        body["routingPreference"] = "TRAFFIC_AWARE"
    else:
        body["departureTime"] = when.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return body


def _error_snippet(response, api_key: str) -> str:
    try:
        text = response.text or ""
    except Exception:
        return ""
    text = " ".join(text.split())
    key = (api_key or "").strip()
    if key:
        text = text.replace(key, "[redacted]")
    if len(text) > ERROR_BODY_LIMIT:
        text = text[:ERROR_BODY_LIMIT] + "…"
    return text


def blank_card(destination: Destination, **overrides) -> dict:
    card = {
        "id": destination.id,
        "label": destination.label,
        "detail": destination.detail,
        "mode": destination.mode,
        "ok": False,
        "pending": False,
        "stale": False,
        "minutes": None,
        "summary": "",
        "depart": None,
        "arrive": None,
        "error": None,
        "note": None,
        "updated_at": None,
        "quiet": False,
    }
    card.update(overrides)
    return card


def _status_message(status: int) -> str:
    if status == 400:
        return "Google could not route this trip."
    if status == 403:
        return "Google rejected the API key. Enable the Routes API, and check the key restriction."
    if status == 429:
        return "Google Routes quota is used up for now."
    return "Route lookup failed."


def parse_duration_seconds(value) -> float:
    if not isinstance(value, str) or not value.endswith("s"):
        raise ValueError(f"unexpected duration {value!r}")
    return float(value[:-1])


def short_stop(name: str) -> str:
    text = (name or "").strip()
    for suffix in (" Subway Station", " Station"):
        if text.endswith(suffix):
            text = text[: -len(suffix)].strip()
    return text


def _step_seconds(step: dict) -> float:
    raw = step.get("staticDuration") or step.get("duration")
    if not raw:
        return 0
    try:
        return parse_duration_seconds(raw)
    except ValueError:
        return 0


def summarize_steps(legs: list) -> str:
    """'Walk 3 · N → Canal St · Walk 5'. Consecutive walks are added together."""
    parts: list[str] = []
    pending_walk = 0.0

    def flush_walk() -> None:
        nonlocal pending_walk
        minutes = round_minutes(pending_walk)
        pending_walk = 0
        if minutes >= 1:
            parts.append(f"Walk {minutes}")

    for leg in legs:
        for step in leg.get("steps") or []:
            mode = (step.get("travelMode") or "").upper()
            if mode == "WALK":
                pending_walk += _step_seconds(step)
                continue
            flush_walk()
            if mode == "TRANSIT":
                details = step.get("transitDetails") or {}
                line = details.get("transitLine") or {}
                name = (line.get("nameShort") or line.get("name") or "").strip()
                if not name:
                    name = (details.get("headsign") or "Transit").strip()
                stop = short_stop(
                    ((details.get("stopDetails") or {}).get("arrivalStop") or {}).get("name")
                    or ""
                )
                if not stop:
                    stop = short_stop(details.get("headsign") or "")
                parts.append(f"{name} → {stop}" if stop else name)
            elif mode:
                parts.append(mode.title())
    flush_walk()
    if len(parts) > 8:
        parts = parts[:7] + ["…"]
    return " · ".join(parts)


def drive_summary(route: dict, live_minutes: int) -> str:
    parts = []
    meters = route.get("distanceMeters")
    if isinstance(meters, (int, float)) and meters > 0:
        parts.append(f"{meters / 1609.344:.1f} mi")
    parts.append("with traffic")
    static_raw = route.get("staticDuration")
    if static_raw:
        try:
            usual = round_minutes(parse_duration_seconds(static_raw))
        except ValueError:
            usual = None
        if usual is not None and abs(usual - live_minutes) >= 2:
            parts.append(f"usually {usual} min")
    return " · ".join(parts)


def parse_compute_routes(payload: dict, mode: str, when) -> dict:
    routes = payload.get("routes") if isinstance(payload, dict) else None
    if not routes:
        return {"ok": False, "error": "No route found."}
    route = routes[0]
    try:
        seconds = parse_duration_seconds(route.get("duration"))
    except ValueError:
        return {"ok": False, "error": "Route lookup returned something unexpected."}
    minutes = round_minutes(seconds)
    if mode == "DRIVE":
        summary = drive_summary(route, minutes)
    else:
        summary = summarize_steps(route.get("legs") or [])
    return {
        "ok": True,
        "error": None,
        "minutes": minutes,
        "summary": summary,
        "depart": format_clock_rounded(when),
        "arrive": format_clock_rounded(when + timedelta(seconds=seconds)),
    }


def load_fixture(destination_id: str) -> dict | None:
    path = FIXTURES / f"{destination_id}.json"
    if not path.is_file():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def lookup(destination: Destination, home: str, api_key: str, when, session=None, mock: bool = False) -> dict:
    """Always returns a card dict. Never raises for a failed lookup."""
    if mock:
        payload = load_fixture(destination.id)
        if payload is None:
            return blank_card(
                destination,
                error="No sample route is saved for this destination.",
            )
        card = blank_card(destination)
        card.update(parse_compute_routes(payload, destination.mode, when))
        return card

    if not (api_key or "").strip():
        return blank_card(destination, error=MISSING_KEY)

    body = build_body(home, destination.address, destination.mode, when)
    mask = field_mask_for(destination.mode)
    client = session or requests
    try:
        response = client.post(
            ROUTES_URL,
            json=body,
            headers={
                "Content-Type": "application/json",
                "X-Goog-Api-Key": api_key.strip(),
                "X-Goog-FieldMask": mask,
            },
            timeout=20,
        )
    except requests.Timeout:
        return blank_card(destination, error="The route lookup timed out.")
    except requests.RequestException:
        log.warning("Routes request failed for %s", destination.id)
        return blank_card(destination, error="Could not reach Google Routes.")

    if response.status_code >= 400:
        log.warning(
            "Routes HTTP %s for %s: %s",
            response.status_code,
            destination.id,
            _error_snippet(response, api_key),
        )
        return blank_card(destination, error=_status_message(response.status_code))
    try:
        payload = response.json()
    except ValueError:
        return blank_card(destination, error="Route lookup returned something unexpected.")
    card = blank_card(destination)
    card.update(parse_compute_routes(payload, destination.mode, when))
    return card
