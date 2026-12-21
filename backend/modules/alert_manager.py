def should_alert(risk_level, alerts_enabled=True):
    return bool(alerts_enabled and risk_level in {'High','Critical'})
