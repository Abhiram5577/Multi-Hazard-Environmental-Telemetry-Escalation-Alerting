import unittest
from datetime import datetime, timezone, timedelta
from backend.config import DEFAULT_SETTINGS
from backend.modules.risk_engine import assess
from backend.modules.sensor_monitor import classify_sensor, validate_reading

class RiskTests(unittest.TestCase):
    def test_normal_rainfall(self):
        self.assertEqual(assess({'rainfall_mm':4},DEFAULT_SETTINGS)['risk_level'],'Normal')
    def test_heavy_rainfall(self):
        self.assertEqual(assess({'rainfall_mm':120},DEFAULT_SETTINGS)['risk_level'],'Moderate')
    def test_rising_river(self):
        self.assertEqual(assess({'river_level_m':9.5},DEFAULT_SETTINGS)['risk_level'],'Moderate')
    def test_multiple_hazards(self):
        self.assertEqual(assess({'rainfall_mm':120,'river_level_m':9.5,'temperature_c':41},DEFAULT_SETTINGS)['risk_level'],'Critical')
    def test_escalation_persistence_suppresses_first_rise(self):
        self.assertEqual(assess({'rainfall_mm':120},DEFAULT_SETTINGS,'Normal',1)['risk_level'],'Normal')
    def test_repeated_escalation_allowed(self):
        self.assertEqual(assess({'rainfall_mm':120},DEFAULT_SETTINGS,'Normal',2)['risk_level'],'Moderate')

class SensorTests(unittest.TestCase):
    sensor={'active':True}
    def test_missing(self): self.assertEqual(classify_sensor(self.sensor,None),'Missing')
    def test_stale(self):
        stamp=(datetime.now(timezone.utc)-timedelta(hours=3)).isoformat()
        self.assertEqual(classify_sensor(self.sensor,{'observed_at':stamp},60),'Stale')
    def test_invalid(self):
        self.assertEqual(classify_sensor(self.sensor,{'observed_at':'bad'},60),'Invalid')
    def test_invalid_range(self):
        self.assertTrue(validate_reading({'station_id':'X','observed_at':'2025-01-01T00:00:00Z','rainfall_mm':-4}))
    def test_duplicate_reading_handled_by_unique_constraint(self):
        # Database schema's UNIQUE(station_id, observed_at) is covered by API integration suite.
        from backend.database import SCHEMA
        self.assertIn('UNIQUE(station_id,observed_at)',SCHEMA)

if __name__=='__main__': unittest.main()
