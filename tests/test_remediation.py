import io
import tempfile
import time
from unittest.mock import patch
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from datetime import datetime,timezone,timedelta
from backend import database
from test_api import signed_client

class ProductionPaths(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        files = patch.multiple("backend.adapters.storage", DATASET_DIR=Path(tmp.name), REPORTS_DIR=Path(tmp.name))
        files.start()
        self.addCleanup(files.stop)
        database.DB_PATH=Path(tmp.name)/'qa.db'
        from backend.app import app,seed
        database.init_db()
        seed()
        self.c=signed_client(app)
        # These regression cases start with a known, previously confirmed Normal baseline.
        # Fresh-install behavior is exercised independently in the browser test.
        stamp=datetime.now(timezone.utc).isoformat()
        with database.connect() as db:
            for station, in db.execute("SELECT id FROM sensors").fetchall():
                reading=db.execute("INSERT INTO environmental_readings(station_id,observed_at,rainfall_mm,river_level_m,temperature_c,source,simulated) VALUES(?,?,2,1,25,'SIMULATED',1)",(station,stamp))
                db.execute("INSERT INTO risk_assessments(station_id,reading_id,assessed_at,risk_level,score,explanation) VALUES(?,?,?,'Normal',0,'QA baseline')",(station,reading.lastrowid,stamp))
                db.execute("UPDATE sensors SET last_heartbeat=? WHERE id=?",(stamp,station))
        self.station='IN-GUW-01'
    def sim(self,key):
        r=self.c.post('/api/simulator/run',json=dict(station_id=self.station,scenario=key))
        self.assertEqual(r.status_code,200,r.data)
        return r.json
    def get(self,key): return self.c.get('/api/'+key).json
    def test_episode(self):
        first=self.sim('multiple_hazards')
        self.assertEqual(first['risk_level'],'Normal')
        self.assertEqual(self.get('alerts'),[])
        database.init_db()
        self.sim('multiple_hazards')
        self.sim('multiple_hazards')
        self.assertEqual(len(self.get('alerts')),1)
        episode=self.get('incidents')[0]['id']
        self.sim('recovery')
        self.assertEqual([e['event'] for e in self.get('incidents/'+episode+'/events')],['Confirmed','Alert logged','Recovered'])
        self.sim('sustained')
        self.assertEqual(len(self.get('incidents')),2)
    def test_spike(self):
        self.sim('false_alarm')
        self.assertEqual(self.get('incidents'),[])
    def test_escalate(self):
        for _ in range(2):
            r=self.c.post('/api/readings',json=dict(station_id=self.station,observed_at=datetime.now(timezone.utc).isoformat(),rainfall_mm=100,temperature_c=40))
            self.assertEqual(r.json['raw_level'],'High')
        self.sim('sustained')
        self.assertEqual(len(self.get('alerts')),2)
        self.assertEqual(len(self.get('incidents')),1)
    def test_concurrent_retries(self):
        from backend.app import app
        self.sim('multiple_hazards')
        reading=dict(station_id=self.station,observed_at=datetime.now(timezone.utc).isoformat(),rainfall_mm=100,river_level_m=9)
        def submit(_):return signed_client(app).post('/api/readings',json=reading).status_code
        with ThreadPoolExecutor(4) as pool:
            self.assertEqual(sorted(pool.map(submit,range(4))),[201,409,409,409])
        self.assertEqual(len(self.get('incidents')),1)
        self.assertEqual(len(self.get('alerts')),1)
    def test_sensor_faults(self):
        for key,status in [('stale_data','Stale'),('invalid_reading','Invalid'),('missing_heartbeat','Missing')]:
            self.sim(key)
            r=next(r for r in self.get('dashboard')['readings'] if r['station_id']==self.station)
            self.assertEqual((r['sensor_status'],r['risk_level']),(status,'Unavailable'))
        self.sim('normal')
        self.assertEqual(next(r['sensor_status'] for r in self.get('sensors')['sensors'] if r['id']==self.station),'Active')
    def test_worker(self):
        from backend.services.health import monitor
        monitor.start()
        try:
            thread=monitor.thread
            monitor.start()
            self.assertIs(thread,monitor.thread)
            with database.connect() as db:db.execute("UPDATE sensors SET last_heartbeat=NULL WHERE id=?",(self.station,))
            time.sleep(2.2)
            with database.connect() as db:self.assertEqual(db.execute("SELECT count(*) FROM health_events WHERE station=? AND status='Missing'",(self.station,)).fetchone()[0],1)
        finally:monitor.stop()
    def test_bad_inputs(self):
        for fields in [{},{'observed_at':'bad','rainfall_mm':2},{'rainfall_mm':'bad'},{'temperature_c':'nan'}]:
            d=dict(station_id=self.station,observed_at=datetime.now(timezone.utc).isoformat())
            self.assertEqual(self.c.post('/api/readings',json=d|fields).status_code,400)
        self.assertEqual(self.c.post('/api/settings',json={'rain_low_mm':999}).status_code,400)
    def test_archive(self):
        stamp=self.get('dashboard')['last_update']
        raw = (Path(__file__).parent / 'fixtures' / 'archive.csv').read_bytes()
        r=self.c.post('/api/historical/upload',data={'file':(io.BytesIO(raw),'archive.csv')})
        self.assertEqual(r.json['inserted'],2)
        self.assertEqual(self.get('dashboard')['last_update'],stamp)
        self.assertEqual(self.get('alerts'),[])
        page=self.get('historical?frequency=daily&parameter=rainfall_mm&page_size=1&page=2')
        self.assertEqual(page['total'],2)
        self.assertEqual(page['rows'][0]['rainfall_mm'],0)
        self.assertEqual(page['gaps'][0]['count'],1)
        for path,found in [('daily.csv',False),('historical.csv?frequency=daily',True)]:
            r=self.c.get('/api/reports/'+path)
            try:self.assertEqual(b'Fixture' in r.data,found)
            finally:r.close()
    def test_process_restart(self):
        import subprocess,os,sys
        env=dict(os.environ,APP_DB_PATH=str(database.DB_PATH))
        script="import sys;sys.path.insert(0,'tests');from test_api import signed_client;from backend.app import app;c=signed_client(app);print(c.post('/api/simulator/run',json={'scenario':'multiple_hazards'}).json['risk_level'],len(c.get('/api/incidents').json))"
        for expected in ['Normal 0','Critical 1','Critical 1']:
            self.assertEqual(subprocess.check_output([sys.executable,'-c',script],env=env,text=True).strip(),expected)
    def test_worker_stale_no_browser(self):
        from backend.services.health import monitor
        with database.connect() as db:
            db.execute("UPDATE environmental_readings SET observed_at=? WHERE station_id=?",((datetime.now(timezone.utc)-timedelta(hours=3)).isoformat(),self.station))
        monitor.start()
        try:
            time.sleep(1.2)
            with database.connect() as db:self.assertEqual(db.execute('SELECT status FROM health_events WHERE station=? ORDER BY id DESC LIMIT 1',(self.station,)).fetchone()[0],'Stale')
        finally: monitor.stop()
    def test_station_thresholds_and_boundaries(self):
        self.assertEqual(self.c.post('/api/sensors/'+self.station+'/river-thresholds',json=dict(low=1,moderate=2,high=3)).status_code,200)
        for value,points in [(0.99,0),(1,1),(1.99,1),(2,2),(2.99,2),(3,3)]:
            d=dict(station_id=self.station,observed_at=datetime.now(timezone.utc).isoformat(),river_level_m=value)
            self.assertEqual(self.c.post('/api/readings',json=d).json['score'],points)
    def test_atomic_csv_and_settings(self):
        raw=b'station_id,observed_at,rainfall_mm\nIN-GUW-01,2018-01-01T00:00:00Z,0\nIN-GUW-01,bad,2'
        r=self.c.post('/api/historical/upload',data={'file':(io.BytesIO(raw),'bad.csv')})
        self.assertEqual((r.status_code,r.json['inserted']),(400,0))
        before=self.get('settings')
        self.assertEqual(self.c.post('/api/settings',json=dict(refresh_seconds=5,persistence_count=0)).status_code,400)
        self.assertEqual(self.get('settings'),before)

    def test_matrix_config_matches_dashboard_and_ingestion(self):
        self.assertEqual(self.c.post('/api/settings',json={'rain_low_mm':20}).status_code,200)
        self.assertEqual(self.c.post('/api/sensors/'+self.station+'/river-thresholds',json=dict(low=1,moderate=2,high=3)).status_code,200)
        matrix=self.get('severity-matrix')
        self.assertEqual(matrix['settings']['rain_low_mm'],20)
        self.assertEqual(matrix['river_overrides'][0]['high'],3)
        reading=dict(station_id=self.station,observed_at=datetime.now(timezone.utc).isoformat(),river_level_m=3,rainfall_mm=20)
        result=self.c.post('/api/readings',json=reading).json
        dashboard=next(r for r in self.get('dashboard')['readings'] if r['station_id']==self.station)
        self.assertEqual(result['score'],4)
        self.assertEqual(dashboard['indicators'],result['indicators'])
        for patch in [{'rain_high_mm':2001},{'river_high_m':101},{'temperature_high_c':66}]:
            self.assertEqual(self.c.post('/api/settings',json=patch).status_code,400)

    def test_simulated_telemetry_cycles(self):
        from backend.services.simulation import generate_reading
        from backend.services.ingestion import FIELDS, normalize
        from random import Random
        rng=Random(2026)
        samples=[generate_reading(self.station,rng=rng) for _ in range(20)]
        for field in FIELDS:
            self.assertGreater(len({r[field] for r in samples}),1)
        for sample in samples:
            self.assertEqual(normalize(sample)['source'],'SIMULATED')
        with database.connect() as db:
            db.execute('UPDATE sensors SET active=0 WHERE id=?',('IN-DEL-01',))
            before=db.execute('SELECT count(*) FROM environmental_readings').fetchone()[0]
        records=[]
        for _ in range(3):
            result=self.c.post('/api/simulator/cycle',json={})
            self.assertEqual(result.status_code,201,result.data)
            self.assertEqual(len(result.json['saved']),5)
            records.extend(result.json['saved'])
        self.assertEqual(len({(r['station_id'],r['observed_at']) for r in records}),15)
        with database.connect() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM environmental_readings').fetchone()[0],before+15)
        latest=next(r for r in self.get('readings') if r['station_id']==self.station)
        self.assertEqual(latest['source'],'SIMULATED')
        self.assertTrue(latest['simulated'])
        self.assertEqual(latest['id'],next(r['id'] for r in reversed(records) if r['station_id']==self.station))
        self.assertEqual(self.c.post('/api/readings',json=records[-1]).status_code,409)

    def test_telemetry_validation(self):
        from backend.services.simulation import generate_reading
        for changes,expected in [
            ({'station_id':'unknown'},404),({'observed_at':'bad'},400),
            ({'units':{'rainfall_mm':'inches'}},400),({'humidity_pct':101},400),
            ({'wind_speed_kmh':-1},400),({'simulated':'false'},400),
        ]:
            record=generate_reading(self.station)
            self.assertEqual(self.c.post('/api/readings',json=record|changes).status_code,expected)

    def test_sensor_timestamps_and_first_invalid_packet(self):
        station='QA-NEW'
        self.assertEqual(self.c.post('/api/sensors',json=dict(id=station,station_name='QA',state='Assam',basin='QA')).status_code,201)
        def sensor():
            return next(r for r in self.get('sensors')['sensors'] if r['id']==station)
        self.assertEqual(sensor()['sensor_status'],'Missing')
        self.assertIsNone(sensor()['last_observation'])
        self.assertEqual(self.c.post('/api/readings',json=dict(station_id=station,observed_at=datetime.now(timezone.utc).isoformat(),rainfall_mm=-1)).status_code,400)
        self.assertEqual(sensor()['sensor_status'],'Invalid')
        self.assertIsNone(sensor()['last_observation'])
        from backend.services.simulation import generate_reading
        record=generate_reading(station)
        self.assertEqual(self.c.post('/api/readings',json=record).status_code,201)
        fresh=sensor()
        self.assertEqual(fresh['sensor_status'],'Active')
        self.assertEqual(fresh['last_observation'],record['observed_at'])
        self.assertGreaterEqual(fresh['last_heartbeat'],fresh['last_observation'])
        self.assertEqual(self.c.post('/api/sensors/'+station+'/heartbeat',json={}).status_code,200)
        self.assertEqual(sensor()['last_observation'],fresh['last_observation'])
        self.assertEqual(sensor()['last_received'],fresh['last_received'])
        self.assertEqual(self.c.patch('/api/sensors/'+station+'/active',json={'active':False}).json['sensor_status'],'Inactive')
        row=next(r for r in self.get('dashboard')['readings'] if r['station_id']==station)
        self.assertEqual((row['risk_level'],row['raw_level'],row['score']),('Unavailable','Unavailable',None))
        self.assertEqual(self.c.patch('/api/sensors/'+station+'/active',json={'active':True}).json['sensor_status'],'Active')
        states=[r['status'] for r in self.get('sensors/'+station+'/health-history')]
        self.assertEqual(states,['Active','Inactive','Active','Invalid'])

    def test_health_timeout_boundaries(self):
        from backend.services.health import status
        from backend.config import DEFAULT_SETTINGS
        now=datetime.now(timezone.utc)
        cfg=dict(DEFAULT_SETTINGS,heartbeat_timeout_minutes=2,sensor_timeout_minutes=1)
        def classify(heartbeat_age,observation_age):
            sensor={'active':True,'last_heartbeat':(now-timedelta(seconds=heartbeat_age)).isoformat()}
            reading={'station_id':self.station,'observed_at':(now-timedelta(seconds=observation_age)).isoformat(),
                     'rainfall_mm':5,'status':'valid'}
            return status(sensor,reading,cfg,now)
        for hb,obs,expected in [(119.99,59.99,'Active'),(120,59,'Missing'),(120.01,59,'Missing'),
                                (0,60,'Stale'),(0,60.01,'Stale'),(0,-1,'Invalid')]:
            self.assertEqual(classify(hb,obs),expected)

    def test_health_scenarios_persist_and_recover(self):
        for scenario,expected in [('missing_heartbeat','Missing'),('stale_data','Stale'),('invalid_reading','Invalid')]:
            self.sim(scenario)
            row=next(r for r in self.get('sensors')['sensors'] if r['id']==self.station)
            self.assertEqual(row['sensor_status'],expected)
            self.assertEqual(self.get('sensors/'+self.station+'/health-history')[0]['status'],expected)
            risk=next(r for r in self.get('dashboard')['readings'] if r['station_id']==self.station)
            self.assertEqual((risk['risk_level'],risk['raw_level'],risk['score']),('Unavailable','Unavailable',None))
            self.sim('normal')
            self.assertEqual(self.get('sensors/'+self.station+'/health-history')[0]['status'],'Active')
        self.sim('stale_data')
        stale=next(r for r in self.get('sensors')['sensors'] if r['id']==self.station)
        self.assertGreater(stale['last_heartbeat'],stale['last_observation'])
        self.assertEqual(self.c.post('/api/sensors/'+self.station+'/heartbeat',json={}).json['sensor_status'],'Stale')

    def test_worker_detects_missing_and_stale_in_server_process(self):
        import subprocess,sys,os
        from contextlib import closing
        import sqlite3
        self.c.post('/api/settings',json=dict(heartbeat_timeout_minutes=1,sensor_timeout_minutes=1))
        now=datetime.now(timezone.utc)
        with database.connect() as db:
            db.execute('UPDATE sensors SET last_heartbeat=? WHERE id=?',((now-timedelta(minutes=2)).isoformat(),self.station))
            db.execute('UPDATE environmental_readings SET observed_at=? WHERE station_id=?',((now-timedelta(minutes=2)).isoformat(),'IN-DEL-01'))
        # Use the same worker lifecycle as run.py in a separate Python process, without HTTP requests.
        script='from backend.app import app; from backend.services.health import monitor; import time; monitor.start(); time.sleep(2.4); monitor.stop()'
        subprocess.run([sys.executable,'-c',script],env=dict(os.environ,APP_DB_PATH=str(database.DB_PATH)),check=True)
        with closing(sqlite3.connect(database.DB_PATH)) as db:
            for station,expected in [(self.station,'Missing'),('IN-DEL-01','Stale')]:
                self.assertEqual(db.execute('SELECT status FROM health_events WHERE station=? ORDER BY id DESC LIMIT 1',(station,)).fetchone()[0],expected)
                self.assertEqual(db.execute('SELECT count(*) FROM health_events WHERE station=? AND status=?',(station,expected)).fetchone()[0],1)

    def test_risk_confirmation_ui_projection_and_reduction(self):
        def current():
            return next(r for r in self.get('dashboard')['readings'] if r['station_id']==self.station)
        first=self.sim('multiple_hazards')
        self.assertEqual((first['raw_level'],first['risk_level'],first['qualifying'],first['required']),('Critical','Normal',1,2))
        for field in ('raw_level','risk_level','confirmed_level','score','confirmation_status','qualifying','required','confirmation_reason'):
            self.assertEqual(first[field],current()[field])
        confirmed=self.sim('multiple_hazards')
        self.assertEqual((confirmed['risk_level'],confirmed['confirmation_status']),('Critical','Confirmed'))
        self.assertEqual(len(self.get('incidents')),1)
        first_reduction=self.sim('combined_high')
        self.assertEqual((first_reduction['raw_level'],first_reduction['risk_level'],first_reduction['confirmation_status']),('High','Critical','Pending'))
        second_reduction=self.sim('combined_high')
        self.assertEqual(second_reduction['risk_level'],'High')
        self.assertEqual(len(self.get('alerts')),1)
        first_normal=self.sim('normal')
        self.assertEqual((first_normal['risk_level'],first_normal['confirmation_status']),('High','Pending'))
        self.assertEqual(self.sim('normal')['risk_level'],'Normal')
        self.assertEqual(self.get('incidents')[0]['alert_status'],'Recovered')

    def test_partial_measurements_cannot_confirm_recovery(self):
        self.sim('sustained')
        for _ in range(2):
            result=self.c.post('/api/readings',json=dict(station_id=self.station,observed_at=datetime.now(timezone.utc).isoformat(),rainfall_mm=0)).json
            self.assertEqual((result['risk_level'],result['confirmed_level'],result['evidence'],result['qualifying']),('Unavailable','Critical','Partial',0))
        self.assertEqual(self.get('incidents')[0]['alert_status'],'Monitoring')
        self.assertEqual(self.sim('normal')['risk_level'],'Critical')
        self.assertEqual(self.sim('normal')['risk_level'],'Normal')

    def test_risk_rule_changes_restart_pending_confirmation(self):
        first=self.sim('multiple_hazards')
        self.assertEqual(first['qualifying'],1)
        self.assertEqual(self.c.post('/api/settings',json={'rain_high_mm':99}).status_code,200)
        self.assertEqual(self.sim('multiple_hazards')['confirmation_status'],'Pending')
        self.assertEqual(self.get('alerts'),[])
        self.assertEqual(self.c.post('/api/sensors/'+self.station+'/river-thresholds',json=dict(low=4,moderate=6,high=8)).status_code,200)
        self.assertEqual(self.sim('multiple_hazards')['qualifying'],1)
        self.assertEqual(self.sim('multiple_hazards')['risk_level'],'Critical')
        self.assertEqual(len(self.get('alerts')),1)

    def test_faults_and_different_tiers_break_pending_sequence(self):
        for scenario in ('missing_heartbeat','stale_data','invalid_reading'):
            self.sim('normal')
            self.assertEqual(self.sim('multiple_hazards')['qualifying'],1)
            self.sim(scenario)
            next_result=self.sim('multiple_hazards')
            self.assertEqual((next_result['qualifying'],next_result['confirmation_status']),(1,'Pending'))
        self.sim('normal')
        self.assertEqual(self.sim('combined_high')['qualifying'],1)
        self.assertEqual(self.sim('multiple_hazards')['qualifying'],1)
        self.assertEqual(self.get('alerts'),[])
        self.sim('normal')
        result=self.sim('false_alarm')
        spike=next(step for step in result['steps'] if step['raw_level']=='Critical')
        self.assertEqual((spike['risk_level'],spike['confirmation_status']),('Normal','Pending'))
        self.assertEqual(result['risk_level'],'Normal')
        self.assertEqual(self.get('alerts'),[])

    def test_weather_only_and_new_station_baseline(self):
        station='QA-NEW-RISK'
        self.assertEqual(self.c.post('/api/sensors',json=dict(id=station,station_name='QA',state='Assam',basin='QA')).status_code,201)
        def post(**fields):
            response=self.c.post('/api/readings',json=dict(station_id=station,observed_at=datetime.now(timezone.utc).isoformat(),**fields))
            self.assertEqual(response.status_code,201,response.data)
            return response.json
        self.assertEqual(post(humidity_pct=90)['risk_level'],'Unavailable')
        first=post(rainfall_mm=0,river_level_m=1,temperature_c=25)
        self.assertEqual((first['risk_level'],first['raw_level'],first['confirmation_status']),('Unavailable','Normal','Pending'))
        self.assertEqual(post(rainfall_mm=0,river_level_m=1,temperature_c=25)['risk_level'],'Normal')

    def test_risk_settings_persistence_three_and_station_isolation(self):
        self.c.post('/api/settings',json={'persistence_count':3})
        for count in (1,2,3):
            result=self.sim('multiple_hazards')
            self.assertEqual(result['qualifying'],count)
            self.assertEqual(result['risk_level'],'Critical' if count==3 else 'Normal')
            other=self.c.post('/api/simulator/run',json=dict(scenario='normal',station_id='IN-DEL-01')).json
            self.assertEqual(other['risk_level'],'Normal')
        self.assertEqual(len(self.get('alerts')),1)

    def test_complete_incident_history_and_unique_tier_alerts(self):
        first=self.sim('combined_high')
        self.assertEqual(first['confirmation_status'],'Pending')
        self.assertEqual(self.get('incidents'),[])
        self.sim('combined_high')
        self.sim('combined_high')
        episode=self.get('incidents')[0]['id']
        self.assertEqual([a['risk_level'] for a in self.get('alerts')],['High'])
        self.sim('sustained')
        for _ in range(2): self.sim('combined_high')
        self.sim('sustained')
        incident=self.get('incidents')[0]
        self.assertEqual((incident['id'],incident['episode_tier'],incident['peak_tier'],incident['alert_count']),
                         (episode,'Critical','Critical',2))
        self.assertEqual([a['risk_level'] for a in self.get('alerts')],['Critical','High'])
        events=self.get('incidents/'+episode+'/events')
        self.assertEqual([e['event'] for e in events],
                         ['Confirmed','Alert logged','Escalated','Alert logged','Decreased','Escalated','Alert suppressed'])
        opened=events[0]
        self.assertEqual(opened['details']['indicators']['rainfall_mm']['value'],100)
        self.assertEqual(opened['details']['score'],4)
        self.assertEqual(opened['details']['source'],'SIMULATED')
        self.assertTrue(opened['details']['observed_at'])
        self.assertTrue(opened['details']['reason'])
        alerts=self.get('alerts')
        self.assertTrue(all(a['status']=='SIMULATED' and a['reading_id'] and a['observed_at'] for a in alerts))
        self.assertEqual({e['alert_id'] for e in events if e['alert_id'] is not None},{a['id'] for a in alerts})
        self.assertTrue(all(e['reading_id'] for e in events))
        self.assertTrue(all(e['episode']==episode for e in events))
        self.assertEqual(incident['environment_status'],'Ongoing')
        # Changing rules cannot rewrite evidence captured at the original transition.
        self.c.post('/api/settings',json={'rain_high_mm':95})
        self.assertEqual(self.get('incidents/'+episode+'/events')[0],opened)

    def test_manual_resolution_and_recovery_remain_independent(self):
        self.sim('sustained')
        episode=self.get('incidents')[0]['id']
        route='/api/incidents/'+episode
        for status in ('Investigating','Resolved'):
            self.assertTrue(self.c.patch(route,json={'resolution_status':status}).json['changed'])
            self.assertFalse(self.c.patch(route,json={'resolution_status':status}).json['changed'])
        self.sim('sustained')
        row=self.get('incidents')[0]
        self.assertEqual((row['environment_status'],row['resolution_status'],row['episode_tier']),('Ongoing','Resolved','Critical'))
        self.assertEqual(len(self.get('alerts')),1)
        self.assertEqual(self.get('incidents/'+episode+'/events')[-1]['event'],'Manual Resolved')
        self.sim('normal')
        self.assertEqual(self.get('incidents')[0]['environment_status'],'Ongoing')
        self.sim('normal')
        row=self.get('incidents')[0]
        self.assertEqual((row['environment_status'],row['resolution_status'],row['episode_tier'],row['peak_tier']),
                         ('Recovered','Resolved','Normal','Critical'))
        self.assertTrue(row['recovered_at'])
        self.assertTrue(row['manual_updated_at'])
        events=self.get('incidents/'+episode+'/events')
        self.assertEqual([e['event'] for e in events],['Confirmed','Alert logged','Manual Investigating','Manual Resolved','Recovered'])
        self.assertEqual(events[-1]['details']['score'],0)
        self.sim('sustained')
        new=self.get('incidents')[0]
        self.assertNotEqual(new['id'],episode)
        self.assertEqual((new['environment_status'],new['resolution_status'],new['alert_count']),('Ongoing','Open',1))
        self.assertEqual(len(self.get('alerts')),2)
        self.assertEqual(self.c.get('/api/incidents/unknown/events').status_code,404)
        self.assertEqual(self.c.patch(route,json={'resolution_status':'Recovered'}).status_code,400)

    def test_notification_policy_and_suppressed_transitions(self):
        self.assertEqual(self.c.post('/api/settings',json={'alert_minimum_tier':'Moderate'}).status_code,400)
        self.assertEqual(self.c.post('/api/settings',json={'alert_minimum_tier':'Critical'}).status_code,200)
        self.sim('combined_high')
        self.sim('combined_high')
        episode=self.get('incidents')[0]['id']
        self.assertEqual(self.get('alerts'),[])
        events=self.get('incidents/'+episode+'/events')
        self.assertEqual(events[-1]['event'],'Alert suppressed')
        self.assertIn('minimum',events[-1]['details']['notification_reason'])
        self.sim('sustained')
        self.assertEqual([a['risk_level'] for a in self.get('alerts')],['Critical'])
        self.sim('recovery')
        self.c.post('/api/settings',json={'alerts_enabled':False})
        self.sim('sustained')
        second=self.get('incidents')[0]['id']
        self.assertNotEqual(episode,second)
        self.assertEqual(len(self.get('alerts')),1)
        self.assertIn('disabled',self.get('incidents/'+second+'/events')[-1]['details']['notification_reason'])
        self.c.post('/api/settings',json={'alerts_enabled':True})
        self.sim('sustained')
        self.assertEqual(len(self.get('alerts')),1)
        self.sim('recovery')
        for _ in range(2):
            data=dict(station_id=self.station,observed_at=datetime.now(timezone.utc).isoformat(),
                      rainfall_mm=120,river_level_m=9,temperature_c=42,source='QA test fixture')
            self.assertEqual(self.c.post('/api/readings',json=data).status_code,201)
        self.assertEqual(self.get('alerts')[0]['status'],'LOGGED')

    def test_incident_and_alert_history_restart(self):
        import subprocess,os,sys,json
        self.sim('combined_high')
        self.sim('combined_high')
        self.sim('sustained')
        episode=self.get('incidents')[0]['id']
        self.c.patch('/api/incidents/'+episode,json={'resolution_status':'Investigating'})
        self.sim('recovery')
        expected=[self.get('incidents'),self.get('alerts'),self.get('incidents/'+episode+'/events')]
        script=f"import json;import sys;sys.path.insert(0,'tests');from test_api import signed_client;from backend.app import app;c=signed_client(app);print(json.dumps([c.get('/api/incidents').json,c.get('/api/alerts').json,c.get('/api/incidents/{episode}/events').json]))"
        actual=json.loads(subprocess.check_output([sys.executable,'-c',script],env=dict(os.environ,APP_DB_PATH=str(database.DB_PATH)),text=True))
        self.assertEqual(actual,expected)

    def test_incident_evidence_immutable_and_sensor_failure_does_not_recover(self):
        import sqlite3
        self.sim('sustained')
        episode=self.get('incidents')[0]['id']
        for scenario in ('missing_heartbeat','stale_data','invalid_reading'):
            self.sim(scenario)
            self.assertEqual(self.get('incidents')[0]['environment_status'],'Ongoing')
        self.assertEqual(len(self.get('alerts')),1)
        for operation in ("UPDATE episode_events SET tier='Normal' WHERE episode=?", "DELETE FROM episode_events WHERE episode=?"):
            with self.assertRaises(sqlite3.IntegrityError):
                with database.connect() as db: db.execute(operation,(episode,))
        self.assertEqual(len(self.get('incidents/'+episode+'/events')),2)

    def test_scenario_catalog_and_individual_presets(self):
        catalog=self.get('simulator/scenarios')
        self.assertEqual(len(catalog),14)
        self.assertEqual(len({item['id'] for item in catalog}),14)
        for key,score,tier in [('normal',0,'Normal'),('heavy_rain',3,'Moderate'),
                               ('rising_river',3,'Moderate'),('high_temperature',1,'Low'),
                               ('combined_high',4,'High'),('multiple_hazards',7,'Critical')]:
            self.sim('recovery')
            before=len(self.get('alerts'))
            first=self.sim(key)
            self.assertEqual((first['score'],first['raw_level'],first['sensor_status']),(score,tier,'Active'))
            self.assertEqual(first['readings_saved'],1)
            self.assertEqual(first['alert_ids'],[])
            self.assertEqual(first['source'],'SIMULATED')
            self.assertEqual(first['risk_level'],'Normal')
            self.assertEqual(first['confirmation_status'],'Confirmed' if tier=='Normal' else 'Pending')
            second=self.sim(key)
            self.assertEqual(second['risk_level'],tier)
            logged=1 if tier in ('High','Critical') else 0
            self.assertEqual(len(second['alert_ids']),logged)
            self.assertEqual(len(self.get('alerts')),before+logged)
            with database.connect() as db:
                row=db.execute('SELECT * FROM environmental_readings WHERE id=?',(first['id'],)).fetchone()
                self.assertEqual((row['station_id'],row['source'],row['simulated'],row['status']),
                                 (self.station,'SIMULATED',1,'valid'))
                self.assertEqual(row['rainfall_mm'],first['submitted_packet']['rainfall_mm'])
                self.assertEqual(db.execute('SELECT score FROM risk_assessments WHERE reading_id=?',(first['id'],)).fetchone()[0],score)

    def test_gradual_escalation_actual_transition_and_alert_ids(self):
        result=self.sim('gradual_escalation')
        self.assertEqual(result['readings_saved'],10)
        self.assertEqual([s['raw_level'] for s in result['steps']],
                         ['Normal']*2+['Low']*2+['Moderate']*2+['High']*2+['Critical']*2)
        self.assertEqual([s['risk_level'] for s in result['steps']],
                         ['Normal','Normal','Normal','Low','Low','Moderate','Moderate','High','High','Critical'])
        self.assertEqual([s['score'] for s in result['steps']],[0,0,1,1,2,2,4,4,7,7])
        self.assertEqual(len(result['incidents_opened']),1)
        self.assertEqual(len(result['alert_ids']),2)
        alerts=self.get('alerts')
        self.assertEqual([a['risk_level'] for a in alerts],['Critical','High'])
        self.assertEqual(set(result['alert_ids']),{a['id'] for a in alerts})
        with database.connect() as db:
            for step in result['steps']:
                row=db.execute('SELECT source,simulated,observed_at FROM environmental_readings WHERE id=?',(step['id'],)).fetchone()
                self.assertEqual(tuple(row),('SIMULATED',1,step['submitted_packet']['observed_at']))
                if step['alert_id'] is not None:
                    self.assertEqual(db.execute('SELECT risk_level FROM alerts WHERE id=?',(step['alert_id'],)).fetchone()[0],step['risk_level'])
                else:
                    self.assertEqual(step['alert_outcome'],'Not triggered')
        repeated=self.sim('sustained')
        self.assertEqual(repeated['alert_ids'],[])
        self.assertEqual(repeated['incidents_opened'],[])
        self.assertEqual(len(self.get('incidents')),1)

    def test_temporary_spike_respects_persistence_and_notifications(self):
        for count in (2,3,1):
            self.c.post('/api/settings',json={'persistence_count':count})
            result=self.sim('false_alarm')
            self.assertEqual(result['readings_saved'],2*count+1)
            spike=next(s for s in result['steps'] if s['stage']=='Temporary spike')
            self.assertEqual((spike['raw_level'],spike['score']),('Critical',7))
            self.assertEqual(spike['confirmation_status'],'Confirmed' if count==1 else 'Pending')
            self.assertEqual(len(result['alert_ids']),1 if count==1 else 0)
            self.assertEqual(result['risk_level'],'Normal')
        self.c.post('/api/settings',json={'persistence_count':3,'alerts_enabled':False})
        hazard=self.sim('sustained')
        self.assertEqual((hazard['readings_saved'],hazard['risk_level']),(3,'Critical'))
        self.assertEqual(len(hazard['incidents_opened']),1)
        self.assertEqual(hazard['alert_ids'],[])
        self.assertEqual(hazard['steps'][-1]['alert_outcome'],'Suppressed')
        self.assertIn('disabled',hazard['steps'][-1]['notification_reason'])

    def test_scenario_fault_records_and_separate_sensor_recovery(self):
        sustained=self.sim('sustained')
        incident=sustained['incident_id']
        for key,health in [('missing_heartbeat','Missing'),('stale_data','Stale'),('invalid_reading','Invalid')]:
            fault=self.sim(key)
            self.assertEqual((fault['risk_level'],fault['sensor_status'],fault['source']),('Unavailable',health,'SIMULATED'))
            self.assertEqual(len(fault['steps']),1)
            self.assertEqual(fault['alert_ids'],[])
            self.assertEqual(fault['confirmed_level'],'Critical')
            with database.connect() as db:
                hp=db.execute('SELECT status,source FROM health_events WHERE station=? ORDER BY id DESC LIMIT 1',(self.station,)).fetchone()
                self.assertEqual(tuple(hp),(health,'SIMULATED'))
                if key=='missing_heartbeat':
                    self.assertEqual(fault['readings_saved'],0)
                    self.assertIsNone(fault['submitted_packet'])
                elif key=='stale_data':
                    row=db.execute('SELECT * FROM environmental_readings WHERE id=?',(fault['id'],)).fetchone()
                    self.assertEqual((row['status'],row['source'],row['historical']),('stale','SIMULATED',0))
                    self.assertGreater(datetime.fromisoformat(row['received_at'])-datetime.fromisoformat(row['observed_at']),timedelta(minutes=60))
                    self.assertEqual(db.execute('SELECT count(*) FROM risk_assessments WHERE reading_id=?',(fault['id'],)).fetchone()[0],0)
                else:
                    rejected=db.execute('SELECT * FROM rejected_packets WHERE id=?',(fault['rejection_id'],)).fetchone()
                    self.assertEqual(rejected['source'],'SIMULATED')
                    self.assertIn('rainfall_mm',rejected['reason'])
                    self.assertEqual(fault['readings_saved'],0)
                    self.assertEqual(fault['rejected_packets'],1)
            self.assertEqual(self.get('incidents')[0]['environment_status'],'Ongoing')
            fresh=self.sim('sensor_recovery')
            self.assertEqual((fresh['sensor_status'],fresh['raw_level'],fresh['risk_level']),('Active','Normal','Critical'))
            self.assertEqual(fresh['incidents_recovered'],[])
            self.assertEqual(fresh['alert_ids'],[])
        resolution=self.sim('recovery')
        self.assertEqual(resolution['incidents_recovered'],[incident])
        self.assertEqual(self.get('incidents')[0]['environment_status'],'Recovered')

    def test_scenarios_honor_modified_thresholds_and_prototype_limits(self):
        self.assertEqual(self.c.post('/api/settings',json={'rain_high_mm':150,'temperature_high_c':45}).status_code,200)
        self.assertEqual(self.c.post('/api/sensors/'+self.station+'/river-thresholds',json=dict(low=10,moderate=12,high=14)).status_code,200)
        result=self.sim('sustained')
        self.assertEqual((result['raw_level'],result['score'],result['risk_level']),('Moderate',2,'Moderate'))
        self.assertEqual(result['alert_ids'],[])
        for n in (0,101):
            self.assertEqual(self.c.post('/api/settings',json={'persistence_count':n}).status_code,400)
        self.assertEqual(self.c.post('/api/settings',json={'persistence_count':100}).status_code,200)
        for payload,expected in [({'scenario':'unknown'},400),({'scenario':'normal','station_id':'unknown'},404)]:
            self.assertEqual(self.c.post('/api/simulator/run',json=payload).status_code,expected)
        self.c.patch('/api/sensors/'+self.station+'/active',json={'active':False})
        self.assertEqual(self.c.post('/api/simulator/run',json={'scenario':'normal','station_id':self.station}).status_code,409)
        self.c.patch('/api/sensors/'+self.station+'/active',json={'active':True})
        for values in [dict(rainfall_mm=0,river_level_m=0,temperature_c=-60,humidity_pct=0,wind_speed_kmh=0),
                       dict(rainfall_mm=2000,river_level_m=100,temperature_c=65,humidity_pct=100,wind_speed_kmh=500)]:
            response=self.c.post('/api/readings',json=dict(station_id=self.station,observed_at=datetime.now(timezone.utc).isoformat(),simulated=True,**values))
            self.assertEqual(response.status_code,201)
        for values in [dict(rainfall_mm=2000.01),dict(river_level_m=100.01),dict(temperature_c=65.01),dict(humidity_pct=100.01),dict(wind_speed_kmh=500.01)]:
            response=self.c.post('/api/readings',json=dict(station_id=self.station,observed_at=datetime.now(timezone.utc).isoformat(),simulated=True,**values))
            self.assertEqual(response.status_code,400)
