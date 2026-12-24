# EnviroWatch — Multi-Hazard Environmental Telemetry Prototype

An educational local web application for environmental telemetry, deterministic risk rules, sensor health, incident history and scenario simulation. **This is not an official disaster warning or prediction system.** Prototype thresholds are configurable and are not certified or universal.

## Requirements

- Windows 10/11
- Python 3.10 or later available as `python`

## Run locally (PowerShell)

```powershell
# Open PowerShell in the project root
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python run.py
```

Open **http://127.0.0.1:5000**. Stop the server with **Ctrl+C** in PowerShell. On first launch SQLite tables and station inventory are created automatically. Stations start without readings. Select **Create an account** on the sign-in page whenever you need a new local account. All accounts share the same workspace and permissions. Restarting the server requires signing in again. The dashboard and API share the session cookie. No AWS credentials or backend network access are needed in SQLite mode. Chart.js, Leaflet and map tiles are currently loaded from public CDN endpoints, so charts and map tiles need internet access; core APIs and local storage do not.

## DynamoDB storage and SQLite migration

EnviroWatch can use either SQLite (default) or AWS DynamoDB via boto3, using the same Flask APIs, browser interface, deterministic risk rules and incident workflow. Selecting DynamoDB does not create a second SQLite database or write current application records to SQLite. Raw CSV files and generated reports remain filesystem files; S3 and SNS are not enabled.

### Existing DynamoDB tables

Create the following primary keys in one AWS account and Region. The table prefix defaults to EnviroWatch_. All partition keys use String. Numeric event sort keys can use Number or String (the adapter converts them to numeric IDs for chronological ordering). All other sort keys use String. Table creation is your existing AWS configuration; the application checks the actual schema with DescribeTable before use.

| SQLite table | DynamoDB table | Partition key | Sort key |
|---|---|---|---|
| sensors | EnviroWatch_Sensors | station_id (S) | |
| environmental_readings | EnviroWatch_EnvironmentalReadings | station_id (S) | observed_at (S) |
| risk_assessments | EnviroWatch_RiskAssessments | station_id (S) | assessment_id (N or S) |
| incidents | EnviroWatch_Incidents | incident_id (S) | |
| alerts | EnviroWatch_Alerts | incident_id (S) | alert_id (N or S) |
| episode_events | EnviroWatch_IncidentHistory | incident_id (S) | event_id (N or S) |
| confirmation | EnviroWatch_EscalationState | station_id (S) | hazard_type (S) |
| health_events | EnviroWatch_SensorHealthHistory | station_id (S) | event_id (N or S) |
| rejected_packets | EnviroWatch_RejectedTelemetry | station_id (S) | packet_id (N or S) |
| river_limits | EnviroWatch_StationThresholds | station_id (S) | |
| application_settings | EnviroWatch_Settings | setting_key (S) | |
| users | EnviroWatch_Users | username (S) | |

The adapter preserves original record IDs and relationship attributes. Measurements and thresholds use DynamoDB Number, state flags use Boolean, timestamps and source attributes use String, and settings retain their JSON-encoded values. One reserved item, __envirowatch_storage__, in EnviroWatch_Settings stores transaction revision and ID counters. The app hides this item from settings, reports and the migration record count. There is no separate SQLite sequence table in DynamoDB.

### Connection and permissions

Install the updated requirements. Select the Region where your tables already exist. This example assumes ap-south-1 (Mumbai); replace it if your tables are in another Region.

```powershell
python -m pip install -r requirements.txt
$env:AWS_DEFAULT_REGION = "ap-south-1"
$env:DYNAMODB_TABLE_PREFIX = "EnviroWatch_"
```

Use an EC2 IAM instance role when running on EC2, or an authorized local AWS SDK profile (for example, `$env:AWS_PROFILE = "envirowatch"`). Boto3 uses its standard credential provider chain. Never add AWS access keys to the source, .env.example or README. The application needs access to the twelve tables. A scoped IAM policy can use the following actions and table resource pattern, substituting the correct account ID and Region:

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Effect": "Allow",
      "Action": [
        "dynamodb:DescribeTable",
        "dynamodb:GetItem",
        "dynamodb:Query",
        "dynamodb:Scan",
        "dynamodb:PutItem"
      ],
      "Resource": "arn:aws:dynamodb:ap-south-1:YOUR_ACCOUNT_ID:table/EnviroWatch_*"
    }
  ]
}
```

See [IAM permissions for DynamoDB transactions](https://docs.aws.amazon.com/amazondynamodb/latest/developerguide/transaction-apis-iam.html) for the authorization of underlying Put operations. The code does not create, delete or change the schema of AWS tables.

### Safely copy existing data

Stop the local EnviroWatch server with Ctrl+C, and keep other writers to the source and target stopped throughout the migration and verification. Transfer the existing database and associated upload files to EC2 if running the copy there. From the project folder run:

```powershell
# Read-only check: prints source, proposed new, and already-present counts per table.
python -m backend.migrate_dynamodb

# After confirming the table and record counts, copy and verify all records.
python -m backend.migrate_dynamodb --apply

# Switch all application requests to the cloud datastore.
$env:APP_DB_BACKEND = "dynamodb"
python run.py
```

The apply command creates and verifies a SQLite backup first. It copies parent records before dependent records, retains IDs, timestamps, password hashes and provenance, uses conditional DynamoDB transactions, and compares every source record with the cloud copy. Existing identical records are skipped. If a target key or ID has conflicting data, preflight stops before copying, or a concurrent conflict stops the current batch. Completed batches are retained so an interrupted copy can be resumed by repeating the command. No SQLite rows are deleted. The source may also be selected with --source PATH. Running the migration against a populated target that changed after cutover is not a synchronization mechanism.

To return to local storage, stop the application, set `$env:APP_DB_BACKEND = "sqlite"`, and run `python run.py` again. The original SQLite database is retained; later DynamoDB changes will not be automatically copied back.

### Operations and limits

The repository uses native GetItem for full keys, Query for a known partition, and paginated Scan where the existing keys cannot cover a global filter. The incident, alert, risk, reading and escalation state changes commit in one TransactWriteItems call with a conditional revision. The autonomous health worker polls every 15 seconds in DynamoDB mode and every second in local mode. One application process is recommended for this prototype. Concurrent application writes use the conditional revision to prevent inconsistent state; a conflicting request returns HTTP 409 and can be retried.

The existing table design is appropriate for small prototype datasets. Global reports and historical filters can read many items, and the current health calculation queries station partitions including older readings; DynamoDB charges for consumed read/write capacity. For a large history, add indexes or a latest-telemetry projection before keeping a high-frequency monitor running. Transactions allow at most 100 items and 4 MB; one operation is reserved for the revision record. CSV uploads in DynamoDB mode accept up to 99 rows per atomic batch. The migration copies existing archives in batches of 50 records and verifies the results without changing the source. Larger uploads should be split into smaller CSVs. The underlying AWS limits are documented in [DynamoDB transactions](https://docs.aws.amazon.com/amazondynamodb/latest/developerguide/transaction-apis.html).

Offline cloud tests (Moto simulates the DynamoDB APIs without AWS credentials):

```powershell
python -m pip install "moto[dynamodb]>=5,<6"
python -m unittest discover -s tests -q
```

## Features

- Responsive overview dashboard, interactive India station map, trend and risk charts.
- Live station view, manually triggered simulated station cycles, explicit SIMULATED labels.
- Historical filters, chart preview, CSV import with row validation and downloadable CSV.
- Sensor health classification: active, inactive, missing, stale and invalid.
- Deterministic five-tier risk engine, configurable thresholds and escalation persistence.
- Scenario simulator for normal, rain, river, heat, missing/stale/invalid, compound hazard and false-alarm cases.
- Incident and alert history with incident resolution workflow.
- CSV and PDF reports.
- Selectable SQLite or DynamoDB repository, local file storage and local notification adapters.

## CSV import format

Required columns: `station_id,observed_at`. Optional numeric columns: `rainfall_mm,river_level_m,temperature_c,humidity_pct,wind_speed_kmh`; optional `source,status`. Dates should be ISO 8601. Existing station IDs are listed in Sensor health. Duplicate station/timestamp pairs are rejected. Imported observations are not certified; preserve source and provenance in your CSV.

## API overview

`GET /api/dashboard`, `/api/readings`, `/api/historical`, `/api/sensors`, `/api/incidents`, `/api/alerts`, `/api/reports`, `/api/settings`; `POST /api/readings`, `/api/historical/upload`, `/api/simulator/run`, `/api/sensors`, `/api/settings`; `PATCH /api/incidents/{id}`. JSON validation errors return 400, unknown entities 404, duplicates 409.

## Structure

```text
frontend/                 Browser UI, CSS and JavaScript
backend/
  app.py                  Flask API and static file routes
  config.py               Local paths and defaults
  database.py             SQLite schema, migrations and connections
  modules/                Risk rules and sensor validation
  services/               Reading ingestion and background health checks
  adapters/               SQLite/DynamoDB repositories, local files and alert log
  migrate_dynamodb.py     Read-only preflight and explicit verified data copy
data/
  environmental_monitor.db  Local database and adjacent migration backups
  uploads/                Imported CSV files
Reports/                  Generated CSV and PDF files
docs/                     Technical brief and original QA review
tests/                    Unit, API, regression and browser tests
run.py                    Starts Flask and the monitoring worker
requirements.txt          Runtime dependencies
```

The [technical brief](docs/PROJECT_TECHNICAL_BRIEF.md) and [original QA review](docs/QA_REVIEW.md) describe earlier project stages. See the migration and episode rules below for current behavior.

For an older checkout, stop the server before moving the database and its backups into data/ and the contents of Dataset/ into data/uploads/. Preserve existing destination files. This workspace has already been moved. The layout change requires no schema migration. APP_DB_PATH, APP_UPLOAD_DIR and APP_REPORT_DIR override local defaults when set in PowerShell. Relative overrides resolve from the launch directory.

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

The tracked hazard identity is the combined Environmental hazard at each station. Rain and river indicators contribute 0, 1, 2 or 3 points at their inclusive low, moderate and high thresholds. Temperature contributes 1 point at its configured high threshold. Humidity and wind are displayed measurements. Final combined tiers are Normal (0), Low (1), Moderate (2-3), High (4-5) and Critical (6-7). Thus the individual high-rain boundary alone produces Moderate overall. Supply station-specific river limits via POST /api/sensors/<station>/river-thresholds with low, moderate and high in meters.

A changed candidate tier starts a new consecutive run. A matching tier increments it. At the configured count, High or Critical opens an episode. A confirmed increase within the episode logs an escalation. Repeats create no notification. Confirming a lower tier below High records environmental recovery and releases the episode identity. Manual resolution is a separate administrative status. The immutable episode log is available at GET /api/incidents/<id>/events. LOGGED and SIMULATED describe local alert records. The default count is two; choosing one intentionally confirms a single spike immediately.

### Sensor and archive rules

Observation means measurement time, receipt means ingestion time and heartbeat means last contact. A heartbeat can also be submitted separately as an empty JSON object to POST /api/sensors/<station>/heartbeat. Missing denotes absent contact beyond the heartbeat timeout or no reading; Stale denotes an old measurement despite recent contact. Invalid denotes rejected evidence. The worker persists health changes and resets qualifying counts on failures. These transitions are separate from environmental alerts.

Use timezone-aware ISO 8601 observation times. New timestamps are normalized to UTC microseconds. Measurement field suffixes specify canonical units. CSV imports accept hourly/daily frequency and source, retain original timestamps, and commit validated batches atomically. Historical records never advance live confirmation. Reports use UTC calendar dates: /api/reports/daily.csv?date=YYYY-MM-DD. The historical API and historical report endpoint support start, end, state, basin, station_id, parameter and frequency. The API paginates with page and page_size; exports include all filtered rows. Gap counts cover interior intervals between observations of a known cadence.

### Verification

Run `python -W error::ResourceWarning -m unittest discover -s tests -v`. The optional browser regression requires Microsoft Edge and Playwright: `python tests/browser_smoke.py`. Verification uses temporary SQLite databases. Tests redirect exports and CSV uploads to temporary directories.

### Architecture and limitations

Flask orchestrates REST requests. services/ingestion.py serializes live processing under a SQLite write transaction. modules/risk_engine.py computes raw severity. services/health.py runs autonomous checks. adapters/repository.py selects current observations, adapters/notifications.py logs transitions and adapters/storage.py handles files. SQL remains in Flask history, sensor, report, settings and incident routes and in the episode/health services. DynamoDB will require a transaction-aware repository and an explicit migration of those queries. Deployment, IAM, distributed worker coordination, external notifications and source datasets remain future work. Full exports currently materialize records in memory. Browser verification covers desktop Edge, and the dashboard trend currently selects the first station.

### Objective 1 indicator matrix

Defaults are educational. Rainfall is accumulated mm per observation, with comparable accumulation intervals required; river level is meters relative to the station datum (station overrides supported); temperature is degrees Celsius. Rainfall thresholds 30/60/100 and river thresholds 5/7/9 contribute 1/2/3 points inclusively. Temperature at 40 or above is a High indicator contributing one point. Humidity (%) and wind (km/h) are displayed only. Missing indicators have unavailable severity and no points. If all scored indicators are absent, risk is unavailable. Combined scores 0, 1, 2-3, 4-5 and 6-7 map to Normal, Low, Moderate, High and Critical. Confirmation persistence separately controls the reported combined tier. Settings displays current values and station river overrides via the severity-matrix API.

### Objective 2 local simulation

Live Monitoring starts a browser-controlled cycle immediately. Each cycle calls POST /api/simulator/cycle, which generates a synthetic reading for each active station in Python and sends it through the same validation and SQLite ingestion path as POST /api/readings. Five measurements vary within bounded routine demonstration ranges. All rows carry SIMULATED provenance, canonical units and UTC observation timestamps. Subsequent cycles wait for the configured refresh interval after the preceding cycle completes. Stop or navigation away from Live Monitoring prevents additional scheduled cycles; an already submitted request may finish. This local browser-controlled scheduler is intended for educational use and can later be replaced with an external event trigger. Scenario Simulator remains available for intentional extreme readings.

### Objective 3 sensor health

The local backend polls all stations every second while run.py is running. Missing heartbeat means the last contact is absent or at least the configured heartbeat timeout old; Stale means contact is current but the most recently received observation is at least the observation timeout old. Invalid means the most recent packet failed validation (including a corrupted first packet). An administratively disabled station is Inactive. Active requires current contact and a valid, fresh observation. A station with contact but no observation is Missing. Missing contact takes priority over invalid or stale measurements. Heartbeat-only requests update contact without refreshing the observation. Sensor health transitions are persisted in health_events and available from GET /api/sensors/<station>/health-history. The Sensors page displays both contact and observation timestamps, refreshes using the configured interval and supports Enable/Disable. Fresh valid telemetry restores active sensor health; unreliable evidence is shown as Unavailable risk. Health faults and environmental incident confirmation remain separate.

### Objective 4 deterministic risk confirmation

The Objective 1 matrix is unchanged. Available indicators contribute their documented points and the raw tier is the sum's severity. Humidity and wind are contextual only. A partial score is a lower bound. Partial positive readings can qualify for the same or higher risk tier; partial zero scores and incomplete evidence of a reduction are Unavailable for station confirmation. Such readings cannot clear an existing incident. Full evidence means valid rainfall, river level and temperature. Missing, stale, invalid and disabled stations show Unavailable risk while retaining their previous confirmed tier in history. A newly registered station starts Unavailable until enough qualifying readings establish its first tier; demonstration baselines retain their seeded assessment.

The configured persistence count applies to every changed tier, including a reduction. Each new valid chronological qualifying observation at the exact same candidate tier adds one vote. A different tier, insufficient evidence, a health failure or a relevant settings change resets the run. Duplicate requests and historical or late observations never add votes. Confirmation state is persisted in SQLite and scoped to each station's combined environmental hazard. At the required count, the candidate becomes confirmed. High/Critical episode and notification transitions use confirmed tiers only. A confirmed reduction from Critical to High keeps the episode open; confirmed Moderate, Low or Normal ends it. Separate administrative resolution does not establish environmental recovery. Configuration edits retain prior confirmed history and require new observations to qualify under new rules.

Overview, Live Monitoring and Scenario Simulator show observed score and tier, confirmation status, qualifying count, evidence coverage and reasons. The scenario simulator includes a combined High case and shows the per-reading result for multi-reading scenarios. False-alarm testing establishes a normal baseline, sends one compound spike, then sends normal readings; a persistence count of one intentionally permits immediate confirmation.

### Objective 5 local incidents and alerts

Confirmed High or Critical risk opens one environmental episode per station. A confirmed increase updates that episode and can log a new notification. Notification settings allow High and Critical (default), Critical only, or disabled. Each ongoing episode can log at most one High alert and one Critical alert; a previously logged Critical alert also suppresses any later High alert. Repeated readings, lower-tier changes, pending risk, and unavailable evidence do not log environmental alerts. A setting change does not send retroactive alerts. An eligible later upward transition can log an alert if its tier has not already been logged at that severity or higher. Local records are marked SIMULATED or LOGGED.

A confirmed reduction from Critical to High keeps the episode ongoing. Confirmed Moderate, Low or Normal records recovery and ends it. Manual Open/Investigating/Resolved status never ends an environmental episode or changes risk. Repeating the same manual status is idempotent. A later hazardous episode gets a new incident ID even when the previous incident remains administratively open.

The incident view separates Ongoing/Recovered environmental state from manual status, displays the last confirmed and peak episode tiers, shows local alerts by incident ID, and provides a chronological timeline. Each new confirmed transition captures observation ID/time, source, indicator values, thresholds, points, combined score and reason. Logged and suppressed notification decisions link to the transition observation, and logged decisions link to their alert ID. Manual status changes and recovery are immutable timeline records. GET /api/incidents/<id>/events returns the timeline. Earlier records remain accessible, with unavailable historical detail explicitly flagged. The startup migration adds reading_id, alert_id and details_json to episode_events, with a SQLite backup before modifying an existing schema. No old records are removed or rewritten.

### Objective 6 scenario validation

The simulator catalog includes 14 scenarios, including gradual escalation and independent sensor recovery. It uses the same ingestion, health, risk and incident services as normal telemetry. Each run shows actual per-step observations, validation results, confirmation progress, incident transitions and alert logging/suppression decisions. The local database retains SIMULATED provenance for readings, rejected packets and newly simulated health transitions. The first startup after this update backs up the existing database before adding the health event source field.

See [scenario validation and prototype limitations](docs/SCENARIO_VALIDATION.md) for expected versus actual outcomes, configuration boundary checks and the supported local workflow.
