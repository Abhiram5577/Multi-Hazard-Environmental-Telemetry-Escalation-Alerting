"""Local notification log, written in the same transaction as the episode."""
class LocalNotifications:
    def log(self, db, incident, station, stamp, tier, message, simulated):
        # High cannot be logged after Critical; each severity is logged at most once.
        existing = db.execute(
            "SELECT 1 FROM alerts WHERE incident_id=? AND (risk_level=? OR risk_level='Critical')",
            (incident, tier),
        ).fetchone()
        if existing:
            return None
        status = 'SIMULATED' if simulated else 'LOGGED'
        return db.execute(
            'INSERT INTO alerts(incident_id,station_id,created_at,risk_level,message,status) VALUES(?,?,?,?,?,?)',
            (incident, station, stamp, tier, message, status),
        ).lastrowid


notifications = LocalNotifications()
