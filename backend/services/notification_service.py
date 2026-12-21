class LocalNotifications:
    def log(self, db, incident, station, stamp, tier, message, simulated):
        status = 'SIMULATED' if simulated else 'LOGGED'
        db.execute('INSERT INTO alerts(incident_id,station_id,created_at,risk_level,message,status) VALUES(?,?,?,?,?,?)',
                   (incident,station,stamp,tier,message,status))

notifications = LocalNotifications()
