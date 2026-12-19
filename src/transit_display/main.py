from .config import load_stations
from .simulator import run

def main():
    refresh_seconds, stations = load_stations()
    run(stations, refresh_seconds)

if __name__ == "__main__":
    main()
