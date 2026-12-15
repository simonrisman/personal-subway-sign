from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest
from google.transit import gtfs_realtime_pb2

from app import create_app
from wallsign.board import Board
from wallsign.clock import in_quiet_hours
from wallsign.config import load_config
from wallsign.subway import build_snapshot

NY = ZoneInfo("America/New_York")
ACTIVE = datetime(2026, 12, 11, 15, 40, tzinfo=NY)  # 3:40 PM Eastern


def _feed_bytes():
    feed = gtfs_realtime_pb2.FeedMessage()
    feed.header.gtfs_realtime_version = "2.0"
    feed.header.timestamp = 1_700_000_000
    south = feed.entity.add()
    south.id = "1"
    south.trip_update.trip.trip_id = "n1"
    south.trip_update.trip.route_id = "N"
    update = south.trip_update.stop_time_update.add()
    update.stop_id = "R04S"
    update.arrival.time = 1_700_000_000 + 180
    west = feed.entity.add()
    west.id = "2"
    west.trip_update.trip.trip_id = "w1"
    west.trip_update.trip.route_id = "W"
    update = west.trip_update.stop_time_update.add()
    update.stop_id = "R04S"
    update.arrival.time = 1_700_000_000 + 420
    return feed.SerializeToString()


def test_missing_key_leaves_subway_up(monkeypatch):
    monkeypatch.delenv("GOOGLE_MAPS_API_KEY", raising=False)
    app = create_app(mock_routes=False)
    board = app.config["board"]
    # Fixed clock so the fixture arrivals stay in the future.
    board.subway = build_snapshot(load_config(), _feed_bytes(), 1_700_000_000)
    board.now = lambda: ACTIVE
    board.refresh_routes()

    body = app.test_client().get("/api/board").get_json()
    assert body["subway"]["ok"] is True
    routes = [train["route"] for direction in body["subway"]["directions"] for train in direction["trains"]]
    assert "N" in routes
    assert "W" in routes
    for card in body["commutes"]:
        assert card["ok"] is False
        assert "GOOGLE_MAPS_API_KEY" in card["error"]

    html = app.test_client().get("/").get_data(as_text=True)
    assert "GOOGLE_MAPS_API_KEY" in html
    assert "<script id=\"boot\"" in html


def test_mock_routes_parse_into_the_page(monkeypatch):
    monkeypatch.delenv("GOOGLE_MAPS_API_KEY", raising=False)
    app = create_app(mock_routes=True)
    board = app.config["board"]
    board.now = lambda: ACTIVE
    board.refresh_routes()
    body = app.test_client().get("/api/board").get_json()
    by_id = {card["id"]: card for card in body["commutes"]}
    assert by_id["downtown"]["summary"] == "Walk 3 · N → Canal St · Walk 5"
    assert by_id["downtown"]["ok"] is True
    assert by_id["office"]["minutes"] == 28
    assert by_id["airport"]["mode"] == "DRIVE"
    assert "with traffic" in by_id["airport"]["summary"]
    assert by_id["downtown"]["updated_at"] == "3:40 PM"
    assert by_id["airport"]["updated_at"] == "3:40 PM"
    html = app.test_client().get("/").get_data(as_text=True)
    assert '"updated_at": "3:40 PM"' in html
    assert "Walk 3 · N → Canal St · Walk 5" in html
    assert "with traffic" in html


def test_failed_refresh_keeps_the_last_good_route(monkeypatch):
    calls = {"n": 0}

    def fake_lookup(destination, *_args, **_kwargs):
        calls["n"] += 1
        base = {
            "id": destination.id,
            "label": destination.label,
            "detail": destination.detail,
            "mode": destination.mode,
            "pending": False,
            "stale": False,
            "note": None,
        }
        if calls["n"] <= 3:
            return {
                **base,
                "ok": True,
                "minutes": 12,
                "summary": "Walk 4",
                "depart": "8:00 AM",
                "arrive": "8:12 AM",
                "error": None,
            }
        return {
            **base,
            "ok": False,
            "minutes": None,
            "summary": "",
            "depart": None,
            "arrive": None,
            "error": "The route lookup timed out.",
        }

    monkeypatch.setattr("wallsign.board.routes_api.lookup", fake_lookup)
    board = Board(load_config(), mock_routes=False)
    board.now = lambda: ACTIVE
    board.refresh_routes()
    board.refresh_routes()
    card = board.payload()["commutes"][0]
    assert card["ok"] is True
    assert card["stale"] is True
    assert card["minutes"] == 12
    assert card["updated_at"] == "3:40 PM"
    assert "timed out" in card["note"]


def _ok(destination, minutes=12):
    return {
        "id": destination.id,
        "label": destination.label,
        "detail": destination.detail,
        "mode": destination.mode,
        "ok": True,
        "pending": False,
        "stale": False,
        "minutes": minutes,
        "summary": "Walk 4",
        "depart": "3:40 PM",
        "arrive": "3:52 PM",
        "error": None,
        "note": None,
    }


def _at(month, day, hour, minute, second=0):
    return datetime(2026, month, day, hour, minute, second, tzinfo=NY)


def test_quiet_hours_boundaries():
    config = load_config()
    window = (config.quiet_start, config.quiet_end)
    assert window == (time(0, 0), time(9, 0))
    assert in_quiet_hours(_at(12, 11, 23, 59), *window) is False
    assert in_quiet_hours(_at(12, 11, 23, 59, 59), *window) is False
    assert in_quiet_hours(_at(12, 11, 0, 0), *window) is True
    assert in_quiet_hours(_at(12, 11, 0, 0, 1), *window) is True
    assert in_quiet_hours(_at(12, 11, 8, 59), *window) is True
    assert in_quiet_hours(_at(12, 11, 8, 59, 59), *window) is True
    assert in_quiet_hours(_at(12, 11, 9, 0), *window) is False
    assert in_quiet_hours(_at(12, 11, 9, 0, 1), *window) is False
    # July is EDT. 8:59 AM New York is 12:59 UTC, so this is not a UTC-hour check.
    assert in_quiet_hours(_at(7, 15, 8, 59, 59), *window) is True
    assert in_quiet_hours(_at(7, 15, 9, 0), *window) is False


def test_quiet_hours_can_cross_midnight():
    start, end = time(22, 0), time(6, 0)
    assert in_quiet_hours(_at(12, 11, 21, 59), start, end) is False
    assert in_quiet_hours(_at(12, 11, 22, 0), start, end) is True
    assert in_quiet_hours(_at(12, 11, 23, 59), start, end) is True
    assert in_quiet_hours(_at(12, 11, 0, 0), start, end) is True
    assert in_quiet_hours(_at(12, 11, 5, 59), start, end) is True
    assert in_quiet_hours(_at(12, 11, 6, 0), start, end) is False
    assert in_quiet_hours(_at(12, 11, 12, 0), start, start) is False


@pytest.mark.parametrize(
    ("month", "day", "hour", "minute", "second", "calls_google"),
    [
        (12, 11, 23, 59, 0, True),
        (12, 11, 0, 0, 0, False),
        (12, 11, 8, 59, 59, False),
        (12, 11, 9, 0, 0, True),
    ],
)
def test_quiet_hour_boundaries_gate_google(monkeypatch, month, day, hour, minute, second, calls_google):
    seen = []

    def fake_lookup(destination, *_args, **_kwargs):
        seen.append(destination.id)
        return _ok(destination)

    monkeypatch.setattr("wallsign.board.routes_api.lookup", fake_lookup)
    when = _at(month, day, hour, minute, second)
    board = Board(load_config())
    board.now = lambda: when
    board._subway_at = 10**12
    board.refresh_if_due()
    if calls_google:
        assert seen == ["downtown", "office", "airport"]
        assert board.payload()["routes_quiet"] is False
        assert board.payload()["commutes"][0]["updated_at"]
        assert board.payload()["commutes"][0]["error"] is None
    else:
        assert seen == []
        body = board.payload()
        assert body["routes_quiet"] is True
        assert body["quiet_resume"] == "9:00 AM"
        for card in body["commutes"]:
            assert card["quiet"] is True
            assert card["error"] is None
            assert card["ok"] is False
            assert card["note"] == "Routes resume at 9:00 AM."


def test_each_destination_refreshes_on_its_own_timer(monkeypatch):
    calls = []
    seq = {"n": 0}
    clock = {"mono": 10_000.0, "when": ACTIVE}

    def fake_lookup(destination, *_args, **_kwargs):
        seq["n"] += 1
        calls.append(destination.id)
        return _ok(destination, minutes=seq["n"])

    monkeypatch.setattr("wallsign.board.routes_api.lookup", fake_lookup)
    monkeypatch.setattr("wallsign.board.time.monotonic", lambda: clock["mono"])
    board = Board(load_config())
    board.now = lambda: clock["when"]
    board._subway_at = 10**12

    board.refresh_if_due()
    assert calls == ["downtown", "office", "airport"]
    assert [card["minutes"] for card in board.payload()["commutes"]] == [1, 2, 3]
    assert board.payload()["commutes"][2]["updated_at"] == "3:40 PM"

    calls.clear()
    clock["mono"] = 10_000 + 299
    board.refresh_if_due()
    assert calls == []

    clock["mono"] = 10_000 + 300
    clock["when"] = ACTIVE + timedelta(minutes=5)
    board.refresh_if_due()
    assert calls == ["downtown", "office"]
    cards = board.payload()["commutes"]
    assert [card["minutes"] for card in cards] == [4, 5, 3]
    assert cards[0]["updated_at"] == "3:45 PM"
    assert cards[2]["updated_at"] == "3:40 PM"
    assert cards[2]["id"] == "airport"

    calls.clear()
    clock["mono"] = 10_000 + 1800
    clock["when"] = ACTIVE + timedelta(minutes=30)
    board.refresh_if_due()
    assert calls == ["downtown", "office", "airport"]
    assert board.payload()["commutes"][2]["updated_at"] == "4:10 PM"


def test_each_lookup_gets_a_fresh_clock(monkeypatch):
    seen = []
    ticks = {"n": 0}

    def clock():
        ticks["n"] += 1
        return ACTIVE + timedelta(seconds=ticks["n"])

    def fake_lookup(destination, _home, _key, when, **_kwargs):
        seen.append((destination.id, when))
        return _ok(destination)

    monkeypatch.setattr("wallsign.board.routes_api.lookup", fake_lookup)
    board = Board(load_config())
    board.now = clock
    board.refresh_routes()
    assert [item[0] for item in seen] == ["downtown", "office", "airport"]
    assert seen[0][1] < seen[1][1] < seen[2][1]


def test_quiet_hours_keep_the_subway_feed_running(monkeypatch):
    feeds = {"n": 0}

    def fake_feed(*_args, **_kwargs):
        feeds["n"] += 1
        return _feed_bytes()

    def boom(*_args, **_kwargs):
        raise AssertionError("Google should not be called during quiet hours")

    monkeypatch.setattr("wallsign.board.subway.fetch_feed", fake_feed)
    monkeypatch.setattr("wallsign.board.routes_api.lookup", boom)
    monkeypatch.setattr("wallsign.board.time.time", lambda: 1_700_000_000)
    board = Board(load_config())
    board.now = lambda: _at(12, 11, 0, 0)
    board.refresh_if_due()
    assert feeds["n"] == 1
    body = board.payload()
    assert body["subway"]["ok"] is True
    assert body["routes_quiet"] is True
    assert all(card["error"] is None for card in body["commutes"])


def test_quiet_hours_keep_cached_times_and_clear_errors(monkeypatch):
    phase = {"fail": False}

    def fake_lookup(destination, *_args, **_kwargs):
        if phase["fail"]:
            return {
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
                "error": "The route lookup timed out.",
                "note": None,
            }
        return _ok(destination, minutes=18)

    monkeypatch.setattr("wallsign.board.routes_api.lookup", fake_lookup)
    board = Board(load_config())
    board.now = lambda: ACTIVE
    board.refresh_routes()
    phase["fail"] = True
    board.refresh_routes()
    stale = board.payload()["commutes"][2]
    assert stale["stale"] is True
    assert "timed out" in stale["note"]

    board.now = lambda: _at(12, 11, 2, 15)
    board._subway_at = 10**12
    board.refresh_if_due()
    card = board.payload()["commutes"][2]
    assert card["id"] == "airport"
    assert card["ok"] is True
    assert card["minutes"] == 18
    assert card["error"] is None
    assert card["note"] is None
    assert card["quiet"] is False
    assert card["updated_at"] == "3:40 PM"
    assert board.payload()["routes_quiet"] is True
    assert board.payload()["quiet_resume"] == "9:00 AM"


def test_routes_refresh_as_soon_as_quiet_hours_end(monkeypatch):
    seen = []
    clock = {"mono": 5_000.0, "when": _at(12, 11, 8, 59, 30)}

    def fake_lookup(destination, *_args, **_kwargs):
        seen.append(destination.id)
        return _ok(destination)

    monkeypatch.setattr("wallsign.board.routes_api.lookup", fake_lookup)
    monkeypatch.setattr("wallsign.board.time.monotonic", lambda: clock["mono"])
    board = Board(load_config())
    board.now = lambda: clock["when"]
    board._subway_at = 10**12

    board.refresh_if_due()
    assert seen == []
    clock["mono"] = 5_000 + 50_000
    board.refresh_if_due()
    assert seen == []

    clock["when"] = _at(12, 11, 9, 0)
    board.refresh_if_due()
    assert seen == ["downtown", "office", "airport"]
    assert board.payload()["commutes"][0]["updated_at"] == "9:00 AM"
    assert board.payload()["routes_quiet"] is False
