# Vienna Transit Display

A Raspberry Pi 3 public-transport departure display for Vienna, developed on Windows first.

## Current status
- Tkinter desktop display with keyboard station navigation.
- Wiener Linien OGD monitor for local configured platforms, plus two configurable ÖBB train boards.
- One batched API request refreshes all configured platforms every 30 seconds; arrow navigation uses cached departures and does not request the API.
- If the live API is unavailable, the display calculates the next two departures from a local GTFS timetable and marks them `TIMETABLE · API OFFLINE`.
- If ÖBB Scotty is unavailable and a local ÖBB GTFS snapshot exists, train views show the next two scheduled trains and mark them `TIMETABLE · ÖBB API OFFLINE`.
- ÖBB boards show the next S80 toward Aspern Nord and REX 8 toward Bratislava, both serving Simmering / Stadlau, plus direct IC / REX 7 / RJ / RJX trips to Flughafen Wien. Train delay values are shown when Scotty supplies them.
- ELEGOO shield and gamepad integration are not implemented or hardware tested.

## Requirements
- Python 3.11+
- Windows, macOS or Linux for development
- Raspberry Pi OS for eventual deployment

## Windows setup (PowerShell)
```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
if (-not (Test-Path config/stations.json)) { Copy-Item config/stations.example.json config/stations.json }
$env:PYTHONPATH = "src"
python -m transit_display.main
```
Edit `config/stations.json` with your own stops and IDs. This personal file is ignored by Git; commit only `config/stations.example.json`. The example train entry is a placeholder; add your preferred ÖBB line groups locally with `provider: "oebb"` and `line_filters`.

To preview the ELEGOO screen's 320×240 layout on Windows, run:
```powershell
python -m transit_display.main --lcd-preview
```
This changes the desktop window and compact layout only; it does not enable or verify the physical TFT.

## Tests
```powershell
python -m pip install pytest
$env:PYTHONPATH = "src"
pytest
```

## Data source
Wiener Linien Open Data monitor (provides real-time estimates where available and scheduled times otherwise). The app sends one `stopId` query parameter per configured platform in each batch request.

The API expects a platform (Haltepunkt/RBL) ID. The configured IDs were matched against Wiener Linien's official OGD reference data and checked against the live monitor. Stop configuration is in `config/stations.json`.

ÖBB train departures use the HAFAS endpoint currently used by Scotty at `https://fahrplan.oebb.at/bin/mgate.exe`. It is not a documented public API and may change without notice. The app queries the verified Wien Hbf railway station entry, then polls its station board on the same refresh interval. Airport departures use direct-trip searches to Flughafen Wien Bahnhof, so unrelated trains on those lines are excluded. When realtime estimates are supplied, the display shows the estimated countdown and the difference from the scheduled time. When the live endpoint is unavailable, the app uses the local ÖBB GTFS schedule if it has been built.

## Offline timetable
`data/offline_timetable.json` contains the scheduled trips for your configured platforms, extracted from Wiener Linien's GTFS feed. It is used only when the live API request fails. It cannot include delays, cancellations, or other real-time changes. This personalized cache is ignored by Git; each user generates a local copy after setting up their own station config.

After cloning, create your local station config from the example, then fill in each configured station:

- `stop_id`: Wiener Linien's platform RBL ID used by the live API.
- `timetable_stop_id`: the matching `stop_id` value from GTFS `stops.txt`. Select the GTFS platform for that location; the builder checks its line and destination against `line_filter` and the destination after `→` in `name`.

Download the official feed and build the scoped cache:
```powershell
New-Item -ItemType Directory -Force data | Out-Null
Invoke-WebRequest "https://www.wienerlinien.at/ogd_realtime/doku/ogd/gtfs/gtfs.zip" -OutFile data/wienerlinien-gtfs.zip
python tools/build_offline_timetable.py
```
The builder reads `config/stations.json` and the downloaded zip, then writes `data/offline_timetable.json`. Keep both generated files local; they are ignored by Git. The generated JSON contains only the stops configured on that computer.

When the app is running and has internet access, it checks the GTFS snapshot age daily and downloads the official feed if the snapshot is at least 30 days old or past its validity end. It rebuilds the private cache in the background, keeps the previous cache if an update fails, and retries the next day. A full feed download is about 36 MB. The current snapshot is valid through **2027-12-11**. The builder needs only Python's standard library. The display uses the computer's local date/time; set the Raspberry Pi timezone to `Europe/Vienna` for correct scheduled countdowns.

## Offline train timetable
ÖBB train screens have a separate private cache, `data/offline_rail_timetable.json`, built from the official ÖBB GTFS feed. The builder keeps only trains from Wien Hbf that serve the configured route targets; it does not place the full feed or your station choices in Git. Its monthly updater checks the current resource link on the [ÖBB GTFS page](https://data.oebb.at/de/datensaetze~soll-fahrplan-gtfs~), downloads the current schedule when due, rebuilds the compact cache, and retains the previous cache if an update fails. The current ÖBB feed is a static schedule for a timetable period, not a live delay feed; the ÖBB page lists its update frequency as yearly.

ÖBB requires confirming its data-use terms before downloading. After reviewing and accepting those terms on the ÖBB GTFS page, set `oebb_gtfs_terms_accepted` to `true` in your local, Git-ignored `config/stations.json`. It defaults to `false`; the app will not download the feed until you change it. You can also download the ZIP yourself to `data/oebb-gtfs.zip` and build once with `python tools/build_offline_rail_timetable.py`. The generated ZIP and schedule cache are ignored by Git. Scheduled fallback departures have no delay data.

## Controls
- Left / Right: previous / next stop and line choice
- Up / Down: switch travel direction for the current stop and line
- Escape: quit

When a station has no configured ID, the app shows that no live data is available; it no longer displays simulated departures. The gamepad is not currently supported.

## Raspberry Pi and display hardware
The ELEGOO 2.8-inch TFT shield is an Arduino Uno style shield with an 8-bit parallel interface. It does not plug directly into the Pi's 40-pin header. Do not wire it to the Pi based on the Arduino pin labels: identify the exact board revision, connector signals, voltage translation, and a safe Pi wiring/interface plan first. No LCD pin mapping or Pi hardware support is currently implemented.

The current Pi image is RetroPie. This application has not been installed or tested there. A Raspberry Pi OS environment will likely be the simplest target for the Tkinter desktop app; the Pi deployment steps and gamepad/display integration remain to be verified on the actual device.
