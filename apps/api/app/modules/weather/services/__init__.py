"""Weather module services: cached provider access (forecast, geocoding, hazards, IMD) and DB helpers."""


def round_coord(value: float) -> float:
    """~1 km grid: nearby users share cache entries and upstream requests. -0.0 becomes 0.0."""
    return round(value, 2) + 0.0


def coord_key(lat: float, lon: float) -> str:
    return f"{round_coord(lat):.2f}:{round_coord(lon):.2f}"
