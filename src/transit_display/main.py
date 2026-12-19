import argparse
from .config import load_stations
from .simulator import run

def main():
    parser = argparse.ArgumentParser(description="Vienna public transport departure display")
    parser.add_argument(
        "--lcd-preview",
        action="store_true",
        help="preview the interface at the ELEGOO screen's 320x240 resolution",
    )
    args = parser.parse_args()
    refresh_seconds, stations = load_stations()
    run(stations, refresh_seconds, lcd_preview=args.lcd_preview)

if __name__ == "__main__":
    main()
