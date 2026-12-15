"""Cached board. Page polls are cheap; Google is called on its own timer.

Each destination has its own interval. Quiet hours skip Google entirely and
leave the last good commute times on screen. The subway feed is not paused.
"""

from __future__ import annotations

import copy
import logging
import os
import threading
import time

import requests

from wallsign import routes_api, subway
from wallsign.clock import format_clock, format_time_of_day, in_quiet_hours, now_ny
from wallsign.config import Config

log = logging.getLogger(__name__)


class Board:
    def __init__(self, config: Config, mock_routes: bool = False, session=None):
        self.config = config
        self.mock_routes = mock_routes
        self.session = session
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._subway_at = 0.0
        self._route_mono: dict[str, float] = {}
        self._quiet_logged = False
        self._subway_ok: dict | None = None
        self._route_ok: dict[str, dict] = {}
        self.now = now_ny
        self.subway = subway.error_snapshot(config, "", pending=True)
        self.commutes = [
            routes_api.blank_card(destination, pending=True) for destination in config.destinations
        ]
        if self._routes_are_quiet():
            self._apply_quiet_display()

    def start_background(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._thread = threading.Thread(target=self._loop, name="wallsign-refresh", daemon=True)
        self._thread.start()

    def stop_background(self) -> None:
        self._stop.set()

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.refresh_if_due()
            except Exception:
                log.exception("refresh failed")
            self._stop.wait(2)

    def _routes_are_quiet(self) -> bool:
        return in_quiet_hours(self.now(), self.config.quiet_start, self.config.quiet_end)

    def _quiet_note(self) -> str:
        return f"Routes resume at {format_time_of_day(self.config.quiet_end)}."

    def _due_destinations(self, mono: float) -> list:
        due = []
        for destination in self.config.destinations:
            last = self._route_mono.get(destination.id)
            if last is None or mono - last >= destination.refresh_seconds:
                due.append(destination)
        return due

    def _apply_quiet_display(self) -> None:
        """Keep the last good times, or a note when nothing has been fetched yet."""
        note = self._quiet_note()
        if not self._quiet_logged:
            log.info("quiet hours, skipping Google Routes until %s", note)
            self._quiet_logged = True
        cards = []
        for destination in self.config.destinations:
            cached = self._route_ok.get(destination.id)
            if cached:
                shown = dict(cached)
                shown["stale"] = False
                shown["note"] = None
                shown["error"] = None
                shown["quiet"] = False
                shown["pending"] = False
                cards.append(shown)
                continue
            cards.append(
                routes_api.blank_card(
                    destination,
                    pending=False,
                    quiet=True,
                    error=None,
                    note=note,
                )
            )
        with self._lock:
            self.commutes = cards

    def refresh_if_due(self) -> None:
        mono = time.monotonic()
        if self._subway_at == 0 or mono - self._subway_at >= self.config.subway_seconds:
            self.refresh_subway()
        if self._routes_are_quiet():
            self._apply_quiet_display()
            return
        due = self._due_destinations(mono)
        if due:
            self.refresh_routes(due)

    def refresh_subway(self) -> None:
        self._subway_at = time.monotonic()
        try:
            payload = subway.fetch_feed(self.config.feed_url, session=self.session)
            snapshot = subway.build_snapshot(self.config, payload, time.time())
        except requests.Timeout:
            snapshot = subway.error_snapshot(self.config, "The MTA feed timed out.")
        except requests.HTTPError as exc:
            code = exc.response.status_code if exc.response is not None else "?"
            snapshot = subway.error_snapshot(self.config, f"The MTA feed returned HTTP {code}.")
        except requests.RequestException:
            snapshot = subway.error_snapshot(self.config, "Could not reach the MTA feed.")
        except Exception:
            log.exception("subway refresh failed")
            snapshot = subway.error_snapshot(
                self.config, "The subway board hit an unexpected error."
            )

        with self._lock:
            if snapshot.get("ok"):
                if self._subway_ok is None:
                    count = sum(len(direction["trains"]) for direction in snapshot["directions"])
                    log.info("subway feed ok, %s upcoming trains at %s", count, self.config.station_name)
                self._subway_ok = copy.deepcopy(snapshot)
                self.subway = snapshot
            elif self._subway_ok is not None:
                shown = copy.deepcopy(self._subway_ok)
                shown["stale"] = True
                shown["error"] = snapshot.get("error")
                self.subway = shown
                log.warning("subway refresh failed, showing last board: %s", snapshot.get("error"))
            else:
                self.subway = snapshot
                log.warning("subway refresh failed: %s", snapshot.get("error"))

    def refresh_routes(self, destinations=None) -> None:
        if self._routes_are_quiet():
            self._apply_quiet_display()
            return
        self._quiet_logged = False
        targets = list(self.config.destinations if destinations is None else destinations)
        api_key = os.environ.get("GOOGLE_MAPS_API_KEY", "")
        updates: dict[str, dict] = {}
        for destination in targets:
            # Stamp the attempt so a failure waits out the interval instead of
            # retrying every loop. Quiet hours never reach this line, so the
            # first check after 9:00 AM still sees the pre-midnight stamp.
            self._route_mono[destination.id] = time.monotonic()
            when = self.now()
            try:
                fresh = routes_api.lookup(
                    destination,
                    self.config.home_address,
                    api_key,
                    when,
                    session=self.session,
                    mock=self.mock_routes,
                )
            except Exception:
                log.exception("route lookup crashed for %s", destination.id)
                fresh = routes_api.blank_card(destination, error="Route lookup failed.")
            if fresh.get("ok"):
                fresh = dict(fresh)
                fresh["updated_at"] = format_clock(when)
                fresh["quiet"] = False
                self._route_ok[destination.id] = fresh
                updates[destination.id] = fresh
                continue
            previous = self._route_ok.get(destination.id)
            if previous:
                shown = dict(previous)
                shown["stale"] = True
                shown["quiet"] = False
                shown["note"] = fresh.get("error") or "Showing the last route."
                updates[destination.id] = shown
            else:
                updates[destination.id] = fresh
        with self._lock:
            by_id = {card["id"]: card for card in self.commutes}
            by_id.update(updates)
            self.commutes = [by_id[destination.id] for destination in self.config.destinations]
        if not self.mock_routes and updates:
            summary = ", ".join(
                f"{card['id']}={'ok' if card.get('ok') else 'error'}" for card in updates.values()
            )
            log.info("routes refresh: %s", summary)

    def payload(self) -> dict:
        quiet = self._routes_are_quiet()
        with self._lock:
            subway_snapshot = copy.deepcopy(self.subway)
            commutes = copy.deepcopy(self.commutes)
        pending = any(card.get("pending") for card in commutes)
        return {
            "timezone": "America/New_York",
            "place": {
                "title": self.config.place_title,
                "subtitle": self.config.place_subtitle,
            },
            "station": self.config.station_name,
            "service": [subway.bullet(line) for line in self.config.service_lines],
            "poll_seconds": 5 if pending else self.config.page_seconds,
            "routes_refresh_seconds": self.config.routes_seconds,
            "routes_quiet": quiet,
            "quiet_resume": format_time_of_day(self.config.quiet_end) if quiet else None,
            "subway": subway_snapshot,
            "commutes": commutes,
        }
