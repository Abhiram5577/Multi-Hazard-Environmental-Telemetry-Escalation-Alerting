import sqlite3
from contextlib import contextmanager, closing
from .config import DB_PATH

SCHEMA = '''
CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY  , username TEXT NOT NULL UNIQUE, password_hash TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS sensors(id TEXT PRIMARY KEY, station_name TEXT NOT NULL, state TEXT NOT NULL, basin TEXT NOT NULL, latitude REAL, longitude REAL, active INTEGER NOT NULL DEFAULT 1, last_heartbeat TEXT, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS environmental_readings(id INTEGER PRIMARY KEY AUTOINCREMENT, station_id TEXT NOT NULL REFERENCES sensors(id), observed_at TEXT NOT NULL, rainfall_mm REAL, river_level_m REAL, temperature_c REAL, humidity_pct REAL, wind_speed_kmh REAL, source TEXT NOT NULL DEFAULT 'demonstration', simulated INTEGER NOT NULL DEFAULT 0, status TEXT NOT NULL DEFAULT 'valid', UNIQUE(station_id,observed_at));
CREATE INDEX IF NOT EXISTS idx_readings_station_time ON environmental_readings(station_id,observed_at);
CREATE TABLE IF NOT EXISTS risk_assessments(id INTEGER PRIMARY KEY AUTOINCREMENT, station_id TEXT NOT NULL REFERENCES sensors(id), reading_id INTEGER REFERENCES environmental_readings(id), assessed_at TEXT NOT NULL, risk_level TEXT NOT NULL, score INTEGER NOT NULL, explanation TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS incidents(id TEXT PRIMARY KEY, station_id TEXT NOT NULL REFERENCES sensors(id), created_at TEXT NOT NULL, hazard_type TEXT NOT NULL, risk_level TEXT NOT NULL, sensor_status TEXT NOT NULL, alert_status TEXT NOT NULL, resolution_status TEXT NOT NULL DEFAULT 'Open', explanation TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS alerts(id INTEGER PRIMARY KEY AUTOINCREMENT, incident_id TEXT REFERENCES incidents(id), station_id TEXT NOT NULL REFERENCES sensors(id), created_at TEXT NOT NULL, risk_level TEXT NOT NULL, message TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'Active');
CREATE TABLE IF NOT EXISTS application_settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);
'''

@contextmanager
def connect():
    con = sqlite3.connect(DB_PATH, timeout=15)
    con.row_factory = sqlite3.Row
    con.execute('PRAGMA foreign_keys=ON')
    try:
        yield con
        con.commit()
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()

def init_db():
    with connect() as con:
        tables={r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        event_columns={r[1] for r in con.execute('PRAGMA table_info(episode_events)')}
        health_columns={r[1] for r in con.execute('PRAGMA table_info(health_events)')}
        if 'sensors' in tables and ('confirmation' not in tables or 'details_json' not in event_columns or 'source' not in health_columns):
            from uuid import uuid4
            with closing(sqlite3.connect(str(DB_PATH)+'.'+uuid4().hex+'.bak')) as backup:
                con.backup(backup)
        users_schema=con.execute("SELECT sql FROM sqlite_master WHERE name='users'").fetchone()
        if users_schema and 'CHECK(id=1)' in users_schema[0]:
            from uuid import uuid4
            with closing(sqlite3.connect(str(DB_PATH)+'.'+uuid4().hex+'.bak')) as backup:
                con.backup(backup)
            con.execute('BEGIN IMMEDIATE')
            current=con.execute("SELECT sql FROM sqlite_master WHERE name='users'").fetchone()[0]
            if 'CHECK(id=1)' in current:
                con.execute('ALTER TABLE users RENAME TO legacy_users')
                con.execute('CREATE TABLE users(id INTEGER PRIMARY KEY, username TEXT NOT NULL UNIQUE, password_hash TEXT NOT NULL)')
                con.execute('INSERT INTO users SELECT * FROM legacy_users')
                con.execute('DROP TABLE legacy_users')
            con.commit()
        con.executescript(SCHEMA)
        cols={r[1] for r in con.execute('PRAGMA table_info(environmental_readings)')}
        if 'received_at' not in cols:
            con.execute('ALTER TABLE environmental_readings ADD COLUMN received_at TEXT')
            con.execute("ALTER TABLE environmental_readings ADD COLUMN historical INTEGER NOT NULL DEFAULT 0")
            con.execute("UPDATE environmental_readings SET historical=1 WHERE source NOT IN ('DEMONSTRATION','SIMULATED','manual') AND id NOT IN (SELECT reading_id FROM risk_assessments WHERE reading_id IS NOT NULL)")
        for field in ('upload_id','original_stamp'):
            if field not in cols: con.execute(f'ALTER TABLE environmental_readings ADD COLUMN {field} TEXT')
        if 'frequency' not in cols: con.execute("ALTER TABLE environmental_readings ADD COLUMN frequency TEXT DEFAULT 'unknown'")
        con.executescript("""
        CREATE TABLE IF NOT EXISTS rejected_packets(id INTEGER PRIMARY KEY,station TEXT REFERENCES sensors(id),received TEXT,reason TEXT,source TEXT);
        CREATE TABLE IF NOT EXISTS river_limits(station TEXT PRIMARY KEY REFERENCES sensors(id),low REAL,moderate REAL,high REAL,CHECK(0<=low AND low<moderate AND moderate<high));
        CREATE TABLE IF NOT EXISTS confirmation(station TEXT REFERENCES sensors(id),hazard TEXT,candidate TEXT,confirmed TEXT,qualifying INTEGER,observed TEXT,episode TEXT UNIQUE REFERENCES incidents(id),escalated TEXT,recovery TEXT,PRIMARY KEY(station,hazard));
        CREATE TABLE IF NOT EXISTS episode_events(id INTEGER PRIMARY KEY,episode TEXT REFERENCES incidents(id),stamp TEXT,event TEXT,tier TEXT);
        CREATE TRIGGER IF NOT EXISTS immutable_event BEFORE UPDATE ON episode_events BEGIN SELECT RAISE(ABORT,'immutable'); END;
        CREATE TRIGGER IF NOT EXISTS retain_event BEFORE DELETE ON episode_events BEGIN SELECT RAISE(ABORT,'immutable'); END;
        CREATE TABLE IF NOT EXISTS health_events(id INTEGER PRIMARY KEY,station TEXT,stamp TEXT,status TEXT,source TEXT);
        """)
        if 'source' not in {r[1] for r in con.execute('PRAGMA table_info(health_events)')}:
            con.execute('ALTER TABLE health_events ADD COLUMN source TEXT')
        event_columns={r[1] for r in con.execute('PRAGMA table_info(episode_events)')}
        for field,definition in (
            ('reading_id','INTEGER REFERENCES environmental_readings(id)'),
            ('alert_id','INTEGER REFERENCES alerts(id)'),
            ('details_json','TEXT'),
        ):
            if field not in event_columns:
                con.execute(f'ALTER TABLE episode_events ADD COLUMN {field} {definition}')
        con.executescript("""
        CREATE INDEX IF NOT EXISTS idx_episode_events_episode ON episode_events(episode,id);
        CREATE INDEX IF NOT EXISTS idx_alerts_episode_tier ON alerts(incident_id,risk_level);
        CREATE UNIQUE INDEX IF NOT EXISTS idx_event_alert ON episode_events(alert_id) WHERE alert_id IS NOT NULL;
        """)
