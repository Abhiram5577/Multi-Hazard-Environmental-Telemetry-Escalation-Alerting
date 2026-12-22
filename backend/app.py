import math
import csv, io, json, uuid
from datetime import datetime, timezone, timedelta
from flask import Flask, jsonify, request, send_file
from backend.services.health import sensor_snapshot, record_health, sweep
from backend.services.incidents import incident_history, event_history, update_manual_status
from backend.config import DEFAULT_SETTINGS
from backend.database import connect, init_db
from backend.modules.risk_engine import assess, LEVELS, confirmation_details
from backend.adapters.repository import repository
from backend.adapters.storage import storage

app = Flask(__name__, static_folder='../frontend', static_url_path='')
app.config['MAX_CONTENT_LENGTH'] = 20 * 1024 * 1024

def now_iso(): return datetime.now(timezone.utc).isoformat(timespec='microseconds')

def settings_dict(db):
    out=DEFAULT_SETTINGS.copy()
    for r in db.execute('SELECT key,value FROM application_settings'):
        val=r['value']
        out[r['key']] = json.loads(val)
    return out

def seed():
    stations=[('IN-DEL-01','Delhi Central','Delhi','Yamuna',28.6139,77.2090),('IN-MUM-01','Mumbai Coast','Maharashtra','Coastal West',19.0760,72.8777),('IN-GUW-01','Guwahati Riverfront','Assam','Brahmaputra',26.1445,91.7362),('IN-KOL-01','Kolkata East','West Bengal','Ganga',22.5726,88.3639),('IN-CHN-01','Chennai South','Tamil Nadu','Coastal East',13.0827,80.2707),('IN-BLR-01','Bengaluru South','Karnataka','Cauvery',12.9716,77.5946)]
    samples=[(4.0,3.1,31,55,11),(12.0,2.0,32,68,18),(18.0,4.7,29,83,15),(8.5,3.8,30,73,12),(5.0,2.2,34,62,21),(2.0,1.8,27,48,8)]
    with connect() as db:
        for st in stations:
            db.execute('INSERT OR IGNORE INTO sensors(id,station_name,state,basin,latitude,longitude,active,last_heartbeat) VALUES(?,?,?,?,?,?,1,?)',(*st,now_iso()))
        if db.execute('SELECT count(*) FROM environmental_readings').fetchone()[0] == 0:
            stamp=now_iso()
            for st,v in zip(stations,samples):
                db.execute('INSERT INTO environmental_readings(station_id,observed_at,rainfall_mm,river_level_m,temperature_c,humidity_pct,wind_speed_kmh,source,simulated) VALUES(?,?,?,?,?,?,?,?,?)',(st[0],stamp,*v,'DEMONSTRATION',0))
        for k,v in DEFAULT_SETTINGS.items(): db.execute('INSERT OR IGNORE INTO application_settings(key,value) VALUES(?,?)',(k,json.dumps(v)))
        if db.execute('SELECT count(*) FROM risk_assessments').fetchone()[0] == 0:
            cfg=settings_dict(db)
            for row in db.execute("SELECT id,station_id,rainfall_mm,river_level_m,temperature_c FROM environmental_readings WHERE source='DEMONSTRATION' AND historical=0 AND status='valid'"):
                result=assess(dict(row),cfg)
                if result['score'] is None: continue
                db.execute('INSERT INTO risk_assessments(station_id,reading_id,assessed_at,risk_level,score,explanation) VALUES(?,?,?,?,?,?)',(row['station_id'],row['id'],now_iso(),result['risk_level'],result['score'],result['explanation']))

@app.get('/')
def index(): return app.send_static_file('index.html')
@app.get('/<path:path>')
def frontend(path): return app.send_static_file(path)

@app.get('/api/dashboard')
def dashboard():
    with connect() as db:
        db.execute('BEGIN')
        readings=repository.latest_readings(db)
        st=[dict(r) for r in db.execute('SELECT * FROM sensors ORDER BY state,station_name')]
        incidents=[dict(r) for r in db.execute('SELECT i.*,s.station_name,s.state FROM incidents i JOIN sensors s ON s.id=i.station_id ORDER BY created_at DESC LIMIT 8')]
        cfg=settings_dict(db)
        overrides={r['station']:dict(zip(('river_low_m','river_moderate_m','river_high_m'),(r['low'],r['moderate'],r['high']))) for r in db.execute('SELECT * FROM river_limits')}
        states={r['station']:dict(r) for r in db.execute('SELECT * FROM confirmation')}
        baselines={}
        for reading in readings:
            if reading['station_id'] not in states:
                baseline=db.execute('SELECT risk_level FROM risk_assessments WHERE reading_id=? ORDER BY id DESC LIMIT 1',(reading['id'],)).fetchone()
                if baseline: baselines[reading['id']]=baseline[0]
        recent=[dict(r) for r in db.execute('SELECT a.*,s.station_name FROM alerts a JOIN sensors s ON s.id=a.station_id ORDER BY a.id DESC LIMIT 8')]
        trends=[dict(r) for r in db.execute("SELECT observed_at,rainfall_mm,river_level_m FROM environmental_readings WHERE station_id=(SELECT min(id) FROM sensors) AND historical=0 AND status='valid' ORDER BY observed_at DESC LIMIT 30")][::-1]
        st=[sensor_snapshot(db,s,cfg,datetime.now(timezone.utc)) for s in st]
    counts={}; health=[]; enriched=[]
    for s in st:
        r=next((x for x in readings if x['station_id']==s['id']),None)
        health.append(s['sensor_status']=='Active')
        if r:
            assessment=assess(r if s['sensor_status']=='Active' else {},dict(cfg,**overrides.get(s['id'],{})))
            state=states.get(s['id'])
            confirmed=state['confirmed'] if state else baselines.get(r['id'],'Unavailable')
            count=state['qualifying'] if state and state['observed']==r['observed_at'] and state['candidate']==assessment['raw_level'] else 0
            if s['sensor_status']!='Active':
                assessment['explanation']=f"Reliable hazard evidence unavailable: sensor {s['sensor_status']}."
            r.update(assessment)
            r.update(confirmation_details(assessment,confirmed,count,cfg['persistence_count']))
            r['sensor_status']=s['sensor_status']
            enriched.append(r)
        else:
            # A registered station without measurements still belongs in the risk distribution.
            r={'risk_level':'Unavailable'}
        s['risk_level']=r['risk_level']
        counts[r['risk_level']]=counts.get(r['risk_level'],0)+1
    vals=lambda field:[r[field] for r in enriched if r['sensor_status']=='Active' and r.get(field) is not None]
    avg=lambda a:round(sum(a)/len(a),1) if a else None
    return jsonify({'stations':st,'readings':enriched,'metrics':{'station_count':len(st),'rainfall_mm':avg(vals('rainfall_mm')),'river_level_m':avg(vals('river_level_m')),'temperature_c':avg(vals('temperature_c')),'sensor_health_pct':round(100*sum(health)/len(health)) if health else 0},'risk_distribution':counts,'incidents':incidents,'last_update':max((r['observed_at'] for r in readings),default=None),'alerts':recent,'trends':trends,'refresh_seconds':cfg['refresh_seconds'],'demonstration':all(r['source']=='DEMONSTRATION' for r in readings)})

@app.get('/api/readings')
def readings():
    return jsonify(dashboard().get_json()['readings'])

@app.post('/api/simulator/cycle')
def simulated_cycle():
    from backend.services.simulation import generate_reading
    with connect() as db:
        stations = [row['id'] for row in db.execute('SELECT id FROM sensors WHERE active=1 ORDER BY id')]
    previous = {row['station_id']: row for row in repository.latest_readings()
                if row['simulated'] and row['status']=='valid'}
    saved, errors = [], []
    for station in stations:
        reading = generate_reading(station, previous.get(station))
        response, code = process_reading(reading)
        if code == 201:
            saved.append(dict(reading, id=response.get_json()['id']))
        else:
            errors.append(dict(station_id=station, error=response.get_json()['error']))
    return jsonify(saved=saved, errors=errors), 201 if not errors else 409

@app.post('/api/readings')
def add_reading():
    return process_reading(request.get_json(silent=True))

def unavailable_result(db, station, cfg, reason):
    state=db.execute('SELECT confirmed,episode FROM confirmation WHERE station=? AND hazard=?',
                     (station,'Environmental')).fetchone()
    assessment=assess({},cfg)
    assessment['explanation']=reason
    details=confirmation_details(assessment,state['confirmed'] if state else 'Unavailable',0,cfg['persistence_count'])
    return dict(assessment | details, incident_id=state['episode'] if state else None,
                affected_incident_id=state['episode'] if state else None,incident_event=None,
                alert_id=None,alert_outcome='Not triggered',notification_reason=reason)


def process_reading(data, *, stale_probe=False):
    from backend.services.ingestion import ingest
    import sqlite3
    try:
        with connect() as db:
            db.execute('BEGIN IMMEDIATE')
            cfg=settings_dict(db)
            result=ingest(db,data,cfg,now_iso(),stale_probe=stale_probe)
            saved=dict(db.execute('SELECT observed_at,received_at,source,simulated,status FROM environmental_readings WHERE id=?',
                                  (result['id'],)).fetchone())
            health=record_health(db,data['station_id'],cfg,datetime.now(timezone.utc),saved['source'])
            if 'confirmation_status' not in result:
                result.update(unavailable_result(db,data['station_id'],cfg,result['explanation']))
            result.update(saved,sensor_status=health)
        return jsonify(result),201
    except sqlite3.IntegrityError:
        return jsonify(error='Duplicate observation'),409
    except LookupError as ex:
        return jsonify(error=str(ex)),404
    except (TypeError,ValueError,OverflowError) as ex:
        # A malformed packet can prove contact, but never contributes hazard evidence.
        station=data.get('station_id') if isinstance(data,dict) else None
        result=dict(error=str(ex))
        if isinstance(station,str):
            with connect() as db:
                db.execute('BEGIN IMMEDIATE')
                if db.execute('SELECT 1 FROM sensors WHERE id=?',(station,)).fetchone():
                    receipt=now_iso()
                    source='SIMULATED' if data.get('simulated') is True or data.get('source')=='SIMULATED' else str(data.get('source','manual'))
                    rejected=db.execute('INSERT INTO rejected_packets(station,received,reason,source) VALUES(?,?,?,?)',
                                        (station,receipt,str(ex),source)).lastrowid
                    db.execute('UPDATE sensors SET last_heartbeat=? WHERE id=?',(receipt,station))
                    db.execute('UPDATE confirmation SET qualifying=0 WHERE station=?',(station,))
                    cfg=settings_dict(db)
                    health=record_health(db,station,cfg,datetime.now(timezone.utc),source)
                    result.update(unavailable_result(db,station,cfg,str(ex)))
                    result.update(rejection_id=rejected,received_at=receipt,source=source,
                                  simulated=source=='SIMULATED',sensor_status=health,status='rejected')
        return jsonify(result),400

@app.get('/api/historical')
def historical():
    rows, gaps = history_records()
    page=request.args.get('page',1,type=int)
    size=request.args.get('page_size',100,type=int)
    if page<1 or not 1<=size<=1000: return jsonify(error='Invalid page or page size'),400
    with connect() as db: stations=[dict(r) for r in db.execute('SELECT id,station_name,state,basin FROM sensors')]
    return jsonify(rows=rows[(page-1)*size:page*size],total=len(rows),page=page,stations=stations,gaps=gaps)

def history_records():
    from backend.services.ingestion import FIELDS
    from flask import abort
    sql='SELECT r.*,s.station_name,s.state,s.basin FROM environmental_readings r JOIN sensors s ON s.id=r.station_id WHERE 1=1'
    args=[]
    for key,clause in [('start','date(observed_at)>=?'),('end','date(observed_at)<=?'),('state','s.state=?'),('basin','s.basin=?'),('station_id','s.id=?'),('frequency','r.frequency=?')]:
        if request.args.get(key): sql+=' AND '+clause; args.append(request.args[key])
    param=request.args.get('parameter')
    if param:
        if param not in FIELDS: abort(400,description='Unknown parameter')
        sql+=' AND '+param+' IS NOT NULL'
    with connect() as db: rows=[dict(r) for r in db.execute(sql+' ORDER BY julianday(observed_at) DESC,r.id DESC',args)]
    gaps=[]; previous={}
    for row in reversed(rows):
        freq=row['frequency']
        if freq not in ('daily','hourly'): continue
        key=(row['station_id'],freq,row['source'])
        stamp=datetime.fromisoformat(row['observed_at'])
        step=86400 if freq=='daily' else 3600
        if key in previous:
            missing=int((stamp-previous[key]).total_seconds()//step)-1
            if missing>0: gaps.append(dict(station_id=key[0],frequency=freq,after=previous[key].isoformat(),count=missing))
        previous[key]=stamp
    return rows,gaps

@app.post('/api/historical/upload')
def upload_csv():
    f=request.files.get('file')
    if not f or not f.filename or not f.filename.lower().endswith('.csv'): return jsonify({'error':'Upload a CSV file'}),400
    raw=f.read()
    try: items=list(csv.DictReader(io.StringIO(raw.decode('utf-8-sig'))))
    except Exception as ex: return jsonify({'error':f'Could not parse CSV: {ex}'}),400
    if not items: return jsonify(error='Empty CSV'),400
    upload_id=uuid.uuid4().hex
    from backend.services.ingestion import normalize,FIELDS
    import sqlite3
    pending=[]; errors=[]
    for ix,row in enumerate(items,2):
        try:
            original=row.get('observed_at')
            row=normalize(row)
            frequency=row.get('frequency') or 'unknown'
            if frequency not in ('unknown','daily','hourly'): raise ValueError('Unknown frequency')
            pending.append((row['station_id'],row['observed_at'],*(row[k] for k in FIELDS),row.get('source') or f.filename,frequency,upload_id,original))
        except (ValueError,TypeError,OverflowError) as ex: errors.append(dict(row=ix,error=str(ex)))
    if errors: return jsonify(error='Invalid CSV rows',inserted=0,errors=errors),400
    try:
        with connect() as db:
            for ix,record in enumerate(pending,2):
                db.execute('INSERT INTO environmental_readings(station_id,observed_at,rainfall_mm,river_level_m,temperature_c,humidity_pct,wind_speed_kmh,source,frequency,upload_id,original_stamp,historical) VALUES(?,?,?,?,?,?,?,?,?,?,?,1)',record)
            storage.save_dataset(upload_id+'_'+f.filename,raw)
    except sqlite3.IntegrityError as ex:
        return jsonify(error='Duplicate observation or unknown station',inserted=0,errors=[dict(row=ix,error=str(ex))]),409 if 'UNIQUE' in str(ex) else 400
    return jsonify(inserted=len(pending),upload_id=upload_id,errors=[])

@app.get('/api/sensors')
def sensors():
    with connect() as db:
        cfg=settings_dict(db)
        stations=[sensor_snapshot(db,s,cfg,datetime.now(timezone.utc))
                  for s in db.execute('SELECT * FROM sensors ORDER BY station_name').fetchall()]
    return jsonify(sensors=stations,settings=cfg)

@app.get('/api/sensors/<station>/health-history')
def health_history(station):
    with connect() as db:
        if not db.execute('SELECT 1 FROM sensors WHERE id=?',(station,)).fetchone():
            return jsonify(error='Unknown station'),404
        return jsonify([dict(row) for row in db.execute(
            'SELECT stamp,status,source FROM health_events WHERE station=? ORDER BY id DESC',(station,))])

@app.patch('/api/sensors/<station>/active')
def set_sensor_active(station):
    data=request.get_json()
    if type(data.get('active')) is not bool:
        return jsonify(error='active must be boolean'),400
    with connect() as db:
        if not db.execute('UPDATE sensors SET active=? WHERE id=?',(int(data['active']),station)).rowcount:
            return jsonify(error='Unknown station'),404
        health=record_health(db,station,settings_dict(db),datetime.now(timezone.utc))
    return jsonify(station_id=station,sensor_status=health)

@app.post('/api/sensors')
def create_sensor():
    d=request.get_json(silent=True) or {}
    if not all(isinstance(d.get(k),str) and d[k].strip() for k in ('id','station_name','state','basin')): return jsonify({'error':'id, station_name, state and basin are required'}),400
    for key,limit in [('latitude',90),('longitude',180)]:
        if key in d and (type(d[key]) not in (float,int) or not -limit<=d[key]<=limit): return jsonify(error='Invalid '+key),400
    try:
        with connect() as db: db.execute('INSERT INTO sensors(id,station_name,state,basin,latitude,longitude,active,last_heartbeat) VALUES(?,?,?,?,?,?,1,?)',(d['id'],d['station_name'],d['state'],d['basin'],d.get('latitude'),d.get('longitude'),None))
    except Exception: return jsonify({'error':'Station ID already exists or coordinates are invalid'}),409
    return jsonify({'id':d['id']}),201

@app.get('/api/incidents')
def incidents():
    with connect() as db:
        db.execute('BEGIN')
        return jsonify(incident_history(db))
@app.patch('/api/incidents/<incident_id>')
def update_incident(incident_id):
    d=request.get_json(silent=True) or {}; state=d.get('resolution_status')
    if state not in ('Open','Investigating','Resolved'): return jsonify({'error':'resolution_status must be Open, Investigating or Resolved'}),400
    with connect() as db:
        changed=update_manual_status(db,incident_id,state,now_iso())
        if changed is None: return jsonify(error='Incident not found'),404
    return jsonify(id=incident_id,resolution_status=state,changed=changed)
@app.get('/api/alerts')
def alerts():
    with connect() as db:
        return jsonify([dict(r) for r in db.execute('''SELECT a.*,s.station_name,s.state,e.reading_id,r.observed_at
            FROM alerts a JOIN sensors s ON s.id=a.station_id
            LEFT JOIN episode_events e ON e.alert_id=a.id
            LEFT JOIN environmental_readings r ON r.id=e.reading_id ORDER BY a.created_at DESC,a.id DESC''')])

@app.get('/api/simulator/scenarios')
def scenario_catalog():
    from backend.services.scenarios import catalog
    return jsonify(catalog())


def simulate_missing_contact(station):
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        cfg=settings_dict(db)
        now=datetime.now(timezone.utc)
        old=(now-timedelta(minutes=cfg['heartbeat_timeout_minutes']+1)).isoformat(timespec='microseconds')
        # Leave a missing contact absent and only move a recent contact backwards for the probe.
        db.execute("""UPDATE sensors SET last_heartbeat=CASE
            WHEN last_heartbeat IS NULL OR last_heartbeat<? THEN last_heartbeat ELSE ? END WHERE id=?""",
            (old,old,station))
        health=record_health(db,station,cfg,now,'SIMULATED')
        result=unavailable_result(db,station,cfg,f'Simulated missed contact; health monitor classified {health}.')
        snapshot=sensor_snapshot(db,db.execute('SELECT * FROM sensors WHERE id=?',(station,)).fetchone(),cfg,now)
        return dict(result,sensor_status=health,source='SIMULATED',simulated=True,status='no packet',
                    last_heartbeat=snapshot['last_heartbeat'],last_observation=snapshot['last_observation'])


@app.post('/api/simulator/run')
def simulate():
    from backend.services.scenarios import SCENARIOS, plan, packet
    d=request.get_json()
    key=d.get('scenario')
    station=d.get('station_id','IN-GUW-01')
    if not isinstance(key,str) or key not in SCENARIOS:
        return jsonify(error='Unknown scenario'),400
    if not isinstance(station,str):
        return jsonify(error='Invalid station'),400
    with connect() as db:
        sensor=db.execute('SELECT * FROM sensors WHERE id=?',(station,)).fetchone()
        if not sensor:
            return jsonify(error='Unknown station'),404
        if not sensor['active']:
            return jsonify(error='Enable this station before running a scenario.'),409
        cfg=settings_dict(db)

    steps=[]
    started=now_iso()
    for item in plan(key,cfg['persistence_count']):
        if item['action']=='Heartbeat timeout':
            result=simulate_missing_contact(station)
            raw=None
        else:
            raw=packet(station,item,cfg)
            response,code=process_reading(raw,stale_probe=item['action']=='Stale probe')
            result=response.get_json()
            expected=400 if item['action']=='Invalid packet' else 201
            if code!=expected:
                return jsonify(error=f"Scenario stopped after {len(steps)} steps: {result.get('error','Unexpected telemetry result')}",
                               steps=steps),code if code>=400 else 409
        steps.append(dict(result,step=len(steps)+1,stage=item['stage'],action=item['action'],
                          submitted_packet=raw,simulated=True,source='SIMULATED'))

    last=steps[-1]
    return jsonify(dict(last,scenario=key,station_id=station,station_name=sensor['station_name'],
                        started_at=started,finished_at=now_iso(),persistence_count=cfg['persistence_count'],
                        alerts_enabled=cfg['alerts_enabled'],alert_minimum_tier=cfg['alert_minimum_tier'],
                        steps=steps,readings_saved=sum(step.get('id') is not None for step in steps),
                        rejected_packets=sum(step.get('rejection_id') is not None for step in steps),
                        alert_ids=[step['alert_id'] for step in steps if step.get('alert_id') is not None],
                        incidents_opened=[step['affected_incident_id'] for step in steps if step.get('incident_event')=='Confirmed'],
                        incidents_recovered=[step['affected_incident_id'] for step in steps if step.get('incident_event')=='Recovered']))

@app.post('/api/sensors/<station>/heartbeat')
def heartbeat(station):
    with connect() as db:
        if not db.execute('UPDATE sensors SET last_heartbeat=? WHERE id=?',(now_iso(),station)).rowcount: return jsonify(error='Unknown station'),404
        health=record_health(db,station,settings_dict(db),datetime.now(timezone.utc))
    return jsonify(station=station,sensor_status=health)

@app.post('/api/sensors/<station>/river-thresholds')
def station_thresholds(station):
    payload=request.get_json()
    limits=[payload.get(k) for k in ('low','moderate','high')]
    if any(type(v) not in (float,int) for v in limits) or not 0<=limits[0]<limits[1]<limits[2]<=100:
        return jsonify(error='Expected increasing river limits in meters'),400
    with connect() as db:
        if not db.execute('SELECT 1 FROM sensors WHERE id=?',(station,)).fetchone(): return jsonify(error='Unknown station'),404
        db.execute('BEGIN IMMEDIATE')
        old=db.execute('SELECT low,moderate,high FROM river_limits WHERE station=?',(station,)).fetchone()
        if not old or list(old)!=limits:
            db.execute('UPDATE confirmation SET qualifying=0 WHERE station=?',(station,))
        db.execute('INSERT OR REPLACE INTO river_limits VALUES(?,?,?,?)',(station,*limits))
    return jsonify(station=station,limits=limits)

@app.get('/api/severity-matrix')
def severity_matrix():
    with connect() as db:
        return jsonify(settings=settings_dict(db), river_overrides=[dict(r) for r in db.execute('SELECT * FROM river_limits')])

@app.get('/api/settings')
def get_settings():
    with connect() as db: return jsonify(settings_dict(db))
@app.post('/api/settings')
def save_settings():
    d=request.get_json(silent=True) or {}; allowed=set(DEFAULT_SETTINGS)
    if not isinstance(d,dict) or not d or set(d)-allowed: return jsonify({'error':'Provide one or more supported settings'}),400
    for k,v in d.items():
        if k=='alert_minimum_tier':
            if v not in ('High','Critical'): return jsonify(error='Minimum alert tier must be High or Critical'),400
        elif isinstance(DEFAULT_SETTINGS[k],bool):
            if not isinstance(v,bool): return jsonify({'error':f'{k} must be boolean'}),400
        elif type(v) not in (int,float) or not math.isfinite(v) or v<(-60 if k=='temperature_high_c' else 0): return jsonify({'error':f'{k} outside allowed range'}),400
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        previous=settings_dict(db)
        cfg=dict(previous,**d)
        if cfg['rain_high_mm']>2000 or cfg['river_high_m']>100 or cfg['temperature_high_c']>65:
            return jsonify(error='Threshold exceeds supported measurement range'),400
        for keys in [('rain_low_mm','rain_moderate_mm','rain_high_mm'),('river_low_m','river_moderate_m','river_high_m')]:
            if not cfg[keys[0]] < cfg[keys[1]] < cfg[keys[2]]: return jsonify(error='Thresholds must increase'),400
        for key in ('persistence_count','sensor_timeout_minutes','heartbeat_timeout_minutes','refresh_seconds'):
            if type(cfg[key]) is not int or not 1<=cfg[key]<=(100 if key=='persistence_count' else 86400): return jsonify(error='Invalid '+key),400
        risk_keys=[key for key in DEFAULT_SETTINGS if key.startswith(('rain_','river_','temperature_'))]+['persistence_count','heartbeat_timeout_minutes','sensor_timeout_minutes']
        if any(cfg[key]!=previous[key] for key in risk_keys):
            db.execute('UPDATE confirmation SET qualifying=0')
        for k,v in d.items(): db.execute('INSERT INTO application_settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value',(k,json.dumps(v)))
        return jsonify(settings_dict(db))

@app.get('/api/reports')
def reports(): return jsonify({'available':['daily','historical','incidents','alerts','sensors'],'formats':['csv','pdf']})
@app.get('/api/reports/<kind>.<fmt>')
def export_report(kind,fmt):
    tables={'daily':('environmental_readings','observed_at'),'historical':('environmental_readings','observed_at'),'incidents':('incidents','created_at'),'alerts':('alerts','created_at'),'sensors':('sensors','created_at')}
    if kind not in tables or fmt not in ('csv','pdf'): return jsonify({'error':'Unsupported report or format'}),404
    where=' WHERE date(observed_at)=?' if kind=='daily' else ''
    args=(request.args.get('date',now_iso()[:10]),) if where else ()
    with connect() as db: rows=[dict(r) for r in db.execute(f'SELECT * FROM {tables[kind][0]}{where} ORDER BY {tables[kind][1]} DESC',args)]
    if kind=='historical': rows,_=history_records()
    if kind=='sensors': rows=sensors().get_json()['sensors']
    if fmt=='csv':
        rows=[{k:(chr(39)+v if isinstance(v,str) and v.lstrip().startswith(('=','+','-','@')) else v) for k,v in row.items()} for row in rows]
        out=io.StringIO(); fields=list(rows[0]) if rows else ['message']; w=csv.DictWriter(out,fieldnames=fields); w.writeheader(); w.writerows(rows) if rows else w.writerow({'message':'No records'}); content=out.getvalue().encode('utf-8-sig'); mimetype='text/csv'
    else:
        try:
            from reportlab.lib.pagesizes import letter
            from reportlab.pdfgen import canvas
        except ImportError: return jsonify({'error':'PDF export requires reportlab. Install requirements.txt.'}),503
        b=io.BytesIO(); c=canvas.Canvas(b,pagesize=letter); c.setFont('Helvetica-Bold',15); c.drawString(45,755,'Environmental Telemetry Prototype — '+kind.title()); c.setFont('Helvetica',8); y=735
        c.drawString(45,y,'Educational prototype. Not an official warning or prediction system.'); y-=22
        for row in rows:
            import textwrap
            for line in textwrap.wrap(' | '.join(f'{k}: {v}' for k,v in row.items()),width=92):
                if y<45: c.showPage(); y=755; c.setFont('Helvetica',8)
                c.drawString(45,y,line); y-=12
            y-=8
        c.save(); content=b.getvalue(); mimetype='application/pdf'
    name=f'{kind}_{uuid.uuid4().hex}_report_{datetime.now().strftime("%Y%m%d_%H%M%S")}.{fmt}'; path=storage.save_report(name,content)
    return send_file(path,as_attachment=True,download_name=name,mimetype=mimetype)

@app.errorhandler(413)
def too_large(_): return jsonify({'error':'Upload is larger than 20 MB'}),413

@app.before_request
def require_object():
    if request.method in ('POST','PATCH') and request.path.startswith('/api/') and request.path!='/api/historical/upload' and not isinstance(request.get_json(silent=True),dict):
        return jsonify(error='Expected a JSON object'),400

@app.errorhandler(400)
def bad_request(error):
    return jsonify(error=str(error)),400

@app.get('/api/incidents/<incident_id>/events')
def events(incident_id):
    with connect() as db:
        db.execute('BEGIN')
        if not db.execute('SELECT 1 FROM incidents WHERE id=?',(incident_id,)).fetchone():
            return jsonify(error='Incident not found'),404
        return jsonify(event_history(db,incident_id))

init_db(); seed()
