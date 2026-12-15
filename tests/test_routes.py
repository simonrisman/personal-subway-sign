import logging
from datetime import datetime, timezone

import requests

from wallsign import routes_api
from wallsign.config import Destination, load_config
from wallsign.routes_api import (
    DRIVE_FIELD_MASK,
    ERROR_BODY_LIMIT,
    TRANSIT_FIELD_MASK,
    build_body,
    lookup,
    parse_compute_routes,
    summarize_steps,
)

WHEN = datetime(2026, 12, 6, 13, 0, tzinfo=timezone.utc)  # 8:00 AM Eastern


def test_allen_fixture_matches_the_sign_summary():
    payload = routes_api.load_fixture("downtown")
    parsed = parse_compute_routes(payload, "TRANSIT", WHEN)
    assert parsed["ok"] is True
    assert parsed["minutes"] == 36
    assert parsed["summary"] == "Walk 3 · N → Canal St · Walk 5"
    assert parsed["depart"] == "8:00 AM"
    assert parsed["arrive"] == "8:36 AM"


def test_lexington_fixture():
    parsed = parse_compute_routes(routes_api.load_fixture("office"), "TRANSIT", WHEN)
    assert parsed["minutes"] == 28
    assert parsed["summary"] == "Walk 6 · N → Lexington Av/59 St · Walk 3"
    assert parsed["arrive"] == "8:28 AM"


def test_airport_fixture_is_traffic_aware_drive():
    parsed = parse_compute_routes(routes_api.load_fixture("airport"), "DRIVE", WHEN)
    assert parsed["ok"] is True
    assert parsed["minutes"] == 18
    assert parsed["summary"] == "6.1 mi · with traffic · usually 14 min"
    assert parsed["arrive"] == "8:18 AM"


def test_drive_without_usual_time_still_says_with_traffic():
    parsed = parse_compute_routes(
        {"routes": [{"duration": "600s", "distanceMeters": 1609}]},
        "DRIVE",
        WHEN,
    )
    assert parsed["minutes"] == 10
    assert parsed["summary"] == "1.0 mi · with traffic"


def test_consecutive_walks_collapse_and_tiny_walks_drop():
    summary = summarize_steps(
        [
            {
                "steps": [
                    {"travelMode": "WALK", "staticDuration": "40s"},
                    {"travelMode": "WALK", "staticDuration": "50s"},
                    {
                        "travelMode": "TRANSIT",
                        "transitDetails": {
                            "transitLine": {"nameShort": "W"},
                            "stopDetails": {"arrivalStop": {"name": "Times Sq-42 St Station"}},
                        },
                    },
                    {"travelMode": "WALK", "staticDuration": "20s"},
                    {"travelMode": "WALK", "staticDuration": "280s"},
                ]
            }
        ]
    )
    assert summary == "Walk 2 · W → Times Sq-42 St · Walk 5"


def test_empty_routes():
    parsed = parse_compute_routes({"routes": []}, "TRANSIT", WHEN)
    assert parsed["ok"] is False
    assert parsed["error"] == "No route found."


def test_missing_key_does_not_call_google(monkeypatch):
    def boom(*_args, **_kwargs):
        raise AssertionError("Google should not be called")

    monkeypatch.setattr(routes_api.requests, "post", boom)
    destination = load_config().destinations[0]
    result = lookup(destination, "home", "  ", WHEN, mock=False)
    assert result["ok"] is False
    assert "GOOGLE_MAPS_API_KEY" in result["error"]


def test_forbidden_key_is_a_friendly_message():
    captured = {}

    class Response:
        status_code = 403
        text = "denied"

        def json(self):
            return {"error": {"message": "permission denied"}}

    class Session:
        def post(self, url, json=None, headers=None, timeout=None):
            captured["url"] = url
            captured["headers"] = headers
            captured["body"] = json
            return Response()

    destination = load_config().destinations[0]
    result = lookup(destination, "1 Example Avenue, Queens, NY 11101", "test-key", WHEN, session=Session())
    assert result["ok"] is False
    assert "Routes API" in result["error"]
    assert captured["headers"]["X-Goog-Api-Key"] == "test-key"
    assert captured["headers"]["X-Goog-FieldMask"] == TRANSIT_FIELD_MASK
    assert "routingPreference" not in captured["body"]
    assert captured["body"]["travelMode"] == "TRANSIT"
    assert captured["body"]["departureTime"] == "2026-12-06T13:00:00Z"


def test_drive_request_omits_departure_time():
    """A past departureTime on DRIVE + TRAFFIC_AWARE is HTTP 400.

    Transit may send one. Driving must not: Google treats an omitted
    departureTime as the moment the request arrives, which is live traffic.
    The LaGuardia address stays the short name.
    """
    origin = "1 Example Avenue, Queens, NY 11101"
    transit = build_body(origin, "Times Square, New York, NY", "TRANSIT", WHEN)
    drive = build_body(origin, "LaGuardia Airport", "DRIVE", WHEN)
    assert "routingPreference" not in transit
    assert transit["departureTime"] == "2026-12-06T13:00:00Z"
    assert "departureTime" not in drive
    assert drive["routingPreference"] == "TRAFFIC_AWARE"
    assert drive["travelMode"] == "DRIVE"
    assert drive["destination"]["address"] == "LaGuardia Airport"
    assert transit["computeAlternativeRoutes"] is False
    assert drive["computeAlternativeRoutes"] is False


def test_airport_drive_post_omits_departure_time():
    captured = {}

    class Response:
        status_code = 200
        text = ""

        def json(self):
            return routes_api.load_fixture("airport")

    class Session:
        def post(self, url, json=None, headers=None, timeout=None):
            captured["body"] = json
            captured["headers"] = headers
            return Response()

    destination = load_config().destinations[2]
    assert destination.id == "airport"
    assert destination.mode == "DRIVE"
    result = lookup(
        destination,
        "1 Example Avenue, Queens, NY 11101",
        "test-key",
        WHEN,
        session=Session(),
    )
    assert result["ok"] is True
    assert "departureTime" not in captured["body"]
    assert captured["body"]["routingPreference"] == "TRAFFIC_AWARE"
    assert captured["body"]["travelMode"] == "DRIVE"
    assert captured["body"]["destination"]["address"] == "LaGuardia Airport"
    assert captured["headers"]["X-Goog-FieldMask"] == DRIVE_FIELD_MASK
    assert "X-Goog-Api-Key" not in str(captured["body"])


def test_http_error_logs_google_body_without_the_api_key(caplog):
    secret = "AIzaSyWALLSIGNTESTKEY"
    tail = "ENDMARKER"
    body = secret + ("A" * (ERROR_BODY_LIMIT + 50)) + tail

    class Response:
        status_code = 400
        text = body

        def json(self):
            return {"error": {"message": "Timestamp must be set to a future time."}}

    class Session:
        def post(self, url, json=None, headers=None, timeout=None):
            return Response()

    destination = load_config().destinations[2]
    with caplog.at_level(logging.WARNING, logger="wallsign.routes_api"):
        result = lookup(
            destination,
            "1 Example Avenue, Queens, NY 11101",
            secret,
            WHEN,
            session=Session(),
        )
    assert result["ok"] is False
    assert result["error"] == "Google could not route this trip."
    assert secret not in caplog.text
    assert "X-Goog-Api-Key" not in caplog.text
    assert "[redacted]" in caplog.text
    assert "airport" in caplog.text
    assert tail not in caplog.text
    assert "…" in caplog.text


def test_field_masks_stay_small():
    for mask in (TRANSIT_FIELD_MASK, DRIVE_FIELD_MASK):
        assert "*" not in mask
        assert "polyline" not in mask
        assert "navigationInstruction" not in mask
    assert "routes.duration" in TRANSIT_FIELD_MASK
    assert "transitDetails" in TRANSIT_FIELD_MASK
    assert "routes.duration" in DRIVE_FIELD_MASK
    assert "distanceMeters" in DRIVE_FIELD_MASK


def test_timeout_does_not_raise():
    class Session:
        def post(self, *_args, **_kwargs):
            raise requests.Timeout("slow")

    destination = Destination("downtown", "Downtown", "Times Square", "Times Square, New York, NY", "TRANSIT")
    result = lookup(destination, "home", "key", WHEN, session=Session())
    assert result["ok"] is False
    assert "timed out" in result["error"]
