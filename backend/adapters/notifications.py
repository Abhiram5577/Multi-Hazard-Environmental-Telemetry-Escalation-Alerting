"""Local notification records, committed in the same transaction as an episode."""
class LocalNotifications:
    def log(self, db, incident, station, stamp, tier, message, simulated):
        if any(row['risk_level'] in (tier, 'Critical') for row in db.list('alerts', incident_id=incident)):
            return None
        return db.insert('alerts', incident_id=incident, station_id=station, created_at=stamp,
                         risk_level=tier, message=message, status='SIMULATED' if simulated else 'LOGGED')['id']


notifications = LocalNotifications()
