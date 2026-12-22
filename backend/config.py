from pathlib import Path
import os

ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT / "data"
DATASET_DIR = Path(os.getenv("APP_UPLOAD_DIR", DATA_DIR / "uploads")).resolve()
REPORTS_DIR = Path(os.getenv("APP_REPORT_DIR", ROOT / "Reports")).resolve()
DB_PATH = Path(os.getenv("APP_DB_PATH", DATA_DIR / "environmental_monitor.db")).resolve()
for folder in (DB_PATH.parent, DATASET_DIR, REPORTS_DIR):
    folder.mkdir(parents=True, exist_ok=True)

DEFAULT_SETTINGS = {
    "rain_low_mm": 30, "rain_moderate_mm": 60, "rain_high_mm": 100,
    "river_low_m": 5, "river_moderate_m": 7, "river_high_m": 9,
    "temperature_high_c": 40, "sensor_timeout_minutes": 60,
    "heartbeat_timeout_minutes": 60, "persistence_count": 2, "refresh_seconds": 15, "alerts_enabled": True, "alert_minimum_tier": "High",
}
