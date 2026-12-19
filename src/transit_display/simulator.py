from __future__ import annotations
import tkinter as tk
import threading
from .api import WienerLinienAPI
from .gtfs_updater import GtfsUpdater
from .models import Departure, Station
from .oebb_api import OebbAPI
from .oebb_gtfs_updater import OebbGtfsUpdater
from .rail_timetable import OfflineRailTimetable
from .timetable import OfflineTimetable

class TransitSimulator:
    """Horizontal arrows switch stop/line choices; vertical arrows switch their directions."""
    def __init__(self, root: tk.Tk, stations: list[Station], refresh_seconds: int = 30,
                 lcd_preview: bool = False):
        self.root = root
        self.stations = stations
        self.lcd_preview = lcd_preview
        self.station_groups: dict[str, list[int]] = {}
        for index, station in enumerate(stations):
            group = station.navigation_group or station.name
            self.station_groups.setdefault(group, []).append(index)
        self.group_names = list(self.station_groups)
        self.group_index = 0
        self.direction_index = 0
        self.refresh_seconds = refresh_seconds
        self.api = WienerLinienAPI()
        self.oebb_api = OebbAPI()
        try:
            self.timetable = OfflineTimetable()
            self.timetable_error = None
        except (OSError, ValueError) as exc:
            self.timetable = None
            self.timetable_error = str(exc)
        self.api_offline = False
        self.loading = False
        self.request_generation = 0
        self.refresh_after_id = None
        self.departures_by_stop: dict[int, list[Departure]] = {}
        self.rail_departures_by_group: dict[str, list[Departure]] = {}
        self.wl_api_error: str | None = None
        self.oebb_api_error: str | None = None
        self.departures: list[Departure] = []
        self.gtfs_updater = GtfsUpdater()
        self.oebb_gtfs_updater = OebbGtfsUpdater()
        try:
            self.rail_timetable = OfflineRailTimetable()
            self.rail_timetable_error = None
        except (OSError, ValueError) as exc:
            self.rail_timetable = None
            self.rail_timetable_error = str(exc)
        self.root.title("Vienna Transit Display")
        self.root.geometry("320x240" if lcd_preview else "480x320")
        self.root.configure(bg="#101820")
        self.root.resizable(False, False)

        if lcd_preview:
            self.header = tk.Label(root, text="WIEN TRANSIT", bg="#101820",
                                   fg="#ffffff", font=("Segoe UI", 10, "bold"))
            self.header.pack(pady=(4, 1))
        else:
            self.header = tk.Label(root, text="WIEN TRANSIT", bg="#101820",
                                   fg="#ffffff", font=("Segoe UI", 13, "bold"))
            self.header.pack(pady=(12, 4))
        self.station_label = tk.Label(root, bg="#101820", fg="#00d4aa",
                                      font=("Segoe UI", 13 if lcd_preview else 16, "bold"),
                                      wraplength=300 if lcd_preview else 440, justify="center")
        self.station_label.pack(pady=(1, 2) if lcd_preview else 5)
        self.status = tk.Label(root, text="",
                               bg="#101820", fg="#f0b35a",
                               font=("Segoe UI", 8 if lcd_preview else 9, "bold"))
        self.status.pack(pady=(0, 1) if lcd_preview else 0)
        self.rows = tk.Frame(root, bg="#101820")
        self.rows.pack(fill="both", expand=True,
                       padx=8 if lcd_preview else 18, pady=4 if lcd_preview else 10)
        footer_text = ("← → stops   ↑ ↓ direction" if lcd_preview
                       else "← / → station    ↑ / ↓ direction    Esc quit")
        self.footer = tk.Label(root, text=footer_text,
                               bg="#101820", fg="#aab4be",
                               font=("Segoe UI", 8 if lcd_preview else 9))
        self.footer.pack(pady=(0, 3) if lcd_preview else (0, 10))
        root.bind("<Right>", self.next_station)
        root.bind("<Left>", self.previous_station)
        root.bind("<Down>", self.next_direction)
        root.bind("<Up>", self.previous_direction)
        root.bind("<Escape>", lambda _event: root.destroy())
        self.render()
        self.refresh()
        self.root.after(5000, self.check_gtfs_update)
        self.root.after(5000, self.check_rail_gtfs_update)

    @property
    def index(self) -> int:
        group = self.group_names[self.group_index]
        return self.station_groups[group][self.direction_index]

    def select_current(self):
        station = self.stations[self.index]
        if station.provider == "oebb":
            self.station_label.config(text=f"{station.transport}  ·  {station.name}")
            self.departures = self.rail_departures_by_group.get(station.navigation_group or station.name, [])
            if self.oebb_api_error:
                self.show_rail_timetable(station, self.oebb_api_error)
            elif self.loading and not self.rail_departures_by_group:
                self.status.config(text="UPDATING ÖBB DEPARTURES…", fg="#f0b35a")
                self.show_message("Waiting for the shared departure update")
            else:
                self.status.config(text="ÖBB LIVE DEPARTURES · AUTO REFRESH", fg="#00d4aa")
                if self.departures:
                    self.render_rows(self.departures[:2])
                else:
                    self.show_message("No matching train departures returned")
            return
        self.departures = self.departures_by_stop.get(station.stop_id, []) if station.stop_id else []
        self.render()
        if station.stop_id is None:
            self.status.config(text="STOP ID NOT CONFIGURED · NO LIVE DATA", fg="#f0b35a")
            self.show_message("Configure a verified Wiener Linien platform ID")
        elif self.api_offline:
            self.show_timetable_departures(station)
        elif station.stop_id in self.departures_by_stop:
            self.status.config(text="WIENER LINIEN DATA · AUTO REFRESH", fg="#00d4aa")
            if self.departures:
                self.render_rows(self.departures[:2])
            else:
                self.show_message("No upcoming departures returned")
        elif self.loading:
            self.status.config(text="UPDATING ALL STOPS…", fg="#f0b35a")
            self.show_message("Waiting for the shared departure update")
        else:
            self.status.config(text="WAITING FOR NEXT UPDATE", fg="#f0b35a")
            self.show_message("Departures refresh automatically")

    def next_station(self, _event=None):
        self.group_index = (self.group_index + 1) % len(self.group_names)
        self.direction_index = 0
        self.select_current()

    def previous_station(self, _event=None):
        self.group_index = (self.group_index - 1) % len(self.group_names)
        self.direction_index = 0
        self.select_current()

    def next_direction(self, _event=None):
        group = self.group_names[self.group_index]
        self.direction_index = (self.direction_index + 1) % len(self.station_groups[group])
        self.select_current()

    def previous_direction(self, _event=None):
        group = self.group_names[self.group_index]
        self.direction_index = (self.direction_index - 1) % len(self.station_groups[group])
        self.select_current()

    def refresh(self):
        if self.loading:
            return
        stop_ids = sorted({station.stop_id for station in self.stations if station.stop_id is not None})
        rail_stations = [station for station in self.stations if station.provider == "oebb"]
        if not stop_ids and not rail_stations:
            self.status.config(text="STOP IDs NOT CONFIGURED · NO LIVE DATA", fg="#f0b35a")
            self.show_message("Configure verified Wiener Linien platform IDs")
            self.schedule_refresh()
            return
        self.loading = True
        self.request_generation += 1
        generation = self.request_generation
        self.status.config(text="UPDATING ALL STOPS…", fg="#f0b35a")
        def fetch():
            wl_result = {}
            wl_error = None
            rail_result: dict[str, list[Departure]] = {}
            rail_error = None
            try:
                if stop_ids:
                    wl_result = self.api.get_departures_for_stops(stop_ids)
            except (OSError, RuntimeError, ValueError) as exc:
                wl_error = str(exc)
            if rail_stations:
                try:
                    board_stations = [item for item in rail_stations if not item.destination_station]
                    filters = {line for item in board_stations for line in item.line_filters}
                    rail_list = self.oebb_api.get_departures(filters) if filters else []
                    for item in rail_stations:
                        group = item.navigation_group or item.name
                        if item.destination_station:
                            rail_result[group] = self.oebb_api.get_route_departures(
                                item.destination_station, set(item.line_filters)
                            )
                            continue
                        allowed = {"".join(line.casefold().split()) for line in item.line_filters}
                        direction_filters = item.destination_filters or {}
                        matches = []
                        for departure in rail_list:
                            normalized_line = "".join(departure.line.casefold().split())
                            if normalized_line not in allowed:
                                continue
                            needles = next((values for line, values in direction_filters.items()
                                            if "".join(line.casefold().split()) == normalized_line), ())
                            if not needles or any(needle.casefold() in departure.destination.casefold()
                                                  for needle in needles):
                                matches.append(departure)
                        rail_result[group] = matches
                except (OSError, RuntimeError, ValueError) as exc:
                    rail_error = str(exc)
            try:
                self.root.after(0, lambda: self.update_departures(wl_result, rail_result, wl_error, rail_error, generation))
            except tk.TclError:
                pass
        threading.Thread(target=fetch, daemon=True).start()

    def update_departures(self, departures_by_stop: dict[int, list[Departure]], rail_departures: dict[str, list[Departure]],
                          wl_error: str | None, rail_error: str | None, generation: int):
        if generation != self.request_generation:
            return
        self.loading = False
        if wl_error is None:
            self.departures_by_stop = departures_by_stop
            self.api_offline = False
        else:
            self.api_offline = True
        if rail_error is None:
            self.rail_departures_by_group = rail_departures
        self.wl_api_error = wl_error
        self.oebb_api_error = rail_error
        station = self.stations[self.index]
        if station.provider == "oebb":
            self.station_label.config(text=f"{station.transport}  ·  {station.name}")
            self.departures = self.rail_departures_by_group.get(station.navigation_group or station.name, [])
            if rail_error:
                self.show_rail_timetable(station, rail_error)
            else:
                self.status.config(text="ÖBB LIVE DEPARTURES · AUTO REFRESH", fg="#00d4aa")
                if self.departures:
                    self.render_rows(self.departures[:2])
                else:
                    self.show_message("No matching train departures returned")
            self.schedule_refresh()
            return
        if station.stop_id is None:
            self.departures = []
            self.status.config(text="STOP ID NOT CONFIGURED · NO LIVE DATA", fg="#f0b35a")
            self.show_message("Configure a verified Wiener Linien platform ID")
        elif wl_error:
            self.show_timetable_departures(station, wl_error)
        else:
            self.departures = departures_by_stop.get(station.stop_id, [])
            self.status.config(text="WIENER LINIEN DATA · AUTO REFRESH", fg="#00d4aa")
            if self.departures:
                self.render_rows(self.departures[:2])
            else:
                self.show_message("No upcoming departures returned")
        self.schedule_refresh()

    def schedule_refresh(self):
        if self.refresh_after_id is not None:
            self.root.after_cancel(self.refresh_after_id)
        self.refresh_after_id = self.root.after(self.refresh_seconds * 1000, self.refresh)

    def check_gtfs_update(self):
        if not self.gtfs_updater.is_due():
            self.root.after(24 * 60 * 60 * 1000, self.check_gtfs_update)
            return

        def update_feed():
            try:
                updated = self.gtfs_updater.refresh_if_due()
                error = None
            except Exception as exc:
                updated = False
                error = str(exc)
            try:
                self.root.after(0, lambda: self.finish_gtfs_update(updated, error))
            except tk.TclError:
                pass

        threading.Thread(target=update_feed, daemon=True).start()

    def finish_gtfs_update(self, updated: bool, error: str | None):
        if updated:
            try:
                self.timetable = OfflineTimetable()
                self.timetable_error = None
                if self.api_offline:
                    self.show_timetable_departures(self.stations[self.index])
            except (OSError, ValueError) as exc:
                self.timetable = None
                self.timetable_error = str(exc)
        elif error:
            # Keep the existing snapshot; a failed refresh must not disrupt live departures.
            self.timetable_error = error
        self.root.after(24 * 60 * 60 * 1000, self.check_gtfs_update)

    def check_rail_gtfs_update(self):
        if not self.oebb_gtfs_updater.is_due():
            self.root.after(24 * 60 * 60 * 1000, self.check_rail_gtfs_update)
            return

        def update_feed():
            try:
                updated = self.oebb_gtfs_updater.refresh_if_due()
                error = None
            except Exception as exc:
                updated = False
                error = str(exc)
            try:
                self.root.after(0, lambda: self.finish_rail_gtfs_update(updated, error))
            except tk.TclError:
                pass

        threading.Thread(target=update_feed, daemon=True).start()

    def finish_rail_gtfs_update(self, updated: bool, error: str | None):
        if updated:
            try:
                self.rail_timetable = OfflineRailTimetable()
                self.rail_timetable_error = None
                station = self.stations[self.index]
                if station.provider == "oebb" and self.oebb_api_error:
                    self.show_rail_timetable(station, self.oebb_api_error)
            except (OSError, ValueError) as exc:
                self.rail_timetable = None
                self.rail_timetable_error = str(exc)
        elif error:
            self.rail_timetable_error = error
        self.root.after(24 * 60 * 60 * 1000, self.check_rail_gtfs_update)

    def update_error(self, message: str, generation: int):
        if generation != self.request_generation:
            return
        self.loading = False
        station = self.stations[self.index]
        self.api_offline = True
        if station.stop_id is None:
            self.status.config(text="STOP ID NOT CONFIGURED · NO LIVE DATA", fg="#f0b35a")
            self.show_message("Configure a verified Wiener Linien platform ID")
        else:
            self.show_timetable_departures(station, message)
        self.schedule_refresh()

    def show_timetable_departures(self, station: Station, api_error: str | None = None):
        if self.timetable is None:
            self.status.config(text="API OFFLINE · TIMETABLE UNAVAILABLE", fg="#ff7b72")
            detail = self.timetable_error or "Offline timetable could not be loaded"
            if api_error:
                detail = f"{api_error}; {detail}"
            self.show_message(detail[:85])
            return
        try:
            self.departures = self.timetable.get_departures(station.stop_id)
        except (OSError, ValueError, KeyError) as exc:
            self.status.config(text="API OFFLINE · TIMETABLE UNAVAILABLE", fg="#ff7b72")
            detail = f"{api_error}; {exc}" if api_error else str(exc)
            self.show_message(detail[:85])
            return
        self.status.config(text="TIMETABLE · API OFFLINE", fg="#f0b35a")
        if self.departures:
            self.render_rows(self.departures[:2])
        else:
            self.show_message("No scheduled departures in the next 70 minutes")

    def show_rail_timetable(self, station: Station, api_error: str | None = None):
        if self.rail_timetable is None:
            self.status.config(text="ÖBB OFFLINE · NO TIMETABLE", fg="#ff7b72")
            self.show_message("No saved train timetable yet; Scotty will retry automatically")
            return
        group = station.navigation_group or station.name
        try:
            self.departures = self.rail_timetable.get_departures(group)
        except (OSError, ValueError, KeyError) as exc:
            self.status.config(text="ÖBB OFFLINE · NO TIMETABLE", fg="#ff7b72")
            self.show_message(f"{str(exc)[:75]} · Scotty will retry")
            return
        self.status.config(text="TIMETABLE · ÖBB API OFFLINE", fg="#f0b35a")
        if self.departures:
            self.render_rows(self.departures[:2])
        else:
            self.show_message("No scheduled trains in the next 70 minutes")

    def show_message(self, message: str):
        for child in self.rows.winfo_children():
            child.destroy()
        tk.Label(self.rows, text=message, bg="#101820", fg="#aab4be",
                 font=("Segoe UI", 9 if self.lcd_preview else 11),
                 wraplength=290 if self.lcd_preview else 420).pack(
                     pady=10 if self.lcd_preview else 25)

    def render(self):
        station = self.stations[self.index]
        self.station_label.config(text=f"{station.transport}  ·  {station.name}")
        for child in self.rows.winfo_children():
            child.destroy()
        if station.provider == "oebb":
            self.departures = self.rail_departures_by_group.get(station.navigation_group or station.name, [])
            if self.departures:
                self.render_rows(self.departures[:2])
        elif station.stop_id is None:
            self.show_message("No simulated data is shown")
        elif self.departures:
            self.render_rows(self.departures[:2])

    def render_rows(self, departures: list[Departure]):
        for child in self.rows.winfo_children():
            child.destroy()
        for dep in departures:
            row = tk.Frame(self.rows, bg="#1c2a35")
            row.pack(fill="x", pady=2 if self.lcd_preview else 4)
            tk.Label(row, text=dep.line, width=5, bg="#6946a5", fg="white",
                     font=("Segoe UI", 10 if self.lcd_preview else 14, "bold")).pack(
                         side="left", padx=4 if self.lcd_preview else 8,
                         pady=4 if self.lcd_preview else 7)
            tk.Label(row, text=dep.destination, bg="#1c2a35", fg="white",
                     font=("Segoe UI", 9 if self.lcd_preview else 12),
                     wraplength=135 if self.lcd_preview else 0,
                     justify="left").pack(side="left", padx=4 if self.lcd_preview else 8)
            right = tk.Frame(row, bg="#1c2a35")
            right.pack(side="right", padx=4 if self.lcd_preview else 10)
            countdown = f"~{dep.minutes} min" if dep.realtime else f"{dep.minutes} min"
            tk.Label(right, text=countdown, bg="#1c2a35", fg="#00d4aa",
                     font=("Segoe UI", 11 if self.lcd_preview else 14, "bold")).pack(anchor="e")
            if dep.delay_minutes is not None:
                delay = "on time" if dep.delay_minutes == 0 else f"{dep.delay_minutes:+d} min"
                tk.Label(right, text=delay, bg="#1c2a35", fg="#f0b35a",
                         font=("Segoe UI", 7 if self.lcd_preview else 8, "bold")).pack(anchor="e")

def run(stations: list[Station], refresh_seconds: int = 30, lcd_preview: bool = False):
    root = tk.Tk()
    TransitSimulator(root, stations, refresh_seconds, lcd_preview)
    root.mainloop()
