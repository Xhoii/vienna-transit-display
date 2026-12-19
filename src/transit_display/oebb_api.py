"""ÖBB Scotty HAFAS departure-board client (unofficial third-party interface)."""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from .models import Departure

BASE_URL = "https://fahrplan.oebb.at/bin/mgate.exe"
# Public client identifiers used by the ÖBB Scotty web client. This is not a
# documented public API; ÖBB may change it without notice.
AUTH = {"type": "AID", "aid": "OWDL4fE4ixNiPBBm"}
CLIENT = {"id": "OEBB", "type": "WEB", "name": "webapp", "l": "vs_webapp"}
# ÖBB HAFAS railway-station location ID (not the adjacent U-Bahn stop).
# Verified by a successful StationBoard response from ÖBB Scotty.
WIEN_HBF_LID = "A=1@O=Wien Hbf@L=8103000@"


def _time_value(value: object) -> tuple[int, int, int] | None:
    if not isinstance(value, str):
        return None
    value = value.replace(":", "")
    if len(value) != 6 or not value.isdigit():
        return None
    hour, minute, second = int(value[:2]), int(value[2:4]), int(value[4:])
    if hour > 47 or minute > 59 or second > 59:
        return None
    return hour, minute, second


class OebbAPI:
    """Fetch ÖBB Scotty departures and expose live delay when provided."""

    def __init__(self, timeout: float = 15.0):
        self.timeout = timeout
        self._locations: dict[str, str] = {}

    def _post(self, service: dict) -> dict:
        payload = {
            "id": "1", "ver": "1.67", "lang": "deu", "auth": AUTH,
            "client": CLIENT, "formatted": False,
            "svcReqL": [service],
        }
        request = Request(BASE_URL, data=json.dumps(payload).encode("utf-8"),
                          headers={"Content-Type": "application/json", "Accept": "application/json"})
        try:
            with urlopen(request, timeout=self.timeout) as response:
                result = json.loads(response.read().decode("utf-8"))
        except HTTPError as exc:
            raise RuntimeError(f"ÖBB departure service HTTP error {exc.code}") from exc
        except URLError as exc:
            raise RuntimeError(f"ÖBB departure service connection failed: {exc.reason}") from exc
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise RuntimeError("ÖBB returned invalid departure data") from exc
        if not isinstance(result, dict) or result.get("err") not in (None, "OK"):
            detail = result.get("errTxt", "unexpected response") if isinstance(result, dict) else "unexpected response"
            raise RuntimeError(f"ÖBB departure service error: {detail}")
        services = result.get("svcResL")
        if not isinstance(services, list) or not services:
            raise RuntimeError("ÖBB returned no service response")
        response = services[0]
        if not isinstance(response, dict):
            raise RuntimeError("ÖBB returned an invalid service response")
        if response.get("err") not in (None, "OK"):
            raise RuntimeError(f"ÖBB departure service error: {response.get('errTxt') or response['err']}")
        result = response.get("res") or {}
        if not isinstance(result, dict):
            raise RuntimeError("ÖBB returned an invalid departure result")
        return result

    def _find_hauptbahnhof(self) -> str:
        # LocMatch often returns the adjacent "Wien Hbf (U)" entry first and
        # omits the rail station from its short result list. Use the documented
        # rail-station LID that was also verified against StationBoard.
        return WIEN_HBF_LID

    def _find_station(self, name: str) -> str:
        key = name.casefold()
        if key in self._locations:
            return self._locations[key]
        result = self._post({
            "meth": "LocMatch",
            "req": {"input": {"field": "S", "loc": {"name": name, "type": "ALL"}, "maxLoc": 30}},
        })
        locations = (result.get("match") or {}).get("locL") or []
        for location in locations:
            if not isinstance(location, dict):
                continue
            lid = location.get("lid")
            if lid and str(location.get("name", "")).casefold() == key:
                self._locations[key] = str(lid)
                return str(lid)
        raise RuntimeError(f"ÖBB could not resolve station: {name}")

    @staticmethod
    def _clock_minutes(raw: object, now: datetime) -> int | None:
        parts = _time_value(raw)
        if parts is None:
            return None
        hour, minute, second = parts
        day_offset, hour = divmod(hour, 24)
        when = now.replace(hour=hour, minute=minute, second=second, microsecond=0) + timedelta(days=day_offset)
        if day_offset == 0 and when < now - timedelta(hours=12):
            when += timedelta(days=1)
        return max(0, int((when - now).total_seconds() // 60))

    @classmethod
    def parse_board(cls, result: dict, line_filters: set[str], now: datetime | None = None) -> list[Departure]:
        """Parse a HAFAS StationBoard response, keeping configured train lines."""
        now = now or datetime.now().astimezone()
        products = (result.get("common") or {}).get("prodL") or []
        journeys = result.get("jnyL") or []
        accepted = {"".join(value.casefold().split()) for value in line_filters}
        parsed: list[Departure] = []
        for journey in journeys:
            try:
                product = products[int(journey["prodX"])]
                raw_line = str(product["name"]).strip()
                line = re.split(r"\s*\(", raw_line, maxsplit=1)[0].strip()
                stop = journey.get("stbStop") or {}
            except (KeyError, IndexError, TypeError, ValueError):
                continue
            if "".join(line.casefold().split()) not in accepted:
                continue
            scheduled = stop.get("dTimeS")
            estimated = stop.get("dTimeR")
            minutes = cls._clock_minutes(estimated or scheduled, now)
            if minutes is None:
                continue
            delay = None
            scheduled_parts, estimated_parts = _time_value(scheduled), _time_value(estimated)
            if scheduled_parts and estimated_parts:
                s = scheduled_parts[0] * 3600 + scheduled_parts[1] * 60 + scheduled_parts[2]
                r = estimated_parts[0] * 3600 + estimated_parts[1] * 60 + estimated_parts[2]
                difference = r - s
                if difference > 12 * 3600:
                    difference -= 24 * 3600
                elif difference < -12 * 3600:
                    difference += 24 * 3600
                delay = int(round(difference / 60))
            parsed.append(Departure(
                line=line,
                destination=str(journey.get("dirTxt") or "Unknown destination"),
                minutes=minutes,
                realtime=estimated is not None,
                delay_minutes=delay,
            ))
        return sorted(parsed, key=lambda departure: departure.minutes)

    @classmethod
    def parse_trips(cls, result: dict, line_filters: set[str], now: datetime | None = None) -> list[Departure]:
        """Parse direct TripSearch results so the destination is a served stop."""
        now = now or datetime.now().astimezone()
        products = (result.get("common") or {}).get("prodL") or []
        accepted = {"".join(value.casefold().split()) for value in line_filters}
        parsed: list[Departure] = []
        for connection in result.get("outConL") or []:
            if connection.get("chg", 0) != 0:
                continue
            journeys = [section.get("jny") for section in connection.get("secL") or []
                        if section.get("type") == "JNY" and isinstance(section.get("jny"), dict)]
            if len(journeys) != 1:
                continue
            journey = journeys[0]
            try:
                raw_line = str(products[int(journey["prodX"])]["name"]).strip()
                line = re.split(r"\s*\(", raw_line, maxsplit=1)[0].strip()
            except (KeyError, IndexError, TypeError, ValueError):
                continue
            if "".join(line.casefold().split()) not in accepted:
                continue
            departure = connection.get("dep") or {}
            scheduled, estimated = departure.get("dTimeS"), departure.get("dTimeR")
            minutes = cls._clock_minutes(estimated or scheduled, now)
            if minutes is None:
                continue
            delay = cls._delay_minutes(scheduled, estimated)
            parsed.append(Departure(
                line=line,
                destination=str(journey.get("dirTxt") or "Unknown destination"),
                minutes=minutes,
                realtime=estimated is not None,
                delay_minutes=delay,
            ))
        return sorted(parsed, key=lambda departure: departure.minutes)

    @staticmethod
    def _delay_minutes(scheduled: object, estimated: object) -> int | None:
        scheduled_parts, estimated_parts = _time_value(scheduled), _time_value(estimated)
        if not scheduled_parts or not estimated_parts:
            return None
        scheduled_seconds = scheduled_parts[0] * 3600 + scheduled_parts[1] * 60 + scheduled_parts[2]
        estimated_seconds = estimated_parts[0] * 3600 + estimated_parts[1] * 60 + estimated_parts[2]
        difference = estimated_seconds - scheduled_seconds
        if difference > 12 * 3600:
            difference -= 24 * 3600
        elif difference < -12 * 3600:
            difference += 24 * 3600
        return int(round(difference / 60))

    def get_departures(self, line_filters: set[str], now: datetime | None = None) -> list[Departure]:
        if not line_filters:
            raise ValueError("line_filters must contain at least one train line")
        now = now or datetime.now().astimezone()
        station = self._find_hauptbahnhof()
        result = self._post({
            "meth": "StationBoard",
            "req": {
                "stbLoc": {"lid": station, "type": "S"},
                "date": now.strftime("%Y%m%d"),
                "time": now.strftime("%H%M%S"),
                "type": "DEP",
                "maxJny": 100,
            },
        })
        return self.parse_board(result, line_filters, now)

    def get_route_departures(self, destination: str, line_filters: set[str], now: datetime | None = None) -> list[Departure]:
        """Return direct trains from Wien Hbf that serve the selected station."""
        if not line_filters:
            raise ValueError("line_filters must contain at least one train line")
        now = now or datetime.now().astimezone()
        destination_lid = self._find_station(destination)
        result = self._post({
            "meth": "TripSearch",
            "req": {
                "depLocL": [{"lid": self._find_hauptbahnhof(), "type": "S"}],
                "arrLocL": [{"lid": destination_lid, "type": "S"}],
                "jnyFltrL": [{"type": "PROD", "mode": "INC", "value": "63"}],
                "getPolyline": False,
                "getPasslist": True,
                "outDate": now.strftime("%Y%m%d"),
                "outTime": now.strftime("%H%M%S"),
                "outFrwd": True,
                "numF": 30,
            },
        })
        return self.parse_trips(result, line_filters, now)
