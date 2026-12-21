import io
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from datetime import datetime,timezone,timedelta
from backend import database

class ProductionPaths(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        database.DB_PATH=Path(tmp.name)/'qa.db'
        from backend.app import app,seed
        database.init_db()
        seed()
        self.c=app.test_client()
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
        self.assertEqual([e['event'] for e in self.get('incidents/'+episode+'/events')],['Confirmed','Recovered'])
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
        def submit(_):return app.test_client().post('/api/readings',json=reading).status_code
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
        raw=b'station_id,observed_at,rainfall_mm,source,frequency\nIN-GUW-01,2018-01-01T00:00:00Z,0,Fixture,daily\nIN-GUW-01,2018-01-03T00:00:00Z,120,Fixture,daily\n'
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
        script="from backend.app import app;c=app.test_client();print(c.post('/api/simulator/run',json={'scenario':'multiple_hazards'}).json['risk_level'],len(c.get('/api/incidents').json))"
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
