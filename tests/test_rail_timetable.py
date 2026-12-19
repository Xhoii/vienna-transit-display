import csv
import json
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

from transit_display.rail_timetable import OfflineRailTimetable
from tools.build_offline_rail_timetable import build


def _write_csv(archive, name, headers, rows):
    import io
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=headers)
    writer.writeheader()
    writer.writerows(rows)
    archive.writestr(name, stream.getvalue())


def test_builder_filters_trains_by_target_stops_and_fallback_uses_calendar(tmp_path: Path):
    feed = tmp_path / "sample.zip"
    config = tmp_path / "stations.json"
    output = tmp_path / "offline_rail_timetable.json"
    config.write_text(json.dumps({"stations": [
        {"provider": "oebb", "name": "To eastern stops", "navigation_group": "east",
         "line_filters": ["S80", "REX 8"],
         "destination_filters": {"S80": ["Aspern Nord"], "REX 8": ["Bratislava"]}},
        {"provider": "oebb", "name": "To airport", "navigation_group": "airport",
         "line_filters": ["IC", "REX 7", "RJ", "RJX"],
         "destination_station": "Flughafen Wien Bahnhof"},
    ]}), encoding="utf-8")

    with zipfile.ZipFile(feed, "w") as archive:
        _write_csv(archive, "stops.txt", ["stop_id", "stop_name", "parent_station"], [
            {"stop_id": "hbf", "stop_name": "Wien Hbf", "parent_station": ""},
            {"stop_id": "sim", "stop_name": "Simmering (Wien)", "parent_station": ""},
            {"stop_id": "stad", "stop_name": "Wien Stadlau", "parent_station": ""},
            {"stop_id": "airport", "stop_name": "Flughafen Wien Bahnhof", "parent_station": ""},
            {"stop_id": "aspern", "stop_name": "Wien Aspern Nord", "parent_station": ""},
            {"stop_id": "bratislava", "stop_name": "Bratislava hl.st.", "parent_station": ""},
            {"stop_id": "meidling", "stop_name": "Wien Meidling", "parent_station": ""},
        ])
        _write_csv(archive, "routes.txt", ["route_id", "route_short_name"], [
            {"route_id": "s80", "route_short_name": "S 80"},
            {"route_id": "rex8", "route_short_name": "REX8"},
            {"route_id": "rex7", "route_short_name": "REX 7"},
            {"route_id": "ic", "route_short_name": "IC"},
            {"route_id": "rj", "route_short_name": "RJ"},
        ])
        _write_csv(archive, "trips.txt", ["route_id", "service_id", "trip_id", "trip_headsign"], [
            {"route_id": "s80", "service_id": "daily", "trip_id": "s80-east", "trip_headsign": "Wien Aspern Nord"},
            {"route_id": "s80", "service_id": "daily", "trip_id": "s80-west", "trip_headsign": "Wien Meidling"},
            {"route_id": "rex8", "service_id": "daily", "trip_id": "rex-brat", "trip_headsign": "Bratislava hl.st."},
            {"route_id": "rex7", "service_id": "daily", "trip_id": "rex-air", "trip_headsign": "Wolfsthal"},
            {"route_id": "ic", "service_id": "daily", "trip_id": "ic-no-air", "trip_headsign": "Graz Hbf"},
        ])
        stop_time_rows = []
        sequences = {
            "s80-east": [("hbf", "08:00:00"), ("sim", "08:05:00"), ("stad", "08:15:00"), ("aspern", "08:30:00")],
            "s80-west": [("hbf", "08:01:00"), ("meidling", "08:10:00")],
            "rex-brat": [("hbf", "08:04:00"), ("sim", "08:09:00"), ("stad", "08:19:00"), ("bratislava", "10:00:00")],
            "rex-air": [("hbf", "08:10:00"), ("airport", "08:25:00")],
            "ic-no-air": [("hbf", "08:02:00"), ("meidling", "08:12:00")],
        }
        for trip_id, values in sequences.items():
            for sequence, (stop_id, departure_time) in enumerate(values, 1):
                stop_time_rows.append({"trip_id": trip_id, "arrival_time": departure_time,
                                       "departure_time": departure_time, "stop_id": stop_id,
                                       "stop_sequence": str(sequence)})
        _write_csv(archive, "stop_times.txt",
                   ["trip_id", "arrival_time", "departure_time", "stop_id", "stop_sequence"], stop_time_rows)
        _write_csv(archive, "calendar.txt",
                   ["service_id", "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday", "start_date", "end_date"],
                   [{"service_id": "daily", "monday": "1", "tuesday": "1", "wednesday": "1",
                     "thursday": "1", "friday": "1", "saturday": "1", "sunday": "1",
                     "start_date": "20261201", "end_date": "20271231"}])
        _write_csv(archive, "calendar_dates.txt", ["service_id", "date", "exception_type"], [])
        _write_csv(archive, "feed_info.txt", ["feed_start_date", "feed_end_date"],
                   [{"feed_start_date": "20261212", "feed_end_date": "20271211"}])

    build(feed, config, output)
    data = json.loads(output.read_text(encoding="utf-8"))
    assert {row["line"] for row in data["groups"]["east"]} == {"S 80", "REX8"}
    assert {row["line"] for row in data["groups"]["airport"]} == {"REX 7"}

    timetable = OfflineRailTimetable(output)
    now = datetime(2026, 12, 19, 7, 58, tzinfo=timezone(timedelta(hours=1)))
    east = timetable.get_departures("east", now=now)
    assert [row.line for row in east] == ["S 80", "REX8"]
    assert [row.minutes for row in east] == [2, 6]
    assert all(not row.realtime for row in east)
