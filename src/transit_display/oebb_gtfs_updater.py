"""Monthly refresh of the private, scoped ÖBB GTFS fallback cache."""
from __future__ import annotations

import html
import json
import os
import re
import subprocess
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from urllib.request import Request, urlopen

from .rail_timetable import DEFAULT_RAIL_TIMETABLE, PROJECT_ROOT

FEED_PAGE_URL = "https://data.oebb.at/de/datensaetze~soll-fahrplan-gtfs~"
CONFIG_PATH = PROJECT_ROOT / "config" / "stations.json"
BUILDER_PATH = PROJECT_ROOT / "tools" / "build_offline_rail_timetable.py"
DATA_DIR = PROJECT_ROOT / "data"
DOWNLOAD_PATH = DATA_DIR / "oebb-gtfs.zip"
NEXT_TIMETABLE_PATH = DATA_DIR / ".offline_rail_timetable.next.json"
UPDATE_STATE_PATH = DATA_DIR / "oebb_gtfs_update_state.json"
UPDATE_INTERVAL = timedelta(days=30)
RETRY_INTERVAL = timedelta(days=1)


class OebbGtfsUpdater:
    def __init__(self):
        self._running = False

    @staticmethod
    def _configuration():
        return json.loads(CONFIG_PATH.read_text(encoding="utf-8"))

    def is_due(self, now: datetime | None = None) -> bool:
        now = now or datetime.now().astimezone()
        try:
            config = self._configuration()
            if not config.get("oebb_gtfs_terms_accepted"):
                return False
            if not any(item.get("provider") == "oebb" for item in config.get("stations", [])):
                return False
        except (OSError, ValueError, TypeError, json.JSONDecodeError):
            return False

        state = {}
        try:
            state = json.loads(UPDATE_STATE_PATH.read_text(encoding="utf-8"))
            last_attempt = datetime.fromisoformat(state["last_attempt"])
            if last_attempt.tzinfo is None:
                last_attempt = last_attempt.astimezone()
            if now - last_attempt < RETRY_INTERVAL:
                return False
        except (OSError, KeyError, TypeError, ValueError, json.JSONDecodeError):
            pass

        if not DEFAULT_RAIL_TIMETABLE.exists():
            return True
        try:
            snapshot = json.loads(DEFAULT_RAIL_TIMETABLE.read_text(encoding="utf-8"))
            generated_at = datetime.fromisoformat(snapshot["generated_at"])
            if generated_at.tzinfo is None:
                generated_at = generated_at.astimezone()
            valid_to = datetime.strptime(snapshot["valid_to"], "%Y%m%d").date()
            if now.date() >= valid_to:
                return True
            last_check_text = state.get("last_check")
            if not last_check_text:
                return True
            last_check = datetime.fromisoformat(last_check_text)
            if last_check.tzinfo is None:
                last_check = last_check.astimezone()
            return now - last_check >= UPDATE_INTERVAL
        except (OSError, KeyError, TypeError, ValueError, json.JSONDecodeError):
            return True

    @staticmethod
    def _current_feed_url() -> str:
        request = Request(FEED_PAGE_URL, headers={"Accept": "text/html"})
        with urlopen(request, timeout=30) as response:
            page = response.read().decode("utf-8", "replace")
        match = re.search(r'data-download=["\']([^"\']+\.zip)["\']', page, re.IGNORECASE)
        if not match:
            raise RuntimeError("ÖBB GTFS page did not expose a feed download URL")
        return html.unescape(match.group(1))

    def refresh_if_due(self) -> bool:
        if self._running or not self.is_due():
            return False
        self._running = True
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        previous_state = {}
        try:
            previous_state = json.loads(UPDATE_STATE_PATH.read_text(encoding="utf-8"))
        except (OSError, ValueError, json.JSONDecodeError):
            pass
        state = {"last_attempt": datetime.now().astimezone().isoformat(timespec="seconds")}
        try:
            UPDATE_STATE_PATH.write_text(json.dumps(state), encoding="utf-8")
            feed_url = self._current_feed_url()
            metadata_request = Request(feed_url, method="HEAD")
            with urlopen(metadata_request, timeout=30) as response:
                last_modified = response.headers.get("Last-Modified")
                content_length = response.headers.get("Content-Length")
            snapshot_exists = DEFAULT_RAIL_TIMETABLE.exists()
            if (snapshot_exists and last_modified
                    and previous_state.get("feed_last_modified") == last_modified
                    and previous_state.get("feed_url") == feed_url):
                state.update({"last_check": datetime.now().astimezone().isoformat(timespec="seconds"),
                              "feed_last_modified": last_modified, "feed_url": feed_url,
                              "feed_size_bytes": int(content_length) if content_length and content_length.isdigit() else None})
                UPDATE_STATE_PATH.write_text(json.dumps(state), encoding="utf-8")
                return False

            request = Request(feed_url, headers={"Accept": "application/zip"})
            with urlopen(request, timeout=120) as response, DOWNLOAD_PATH.open("wb") as target:
                while True:
                    chunk = response.read(1024 * 1024)
                    if not chunk:
                        break
                    target.write(chunk)
            result = subprocess.run(
                [sys.executable, str(BUILDER_PATH), str(DOWNLOAD_PATH), str(NEXT_TIMETABLE_PATH), str(CONFIG_PATH)],
                check=True, capture_output=True, text=True, timeout=900, cwd=PROJECT_ROOT,
            )
            new_snapshot = json.loads(NEXT_TIMETABLE_PATH.read_text(encoding="utf-8"))
            config = self._configuration()
            expected = {item.get("navigation_group") or item["name"]
                        for item in config["stations"] if item.get("provider") == "oebb"}
            if not expected.issubset(new_snapshot.get("groups", {})):
                raise RuntimeError("Updated ÖBB timetable is missing a configured train view")
            if datetime.strptime(new_snapshot["valid_to"], "%Y%m%d").date() <= datetime.now().date():
                raise RuntimeError("ÖBB returned a GTFS feed that has already expired")
            os.replace(NEXT_TIMETABLE_PATH, DEFAULT_RAIL_TIMETABLE)
            state["last_success"] = datetime.now().astimezone().isoformat(timespec="seconds")
            state["last_check"] = state["last_success"]
            state["feed_url"] = feed_url
            state["feed_last_modified"] = last_modified
            state["feed_size_bytes"] = int(content_length) if content_length and content_length.isdigit() else None
            state["builder_output"] = result.stdout.strip()
            UPDATE_STATE_PATH.write_text(json.dumps(state), encoding="utf-8")
            return True
        finally:
            self._running = False
            for path in (DOWNLOAD_PATH, NEXT_TIMETABLE_PATH):
                try:
                    path.unlink(missing_ok=True)
                except OSError:
                    pass
