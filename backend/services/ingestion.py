from datetime import datetime, timezone, timedelta
from uuid import uuid4
import sqlite3
from backend.modules.risk_engine import assess, LEVELS
from backend.modules.sensor_monitor import validate_reading

FIELDS = ('rainfall_mm','river_level_m','temperature_c','humidity_pct','wind_speed_kmh')

def normalize(raw):
    if not isinstance(raw, dict):
        raise ValueError('Expected a reading object')
    data = dict(raw)
    try:
        stamp = datetime.fromisoformat(data['observed_at'])
        if stamp.tzinfo is None:
            raise ValueError()
        data['observed_at'] = stamp.astimezone(timezone.utc).isoformat(timespec='microseconds')
    except (KeyError, ValueError, TypeError):
        raise ValueError('Supply an ISO timestamp with UTC offset')
    if not isinstance(data.get('station_id'),str) or not data['station_id'].strip():
        raise ValueError('Station ID required')
    for key in FIELDS:
        value = data.get(key)
        if isinstance(value,bool):
            raise ValueError('Invalid numeric value')
        data[key] = None if value in ('',None) else float(value)
    if all(data[k] is None for k in FIELDS):
        raise ValueError('At least one measurement required')
    units=data.get('units',{})
    canonical=dict(zip(FIELDS,('mm','m','C','%','km/h')))
    if not isinstance(units,dict) or any(k not in canonical or canonical[k]!=v for k,v in units.items()):
        raise ValueError('Unsupported measurement unit')
    errors = validate_reading(data)
    if errors:
        raise ValueError('; '.join(errors))
    if data.get('status','valid')!='valid':
        raise ValueError('Reading marked invalid')
    if not isinstance(data.get('source','manual'),str):
        raise ValueError('Invalid source')
    return data

def ingest(db, raw, cfg, received):
    data = normalize(raw)
    station, stamp = data['station_id'], data['observed_at']
    db.execute('BEGIN IMMEDIATE')
    if not db.execute('SELECT 1 FROM sensors WHERE id=?',(station,)).fetchone():
        raise LookupError('Unknown station')
    if stamp > received:
        raise ValueError('Future observation')
    prev=db.execute('SELECT observed_at FROM environmental_readings WHERE station_id=? AND historical=0 ORDER BY julianday(observed_at) DESC,observed_at DESC LIMIT 1',(station,)).fetchone()
    cur = db.execute('INSERT INTO environmental_readings(station_id,observed_at,rainfall_mm,river_level_m,temperature_c,humidity_pct,wind_speed_kmh,source,simulated,received_at) VALUES(?,?,?,?,?,?,?,?,?,?)',(station,stamp,*(data[k] for k in FIELDS),data.get('source','manual'),int(bool(data.get('simulated'))),received))
    state = db.execute('SELECT * FROM confirmation WHERE station=? AND hazard=?',(station,'Environmental')).fetchone()
    if (state and stamp <= state['observed']) or (prev and stamp < prev[0]):
        db.execute('UPDATE environmental_readings SET historical=1 WHERE id=?',(cur.lastrowid,))
        return dict(id=cur.lastrowid,risk_level='Unavailable',explanation='Late observation archived')
    db.execute('UPDATE sensors SET last_heartbeat=? WHERE id=?',(received,station))
    if datetime.fromisoformat(received)-datetime.fromisoformat(stamp)>timedelta(minutes=cfg['sensor_timeout_minutes']):
        return dict(id=cur.lastrowid,risk_level='Unavailable',explanation='Stale observation')
    override=db.execute('SELECT low,moderate,high FROM river_limits WHERE station=?',(station,)).fetchone()
    if override: cfg=dict(cfg,**dict(zip(('river_low_m','river_moderate_m','river_high_m'),override)))
    result = assess(data,cfg)
    raw_level = result['raw_level']
    if all(data.get(k) is None for k in ('rainfall_mm','river_level_m','temperature_c')):
        db.execute('UPDATE confirmation SET qualifying=0 WHERE station=?',(station,))
        return dict(id=cur.lastrowid,risk_level='Unavailable',explanation='No risk indicators present')
    count = state['qualifying']+1 if state and state['candidate']==raw_level else 1
    confirmed = state['confirmed'] if state else 'Normal'
    episode = state['episode'] if state else None
    transition = None
    last = state['escalated'] if state else None
    if count>=cfg['persistence_count'] and raw_level!=confirmed:
        confirmed = raw_level
        if raw_level in ('High','Critical'):
            transition = 'Confirmed' if not episode else 'Escalated' if LEVELS.index(raw_level)>LEVELS.index(state['confirmed']) else 'Decreased'
            if not episode:
                episode = 'INC-'+uuid4().hex
                db.execute('INSERT INTO incidents VALUES(?,?,?,?,?,?,?,?,?)',(episode,station,received,'Environmental',confirmed,'Active','Monitoring','Open',result['explanation']))
            db.execute('UPDATE incidents SET risk_level=?,explanation=? WHERE id=?',(confirmed,result['explanation'],episode))
        elif episode:
            transition = 'Recovered'
        if transition:
            db.execute('INSERT INTO episode_events VALUES(NULL,?,?,?,?)',(episode,received,transition,confirmed))
            if transition in ('Confirmed','Escalated') and cfg['alerts_enabled']:
                from backend.services.notification_service import notifications
                notifications.log(db,episode,station,received,confirmed,result['explanation'],data.get('simulated'))
                last=received
            if transition=='Recovered':
                db.execute("UPDATE incidents SET alert_status='Recovered' WHERE id=?",(episode,))
                episode=None
    db.execute('INSERT OR REPLACE INTO confirmation VALUES(?,?,?,?,?,?,?,?,?)',(station,'Environmental',raw_level,confirmed,count,stamp,episode,last,transition or ('Monitoring' if episode else 'Pending' if raw_level!=confirmed else 'Idle')))
    db.execute('INSERT INTO risk_assessments(station_id,reading_id,assessed_at,risk_level,score,explanation) VALUES(?,?,?,?,?,?)',(station,cur.lastrowid,received,confirmed,result['score'],result['explanation']))
    return dict(result,id=cur.lastrowid,risk_level=confirmed,confirmation_status='Pending' if raw_level!=confirmed else 'Confirmed',qualifying=count,incident_id=episode)
