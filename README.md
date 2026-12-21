# EnviroWatch â€” Multi-Hazard Environmental Telemetry Prototype

An educational local web application for environmental telemetry, deterministic risk rules, sensor health, incident history and scenario simulation. **This is not an official disaster warning or prediction system.** Prototype thresholds are configurable and are not certified or universal.

## Requirements

- Windows 10/11
- Python 3.10 or later available as `python`

## Run locally (PowerShell)

```powershell
cd "C:\Users\ABHIRAM\OneDrive\Desktop\Multi-Hazard Environmental Telemetry & Escalation Alerting Prototype"
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python run.py
```

Open **http://127.0.0.1:5000**. Stop the server with **Ctrl+C** in PowerShell. On first launch SQLite tables and station inventory are created automatically. The six initial readings are marked as demonstration data, not historical observations. No AWS credentials or backend network access are needed. Chart.js, Leaflet and map tiles are currently loaded from public CDN endpoints, so charts and map tiles need internet access; core APIs and local storage do not.

## Features

- Responsive overview dashboard, interactive India station map, trend and risk charts.
- Live station view, manually triggered simulated station cycles, explicit SIMULATED labels.
- Historical filters, chart preview, CSV import with row validation and downloadable CSV.
- Sensor health classification: active, inactive, missing, stale and invalid.
- Deterministic five-tier risk engine, configurable thresholds and escalation persistence.
- Scenario simulator for normal, rain, river, heat, missing/stale/invalid, compound hazard and false-alarm cases.
- Incident and alert history with incident resolution workflow.
- CSV and PDF reports.
- Local SQLite repository, file storage and notification adapters designed for replacement by DynamoDB, S3 and SNS.

## CSV import format

Required columns: `station_id,observed_at`. Optional numeric columns: `rainfall_mm,river_level_m,temperature_c,humidity_pct,wind_speed_kmh`; optional `source,status`. Dates should be ISO 8601. Existing station IDs are listed in Sensor health. Duplicate station/timestamp pairs are rejected. Imported observations are not certified; preserve source and provenance in your CSV.

## API overview

`GET /api/dashboard`, `/api/readings`, `/api/historical`, `/api/sensors`, `/api/incidents`, `/api/alerts`, `/api/reports`, `/api/settings`; `POST /api/readings`, `/api/historical/upload`, `/api/simulator/run`, `/api/sensors`, `/api/settings`; `PATCH /api/incidents/{id}`. JSON validation errors return 400, unknown entities 404, duplicates 409.

## Structure

```text
frontend/                 Single-page responsive UI and shared CSS/JS
  index.html css/ js/
backend/
  app.py config.py database.py
  modules/                risk_engine, sensor_monitor, data_validator, alert_manager
  services/               repository, local storage, local notifications
Dataset/                  CSV upload storage
Reports/                  Generated CSV/PDF files
tests/                    Unit and API tests
run.py                    Local server entry point
```

## Limitations

- No genuine IMD, CWC or ERA5 historical archive is bundled. Demonstration rows are explicitly identified; upload a verified dataset to use real historical data.
- No external real-time telemetry provider is connected. Simulation data is artificial.
- CDN-hosted front-end libraries and OpenStreetMap tiles need an internet connection. A bundled/offline asset mode is a future improvement.
- Thresholds are generic configurable prototype values, not official guidance; station-specific certified levels and domain review are not provided.
- The prototype is intended for single-user local academic demonstration, without authentication, multi-user authorization or production security hardening.

## Local remediation and migration (December 2026)

Start with `python run.py` from the activated virtual environment as described above. Leave this process running for unattended monitoring. The entry point starts one health thread, polls once per second, disables the Flask reloader and joins the thread on shutdown. Use one local server process. Running the app through a generic WSGI or flask CLI launcher requires separate worker lifecycle management.

### Database upgrade

Stop the existing server before upgrading. Startup detects the original SQLite schema and creates a SQLite backup beside the database named `environmental_monitor.db.<uuid>.bak` before the first migration. Existing records are retained. To roll back, stop the process, preserve the newer database under a different name and restore the backup alongside the matching older application version. APP_DB_PATH can point to a copy for a rehearsal. A migration rehearsal retained all 26 readings in the supplied database copy and returned SQLite integrity_check = ok.

New tables: confirmation, episode_events, health_events, rejected_packets and river_limits. Reading records gain received_at, historical, frequency, upload_id and original_stamp. Legacy records lack original receipt timestamps; classification of old imported records uses source and existing assessment history. Old incidents remain accessible as historical records. Their previous confirmation sequences cannot be reconstructed reliably and are not resumed by the new engine.

### Episode rules

The tracked hazard identity is the combined Environmental hazard at each station. Rain and river indicators contribute 0, 1, 2 or 3 points at their inclusive low, moderate and high thresholds. Temperature contributes 1 point at its configured high threshold. Humidity and wind are displayed measurements. Final combined tiers are Normal (0), Low (1), Moderate (2–3), High (4–5) and Critical (6–7). Thus the individual high-rain boundary alone produces Moderate overall. Supply station-specific river limits via POST /api/sensors/<station>/river-thresholds with low, moderate and high in meters.

A changed candidate tier starts a new consecutive run. A matching tier increments it. At the configured count, High or Critical opens an episode. A confirmed increase within the episode logs an escalation. Repeats create no notification. Confirming a lower tier below High records environmental recovery and releases the episode identity. Manual resolution is a separate administrative status. The immutable episode log is available at GET /api/incidents/<id>/events. LOGGED and SIMULATED describe local alert records. The default count is two; choosing one intentionally confirms a single spike immediately.

### Sensor and archive rules

Observation means measurement time, receipt means ingestion time and heartbeat means last contact. A heartbeat can also be submitted separately as an empty JSON object to POST /api/sensors/<station>/heartbeat. Missing denotes absent contact beyond the heartbeat timeout or no reading; Stale denotes an old measurement despite recent contact. Invalid denotes rejected evidence. The worker persists health changes and resets qualifying counts on failures. These transitions are separate from environmental alerts.

Use timezone-aware ISO 8601 observation times. New timestamps are normalized to UTC microseconds. Measurement field suffixes specify canonical units. CSV imports accept hourly/daily frequency and source, retain original timestamps, and commit validated batches atomically. Historical records never advance live confirmation. Reports use UTC calendar dates: /api/reports/daily.csv?date=YYYY-MM-DD. The historical API and historical report endpoint support start, end, state, basin, station_id, parameter and frequency. The API paginates with page and page_size; exports include all filtered rows. Gap counts cover interior intervals between observations of a known cadence.

### Verification

Run `python -W error::ResourceWarning -m unittest discover -s tests -v`. The optional browser regression requires Microsoft Edge and Playwright: `python tests/browser_smoke.py`. Verification uses temporary SQLite databases. Export and upload services still use local Reports and Dataset directories unless isolated externally.

### Architecture and limitations

Flask orchestrates REST requests. services/ingestion.py serializes live processing under a SQLite write transaction. modules/risk_engine.py computes raw severity. services/health.py runs autonomous checks. services/data_service.py selects current observations, services/notification_service.py logs transitions and services/storage_service.py handles files. SQL remains in Flask history, sensor, report, settings and incident routes and in the episode/health services. DynamoDB will require a transaction-aware repository and an explicit migration of those queries. Deployment, IAM, distributed worker coordination, external notifications and source datasets remain future work. Full exports currently materialize records in memory. Browser verification covers desktop Edge, and the dashboard trend currently selects the first station.
