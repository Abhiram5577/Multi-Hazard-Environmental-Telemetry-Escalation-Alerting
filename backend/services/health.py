from datetime import datetime, timezone
from threading import Event, Thread, Lock
from backend.database import connect

def status(sensor, reading, settings, now):
    def age(stamp):
        return (now-datetime.fromisoformat(stamp)).total_seconds()/60
    if not sensor['active']: return 'Inactive'
    try:
        if not sensor['last_heartbeat'] or age(sensor['last_heartbeat'])>settings['heartbeat_timeout_minutes']: return 'Missing'
        if not reading: return 'Missing'
        if reading['status']=='stale': return 'Stale'
        if reading['status']=='invalid': return 'Invalid'
        if age(reading['observed_at'])>settings['sensor_timeout_minutes']: return 'Stale'
    except (ValueError,TypeError): return 'Invalid'
    return 'Active'

def packet_status(db,sensor,packet,cfg,now):
    health=status(sensor,packet,cfg,now)
    rejected=db.execute('SELECT max(received) FROM rejected_packets WHERE station=?',(sensor['id'],)).fetchone()[0]
    if rejected and health not in ('Missing','Inactive') and (not packet or rejected>(packet['received_at'] or packet['observed_at'])): return 'Invalid'
    return health

def sweep():
    from backend.app import settings_dict
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        cfg=settings_dict(db)
        now=datetime.now(timezone.utc)
        for sensor in db.execute('SELECT * FROM sensors'):
            station=sensor['id']
            packet=db.execute('SELECT * FROM environmental_readings WHERE station_id=? AND historical=0 ORDER BY coalesce(received_at,observed_at) DESC LIMIT 1',(station,)).fetchone()
            health=packet_status(db,sensor,packet,cfg,now)
            prev=db.execute('SELECT status FROM health_events WHERE station=? ORDER BY id DESC LIMIT 1',(station,)).fetchone()
            if not prev or prev[0]!=health:
                db.execute('INSERT INTO health_events(station,stamp,status) VALUES(?,?,?)',(station,now.isoformat(),health))
                if health!='Active':
                    db.execute('UPDATE confirmation SET qualifying=0 WHERE station=?',(station,))

class Monitor:
    def __init__(self):
        self.stop_event=Event()
        self.lock=Lock()
        self.thread=None
    def start(self):
        with self.lock:
            if self.thread and self.thread.is_alive(): return
            self.stop_event.clear()
            self.thread=Thread(target=self.run,daemon=True)
            self.thread.start()
    def run(self):
        while not self.stop_event.is_set():
            sweep()
            self.stop_event.wait(1)
    def stop(self):
        self.stop_event.set()
        if self.thread: self.thread.join()
monitor=Monitor()
