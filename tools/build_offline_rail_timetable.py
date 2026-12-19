"""Build a compact, private train timetable from the ÖBB GTFS feed."""
from __future__ import annotations

import csv
import json
import re
import sys
import unicodedata
import zipfile
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def normalize(value: str) -> str:
    value = unicodedata.normalize("NFKD", value.casefold())
    value = "".join(char for char in value if not unicodedata.combining(char))
    return re.sub(r"[^a-z0-9]+", "", value)


def csv_rows(archive: zipfile.ZipFile, filename: str):
    member = next((name for name in archive.namelist()
                   if name == filename or name.endswith("/" + filename)), None)
    if member is None:
        raise ValueError(f"GTFS feed is missing {filename}")
    with archive.open(member) as stream:
        yield from csv.DictReader(line.decode("utf-8-sig") for line in stream)


def _station_aliases(name: str) -> tuple[tuple[str, ...], ...]:
    key = normalize(name)
    if "hbf" in key or "hauptbahnhof" in key:
        return (("wien", "hbf"), ("wien", "hauptbahnhof"))
    if "flughafen" in key:
        return (("flughafen", "wien"),)
    words = tuple(re.findall(r"[a-z0-9]+", name.casefold()))
    words = tuple(word for word in words if word not in {"bahnhof", "bahnhst"})
    return (words,) if words else ((key,),)


def _matching_stops(stops: dict[str, dict], name: str) -> set[str]:
    aliases = _station_aliases(name)
    selected = {stop_id for stop_id, row in stops.items()
                if any(all(word in normalize(row.get("stop_name", "")) for word in alias)
                       for alias in aliases)}
    # Include platform children of a matched parent station, and their children.
    changed = True
    while changed:
        children = {stop_id for stop_id, row in stops.items()
                    if row.get("parent_station") in selected and stop_id not in selected}
        changed = bool(children)
        selected.update(children)
    if not selected:
        raise ValueError(f"Could not find GTFS station matching {name!r}")
    return selected


def build(feed_path: Path, config_path: Path, output_path: Path) -> None:
    config = json.loads(config_path.read_text(encoding="utf-8"))
    rail_groups = [item for item in config["stations"] if item.get("provider") == "oebb"]
    if not rail_groups:
        raise ValueError("No local ÖBB groups are configured")

    with zipfile.ZipFile(feed_path) as archive:
        stops = {row["stop_id"]: row for row in csv_rows(archive, "stops.txt")}
        routes = {row["route_id"]: (normalize(row.get("route_short_name", "")),
                                     row.get("route_short_name", "").strip())
                  for row in csv_rows(archive, "routes.txt")}
        feed_info = next(csv_rows(archive, "feed_info.txt"), {})
        calendar = {row["service_id"]: row for row in csv_rows(archive, "calendar.txt")}
        calendar_dates = list(csv_rows(archive, "calendar_dates.txt"))

        source_name = "Wien Hbf"
        source_ids = _matching_stops(stops, source_name)
        group_rules = {}
        for item in rail_groups:
            group = item.get("navigation_group") or item["name"]
            via_names = ([item["destination_station"]] if item.get("destination_station") else
                         ["Wien Simmering", "Wien Stadlau"])
            target_ids = set().union(*(_matching_stops(stops, name) for name in via_names))
            filters = {normalize(line) for line in item.get("line_filters", [])}
            direction_filters = {normalize(line): [normalize(value) for value in values]
                                 for line, values in (item.get("destination_filters") or {}).items()}
            group_rules[group] = {
                "filters": filters,
                "targets": target_ids,
                "directions": direction_filters,
                "entries": [],
            }

        trips = {}
        for trip in csv_rows(archive, "trips.txt"):
            line_key, line = routes.get(trip.get("route_id", ""), ("", ""))
            if not line_key:
                continue
            service_id = trip.get("service_id", "")
            headsign = trip.get("trip_headsign", "")
            headsign_key = normalize(headsign)
            memberships = []
            for group, rule in group_rules.items():
                if line_key not in rule["filters"]:
                    continue
                needles = rule["directions"].get(line_key, [])
                if needles and not any(needle in headsign_key for needle in needles):
                    continue
                memberships.append(group)
            if memberships:
                trips[trip["trip_id"]] = {
                    "line": line,
                    "line_key": line_key,
                    "service_id": service_id,
                    "headsign": headsign,
                    "groups": memberships,
                }

        stop_data: dict[str, dict] = {}
        for row in csv_rows(archive, "stop_times.txt"):
            trip_id = row.get("trip_id", "")
            if trip_id not in trips:
                continue
            try:
                sequence = int(row.get("stop_sequence", ""))
            except ValueError:
                continue
            record = stop_data.setdefault(trip_id, {"departures": [], "targets": set()})
            stop_id = row.get("stop_id", "")
            if stop_id in source_ids:
                departure = row.get("departure_time") or row.get("arrival_time")
                if departure:
                    record["departures"].append((sequence, departure))
            for group in trips[trip_id]["groups"]:
                if stop_id in group_rules[group]["targets"]:
                    record["targets"].add((group, sequence))

        selected_services = set()
        for trip_id, trip in trips.items():
            record = stop_data.get(trip_id)
            if not record:
                continue
            for group in trip["groups"]:
                target_sequences = [sequence for target_group, sequence in record["targets"]
                                    if target_group == group]
                for departure_sequence, departure_time in record["departures"]:
                    if not any(sequence > departure_sequence for sequence in target_sequences):
                        continue
                    group_rules[group]["entries"].append({
                        "line": trip["line"],
                        "destination": trip["headsign"] or group,
                        "time": departure_time,
                        "service_id": trip["service_id"],
                    })
                    selected_services.add(trip["service_id"])

        empty = [group for group, rule in group_rules.items() if not rule["entries"]]
        if empty:
            raise ValueError("No matching GTFS departures for: " + ", ".join(empty))

    selected_calendar = {key: value for key, value in calendar.items() if key in selected_services}
    selected_exceptions = [row for row in calendar_dates if row.get("service_id") in selected_services]
    start_dates = [row["start_date"] for row in selected_calendar.values() if row.get("start_date")]
    end_dates = [row["end_date"] for row in selected_calendar.values() if row.get("end_date")]
    valid_from = feed_info.get("feed_start_date") or (min(start_dates) if start_dates else None)
    valid_to = feed_info.get("feed_end_date") or (max(end_dates) if end_dates else None)
    if not valid_from or not valid_to:
        raise ValueError("GTFS feed has no usable validity dates")

    output = {
        "source": "ÖBB GTFS static schedule",
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "valid_from": valid_from,
        "valid_to": valid_to,
        "calendar": selected_calendar,
        "calendar_dates": selected_exceptions,
        "groups": {group: sorted(rule["entries"], key=lambda entry: entry["time"])
                   for group, rule in group_rules.items()},
    }
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(output, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    total = sum(len(entries) for entries in output["groups"].values())
    print(f"Wrote {total} scheduled train departures for {len(group_rules)} groups to {output_path}")


if __name__ == "__main__":
    feed_path = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "data" / "oebb-gtfs.zip"
    output_path = Path(sys.argv[2]) if len(sys.argv) > 2 else ROOT / "data" / "offline_rail_timetable.json"
    config_path = Path(sys.argv[3]) if len(sys.argv) > 3 else ROOT / "config" / "stations.json"
    build(feed_path, config_path, output_path)
