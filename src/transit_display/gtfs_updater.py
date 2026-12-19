"""Monthly refresh of the private, scoped offline timetable cache."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from urllib.request import Request, urlopen

from .timetable import DEFAULT_TIMETABLE, PROJECT_ROOT

FEED_URL = "https://www.wienerlinien.at/ogd_realtime/doku/ogd/gtfs/gtfs.zip"
CONFIG_PATH = PROJECT_ROOT / "config" / "stations.json"
BUILDER_PATH = PROJECT_ROOT / "tools" / "build_offline_timetable.py"
DATA_DIR = PROJECT_ROOT / "data"
DOWNLOAD_PATH = DATA_DIR / "wienerlinien-gtfs.zip"
NEXT_TIMETABLE_PATH = DATA_DIR / ".offline_timetable.next.json"
UPDATE_STATE_PATH = DATA_DIR / "gtfs_update_state.json"
UPDATE_INTERVAL = timedelta(days=30)
RETRY_INTERVAL = timedelta(days=1)


class GtfsUpdater:
    """Download and rebuild locally once per month, without interrupting display."""

    def __init__(self):
        self._running = False

    def is_due(self, now: datetime | None = None) -> bool:
        now = now or datetime.now().astimezone()
        try:
            config = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
            configured = [station for station in config["stations"] if station.get("stop_id") is not None]
            if not configured or any(not station.get("timetable_stop_id") for station in configured):
                return False
        except (OSError, KeyError, TypeError, json.JSONDecodeError):
            return False

        if UPDATE_STATE_PATH.exists():
            try:
                state = json.loads(UPDATE_STATE_PATH.read_text(encoding="utf-8"))
                last_attempt = datetime.fromisoformat(state["last_attempt"])
                if last_attempt.tzinfo is None:
                    last_attempt = last_attempt.astimezone()
                if now - last_attempt < RETRY_INTERVAL:
                    return False
            except (OSError, KeyError, TypeError, ValueError, json.JSONDecodeError):
                pass

        if not DEFAULT_TIMETABLE.exists():
            return True
        try:
            snapshot = json.loads(DEFAULT_TIMETABLE.read_text(encoding="utf-8"))
            generated_at = datetime.fromisoformat(snapshot["generated_at"])
            if generated_at.tzinfo is None:
                generated_at = generated_at.astimezone()
            if now - generated_at >= UPDATE_INTERVAL:
                return True
            valid_to = date.fromisoformat(
                f"{snapshot['valid_to'][:4]}-{snapshot['valid_to'][4:6]}-{snapshot['valid_to'][6:8]}"
            )
            if now.date() >= valid_to:
                return True
        except (OSError, KeyError, TypeError, ValueError, json.JSONDecodeError):
            return True
        return False

    def refresh_if_due(self) -> bool:
        if self._running or not self.is_due():
            return False
        self._running = True
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        state = {"last_attempt": datetime.now().astimezone().isoformat(timespec="seconds")}
        try:
            UPDATE_STATE_PATH.write_text(json.dumps(state), encoding="utf-8")
            request = Request(FEED_URL, headers={"Accept": "application/zip"})
            with urlopen(request, timeout=120) as response, DOWNLOAD_PATH.open("wb") as target:
                while True:
                    chunk = response.read(1024 * 1024)
                    if not chunk:
                        break
                    target.write(chunk)
            result = subprocess.run(
                [sys.executable, str(BUILDER_PATH), str(DOWNLOAD_PATH), str(NEXT_TIMETABLE_PATH)],
                check=True,
                capture_output=True,
                text=True,
                timeout=600,
                cwd=PROJECT_ROOT,
            )
            new_snapshot = json.loads(NEXT_TIMETABLE_PATH.read_text(encoding="utf-8"))
            config = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
            expected = {str(item["stop_id"]) for item in config["stations"] if item.get("stop_id") is not None}
            if not expected.issubset(new_snapshot.get("platforms", {})):
                raise RuntimeError("Updated timetable is missing configured platforms")
            os.replace(NEXT_TIMETABLE_PATH, DEFAULT_TIMETABLE)
            state["last_success"] = datetime.now().astimezone().isoformat(timespec="seconds")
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
