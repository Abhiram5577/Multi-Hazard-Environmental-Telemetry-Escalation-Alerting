"""Sensor health classification and persistent transition monitoring."""
from datetime import datetime, timezone
from threading import Event, Thread, Lock
import logging
from backend.adapters.repository import transaction, latest_reading, DATABASE_BACKEND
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
    return latest_reading(db, station, by_receipt=True)

def packet_status(db, sensor, packet, cfg, now):
    health = status(sensor, packet, cfg, now)
    rejected = max((row['received'] for row in db.list('rejected_packets', station=sensor['id']) if row['received']), default=None)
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
    event = max(db.list('health_events', station=sensor['id']), key=lambda row:row['id'], default=None)
    item['last_health_change'] = event['stamp'] if event else None
    return item


def record_health(db, station, cfg, now, source='MONITOR'):
    sensor = db.get('sensors', id=station)
    if not sensor:
        return None
    health = packet_status(db, sensor, latest_packet(db, station), cfg, now)
    prev = max(db.list('health_events', station=station), key=lambda row:row['id'], default=None)
    if not prev or prev['status'] != health:
        db.insert('health_events', station=station, stamp=now.isoformat(), status=health, source=source)
        if health != 'Active':
            db.update('confirmation', {'station':station}, qualifying=0)
    return health


def sweep():
    from backend.app import settings_dict
    with transaction(write=True) as db:
        cfg = settings_dict(db)
        now = datetime.now(timezone.utc)
        for row in db.list('sensors'):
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
            self.stop_event.wait(15 if DATABASE_BACKEND == "dynamodb" else 1)

    def stop(self):
        with self.lock:
            self.stop_event.set()
            if self.thread:
                self.thread.join()


monitor = Monitor()
