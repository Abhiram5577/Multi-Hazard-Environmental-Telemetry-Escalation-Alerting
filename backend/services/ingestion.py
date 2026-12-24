from datetime import datetime, timezone, timedelta
from backend.adapters.repository import latest_reading, latest_assessment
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
    if not db.get('sensors', id=station):
        raise LookupError('Unknown station')
    if stamp > received:
        raise ValueError('Future observation')
    stale = datetime.fromisoformat(received)-datetime.fromisoformat(stamp)>=timedelta(minutes=cfg['sensor_timeout_minutes'])
    if stale_probe and not (data.get('simulated') and stale):
        raise ValueError('A stale probe requires an expired simulated observation')
    from backend.services.health import record_health
    prior_health = record_health(db,station,cfg,datetime.fromisoformat(received))
    prev=latest_reading(db, station)
    cur=db.insert('environmental_readings', station_id=station, observed_at=stamp,
                  source=data.get('source','manual'), simulated=int(bool(data.get('simulated'))),
                  received_at=received, **{field:data[field] for field in FIELDS})
    reading_id=cur['id']
    state=db.get('confirmation', station=station, hazard='Environmental')
    if not stale_probe and ((state and stamp <= state['observed']) or (prev and stamp < prev['observed_at'])):
        db.update('environmental_readings', {'station_id':station, 'observed_at':stamp}, historical=1)
        return dict(id=reading_id,risk_level='Unavailable',explanation='Late observation archived')
    db.update('sensors', {'id':station}, last_heartbeat=received)
    if prior_health == 'Inactive':
        return dict(id=reading_id,risk_level='Unavailable',raw_level='Unavailable',explanation='Station disabled')
    if stale:
        db.update('environmental_readings', {'station_id':station, 'observed_at':stamp}, status='stale')
        return dict(id=reading_id,risk_level='Unavailable',explanation='Observation exceeded the configured stale-data timeout; heartbeat received.')
    override=db.get('river_limits', station=station)
    if override: cfg=dict(cfg,**{'river_'+key+'_m':override[key] for key in ('low','moderate','high')})
    result = assess(data,cfg)
    raw_level = result['raw_level']
    # A seeded or legacy assessment can provide a baseline. A new station starts unavailable.
    baseline = latest_assessment(db, prev)
    confirmed = state['confirmed'] if state else (baseline['risk_level'] if baseline else 'Unavailable')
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
            db, station, episode, previous, confirmed, received, reading_id, data, result, cfg)
        if transition in ('Confirmed','Escalated'):
            last = received
    details = confirmation_details(result, confirmed, count, cfg['persistence_count'])
    db.upsert('confirmation', station=station, hazard='Environmental', candidate=raw_level,
              confirmed=confirmed, qualifying=count, observed=stamp, episode=episode, escalated=last,
              recovery=transition or ('Monitoring' if episode else details['confirmation_status']))
    if result['score'] is not None:
        db.insert('risk_assessments', station_id=station, reading_id=reading_id, assessed_at=received,
                  risk_level=details['risk_level'], score=result['score'],
                  explanation=result['explanation']+' '+details['confirmation_reason'])
    if not outcome:
        reason = (details['confirmation_reason'] if details['confirmation_status']!='Confirmed'
                  else 'No new confirmed hazardous escalation.')
        outcome = dict(affected_incident_id=episode, incident_event=None, alert_id=None,
                       alert_outcome='Not triggered', notification_reason=reason)
    return dict(result | details | outcome, id=reading_id, incident_id=episode)
