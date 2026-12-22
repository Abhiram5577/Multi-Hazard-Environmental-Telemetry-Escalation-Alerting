from datetime import datetime, timezone, timedelta
from backend.modules.risk_engine import assess, qualifies, confirmation_details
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
    if 'simulated' in data and not isinstance(data['simulated'],bool):
        raise ValueError('simulated must be boolean')
    if not isinstance(data.get('source','manual'),str):
        raise ValueError('Invalid source')
    if data.get('simulated') or data.get('source','').upper() == 'SIMULATED':
        data['simulated'] = True
        data['source'] = 'SIMULATED'
    return data

def ingest(db, raw, cfg, received, *, stale_probe=False):
    data = normalize(raw)
    station, stamp = data['station_id'], data['observed_at']
    if not db.in_transaction:
        db.execute('BEGIN IMMEDIATE')
    if not db.execute('SELECT 1 FROM sensors WHERE id=?',(station,)).fetchone():
        raise LookupError('Unknown station')
    if stamp > received:
        raise ValueError('Future observation')
    stale = datetime.fromisoformat(received)-datetime.fromisoformat(stamp)>=timedelta(minutes=cfg['sensor_timeout_minutes'])
    if stale_probe and not (data.get('simulated') and stale):
        raise ValueError('A stale probe requires an expired simulated observation')
    from backend.services.health import record_health
    prior_health = record_health(db,station,cfg,datetime.fromisoformat(received))
    prev=db.execute('SELECT id,observed_at FROM environmental_readings WHERE station_id=? AND historical=0 ORDER BY julianday(observed_at) DESC,observed_at DESC LIMIT 1',(station,)).fetchone()
    cur = db.execute('INSERT INTO environmental_readings(station_id,observed_at,rainfall_mm,river_level_m,temperature_c,humidity_pct,wind_speed_kmh,source,simulated,received_at) VALUES(?,?,?,?,?,?,?,?,?,?)',(station,stamp,*(data[k] for k in FIELDS),data.get('source','manual'),int(bool(data.get('simulated'))),received))
    state = db.execute('SELECT * FROM confirmation WHERE station=? AND hazard=?',(station,'Environmental')).fetchone()
    if not stale_probe and ((state and stamp <= state['observed']) or (prev and stamp < prev['observed_at'])):
        db.execute('UPDATE environmental_readings SET historical=1 WHERE id=?',(cur.lastrowid,))
        return dict(id=cur.lastrowid,risk_level='Unavailable',explanation='Late observation archived')
    db.execute('UPDATE sensors SET last_heartbeat=? WHERE id=?',(received,station))
    if prior_health == 'Inactive':
        return dict(id=cur.lastrowid,risk_level='Unavailable',raw_level='Unavailable',explanation='Station disabled')
    if stale:
        db.execute("UPDATE environmental_readings SET status='stale' WHERE id=?",(cur.lastrowid,))
        return dict(id=cur.lastrowid,risk_level='Unavailable',explanation='Observation exceeded the configured stale-data timeout; heartbeat received.')
    override=db.execute('SELECT low,moderate,high FROM river_limits WHERE station=?',(station,)).fetchone()
    if override: cfg=dict(cfg,**dict(zip(('river_low_m','river_moderate_m','river_high_m'),override)))
    result = assess(data,cfg)
    raw_level = result['raw_level']
    # A seeded or legacy assessment can provide a baseline. A new station starts unavailable.
    baseline = db.execute('SELECT risk_level FROM risk_assessments WHERE reading_id=? ORDER BY id DESC LIMIT 1',
                          (prev['id'],)).fetchone() if prev else None
    confirmed = state['confirmed'] if state else (baseline[0] if baseline else 'Unavailable')
    eligible = qualifies(result, confirmed)
    count = (state['qualifying']+1 if state and state['candidate']==raw_level else 1) if eligible else 0
    episode = state['episode'] if state else None
    transition = None
    outcome = {}
    last = state['escalated'] if state else None
    if eligible and count>=cfg['persistence_count'] and raw_level!=confirmed:
        from backend.services.incidents import change_episode
        previous = confirmed
        confirmed = raw_level
        episode, transition, outcome = change_episode(
            db, station, episode, previous, confirmed, received, cur.lastrowid, data, result, cfg)
        if transition in ('Confirmed','Escalated'):
            last = received
    details = confirmation_details(result, confirmed, count, cfg['persistence_count'])
    db.execute('INSERT OR REPLACE INTO confirmation VALUES(?,?,?,?,?,?,?,?,?)',
               (station,'Environmental',raw_level,confirmed,count,stamp,episode,last,
                transition or ('Monitoring' if episode else details['confirmation_status'])))
    if result['score'] is not None:
        db.execute('INSERT INTO risk_assessments(station_id,reading_id,assessed_at,risk_level,score,explanation) VALUES(?,?,?,?,?,?)',
                   (station,cur.lastrowid,received,details['risk_level'],result['score'],
                    result['explanation']+' '+details['confirmation_reason']))
    if not outcome:
        reason = (details['confirmation_reason'] if details['confirmation_status']!='Confirmed'
                  else 'No new confirmed hazardous escalation.')
        outcome = dict(affected_incident_id=episode, incident_event=None, alert_id=None,
                       alert_outcome='Not triggered', notification_reason=reason)
    return dict(result | details | outcome, id=cur.lastrowid, incident_id=episode)
