import math
import sqlite3
import csv, io, json, uuid
from datetime import datetime, timezone, timedelta
from flask import Flask, jsonify, request, send_file
from backend.services.health import sensor_snapshot, record_health, sweep
from backend.services.incidents import incident_history, event_history, update_manual_status
from backend.auth import configure_auth
from backend.config import DEFAULT_SETTINGS
from backend.adapters.repository import (transaction, initialize, latest_readings, latest_assessment, station_details,
                                         StorageUnavailable, StorageConflict, StorageLimit, utc_stamp, DATABASE_BACKEND)
from backend.modules.risk_engine import assess, LEVELS, confirmation_details

from backend.adapters.storage import storage

app = Flask(__name__, static_folder='../frontend', static_url_path='')
configure_auth(app)
app.config['MAX_CONTENT_LENGTH'] = 20 * 1024 * 1024

def now_iso(): return datetime.now(timezone.utc).isoformat(timespec='microseconds')

def settings_dict(db):
    out=DEFAULT_SETTINGS.copy()
    for r in db.list('application_settings'):
        val=r['value']
        out[r['key']] = json.loads(val)
    return out

def seed():
    stations=[('IN-DEL-01','Delhi Central','Delhi','Yamuna',28.6139,77.2090),('IN-MUM-01','Mumbai Coast','Maharashtra','Coastal West',19.0760,72.8777),('IN-GUW-01','Guwahati Riverfront','Assam','Brahmaputra',26.1445,91.7362),('IN-KOL-01','Kolkata East','West Bengal','Ganga',22.5726,88.3639),('IN-CHN-01','Chennai South','Tamil Nadu','Coastal East',13.0827,80.2707),('IN-BLR-01','Bengaluru South','Karnataka','Cauvery',12.9716,77.5946)]
    with transaction(write=True) as db:
        for station in stations:
            if not db.get('sensors', id=station[0]):
                db.insert('sensors', **dict(zip(('id','station_name','state','basin','latitude','longitude'),station)))
        for key,value in DEFAULT_SETTINGS.items():
            if not db.get('application_settings', key=key):
                db.insert('application_settings', key=key, value=json.dumps(value))

@app.get('/')
def index(): return app.send_static_file('index.html')
@app.get('/<path:path>')
def frontend(path): return app.send_static_file(path)

@app.get('/api/dashboard')
def dashboard():
    with transaction() as db:
        readings=latest_readings(db)
        st=sorted(db.list('sensors'), key=lambda row:(row['state'],row['station_name']))
        incidents=sorted(station_details(db,'incidents'), key=lambda row:row['created_at'], reverse=True)[:8]
        cfg=settings_dict(db)
        overrides={r['station']:{'river_'+key+'_m':r[key] for key in ('low','moderate','high')} for r in db.list('river_limits')}
        states={r['station']:r for r in db.list('confirmation')}
        baselines={}
        for reading in readings:
            if reading['station_id'] not in states:
                baseline=latest_assessment(db,reading)
                if baseline: baselines[reading['id']]=baseline['risk_level']
        recent=sorted(station_details(db,'alerts'), key=lambda row:row['id'], reverse=True)[:8]
        first=min((row['id'] for row in st), default=None)
        samples=db.list('environmental_readings', station_id=first, historical=0, status='valid') if first else []
        trends=[{k:r[k] for k in ('observed_at','rainfall_mm','river_level_m')} for r in sorted(samples,key=lambda r:utc_stamp(r['observed_at']))[-30:]]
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
    return jsonify({'stations':st,'readings':enriched,'metrics':{'station_count':len(st),'rainfall_mm':avg(vals('rainfall_mm')),'river_level_m':avg(vals('river_level_m')),'temperature_c':avg(vals('temperature_c')),'sensor_health_pct':round(100*sum(health)/len(health)) if health else 0},'risk_distribution':counts,'incidents':incidents,'last_update':max((r['observed_at'] for r in readings),default=None),'alerts':recent,'trends':trends,'refresh_seconds':cfg['refresh_seconds'],'demonstration':bool(readings) and all(r['source']=='DEMONSTRATION' for r in readings)})

@app.get('/api/readings')
def readings():
    return jsonify(dashboard().get_json()['readings'])

@app.post('/api/simulator/cycle')
def simulated_cycle():
    from backend.services.simulation import generate_reading
    with transaction() as db:
        stations = sorted(row['id'] for row in db.list('sensors',active=1))
        previous = {row['station_id']:row for row in latest_readings(db) if row['simulated'] and row['status']=='valid'}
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
    state=db.get('confirmation', station=station, hazard='Environmental')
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
        with transaction(write=True) as db:
            cfg=settings_dict(db)
            result=ingest(db,data,cfg,now_iso(),stale_probe=stale_probe)
            record=db.get('environmental_readings', station_id=data['station_id'], id=result['id'])
            saved={key:record[key] for key in ('observed_at','received_at','source','simulated','status')}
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
            with transaction(write=True) as db:
                if db.get('sensors',id=station):
                    receipt=now_iso()
                    source='SIMULATED' if data.get('simulated') is True or data.get('source')=='SIMULATED' else str(data.get('source','manual'))
                    rejected=db.insert('rejected_packets',station=station,received=receipt,reason=str(ex),source=source)['id']
                    db.update('sensors',{'id':station},last_heartbeat=receipt)
                    db.update('confirmation',{'station':station},qualifying=0)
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
    with transaction() as db: stations=[{k:r[k] for k in ('id','station_name','state','basin')} for r in db.list('sensors')]
    return jsonify(rows=rows[(page-1)*size:page*size],total=len(rows),page=page,stations=stations,gaps=gaps)

def history_records():
    from backend.services.ingestion import FIELDS
    from flask import abort
    param=request.args.get('parameter')
    if param and param not in FIELDS:
        abort(400,description='Unknown parameter')
    filters={k:request.args[k] for k in ('station_id','frequency') if request.args.get(k)}
    with transaction() as db:
        stations={r['id']:r for r in db.list('sensors')}
        readings=db.list('environmental_readings', **filters)
        rows=[]
        for reading in readings:
            station=stations.get(reading['station_id'])
            if not station:
                continue
            stamp=utc_stamp(reading['observed_at']).date().isoformat()
            if request.args.get('start') and stamp<request.args['start']: continue
            if request.args.get('end') and stamp>request.args['end']: continue
            if any(request.args.get(k) and station[k]!=request.args[k] for k in ('state','basin')): continue
            if param and reading[param] is None: continue
            rows.append(dict(reading, **{k:station[k] for k in ('station_name','state','basin')}))
    rows.sort(key=lambda r:(utc_stamp(r['observed_at']),r['id']),reverse=True)
    gaps=[]; previous={}
    for row in reversed(rows):
        freq=row['frequency']
        if freq not in ('daily','hourly'): continue
        key=(row['station_id'],freq,row['source'])
        stamp=utc_stamp(row['observed_at'])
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
    if DATABASE_BACKEND=='dynamodb' and len(pending)>99:
        return jsonify(error='DynamoDB CSV imports are limited to 99 rows per atomic upload. Split the file into smaller batches.',inserted=0),400
    try:
        with transaction(write=True) as db:
            for ix,record in enumerate(pending,2):
                db.insert('environmental_readings', **dict(zip(('station_id','observed_at',*FIELDS,'source','frequency','upload_id','original_stamp'),record)), historical=1)
            storage.save_dataset(upload_id+'_'+f.filename,raw)
    except sqlite3.IntegrityError as ex:
        return jsonify(error='Duplicate observation or unknown station',inserted=0,errors=[dict(row=ix,error=str(ex))]),409 if 'UNIQUE' in str(ex) else 400
    return jsonify(inserted=len(pending),upload_id=upload_id,errors=[])

@app.get('/api/sensors')
def sensors():
    with transaction() as db:
        cfg=settings_dict(db)
        stations=[sensor_snapshot(db,s,cfg,datetime.now(timezone.utc))
                  for s in sorted(db.list('sensors'),key=lambda row:row['station_name'])]
    return jsonify(sensors=stations,settings=cfg)

@app.get('/api/sensors/<station>/health-history')
def health_history(station):
    with transaction() as db:
        if not db.get('sensors',id=station):
            return jsonify(error='Unknown station'),404
        return jsonify([{k:row[k] for k in ('stamp','status','source')} for row in sorted(db.list('health_events',station=station),key=lambda row:row['id'],reverse=True)])

@app.patch('/api/sensors/<station>/active')
def set_sensor_active(station):
    data=request.get_json()
    if type(data.get('active')) is not bool:
        return jsonify(error='active must be boolean'),400
    with transaction(write=True) as db:
        if not db.update('sensors',{'id':station},active=int(data['active'])):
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
        with transaction(write=True) as db: db.insert('sensors', **{key:d.get(key) for key in ('id','station_name','state','basin','latitude','longitude')})
    except sqlite3.IntegrityError: return jsonify({'error':'Station ID already exists or coordinates are invalid'}),409
    return jsonify({'id':d['id']}),201

@app.get('/api/incidents')
def incidents():
    with transaction() as db:
        return jsonify(incident_history(db))
@app.patch('/api/incidents/<incident_id>')
def update_incident(incident_id):
    d=request.get_json(silent=True) or {}; state=d.get('resolution_status')
    if state not in ('Open','Investigating','Resolved'): return jsonify({'error':'resolution_status must be Open, Investigating or Resolved'}),400
    with transaction(write=True) as db:
        changed=update_manual_status(db,incident_id,state,now_iso())
        if changed is None: return jsonify(error='Incident not found'),404
    return jsonify(id=incident_id,resolution_status=state,changed=changed)
@app.get('/api/alerts')
def alerts():
    with transaction() as db:
        result=[]
        for alert in station_details(db,'alerts'):
            event=db.get('episode_events',episode=alert['incident_id'],alert_id=alert['id'])
            reading=db.get('environmental_readings',station_id=alert['station_id'],id=event['reading_id']) if event and event['reading_id'] is not None else None
            result.append(dict(alert,reading_id=event['reading_id'] if event else None,observed_at=reading['observed_at'] if reading else None))
        return jsonify(sorted(result,key=lambda row:(row['created_at'],row['id']),reverse=True))

@app.get('/api/simulator/scenarios')
def scenario_catalog():
    from backend.services.scenarios import catalog
    return jsonify(catalog())


def simulate_missing_contact(station):
    with transaction(write=True) as db:
        cfg=settings_dict(db)
        now=datetime.now(timezone.utc)
        old=(now-timedelta(minutes=cfg['heartbeat_timeout_minutes']+1)).isoformat(timespec='microseconds')
        # Leave a missing contact absent and only move a recent contact backwards for the probe.
        sensor=db.get('sensors',id=station)
        if sensor['last_heartbeat'] and sensor['last_heartbeat']>=old:
            db.update('sensors',{'id':station},last_heartbeat=old)
        health=record_health(db,station,cfg,now,'SIMULATED')
        result=unavailable_result(db,station,cfg,f'Simulated missed contact; health monitor classified {health}.')
        snapshot=sensor_snapshot(db,db.get('sensors',id=station),cfg,now)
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
    with transaction() as db:
        sensor=db.get('sensors',id=station)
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
    with transaction(write=True) as db:
        if not db.update('sensors',{'id':station},last_heartbeat=now_iso()): return jsonify(error='Unknown station'),404
        health=record_health(db,station,settings_dict(db),datetime.now(timezone.utc))
    return jsonify(station=station,sensor_status=health)

@app.post('/api/sensors/<station>/river-thresholds')
def station_thresholds(station):
    payload=request.get_json()
    limits=[payload.get(k) for k in ('low','moderate','high')]
    if any(type(v) not in (float,int) for v in limits) or not 0<=limits[0]<limits[1]<limits[2]<=100:
        return jsonify(error='Expected increasing river limits in meters'),400
    with transaction(write=True) as db:
        if not db.get('sensors',id=station): return jsonify(error='Unknown station'),404
        old=db.get('river_limits',station=station)
        if not old or [old[k] for k in ('low','moderate','high')]!=limits:
            db.update('confirmation',{'station':station},qualifying=0)
        db.upsert('river_limits',station=station,**dict(zip(('low','moderate','high'),limits)))
    return jsonify(station=station,limits=limits)

@app.get('/api/severity-matrix')
def severity_matrix():
    with transaction() as db:
        return jsonify(settings=settings_dict(db), river_overrides=db.list('river_limits'))

@app.get('/api/settings')
def get_settings():
    with transaction() as db: return jsonify(settings_dict(db))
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
    with transaction(write=True) as db:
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
            db.update('confirmation',{},qualifying=0)
        for k,v in d.items(): db.upsert('application_settings',key=k,value=json.dumps(v))
        return jsonify(settings_dict(db))

@app.get('/api/reports')
def reports(): return jsonify({'available':['daily','historical','incidents','alerts','sensors'],'formats':['csv','pdf']})
@app.get('/api/reports/<kind>.<fmt>')
def export_report(kind,fmt):
    tables={'daily':('environmental_readings','observed_at'),'historical':('environmental_readings','observed_at'),'incidents':('incidents','created_at'),'alerts':('alerts','created_at'),'sensors':('sensors','created_at')}
    if kind not in tables or fmt not in ('csv','pdf'): return jsonify({'error':'Unsupported report or format'}),404
    if kind=='historical':
        rows,_=history_records()
    elif kind=='sensors':
        rows=sensors().get_json()['sensors']
    else:
        table,field=tables[kind]
        with transaction() as db:
            rows=sorted(db.list(table),key=lambda row:row[field],reverse=True)
        if kind=='daily':
            day=request.args.get('date',now_iso()[:10])
            rows=[row for row in rows if utc_stamp(row['observed_at']).date().isoformat()==day]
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
    with transaction() as db:
        if not db.get('incidents',id=incident_id):
            return jsonify(error='Incident not found'),404
        return jsonify(event_history(db,incident_id))

@app.errorhandler(StorageConflict)
def storage_conflict(error):
    return jsonify(error=str(error)),409

@app.errorhandler(StorageLimit)
def storage_limit(error):
    return jsonify(error=str(error)),400

@app.errorhandler(StorageUnavailable)
def storage_unavailable(error):
    return jsonify(error=str(error)),503

initialize(); seed()
