from __future__ import annotations
import json
from pathlib import Path
from .models import Station

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CONFIG = PROJECT_ROOT / "config" / "stations.json"

def load_stations(path: Path = DEFAULT_CONFIG) -> tuple[int, list[Station]]:
    data = json.loads(path.read_text(encoding="utf-8"))
    stations = [
        Station(
            name=item["name"],
            transport=item["transport"],
            stop_id=item.get("stop_id"),
            line_filter=item.get("line_filter"),
            navigation_group=item.get("navigation_group", item.get("location", item["name"])),
            provider=item.get("provider", "wiener_linien"),
            line_filters=tuple(item.get("line_filters", ())),
            destination_station=item.get("destination_station"),
            destination_filters={key: tuple(value) for key, value in item.get("destination_filters", {}).items()},
        )
        for item in data["stations"]
    ]
    if not stations:
        raise ValueError("Configure at least one station")
    refresh = int(data.get("refresh_interval_seconds", 30))
    if refresh < 5:
        raise ValueError("refresh_interval_seconds must be at least 5")
    return refresh, stations
