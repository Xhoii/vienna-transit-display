"""Build the small offline timetable cache from Wiener Linien GTFS."""
from __future__ import annotations

import csv
import json
import sys
import unicodedata
import zipfile
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FEED_URL = "https://www.wienerlinien.at/ogd_realtime/doku/ogd/gtfs/gtfs.zip"


def rows(archive: zipfile.ZipFile, name: str):
    with archive.open(name) as stream:
        yield from csv.DictReader(line.decode("utf-8-sig") for line in stream)


def normalize(value: str) -> str:
    value = unicodedata.normalize("NFKD", value.casefold())
    return "".join(char for char in value if not unicodedata.combining(char))


def build(feed: Path, config_path: Path, output_path: Path) -> None:
    config = json.loads(config_path.read_text(encoding="utf-8"))
    configured = [station for station in config["stations"] if station.get("stop_id") is not None]
    targets = {}
    for station in configured:
        gtfs_stop = station.get("timetable_stop_id")
        if not gtfs_stop:
            raise ValueError(f"Missing timetable_stop_id for {station['name']}")
        destination = station["name"].split("→", 1)[-1].strip()
        targets.setdefault(gtfs_stop, []).append({
            "rbl": int(station["stop_id"]),
            "line": str(station["line_filter"]),
            "destination": destination,
            "destination_key": normalize(destination),
        })

    with zipfile.ZipFile(feed) as archive:
        stop_names = {row["stop_id"]: row["stop_name"] for row in rows(archive, "stops.txt")}
        missing_stops = set(targets) - set(stop_names)
        if missing_stops:
            raise ValueError(f"GTFS stop IDs not found: {', '.join(sorted(missing_stops))}")

        route_names = {row["route_id"]: row["route_short_name"] for row in rows(archive, "routes.txt")}
        selected_lines = {target["line"] for group in targets.values() for target in group}
        trips = {}
        for trip in rows(archive, "trips.txt"):
            line = route_names.get(trip["route_id"], "")
            if line not in selected_lines:
                continue
            headsign = trip.get("trip_headsign", "")
            # Trip records have no stop_id; defer line and destination matching until stop_times.
            trips[trip["trip_id"]] = (line, trip["service_id"], headsign)

        wanted_trip_ids = set()
        schedules: dict[int, list[dict[str, str]]] = {target["rbl"]: []
            for group in targets.values() for target in group}
        for stop_time in rows(archive, "stop_times.txt"):
            trip = trips.get(stop_time["trip_id"])
            if not trip:
                continue
            line, service_id, headsign = trip
            departure_time = stop_time.get("departure_time") or stop_time.get("arrival_time")
            if not departure_time:
                continue
            headsign_key = normalize(headsign)
            for target in targets.get(stop_time["stop_id"], []):
                if target["line"] == line and target["destination_key"] in headsign_key:
                    schedules[target["rbl"]].append({
                        "time": departure_time,
                        "service_id": service_id,
                    })
                    wanted_trip_ids.add(service_id)

        empty = [str(rbl) for rbl, entries in schedules.items() if not entries]
        if empty:
            raise ValueError(f"No matching GTFS departures for RBL IDs: {', '.join(empty)}")

        calendars = {row["service_id"]: row for row in rows(archive, "calendar.txt")
                     if row["service_id"] in wanted_trip_ids}
        exceptions = [row for row in rows(archive, "calendar_dates.txt")
                      if row["service_id"] in wanted_trip_ids]

    platforms = {}
    for gtfs_stop, group in targets.items():
        for target in group:
            rbl = target["rbl"]
            platforms[str(rbl)] = {
                "line": target["line"],
                "destination": target["destination"],
                "gtfs_stop_id": gtfs_stop,
                "gtfs_stop_name": stop_names[gtfs_stop],
                "departures": sorted(schedules[rbl], key=lambda item: item["time"]),
            }
    start_dates = [row["start_date"] for row in calendars.values()]
    end_dates = [row["end_date"] for row in calendars.values()]
    output = {
        "source": FEED_URL,
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "valid_from": min(start_dates) if start_dates else None,
        "valid_to": max(end_dates) if end_dates else None,
        "calendar": calendars,
        "calendar_dates": exceptions,
        "platforms": platforms,
    }
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(output, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"Wrote {sum(len(p['departures']) for p in platforms.values())} scheduled departures for {len(platforms)} platforms to {output_path}")


if __name__ == "__main__":
    feed_path = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "data" / "wienerlinien-gtfs.zip"
    output = Path(sys.argv[2]) if len(sys.argv) > 2 else ROOT / "data" / "offline_timetable.json"
    build(feed_path, ROOT / "config" / "stations.json", output)
