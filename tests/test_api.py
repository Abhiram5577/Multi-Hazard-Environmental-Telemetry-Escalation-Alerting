from unittest.mock import patch
import unittest, tempfile
from pathlib import Path
import backend.database as database
import backend.config as config

def signed_client(app):
    # Unit/integration tests for protected routes use a signed test session.
    client=app.test_client()
    with client.session_transaction() as session:
        session["user_id"]=1
    return client


class ApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp=tempfile.TemporaryDirectory(); database.DB_PATH=Path(cls.tmp.name)/'test.db'; config.DB_PATH=database.DB_PATH
        files = patch.multiple("backend.adapters.storage", DATASET_DIR=Path(cls.tmp.name), REPORTS_DIR=Path(cls.tmp.name))
        files.start()
        cls.addClassCleanup(files.stop)
        import backend.app as module
        module.app.config['TESTING']=True; cls.app=module.app; cls.client=signed_client(cls.app)
    def test_dashboard_and_scenarios(self):
        self.assertEqual(self.client.get('/api/dashboard').status_code,200)
        r=self.client.post('/api/simulator/run',json={'scenario':'heavy_rain','station_id':'IN-GUW-01'})
        self.assertEqual(r.status_code,200); self.assertTrue(r.json['simulated'])
        self.assertEqual(self.client.get('/api/alerts').status_code,200)
    def test_missing_stale_invalid_sensor_scenarios(self):
        for key,status in [('missing_heartbeat','Missing'),('stale_data','Stale'),('invalid_reading','Invalid')]:
            r=self.client.post('/api/simulator/run',json={'scenario':key})
            self.assertEqual(r.json['sensor_status'],status)
            self.assertEqual(r.json['risk_level'],'Unavailable')
    def test_duplicate_post_rejected(self):
        item={'station_id':'IN-DEL-01','observed_at':'2025-01-01T00:00:00+00:00','rainfall_mm':1}
        self.assertEqual(self.client.post('/api/readings',json=item).status_code,201)
        self.assertEqual(self.client.post('/api/readings',json=item).status_code,409)
    def test_settings_validation(self):
        self.assertEqual(self.client.post('/api/settings',json={'sensor_timeout_minutes':30}).status_code,200)
        self.assertEqual(self.client.post('/api/settings',json={'unknown':1}).status_code,400)
    def test_pdf_export(self):
        r=self.client.get('/api/reports/daily.pdf')
        self.assertEqual(r.status_code,200)
        self.assertEqual(r.mimetype,'application/pdf')
        r.close()
    @classmethod
    def tearDownClass(cls): cls.tmp.cleanup()

if __name__=='__main__': unittest.main()
