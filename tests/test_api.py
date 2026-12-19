from transit_display.api import WienerLinienAPI

def test_parser_extracts_and_sorts_departures():
    api = WienerLinienAPI()
    payload = {"data": {"monitors": [{"lines": [
        {"name": "D", "towards": "Absberggasse", "departures": {"departure": [
            {"departureTime": {"countdown": 8, "timeReal": "2026-01-01T10:08:00+0100"}},
            {"departureTime": {"countdown": 2, "timeReal": None}}
        ]}}
    ]}]}}
    api.get_monitor = lambda _stop_id: payload
    departures = api.get_departures(123)
    assert [d.minutes for d in departures] == [2, 8]
    assert departures[1].line == "D"

def test_parser_filters_line():
    api = WienerLinienAPI()
    payload = {"data": {"monitors": [{"lines": [
        {"name": "D", "towards": "A", "departures": {"departure": [{"departureTime": {"countdown": 2}}]}},
        {"name": "U1", "towards": "B", "departures": {"departure": [{"departureTime": {"countdown": 3}}]}}
    ]}]}}
    api.get_monitor = lambda _stop_id: payload
    assert [d.line for d in api.get_departures(123, "U1")] == ["U1"]
