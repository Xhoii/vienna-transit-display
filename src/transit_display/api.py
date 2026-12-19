"""Client and parser for the official Wiener Linien OGD realtime monitor."""
from __future__ import annotations

import json
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from .models import Departure

BASE_URL = "https://www.wienerlinien.at/ogd_realtime/monitor"

class WienerLinienAPI:
    def __init__(self, timeout: float = 15.0):
        self.timeout = timeout

    def _request(self, query: str) -> dict:
        try:
            request = Request(
                f"{BASE_URL}?{query}",
                headers={"Accept": "application/json"},
            )
            with urlopen(request, timeout=self.timeout) as response:
                payload = json.loads(response.read().decode("utf-8"))
        except HTTPError as exc:
            raise RuntimeError(f"Wiener Linien HTTP error {exc.code}") from exc
        except URLError as exc:
            raise RuntimeError(f"Wiener Linien connection failed: {exc.reason}") from exc
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise RuntimeError("Wiener Linien returned invalid JSON") from exc
        if not isinstance(payload, dict):
            raise RuntimeError("Wiener Linien returned an unexpected response")
        message = payload.get("message")
        if isinstance(message, dict) and message.get("messageCode") not in (None, 1):
            code = message.get("messageCode")
            detail = message.get("value") or "Wiener Linien API error"
            raise RuntimeError(f"Wiener Linien API error {code}: {detail}")
        return payload

    def get_monitor(self, stop_id: int) -> dict:
        if not isinstance(stop_id, int) or stop_id <= 0:
            raise ValueError("stop_id must be a positive integer")
        return self._request(urlencode({"stopId": stop_id}))

    def get_monitors(self, stop_ids: list[int]) -> dict:
        """Fetch several platform monitors in one Wiener Linien API request."""
        if not stop_ids or any(not isinstance(stop_id, int) or stop_id <= 0 for stop_id in stop_ids):
            raise ValueError("stop_ids must contain positive integers")
        query = urlencode([("stopId", stop_id) for stop_id in dict.fromkeys(stop_ids)])
        return self._request(query)

    @staticmethod
    def _monitor_departures(monitor: dict, line_filter: str | None = None) -> list[Departure]:
        results: list[Departure] = []
        lines = (monitor.get("lines", []) or []) if isinstance(monitor, dict) else []
        if not isinstance(lines, list):
            return results
        for line in lines:
            if not isinstance(line, dict):
                continue
            line_name = str(line.get("name", "?"))
            if line_filter and line_name.casefold() != line_filter.casefold():
                continue
            destination = str(line.get("towards") or "Unknown destination")
            departures = line.get("departures") or {}
            departure_items = departures.get("departure", []) if isinstance(departures, dict) else []
            if isinstance(departure_items, dict):
                departure_items = [departure_items]
            for item in departure_items:
                if not isinstance(item, dict):
                    continue
                timing = item.get("departureTime") or {}
                if not isinstance(timing, dict):
                    continue
                countdown = timing.get("countdown")
                if countdown is None:
                    continue
                try:
                    minutes = int(countdown)
                except (TypeError, ValueError):
                    continue
                results.append(Departure(
                    line=line_name,
                    destination=destination,
                    minutes=max(0, minutes),
                    realtime=bool(timing.get("timeReal")),
                ))
        return sorted(results, key=lambda d: d.minutes)

    def get_departures(self, stop_id: int, line_filter: str | None = None) -> list[Departure]:
        payload = self.get_monitor(stop_id)
        data = payload.get("data") or {}
        monitors = data.get("monitors", []) if isinstance(data, dict) else []
        if not isinstance(monitors, list):
            raise RuntimeError("Wiener Linien returned an invalid monitor list")
        results: list[Departure] = []
        for monitor in monitors:
            results.extend(self._monitor_departures(monitor, line_filter))
        return sorted(results, key=lambda d: d.minutes)

    def get_departures_for_stops(self, stop_ids: list[int]) -> dict[int, list[Departure]]:
        """Return departures keyed by RBL ID from one batched monitor request."""
        ids = list(dict.fromkeys(stop_ids))
        payload = self.get_monitors(ids)
        data = payload.get("data") or {}
        monitors = data.get("monitors", []) if isinstance(data, dict) else []
        if not isinstance(monitors, list):
            raise RuntimeError("Wiener Linien returned an invalid monitor list")
        results = {stop_id: [] for stop_id in ids}
        for monitor in monitors:
            try:
                stop_id = int(monitor["locationStop"]["properties"]["attributes"]["rbl"])
            except (KeyError, TypeError, ValueError):
                continue
            if stop_id in results:
                results[stop_id] = self._monitor_departures(monitor)
        return results
