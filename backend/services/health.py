"""Sensor health classification and persistent transition monitoring."""
from datetime import datetime, timezone
from threading import Event, Thread, Lock
import logging
from backend.database import connect
from backend.modules.sensor_monitor import validate_reading

HEALTH_STATES = ("Active", "Inactive", "Missing", "Stale", "Invalid")


def status(sensor, reading, settings, now):
    def age(stamp):
        return (now - datetime.fromisoformat(stamp)).total_seconds() / 60

    if not sensor['active']:
        return 'Inactive'
    try:
        if not sensor['last_heartbeat'] or age(sensor['last_heartbeat']) >= settings['heartbeat_timeout_minutes']:
            return 'Missing'
        if age(sensor['last_heartbeat']) < 0:
            return 'Invalid'
        if not reading:
            return 'Missing'
        reading = dict(reading)
        if reading['status'] == 'invalid' or validate_reading(reading):
            return 'Invalid'
        fields = ('rainfall_mm', 'river_level_m', 'temperature_c', 'humidity_pct', 'wind_speed_kmh')
        if all(reading.get(field) is None for field in fields):
            return 'Invalid'
        observation_age = age(reading['observed_at'])
        if observation_age < 0:
            return 'Invalid'
        if reading['status'] == 'stale' or observation_age >= settings['sensor_timeout_minutes']:
            return 'Stale'
    except (ValueError, TypeError, OverflowError):
        return 'Invalid'
    return 'Active'


def latest_packet(db, station):
    return db.execute("""SELECT * FROM environmental_readings
        WHERE station_id=? AND historical=0
        ORDER BY coalesce(received_at,observed_at) DESC,id DESC LIMIT 1""", (station,)).fetchone()


def packet_status(db, sensor, packet, cfg, now):
    health = status(sensor, packet, cfg, now)
    rejected = db.execute('SELECT max(received) FROM rejected_packets WHERE station=?',
                          (sensor['id'],)).fetchone()[0]
    # Contact with a corrupted first packet is Invalid, even without a prior reading.
    contact = sensor['last_heartbeat']
    if rejected and health != 'Inactive' and contact:
        try:
            contact_age = (now - datetime.fromisoformat(contact)).total_seconds() / 60
            if 0 <= contact_age < cfg['heartbeat_timeout_minutes']:
                if not packet or rejected > (packet['received_at'] or packet['observed_at']):
                    return 'Invalid'
        except (ValueError, TypeError):
            return 'Invalid'
    return health


def sensor_snapshot(db, sensor, cfg, now):
    packet = latest_packet(db, sensor['id'])
    item = dict(sensor)
    item['sensor_status'] = packet_status(db, sensor, packet, cfg, now)
    item['last_observation'] = packet['observed_at'] if packet else None
    item['last_received'] = packet['received_at'] if packet else None
    event = db.execute('SELECT stamp FROM health_events WHERE station=? ORDER BY id DESC LIMIT 1',
                       (sensor['id'],)).fetchone()
    item['last_health_change'] = event[0] if event else None
    return item


def record_health(db, station, cfg, now, source='MONITOR'):
    sensor = db.execute('SELECT * FROM sensors WHERE id=?', (station,)).fetchone()
    if not sensor:
        return None
    health = packet_status(db, sensor, latest_packet(db, station), cfg, now)
    prev = db.execute('SELECT status FROM health_events WHERE station=? ORDER BY id DESC LIMIT 1',
                      (station,)).fetchone()
    if not prev or prev[0] != health:
        db.execute('INSERT INTO health_events(station,stamp,status,source) VALUES(?,?,?,?)',
                   (station, now.isoformat(), health, source))
        if health != 'Active':
            db.execute('UPDATE confirmation SET qualifying=0 WHERE station=?', (station,))
    return health


def sweep():
    from backend.app import settings_dict
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        cfg = settings_dict(db)
        now = datetime.now(timezone.utc)
        for row in db.execute('SELECT id FROM sensors').fetchall():
            record_health(db, row['id'], cfg, now)


class Monitor:
    def __init__(self):
        self.stop_event = Event()
        self.lock = Lock()
        self.thread = None

    def start(self):
        with self.lock:
            if self.thread and self.thread.is_alive():
                return
            self.stop_event.clear()
            self.thread = Thread(target=self.run, daemon=True)
            self.thread.start()

    def run(self):
        while not self.stop_event.is_set():
            try:
                sweep()
            except Exception:
                logging.exception('Sensor health scan failed; retrying')
            self.stop_event.wait(1)

    def stop(self):
        with self.lock:
            self.stop_event.set()
            if self.thread:
                self.thread.join()


monitor = Monitor()
