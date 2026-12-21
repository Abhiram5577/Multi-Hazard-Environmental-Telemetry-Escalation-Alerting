from pathlib import Path
import os

ROOT = Path(__file__).resolve().parents[1]
DATASET_DIR = ROOT / "Dataset"
REPORTS_DIR = ROOT / "Reports"
DB_PATH = Path(os.getenv("APP_DB_PATH", ROOT / "environmental_monitor.db"))
for folder in (DATASET_DIR, REPORTS_DIR):
    folder.mkdir(parents=True, exist_ok=True)

DEFAULT_SETTINGS = {
    "rain_low_mm": 30, "rain_moderate_mm": 60, "rain_high_mm": 100,
    "river_low_m": 5, "river_moderate_m": 7, "river_high_m": 9,
    "temperature_high_c": 40, "sensor_timeout_minutes": 60,
    "heartbeat_timeout_minutes": 60, "persistence_count": 2, "refresh_seconds": 15, "alerts_enabled": True,
}
