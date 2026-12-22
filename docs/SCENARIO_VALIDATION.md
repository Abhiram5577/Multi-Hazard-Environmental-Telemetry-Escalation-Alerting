# Objective 6 scenario validation

The Scenario Simulator uses the educational risk matrix, the production Flask ingestion path, the SQLite confirmation state and the local incident/alert lifecycle. Scenario definitions and purpose descriptions are served by GET /api/simulator/scenarios. A valid reading is generated using canonical units and UTC timestamps. Every synthetic reading and rejection is attributed to SIMULATED. The worker independently persists health transitions. Scenario-triggered health transitions carry SIMULATED provenance.

## Default configuration results

These observations were obtained from an isolated SQLite database using the original default rainfall, river and temperature limits, persistence 2, enabled notifications and minimum alert severity High. Single-reading scenarios and gradual/sustained/spike tests started after establishing a routine confirmed Normal baseline. Fault and recovery tests started from confirmed Critical, with an invalid packet before sensor recovery. Results reflect the actual Flask response and persisted records.

| Scenario | Purpose | Expected result | Actual result and new alerts |
| --- | --- | --- | --- |
| Normal environmental conditions | Routine sample | Normal | Normal, 0 |
| Heavy rainfall | 130 mm rainfall | Moderate raw, pending | Moderate raw / Normal confirmed, 0 |
| Rising river level | 9.6 m river | Moderate raw, pending | Moderate raw / Normal confirmed, 0 |
| Extreme temperature | 43 C heat | Low raw, pending | Low raw / Normal confirmed, 0 |
| Combined high risk | Rain and river together | High raw, pending | High raw / Normal confirmed, 0 |
| Multiple simultaneous hazards | Compound hazard | Critical raw, pending | Critical raw / Normal confirmed, 0 |
| Gradual escalation | Repeat five stages | Normal ? Low ? Moderate ? High ? Critical | 10 readings, one incident, High and Critical alerts (2) |
| Sustained hazard | Repeat compound readings | Critical confirmed | 2 readings, one incident, 1 Critical alert |
| False-alarm testing | Establish routine baseline, one spike, routine recovery | Spike pending, Normal final result | 5 readings, 0 alerts |
| Missing sensor heartbeat | Simulate expired contact without telemetry | Missing / Unavailable | Missing / Unavailable, 0 saved readings, 0 alerts |
| Stale sensor data | Receive a valid but expired observation | Stale / Unavailable | Stale / Unavailable, 1 stale reading saved, 0 alerts |
| Invalid sensor reading | Submit negative rainfall | Invalid / Unavailable | Invalid / Unavailable, 1 rejection, 0 alerts |
| Sensor recovery | Send one fresh valid sample after failure | Active, reduction still pending | Active, Normal raw / Critical confirmed, 0 alerts |
| Environmental recovery | Repeat routine readings | Normal confirmed, close episode environmentally | Normal, one episode recovered, 0 alerts |

Each run shows the submitted samples, raw score and tier, sensor status, confirmed tier and progress, incident transitions and actual alert IDs or suppression reasons. Opening/recovery counts refer only to the selected run. With different threshold values or station overrides, the same samples can produce different results.

## Configuration and boundary verification

- All 55 Python tests passed; the Edge browser regression passed, including the gradual scenario, temporary spike, invalid telemetry and recovery.
- Persistence values of 2 and 3 suppressed the one-reading temporary spike; persistence 1 confirmed the spike and logged one Critical notification when alerts were enabled. In a sustained run with notifications disabled, Critical confirmed and the incident opened while the notification was suppressed.
- Persistence 0 and 101 were rejected. A separate local run at the upper allowed value of 100 generated 500 sequential readings for gradual escalation, one incident and two alerts. SQLite integrity_check returned ok. This was a single local run rather than a throughput or latency benchmark.
- The accepted measurement ranges were exercised at their endpoints and above their maxima: rainfall 0?2000 mm, river level 0?100 m, temperature -60?65 C, humidity 0?100%, wind 0?500 km/h. Values outside these ranges were rejected. These are software validation bounds, not physically certified hazard limits.
- The new health_events.source column migration was rehearsed on a copy of the existing database. All 194 environmental readings, 7 incidents, 8 alerts, 29 episode events, 51 health events, 191 risk assessments and 3 rejection records were preserved. A backup was created and SQLite integrity_check returned ok. On first startup the existing schema is upgraded with a backup. Older health events have unknown source.

## Actual prototype limitations

- This is a deterministic educational demonstration. It uses configured threshold points and synthetic values; it cannot predict flood timing, inundation, discharge, damage, or real-world danger. Station-specific river limits are supported as user configuration and remain unverified against official station measurements.
- Rainfall is an accumulated quantity per observation. Comparing readings requires a consistent accumulation interval. River level depends on the local station datum. Humidity and wind are recorded without contributing to risk scores. Only rainfall, river height and temperature contribute points. One combined environmental incident identity is maintained per station.
- Presets use fixed synthetic inputs and the configured persistence count. The gradual scenario repeats five stages; a false-alarm run first establishes routine conditions, so it can recover a previously active incident. Running a scenario changes the selected station's real local database state. Scenario outcomes follow current thresholds; names describe default examples.
- Missing heartbeat simulation intentionally ages stored contact without a new reading. The stale probe sends an expired simulated packet through the shared ingestion path and explicitly treats it as current faulty evidence. Ordinary duplicate or late archive packets remain subject to the standard ingestion rules. Invalid observations are rejected and logged separately.
- Scenario sequences execute quickly inside a single local HTTP request, with each reading committed individually. Persistence is a number of matching observations, not a real-world duration. A partial run can remain stored if a later step fails. The interface prevents overlapping scenario clicks in one view; other tabs or external clients can still submit telemetry concurrently.
- Live Monitoring generation requires the browser view to remain open; the health worker continues while the local Python server is running. The supported deployment is a single local Flask process on loopback with SQLite. No authentication, production server, distributed worker coordination, multi-user isolation, or sustained concurrent load test is implemented. The upper persistence run verifies one sequential case only.
- No genuine IMD/CWC/ERA5 archive, hardware sensor network, AWS EventBridge, SNS delivery or other cloud services are connected. SIMULATED and LOGGED alerts are local records. Public map tiles and CDN assets can require an internet connection. Large archive/report performance and independent mobile layouts remain unverified.
