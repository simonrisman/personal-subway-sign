"""Personal subway sign.

On a laptop:
    python app.py
    open http://127.0.0.1:8080

Print the live 30 Av board:
    python app.py --print-subway
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import time
from pathlib import Path

from dotenv import load_dotenv
from flask import Flask, Response, jsonify

from wallsign.board import Board
from wallsign.config import ConfigError, load_config
from wallsign.subway import (
    build_snapshot,
    fetch_feed,
    format_report,
    parse_feed,
    sample_stop_chains,
)

ROOT = Path(__file__).resolve().parent
BOOT_MARK = '<script id="boot" type="application/json"></script>'

log = logging.getLogger("wallsign")


def create_app(config=None, mock_routes: bool | None = None) -> Flask:
    if mock_routes is None:
        mock_routes = os.environ.get("WALLSIGN_MOCK_ROUTES") == "1"
    cfg = config or load_config()
    board = Board(cfg, mock_routes=mock_routes)
    app = Flask(__name__, static_folder=str(ROOT / "static"), static_url_path="/static")
    app.config["board"] = board

    @app.get("/health")
    def health():
        return jsonify({"ok": True})

    @app.get("/api/board")
    def api_board():
        return jsonify(board.payload())

    @app.get("/")
    def index():
        html = (ROOT / "static" / "index.html").read_text(encoding="utf-8")
        blob = json.dumps(board.payload(), ensure_ascii=False).replace("<", "\\u003c")
        snippet = f'<script id="boot" type="application/json">{blob}</script>'
        if BOOT_MARK in html:
            html = html.replace(BOOT_MARK, snippet, 1)
        return Response(html, mimetype="text/html; charset=utf-8")

    @app.get("/favicon.ico")
    def favicon():
        return ("", 204)

    return app


def print_subway(config) -> int:
    try:
        payload = fetch_feed(config.feed_url)
        feed = parse_feed(payload)
        snapshot = build_snapshot(config, payload, time.time())
        stop_ids = [stop_id for direction in config.directions for stop_id in direction.stop_ids]
        chains = sample_stop_chains(feed, stop_ids)
    except Exception as exc:
        print(f"Subway feed failed: {exc}", file=sys.stderr)
        return 1
    print(format_report(config, snapshot, chains))
    return 0 if snapshot.get("ok") else 1


def main(argv: list[str] | None = None) -> int:
    load_dotenv(ROOT / ".env")
    parser = argparse.ArgumentParser(description="Personal subway sign")
    parser.add_argument(
        "--print-subway",
        action="store_true",
        help="Fetch the MTA feed and print 30 Av arrivals, then exit",
    )
    parser.add_argument("--host", default=None)
    parser.add_argument("--port", type=int, default=None)
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )
    try:
        config = load_config()
    except ConfigError as exc:
        print(exc, file=sys.stderr)
        return 1

    if args.print_subway:
        return print_subway(config)

    app = create_app(config)
    board: Board = app.config["board"]
    log.info(
        "Routes quiet hours %s–%s America/New_York. Intervals: %s. "
        "Transit is Compute Routes Essentials; the drive trip is Pro (TRAFFIC_AWARE).",
        config.quiet_start.strftime("%H:%M"),
        config.quiet_end.strftime("%H:%M"),
        ", ".join(f"{item.id} every {item.refresh_seconds}s" for item in config.destinations),
    )
    try:
        board.refresh_subway()
    except Exception:
        log.exception("initial subway refresh failed")
    board.start_background()

    host = args.host or config.host
    port = args.port or config.port
    log.info("wall sign on http://%s:%s", host, port)
    app.run(host=host, port=port, threaded=True, use_reloader=False)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
