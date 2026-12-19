from datetime import datetime

from transit_display.oebb_api import OebbAPI


def test_station_board_filters_configured_lines_and_extracts_live_delay():
    payload = {
        "common": {"prodL": [{"name": "S 80"}, {"name": "REX8"}, {"name": "RJ"}]},
        "jnyL": [
            {"prodX": 0, "dirTxt": "Aspern Nord", "stbStop": {"dTimeS": "100000", "dTimeR": "100300"}},
            {"prodX": 1, "dirTxt": "Bratislava hl.st.", "stbStop": {"dTimeS": "100500"}},
            {"prodX": 2, "dirTxt": "Flughafen Wien", "stbStop": {"dTimeS": "100700"}},
        ],
    }

    departures = OebbAPI.parse_board(
        payload, {"S80", "REX 8"}, now=datetime(2026, 1, 1, 9, 58)
    )

    assert [departure.line for departure in departures] == ["S 80", "REX8"]
    assert departures[0].destination == "Aspern Nord"
    assert departures[0].minutes == 5
    assert departures[0].delay_minutes == 3
    assert departures[0].realtime is True
    assert departures[1].delay_minutes is None
    assert departures[1].realtime is False


def test_station_board_skips_missing_or_unparseable_departure_times():
    payload = {
        "common": {"prodL": [{"name": "IC"}]},
        "jnyL": [
            {"prodX": 0, "dirTxt": "Flughafen Wien", "stbStop": {"dTimeS": None}},
            {"prodX": 0, "dirTxt": "Flughafen Wien", "stbStop": {"dTimeS": "soon"}},
        ],
    }
    assert OebbAPI.parse_board(payload, {"IC"}, now=datetime(2026, 1, 1, 9, 58)) == []


def test_trip_search_keeps_only_direct_trains_that_serve_the_target():
    payload = {
        "common": {"prodL": [{"name": "REX 7 (Zug-Nr. 22777)"}, {"name": "RJX 569"}]},
        "outConL": [
            {"chg": 0, "dep": {"dTimeS": "101000", "dTimeR": "101200"},
             "secL": [{"type": "JNY", "jny": {"prodX": 0, "dirTxt": "Wolfsthal"}}]},
            {"chg": 1, "dep": {"dTimeS": "101500"},
             "secL": [{"type": "JNY", "jny": {"prodX": 1, "dirTxt": "Flughafen Wien"}}]},
        ],
    }

    departures = OebbAPI.parse_trips(payload, {"REX 7"}, now=datetime(2026, 1, 1, 10, 0))

    assert len(departures) == 1
    assert departures[0].line == "REX 7"
    assert departures[0].destination == "Wolfsthal"
    assert departures[0].minutes == 12
    assert departures[0].delay_minutes == 2
