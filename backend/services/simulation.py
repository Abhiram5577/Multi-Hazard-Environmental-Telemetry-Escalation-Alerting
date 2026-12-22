"""Synthetic routine telemetry for the local educational demonstration."""
from datetime import datetime, timezone
import random

UNITS = {"rainfall_mm": "mm", "river_level_m": "m", "temperature_c": "C",
         "humidity_pct": "%", "wind_speed_kmh": "km/h"}


def generate_reading(station_id, previous=None, rng=None):
    """Generate bounded variation around the previous routine sample."""
    rng = rng or random
    previous = previous or {}
    ranges = {
        "rainfall_mm": (0, 25, 8, 4),
        "river_level_m": (0.5, 4.8, 2.5, 0.25),
        "temperature_c": (18, 38, 28, 1.3),
        "humidity_pct": (30, 95, 65, 6),
        "wind_speed_kmh": (0, 35, 10, 3),
    }
    reading = {"station_id": station_id,
               "observed_at": datetime.now(timezone.utc).isoformat(timespec="microseconds"),
               "source": "SIMULATED", "simulated": True, "units": UNITS.copy()}
    for field, (low, high, default, variation) in ranges.items():
        value = previous.get(field)
        center = value if value is not None and low <= value <= high else default
        reading[field] = round(max(low, min(high, center + rng.uniform(-variation, variation))), 2)
    return reading
