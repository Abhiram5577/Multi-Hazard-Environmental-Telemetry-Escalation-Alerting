from backend.database import connect
from contextlib import nullcontext

class SQLiteRepository:
    def latest_readings(self, connection=None):
        with (connect() if connection is None else nullcontext(connection)) as db:
            return [dict(r) for r in db.execute('''SELECT r.*,s.station_name,s.state,s.basin,s.latitude,s.longitude FROM environmental_readings r JOIN sensors s ON s.id=r.station_id WHERE r.id=(SELECT x.id FROM environmental_readings x WHERE x.station_id=r.station_id AND historical=0 ORDER BY julianday(x.observed_at) DESC,x.observed_at DESC LIMIT 1) ORDER BY s.station_name''')]

repository = SQLiteRepository()  # Data access boundary for a future DynamoDB adapter.
