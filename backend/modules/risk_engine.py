"""Deterministic educational indicator and combined risk rules."""
import math

LEVELS = ("Normal", "Low", "Moderate", "High", "Critical")
UNAVAILABLE = "Unavailable"


def assess(reading, settings, previous_level=None, consecutive=1):
    """Score available indicators independently of persisted confirmation."""
    indicators = {}
    reasons = []
    invalid = False
    for field, prefix, label, unit, bounds in (
        ('rainfall_mm', 'rain', 'Rainfall', 'mm', (0, 2000)),
        ('river_level_m', 'river', 'River level', 'm', (0, 100)),
        ('temperature_c', 'temperature', 'Temperature', 'C', (-60, 65)),
    ):
        value = reading.get(field)
        thresholds = (
            [settings['temperature_high_c']] if prefix == 'temperature'
            else [settings[f'{prefix}_{tier}_{unit}'] for tier in ('low', 'moderate', 'high')]
        )
        valid = type(value) in (int, float) and math.isfinite(value) and bounds[0] <= value <= bounds[1]
        if value is not None and not valid:
            invalid = True
        points = sum(value >= limit for limit in thresholds) if valid else None
        severity = ('High' if points else 'Normal') if prefix == 'temperature' else LEVELS[points or 0]
        indicators[field] = {'severity': severity if points is not None else UNAVAILABLE,
                             'points': points, 'value': value if valid else None,
                             'unit': unit, 'thresholds': thresholds}
        if points is None:
            reasons.append(f'{label}: {"invalid" if value is not None else "missing"}')
        else:
            reasons.append(f'{label} {value:g} {unit}: {severity} (+{points})')
    missing = [field for field, item in indicators.items() if item['points'] is None]
    if invalid or len(missing) == len(indicators):
        return dict(risk_level=UNAVAILABLE, raw_level=UNAVAILABLE, score=None,
                    indicators=indicators, evidence=UNAVAILABLE, missing_indicators=missing,
                    explanation='Invalid hazard evidence.' if invalid else 'No scored indicators available.')
    score = sum(item['points'] or 0 for item in indicators.values())
    tier = ("Normal" if score == 0 else "Low" if score == 1 else
            "Moderate" if score <= 3 else "High" if score <= 5 else "Critical")
    evidence = 'Partial' if missing else 'Complete'
    reasons.append(f'{"Available-indicator" if missing else "Combined"} score {score}/7 gives {tier}.')
    if missing:
        reasons.append('Missing indicators contribute no points; this score is a lower bound.')
    reported = tier
    if previous_level in LEVELS and tier != previous_level and consecutive < settings['persistence_count']:
        reported = previous_level
    return dict(risk_level=reported, raw_level=tier, score=score, indicators=indicators,
                evidence=evidence, missing_indicators=missing, explanation=' '.join(reasons))


def qualifies(assessment, confirmed):
    """Incomplete evidence may establish a hazard but cannot establish improvement."""
    raw = assessment['raw_level']
    if raw not in LEVELS:
        return False
    if assessment['evidence'] == 'Complete':
        return True
    return raw != 'Normal' and (confirmed not in LEVELS or LEVELS.index(raw) >= LEVELS.index(confirmed))


def confirmation_details(assessment, confirmed, count, required):
    """Describe the current assessment and independent persisted confirmation."""
    raw = assessment['raw_level']
    if not qualifies(assessment, confirmed):
        return dict(risk_level=UNAVAILABLE, confirmed_level=confirmed,
                    confirmation_status=UNAVAILABLE, qualifying=0, required=required,
                    confirmation_reason='Reliable evidence is insufficient to confirm this tier or a reduction.')
    if raw != confirmed:
        direction = ('Initial confirmation' if confirmed not in LEVELS else
                     'Escalation' if LEVELS.index(raw) > LEVELS.index(confirmed) else 'Reduction')
        return dict(risk_level=confirmed, confirmed_level=confirmed, confirmation_status='Pending',
                    qualifying=count, required=required,
                    confirmation_reason=f'{direction} to {raw} pending: {count}/{required} consecutive readings.')
    return dict(risk_level=confirmed, confirmed_level=confirmed, confirmation_status='Confirmed',
                qualifying=count, required=required, confirmation_reason=f'Confirmed tier: {confirmed}.')
