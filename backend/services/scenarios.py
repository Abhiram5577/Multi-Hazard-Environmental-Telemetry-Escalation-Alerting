"""Synthetic scenario catalog and repeatable educational test plans."""
from datetime import datetime, timezone, timedelta
from backend.services.ingestion import FIELDS
from backend.services.simulation import UNITS

NORMAL = (5, 2, 27, 55, 8)
HEAVY = (130, 3, 28, 92, 22)
RIVER = (12, 9.6, 26, 75, 10)
HEAT = (2, 2, 43, 30, 12)
HIGH = (100, 5, 25, 70, 15)
CRITICAL = (125, 9.7, 42, 90, 35)

# Values are deliberately synthetic and evaluated using the user's actual configuration.
SCENARIOS = {
    'normal': ('Normal environmental conditions', 'One routine reading (Normal at default thresholds).', NORMAL),
    'heavy_rain': ('Heavy rainfall', 'One 130 mm rainfall reading; Moderate combined tier at defaults.', HEAVY),
    'rising_river': ('Rising river level', 'One 9.6 m river reading; Moderate at default river limits.', RIVER),
    'high_temperature': ('Extreme temperature', 'One 43 C reading; Low combined tier at defaults.', HEAT),
    'combined_high': ('Combined high risk', 'One rainfall and river combination; High at defaults.', HIGH),
    'multiple_hazards': ('Multiple simultaneous hazards', 'One compound reading; Critical at defaults.', CRITICAL),
    'gradual_escalation': ('Gradual escalation', 'Repeat five increasing stages from Normal through Critical at the configured persistence count.', None),
    'sustained': ('Sustained hazard', 'Repeat the compound hazard for the configured confirmation count.', None),
    'false_alarm': ('False-alarm testing', 'Establish a routine baseline, inject one Critical-level spike at default thresholds, then restore routine observations.', None),
    'missing_heartbeat': ('Missing sensor heartbeat', 'Backdate contact to simulate a missed heartbeat; no observation is submitted.', None),
    'stale_data': ('Stale sensor data', 'Deliver an expired simulated observation with a current receipt and heartbeat.', None),
    'invalid_reading': ('Invalid sensor reading', 'Submit a negative rainfall measurement to the actual validator.', None),
    'sensor_recovery': ('Sensor recovery', 'Send one fresh valid observation; sensor health recovers independently of environmental persistence.', NORMAL),
    'recovery': ('Environmental recovery', 'Submit the configured number of routine observations to confirm a reduction under default thresholds.', None),
}


def catalog():
    return [dict(id=key, title=title, description=description)
            for key, (title, description, _) in SCENARIOS.items()]


def plan(key, count):
    def stage(label, values, repeat=1, action='Reading'):
        return [dict(stage=label, values=values, action=action) for _ in range(repeat)]

    if key == 'gradual_escalation':
        return (stage('Normal stage', NORMAL, count)
                + stage('Low stage', (35, 3, 28, 67, 12), count)
                + stage('Moderate stage', (65, 4, 29, 76, 16), count)
                + stage('High stage', HIGH, count)
                + stage('Critical stage', CRITICAL, count))
    if key == 'false_alarm':
        return (stage('Routine baseline', NORMAL, count)
                + stage('Temporary spike', CRITICAL)
                + stage('Return to routine', NORMAL, count))
    if key == 'sustained':
        return stage('Sustained hazard', CRITICAL, count)
    if key == 'recovery':
        return stage('Environmental recovery', NORMAL, count)
    if key == 'missing_heartbeat':
        return stage('Missing heartbeat', None, action='Heartbeat timeout')
    if key == 'stale_data':
        return stage('Expired observation', NORMAL, action='Stale probe')
    if key == 'invalid_reading':
        return stage('Invalid rainfall', (-9, 1, 20, 50, 5), action='Invalid packet')
    title, _, values = SCENARIOS[key]
    return stage(title, values)


def packet(station, step, cfg):
    """Construct a controlled simulated packet with canonical units and real UTC receipt timing."""
    stamp = datetime.now(timezone.utc)
    if step['action']=='Stale probe':
        stamp -= timedelta(minutes=cfg['sensor_timeout_minutes']+1)
    return dict(zip(FIELDS, step['values'])) | dict(
        station_id=station, observed_at=stamp.isoformat(timespec='microseconds'),
        source='SIMULATED', simulated=True, units=UNITS.copy())
