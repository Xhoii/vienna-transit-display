from dataclasses import dataclass

@dataclass(frozen=True)
class Departure:
    line: str
    destination: str
    minutes: int
    realtime: bool = False
    delay_minutes: int | None = None

@dataclass(frozen=True)
class Station:
    name: str
    transport: str
    stop_id: int | None = None
    line_filter: str | None = None
    navigation_group: str | None = None
    provider: str = "wiener_linien"
    line_filters: tuple[str, ...] = ()
    destination_station: str | None = None
    destination_filters: dict[str, tuple[str, ...]] | None = None
