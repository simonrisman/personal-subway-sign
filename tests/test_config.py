from datetime import time
from pathlib import Path

import pytest

from wallsign.config import ConfigError, load_config


def test_shipped_config_uses_30_av_platforms():
    config = load_config()
    by_id = config.direction_ids()
    assert list(by_id) == ["manhattan"]
    assert by_id["manhattan"].stop_ids == ("R04S",)
    assert config.max_trains == 6
    assert config.station_name == "30 Av"
    assert config.service_lines == ("N", "W")
    assert config.home_address == "1 Example Avenue, Queens, NY 11101"
    assert [item.id for item in config.destinations] == ["downtown", "office", "airport"]
    assert config.destinations[0].mode == "TRANSIT"
    assert config.destinations[0].address == "Times Square, New York, NY"
    assert config.destinations[1].address == "Grand Central Terminal, New York, NY"
    assert config.destinations[2].mode == "DRIVE"
    assert config.destinations[2].address == "LaGuardia Airport"
    assert "gtfs-nqrw" in config.feed_url
    assert config.page_seconds == 30
    assert config.routes_seconds == 300
    assert config.quiet_start == time(0, 0)
    assert config.quiet_end == time(9, 0)
    assert config.destinations[0].refresh_seconds == 300
    assert config.destinations[1].refresh_seconds == 300
    assert config.destinations[2].refresh_seconds == 1800
    assert config.destinations[2].address == "LaGuardia Airport"


def _write_config(tmp_path: Path, refresh: str, destinations: str) -> Path:
    path = tmp_path / "config.yaml"
    path.write_text(
        f"""
place:
  title: "Home"
  subtitle: "Here"
home:
  address: "1 Main St"
subway:
  station_name: "30 Av"
  feed_url: "https://example.test/feed"
  service_lines: ["N"]
  directions:
    - id: manhattan
      label: "Manhattan"
      stop_ids: ["R04S"]
refresh:
{refresh}
destinations:
{destinations}
""",
        encoding="utf-8",
    )
    return path


_DESTINATIONS = """
  - id: downtown
    label: "Downtown"
    detail: "St"
    address: "Times Square"
    mode: transit
  - id: airport
    label: "LaGuardia"
    detail: "Airport"
    address: "LaGuardia Airport"
    mode: drive
"""


def test_refresh_override_and_clock_times(tmp_path):
    path = _write_config(
        tmp_path,
        """
  routes_seconds: 600
  quiet_start: "22:00"
  quiet_end: "06:15"
""",
        _DESTINATIONS
        + """
    refresh_seconds: 1800
""",
    )
    config = load_config(path)
    assert config.routes_seconds == 600
    assert config.quiet_start == time(22, 0)
    assert config.quiet_end == time(6, 15)
    assert config.destinations[0].refresh_seconds == 600
    assert config.destinations[1].refresh_seconds == 1800


def test_quiet_hours_accept_hours_and_unquoted_yaml_times(tmp_path):
    path = _write_config(
        tmp_path,
        """
  routes_seconds: 300
  quiet_start: 0
  quiet_end: 9:00
""",
        _DESTINATIONS,
    )
    config = load_config(path)
    assert config.quiet_start == time(0, 0)
    assert config.quiet_end == time(9, 0)
    assert config.destinations[0].refresh_seconds == 300
    assert config.destinations[1].refresh_seconds == 300


def test_missing_refresh_block_defaults_to_five_minutes_and_overnight(tmp_path):
    path = tmp_path / "config.yaml"
    path.write_text(
        """
place:
  title: "Home"
  subtitle: "Here"
home:
  address: "1 Main St"
subway:
  station_name: "30 Av"
  feed_url: "https://example.test/feed"
  service_lines: ["N"]
  directions:
    - id: manhattan
      label: "Manhattan"
      stop_ids: ["R04S"]
destinations:
  - id: downtown
    label: "Downtown"
    detail: "St"
    address: "Times Square"
    mode: transit
""",
        encoding="utf-8",
    )
    config = load_config(path)
    assert config.routes_seconds == 300
    assert config.quiet_start == time(0, 0)
    assert config.quiet_end == time(9, 0)
    assert config.destinations[0].refresh_seconds == 300


def test_bad_quiet_hour_is_a_config_error(tmp_path):
    path = _write_config(
        tmp_path,
        """
  quiet_end: "25:00"
""",
        _DESTINATIONS,
    )
    with pytest.raises(ConfigError):
        load_config(path)
