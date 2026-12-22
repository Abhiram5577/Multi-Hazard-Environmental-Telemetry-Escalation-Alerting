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

    def test_all_indicator_boundaries(self):
        for field, limits in [('rainfall_mm',[30,60,100]),('river_level_m',[5,7,9]),('temperature_c',[40])]:
            for index, limit in enumerate(limits):
                for delta, points in [(-0.01,index),(0,index+1),(0.01,index+1)]:
                    with self.subTest(field=field,limit=limit,delta=delta):
                        self.assertEqual(assess({field:limit+delta},DEFAULT_SETTINGS)['indicators'][field]['points'],points)

    def test_combined_matrix(self):
        for rain,river,temp,level in [(0,0,20,'Normal'),(30,0,20,'Low'),(60,0,20,'Moderate'),(100,5,20,'High'),(100,9,20,'Critical'),(100,9,40,'Critical')]:
            self.assertEqual(assess(dict(rainfall_mm=rain,river_level_m=river,temperature_c=temp),DEFAULT_SETTINGS)['raw_level'],level)
        self.assertEqual(assess({'humidity_pct':95},DEFAULT_SETTINGS)['raw_level'],'Unavailable')

    def test_deterministic_scores_for_all_combinations(self):
        from itertools import product
        rain_levels=[0,30,60,100]
        river_levels=[0,5,7,9]
        for rain,river,temp in product(range(4),range(4),range(2)):
            reading=dict(rainfall_mm=rain_levels[rain],river_level_m=river_levels[river],
                         temperature_c=40 if temp else 20,humidity_pct=95,wind_speed_kmh=100)
            expected=rain+river+temp
            tier=['Normal','Low','Moderate','Moderate','High','High','Critical','Critical'][expected]
            result=assess(reading,DEFAULT_SETTINGS)
            self.assertEqual(result['score'],expected)
            self.assertEqual(result['raw_level'],tier)
            self.assertEqual(result,assess(reading.copy(),DEFAULT_SETTINGS.copy()))
            other_weather=reading|{'humidity_pct':10,'wind_speed_kmh':0}
            self.assertEqual(result,assess(other_weather,DEFAULT_SETTINGS))

    def test_invalid_and_partial_indicator_evidence(self):
        for value in (-1,2001,float('nan'),float('inf'),'100'):
            self.assertEqual(assess({'rainfall_mm':value},DEFAULT_SETTINGS)['raw_level'],'Unavailable')
        partial=assess({'rainfall_mm':100},DEFAULT_SETTINGS)
        self.assertEqual((partial['raw_level'],partial['score'],partial['evidence']),('Moderate',3,'Partial'))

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
