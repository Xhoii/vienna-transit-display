"""Offline scheduled-departure fallback from a scoped Wiener Linien GTFS feed."""
from __future__ import annotations

import json
import math
from datetime import date, datetime, time, timedelta
from pathlib import Path
from .models import Departure

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_TIMETABLE = PROJECT_ROOT / "data" / "offline_timetable.json"
WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")


class OfflineTimetable:
    def __init__(self, path: Path = DEFAULT_TIMETABLE):
        self.data = json.loads(path.read_text(encoding="utf-8"))
        self.calendar = self.data.get("calendar", {})
        self.exceptions: dict[str, dict[str, int]] = {}
        for item in self.data.get("calendar_dates", []):
            self.exceptions.setdefault(item["date"], {})[item["service_id"]] = int(item["exception_type"])

    @staticmethod
    def _feed_date(value: str) -> date:
        return datetime.strptime(value, "%Y%m%d").date()

    def _active_services(self, service_day: date) -> set[str]:
        date_key = service_day.strftime("%Y%m%d")
        exceptions = self.exceptions.get(date_key, {})
        active = set()
        weekday = WEEKDAYS[service_day.weekday()]
        for service_id, row in self.calendar.items():
            if service_id in exceptions:
                if exceptions[service_id] == 1:
                    active.add(service_id)
                continue
            if row["start_date"] <= date_key <= row["end_date"] and row.get(weekday) == "1":
                active.add(service_id)
        active.update(service_id for service_id, kind in exceptions.items() if kind == 1)
        return active

    def get_departures(self, stop_id: int, now: datetime | None = None, limit: int = 2) -> list[Departure]:
        platform = self.data.get("platforms", {}).get(str(stop_id))
        if platform is None:
            raise ValueError(f"No offline timetable for platform {stop_id}")
        if not self.data.get("valid_from") or not self.data.get("valid_to"):
            raise ValueError("Offline timetable has no published service dates")

        now = now or datetime.now().astimezone()
        if now.tzinfo is None:
            now = now.astimezone()
        today = now.date()
        start = self._feed_date(self.data["valid_from"])
        end = self._feed_date(self.data["valid_to"])
        if not start <= today <= end:
            raise ValueError(f"Offline timetable is valid {start.isoformat()} through {end.isoformat()}")

        upcoming: dict[tuple[str, str, int], Departure] = {}
        # GTFS times can exceed 24:00 to represent after-midnight service.
        for service_day in (today - timedelta(days=1), today):
            active = self._active_services(service_day)
            midnight = datetime.combine(service_day, time.min, tzinfo=now.tzinfo)
            for entry in platform["departures"]:
                if entry["service_id"] not in active:
                    continue
                hours, minutes, seconds = (int(part) for part in entry["time"].split(":"))
                departure_at = midnight + timedelta(hours=hours, minutes=minutes, seconds=seconds)
                remaining = (departure_at - now).total_seconds()
                if 0 <= remaining <= 70 * 60:
                    countdown = max(0, math.ceil(remaining / 60))
                    departure = Departure(
                        line=platform["line"],
                        destination=platform["destination"],
                        minutes=countdown,
                        realtime=False,
                    )
                    upcoming[(entry["time"], entry["service_id"], countdown)] = departure
        return sorted(upcoming.values(), key=lambda item: item.minutes)[:limit]
