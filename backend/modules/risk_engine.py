LEVELS = ("Normal", "Low", "Moderate", "High", "Critical")

def assess(reading, settings, previous_level=None, consecutive=1):
    """Deterministic educational thresholds; these are not official warning limits."""
    score, reasons = 0, []
    rain = reading.get('rainfall_mm')
    river = reading.get('river_level_m')
    temp = reading.get('temperature_c')
    if rain is not None:
        if rain >= settings['rain_high_mm']: score += 3; reasons.append(f"Heavy rainfall {rain:g} mm")
        elif rain >= settings['rain_moderate_mm']: score += 2; reasons.append(f"Elevated rainfall {rain:g} mm")
        elif rain >= settings['rain_low_mm']: score += 1; reasons.append(f"Rainfall watch {rain:g} mm")
    if river is not None:
        if river >= settings['river_high_m']: score += 3; reasons.append(f"River level {river:g} m exceeds configured high threshold")
        elif river >= settings['river_moderate_m']: score += 2; reasons.append(f"River level {river:g} m exceeds configured moderate threshold")
        elif river >= settings['river_low_m']: score += 1; reasons.append(f"River level {river:g} m exceeds configured low threshold")
    if temp is not None and temp >= settings['temperature_high_c']:
        score += 1; reasons.append(f"High temperature {temp:g} °C")
    tier = "Normal" if score == 0 else "Low" if score == 1 else "Moderate" if score <= 3 else "High" if score <= 5 else "Critical"
    # Persistence suppression delays a new alert tier until repeated assessments.
    if previous_level and LEVELS.index(tier) > LEVELS.index(previous_level) and consecutive < settings['persistence_count']:
        reported = previous_level
        reasons.append(f"Escalation pending persistence ({consecutive}/{settings['persistence_count']})")
    else: reported = tier
    return {'risk_level': reported, 'raw_level': tier, 'score': score, 'explanation': '; '.join(reasons) if reasons else 'No configured hazard thresholds exceeded.'}
