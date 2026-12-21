from datetime import datetime, timezone

def classify_sensor(sensor, reading, timeout_minutes=60, now=None):
    now = now or datetime.now(timezone.utc)
    if not sensor.get('active', True): return 'Inactive'
    if not reading: return 'Missing'
    if reading.get('status') == 'invalid': return 'Invalid'
    try:
        stamp = datetime.fromisoformat(reading['observed_at'].replace('Z', '+00:00'))
        if stamp.tzinfo is None: stamp = stamp.replace(tzinfo=timezone.utc)
    except (ValueError, KeyError, TypeError): return 'Invalid'
    if (now - stamp).total_seconds() > timeout_minutes * 60: return 'Stale'
    return 'Active'

def validate_reading(data):
    errors=[]
    if not data.get('station_id'): errors.append('station_id is required')
    if not data.get('observed_at'): errors.append('observed_at is required')
    bounds={'rainfall_mm':(0,2000),'river_level_m':(0,100),'temperature_c':(-60,65),'humidity_pct':(0,100),'wind_speed_kmh':(0,500)}
    for key,(lo,hi) in bounds.items():
        value=data.get(key)
        if value is not None:
            try:
                if not lo <= float(value) <= hi: errors.append(f'{key} must be between {lo} and {hi}')
            except (ValueError,TypeError): errors.append(f'{key} must be numeric')
    return errors
