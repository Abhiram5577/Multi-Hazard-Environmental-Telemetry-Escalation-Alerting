"""Storage-independent operations used by the application and risk engine."""
from contextlib import contextmanager
from datetime import datetime, timezone
import os

from backend.database import connect

# Logical table, physical table suffix, and logical-to-physical primary key names.
TABLES = {
    "sensors": ("Sensors", (("id", "station_id"),)),
    "environmental_readings": ("EnvironmentalReadings", (("station_id", "station_id"), ("observed_at", "observed_at"))),
    "risk_assessments": ("RiskAssessments", (("station_id", "station_id"), ("id", "assessment_id"))),
    "incidents": ("Incidents", (("id", "incident_id"),)),
    "alerts": ("Alerts", (("incident_id", "incident_id"), ("id", "alert_id"))),
    "episode_events": ("IncidentHistory", (("episode", "incident_id"), ("id", "event_id"))),
    "confirmation": ("EscalationState", (("station", "station_id"), ("hazard", "hazard_type"))),
    "health_events": ("SensorHealthHistory", (("station", "station_id"), ("id", "event_id"))),
    "rejected_packets": ("RejectedTelemetry", (("station", "station_id"), ("id", "packet_id"))),
    "river_limits": ("StationThresholds", (("station", "station_id"),)),
    "application_settings": ("Settings", (("key", "setting_key"),)),
    "users": ("Users", (("username", "username"),)),
}
NUMERIC_IDS = {"environmental_readings", "risk_assessments", "alerts", "episode_events",
               "health_events", "rejected_packets", "users"}
COLUMNS = {
    "sensors": "id station_name state basin latitude longitude active last_heartbeat created_at",
    "environmental_readings": "id station_id observed_at rainfall_mm river_level_m temperature_c humidity_pct wind_speed_kmh source simulated status received_at historical upload_id original_stamp frequency",
    "risk_assessments": "id station_id reading_id assessed_at risk_level score explanation",
    "incidents": "id station_id created_at hazard_type risk_level sensor_status alert_status resolution_status explanation",
    "alerts": "id incident_id station_id created_at risk_level message status",
    "episode_events": "id episode stamp event tier reading_id alert_id details_json",
    "confirmation": "station hazard candidate confirmed qualifying observed episode escalated recovery",
    "health_events": "id station stamp status source",
    "rejected_packets": "id station received reason source",
    "river_limits": "station low moderate high",
    "application_settings": "key value",
    "users": "id username password_hash",
}
COLUMNS = {table: fields.split() for table, fields in COLUMNS.items()}


class StorageUnavailable(RuntimeError):
    """A database operation could not safely complete."""


class StorageConflict(StorageUnavailable):
    """A concurrent database operation committed first; retry the request."""


class StorageLimit(StorageUnavailable):
    """A request exceeds the size of an atomic cloud transaction."""


def new_record(table, values):
    defaults = {
        "sensors": {"active": 1, "created_at": datetime.now(timezone.utc).isoformat()},
        "environmental_readings": {"source": "demonstration", "simulated": 0, "status": "valid",
                                   "historical": 0, "frequency": "unknown"},
        "incidents": {"resolution_status": "Open"},
        "alerts": {"status": "Active"},
    }
    return {field: values.get(field, defaults.get(table, {}).get(field)) for field in COLUMNS[table]}


def utc_stamp(value):
    # Legacy database rows may have been stored without an explicit offset.
    stamp = datetime.fromisoformat(value)
    return stamp.replace(tzinfo=timezone.utc) if stamp.tzinfo is None else stamp.astimezone(timezone.utc)


def latest_reading(db, station, *, by_receipt=False):
    rows = db.list("environmental_readings", station_id=station, historical=0)
    if by_receipt:
        key = lambda row: (row["received_at"] or row["observed_at"], row["id"])
    else:
        key = lambda row: (utc_stamp(row["observed_at"]), row["observed_at"], row["id"])
    return max(rows, key=key, default=None)


def latest_assessment(db, reading):
    if reading is None:
        return None
    return max(db.list("risk_assessments", station_id=reading["station_id"], reading_id=reading["id"]),
               key=lambda row: row["id"], default=None)


def latest_readings(db):
    result = []
    for sensor in db.list("sensors"):
        reading = latest_reading(db, sensor["id"])
        if reading:
            result.append(dict(reading, **{k: sensor[k] for k in ("station_name", "state", "basin", "latitude", "longitude")}))
    return sorted(result, key=lambda row: row["station_name"])


def station_details(db, table):
    sensors = {row["id"]: row for row in db.list("sensors")}
    return [dict(row, station_name=sensors[row["station_id"]]["station_name"],
                 state=sensors[row["station_id"]]["state"])
            for row in db.list(table) if row["station_id"] in sensors]


class SQLiteUnit:
    def __init__(self, connection):
        self.connection = connection

    def list(self, table, **filters):
        assert all(key in COLUMNS[table] for key in filters)
        where = " WHERE " + " AND ".join(f"{key} IS ?" for key in filters) if filters else ""
        return [dict(row) for row in self.connection.execute(f"SELECT * FROM {table}{where}", tuple(filters.values()))]

    def get(self, table, **filters):
        return next(iter(self.list(table, **filters)), None)

    def insert(self, table, **values):
        record = new_record(table, values)
        if table in NUMERIC_IDS and record["id"] is None:
            del record["id"]
        fields = ",".join(record)
        placeholders = ",".join("?" for _ in record)
        cursor = self.connection.execute(f"INSERT INTO {table}({fields}) VALUES({placeholders})", tuple(record.values()))
        if table in NUMERIC_IDS:
            record["id"] = cursor.lastrowid if "id" not in record else record["id"]
        return record

    def update(self, table, where, **values):
        assert values and all(key in COLUMNS[table] for key in (*where, *values))
        condition = " WHERE " + " AND ".join(f"{key} IS ?" for key in where) if where else ""
        assignments = ",".join(f"{key}=?" for key in values)
        return self.connection.execute(f"UPDATE {table} SET {assignments}{condition}",
                                       (*values.values(), *where.values())).rowcount

    def upsert(self, table, **values):
        keys = {key: values[key] for key, _ in TABLES[table][1]}
        current = self.get(table, **keys)
        if current:
            changes = {key: value for key, value in values.items() if key not in keys}
            if changes:
                self.update(table, keys, **changes)
            return dict(current, **values)
        return self.insert(table, **values)


DATABASE_BACKEND = os.getenv("APP_DB_BACKEND", "sqlite").lower()
if DATABASE_BACKEND not in ("sqlite", "dynamodb"):
    raise RuntimeError("APP_DB_BACKEND must be sqlite or dynamodb")


@contextmanager
def transaction(*, write=False):
    if DATABASE_BACKEND == "dynamodb":
        from backend.adapters.dynamodb import cloud_store
        with cloud_store().transaction(write=write) as db:
            yield db
    else:
        with connect() as connection:
            connection.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield SQLiteUnit(connection)


def initialize():
    if DATABASE_BACKEND == "dynamodb":
        from backend.adapters.dynamodb import cloud_store
        cloud_store().validate()
    else:
        from backend.database import init_db
        init_db()
