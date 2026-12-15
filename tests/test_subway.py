from google.transit import gtfs_realtime_pb2

from wallsign.config import load_config
from wallsign.subway import collect_arrivals, sample_stop_chains

NOW = 1_700_000_000


def _feed(items):
    feed = gtfs_realtime_pb2.FeedMessage()
    for index, item in enumerate(items):
        entity = feed.entity.add()
        entity.id = item.get("entity_id", str(index))
        trip_update = entity.trip_update
        trip_update.trip.trip_id = item.get("trip_id", f"t{index}")
        trip_update.trip.route_id = item["route"]
        if item.get("canceled"):
            trip_update.trip.schedule_relationship = 3
        for stop_id, when in item["stops"]:
            update = trip_update.stop_time_update.add()
            update.stop_id = stop_id
            update.arrival.time = when
            if item.get("skip") == stop_id:
                update.schedule_relationship = 1
    vehicle = feed.entity.add()
    vehicle.id = "vehicle-only"
    vehicle.vehicle.trip.trip_id = "ignore-me"
    vehicle.vehicle.trip.route_id = "W"
    vehicle.vehicle.stop_id = "R04S"
    return feed


def _direction(snapshot, direction_id):
    return next(item for item in snapshot["directions"] if item["id"] == direction_id)


def test_groups_sorts_and_limits_each_direction():
    config = load_config()
    feed = _feed(
        [
            {"route": "W", "trip_id": "w-late", "stops": [("R04S", NOW + 20 * 60)]},
            {"route": "N", "trip_id": "n-soon", "stops": [("R04S", NOW + 3 * 60)]},
            {"route": "N", "trip_id": "n-mid", "stops": [("R04S", NOW + 8 * 60)]},
            {"route": "W", "trip_id": "w-2", "stops": [("R04S", NOW + 14 * 60)]},
            {"route": "N", "trip_id": "n-5", "stops": [("R04S", NOW + 30 * 60)]},
            {"route": "W", "trip_id": "w-6", "stops": [("R04S", NOW + 40 * 60)]},
            {"route": "N", "trip_id": "n-7", "stops": [("R04S", NOW + 50 * 60)]},
            {"route": "N", "trip_id": "other-platform", "stops": [("R04N", NOW + 5 * 60)]},
            {"route": "W", "trip_id": "other-station", "stops": [("R05S", NOW + 60)]},
        ]
    )
    snapshot = collect_arrivals(config, feed, NOW)
    assert [item["id"] for item in snapshot["directions"]] == ["manhattan"]
    manhattan = _direction(snapshot, "manhattan")["trains"]
    assert [train["route"] + train["text"] for train in manhattan] == ["N3", "N8", "W14", "W20", "N30", "W40"]
    assert manhattan[0]["color"] == "#FCCC0A"
    assert manhattan[0]["text_color"] == "#111111"
    assert len(manhattan) == 6


def test_skips_canceled_skipped_past_and_vehicle_positions():
    config = load_config()
    feed = _feed(
        [
            {"route": "N", "trip_id": "gone", "stops": [("R04S", NOW - 5 * 60)]},
            {"route": "N", "trip_id": "canceled", "canceled": True, "stops": [("R04S", NOW + 120)]},
            {"route": "W", "trip_id": "skip", "skip": "R04S", "stops": [("R04S", NOW + 180)]},
            {"route": "N", "trip_id": "due", "stops": [("R04S", NOW + 20)]},
            {"route": "W", "trip_id": "far", "stops": [("R04S", NOW + 5 * 60 * 60)]},
            {"route": "W", "trip_id": "other-platform", "stops": [("R04N", NOW + 5 * 60)]},
        ]
    )
    snapshot = collect_arrivals(config, feed, NOW)
    manhattan = _direction(snapshot, "manhattan")["trains"]
    assert [train["text"] for train in manhattan] == ["Now"]
    assert len(snapshot["directions"]) == 1


def test_same_trip_keeps_the_sooner_time():
    config = load_config()
    feed = _feed(
        [
            {"route": "N", "trip_id": "same", "entity_id": "a", "stops": [("R04S", NOW + 600)]},
            {"route": "N", "trip_id": "same", "entity_id": "b", "stops": [("R04S", NOW + 240)]},
        ]
    )
    trains = _direction(collect_arrivals(config, feed, NOW), "manhattan")["trains"]
    assert [train["text"] for train in trains] == ["4"]


def test_sample_chain_shows_the_stops_after_30_av():
    feed = _feed(
        [
            {
                "route": "N",
                "trip_id": "south",
                "stops": [
                    ("R03S", NOW),
                    ("R04S", NOW + 60),
                    ("R05S", NOW + 120),
                    ("R06S", NOW + 180),
                ],
            }
        ]
    )
    chains = sample_stop_chains(feed, ["R04S"])
    assert chains["R04S"]["stops"] == ["R04S", "R05S", "R06S"]
