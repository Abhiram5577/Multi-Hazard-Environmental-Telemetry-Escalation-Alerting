# EnviroWatch Project Technical Brief

## Project purpose

EnviroWatch is a local educational prototype for environmental telemetry and escalation workflows. It demonstrates collection, validation and display of rainfall, river-level and weather readings, sensor health checks, deterministic risk assessment, alerts and incident history.

**This is not a certified disaster-warning or prediction system.** Risk thresholds are configurable prototype values, not official or universal limits.

## Objectives covered

- Display station readings, risk tiers and sensor health in a dashboard.
- Accept readings through REST APIs and CSV upload; validate values and reject duplicate station/timestamp readings.
- Classify sensors as Active, Inactive, Missing, Stale or Invalid.
- Assess Normal, Low, Moderate, High and Critical risk using configurable rainfall, river-level and temperature thresholds.
- Simulate environmental and sensor scenarios, and maintain alert and incident history.
- Export local records as CSV and PDF.
- Keep storage and notification services replaceable in a future AWS integration.

## Technical architecture

- **Frontend:** HTML, CSS and JavaScript. It is a responsive single-page interface with views for overview, live monitoring, historical data, sensors, incidents and alerts, simulator, reports and settings.
- **Charts and map:** Chart.js and Leaflet, loaded from public CDNs. Map tiles and fonts also require internet access.
- **Backend:** Python Flask REST API, started by `run.py` at `http://127.0.0.1:5000`.
- **Database:** SQLite, initialized automatically. Tables cover sensors, environmental readings, risk assessments, incidents, alerts and application settings.
- **Risk engine:** `backend/modules/risk_engine.py` applies deterministic configurable rules and escalation persistence.
- **Sensor checks:** `backend/modules/sensor_monitor.py` validates reading ranges and classifies sensor state.
- **Other modules:** `data_validator.py` and `alert_manager.py` provide validation and alert decisions.
- **Service adapters:** `backend/services/` contains a SQLite repository, local file storage and local notifications. These are intended as replacement boundaries for DynamoDB, S3 and SNS adapters.

## Data situation

Six station records and readings are created for demonstration. They are labeled `DEMONSTRATION`; they are not historical observations or live measurements. Simulator readings are labeled `SIMULATED`.

No verified IMD, CWC or Open-Meteo ERA5 historical archive is included. Real historical data must be imported by CSV with its source information preserved. No live sensor or weather provider is connected.

## Current development stage

**Functional local prototype / academic MVP.** Main application flows and backend endpoints are implemented and have been run locally. The project demonstrates data validation, risk rules, sensor health, simulation, alert/incident persistence and exports. It is not ready for operational deployment.

## Verification

- 16 Python unit and API tests passed, covering risk scenarios, escalation persistence, missing/stale/invalid sensors, duplicate readings, settings validation and PDF export.
- Python compilation and JavaScript syntax checks passed.
- Flask homepage, dashboard API, and CSV/PDF export routes responded successfully.

## Current limitations

- No genuine environmental data provider is connected; demonstration and simulated data must not be treated as observations.
- Thresholds are educational defaults, not certified or station-specific limits.
- Frontend chart libraries, map tiles and fonts use CDNs and need internet access. Flask, SQLite and backend operations run locally without AWS.
- Authentication, multi-user access control, production deployment hardening and fully offline frontend assets are not implemented.

## Run locally on Windows

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python run.py
```

Open `http://127.0.0.1:5000`. Stop the server with Ctrl+C. The full project instructions are in `README.md`.
