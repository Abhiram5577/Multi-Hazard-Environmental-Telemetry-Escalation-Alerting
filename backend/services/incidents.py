"""Incident lifecycle and immutable transition evidence for the local prototype."""
import json
from uuid import uuid4
from backend.modules.risk_engine import LEVELS
from backend.adapters.notifications import notifications

HAZARD_TIERS = ('High', 'Critical')
TRANSITIONS = ('Confirmed', 'Escalated', 'Decreased', 'Recovered')


def record_event(db, episode, stamp, event, tier, details, reading_id=None, alert_id=None):
    db.execute(
        """INSERT INTO episode_events(episode,stamp,event,tier,reading_id,alert_id,details_json)
           VALUES(?,?,?,?,?,?,?)""",
        (episode, stamp, event, tier, reading_id, alert_id, json.dumps(details)),
    )


def change_episode(db, station, episode, previous, tier, received, reading_id, data, assessment, cfg):
    """Apply one confirmed tier change inside the ingestion transaction."""
    if tier not in HAZARD_TIERS and not episode:
        return None, None, {}
    evidence = {
        'reason': assessment['explanation'],
        'score': assessment['score'],
        'indicators': assessment['indicators'],
        'evidence': assessment['evidence'],
        'observed_at': data['observed_at'],
        'received_at': received,
        'source': data.get('source', 'manual'),
        'simulated': bool(data.get('simulated')),
        'previous_tier': previous,
    }
    if tier in HAZARD_TIERS:
        if not episode:
            episode = 'INC-' + uuid4().hex
            transition = 'Confirmed'
            db.execute(
                """INSERT INTO incidents(id,station_id,created_at,hazard_type,risk_level,
                   sensor_status,alert_status,resolution_status,explanation) VALUES(?,?,?,?,?,?,?,?,?)""",
                (episode, station, received, 'Environmental', tier, 'Active', 'Monitoring',
                 'Open', assessment['explanation']),
            )
        else:
            transition = 'Escalated' if LEVELS.index(tier) > LEVELS.index(previous) else 'Decreased'
            db.execute('UPDATE incidents SET risk_level=?,explanation=? WHERE id=?',
                       (tier, assessment['explanation'], episode))
    else:
        transition = 'Recovered'
        db.execute("UPDATE incidents SET alert_status='Recovered' WHERE id=?", (episode,))
    record_event(db, episode, received, transition, tier, evidence, reading_id)

    alert_id = None
    reason = 'No notification on environmental recovery or tier reduction.'
    if transition in ('Confirmed', 'Escalated'):
        if not cfg['alerts_enabled']:
            reason = 'Local notifications disabled.'
        elif LEVELS.index(tier) < LEVELS.index(cfg['alert_minimum_tier']):
            reason = 'Below the configured minimum alert tier.'
        else:
            alert_id = notifications.log(db, episode, station, received, tier,
                                         assessment['explanation'], data.get('simulated'))
            reason = ('Local notification logged.' if alert_id is not None else
                      'This incident already has an alert at this or a higher tier.')
        record_event(db, episode, received,
                     'Alert logged' if alert_id is not None else 'Alert suppressed',
                     tier, dict(evidence, notification_reason=reason,
                                notification_status=('SIMULATED' if data.get('simulated') else 'LOGGED') if alert_id is not None else 'SUPPRESSED'),
                     reading_id, alert_id)
    outcome = dict(affected_incident_id=episode, incident_event=transition, alert_id=alert_id,
                   alert_outcome='Logged' if alert_id is not None else
                       'Suppressed' if transition in ('Confirmed','Escalated') else 'Not triggered',
                   notification_reason=reason)
    return (None if transition == 'Recovered' else episode), transition, outcome


def event_history(db, incident):
    events = []
    for row in db.execute('SELECT * FROM episode_events WHERE episode=? ORDER BY id', (incident,)):
        event = dict(row)
        payload = event.pop('details_json')
        event['details'] = json.loads(payload) if payload else {}
        event['legacy'] = payload is None
        events.append(event)
    linked = {event['alert_id'] for event in events if event['alert_id'] is not None}
    # Retain old notification records without inventing missing transition evidence.
    for alert in db.execute('SELECT * FROM alerts WHERE incident_id=? ORDER BY id', (incident,)):
        if alert['id'] not in linked:
            events.append(dict(id=None, episode=incident, stamp=alert['created_at'],
                               event='Alert logged', tier=alert['risk_level'], reading_id=None,
                               alert_id=alert['id'], legacy=True,
                               details={'reason': alert['message'], 'notification_reason': alert['status']}))
    return sorted(events, key=lambda e: (e['stamp'], e['id'] if e['id'] is not None else float('inf'), e['alert_id'] or 0))


def incident_history(db):
    ongoing = {row['episode'] for row in db.execute('SELECT episode FROM confirmation WHERE episode IS NOT NULL')}
    incidents = []
    for row in db.execute("""SELECT i.*,s.station_name,s.state FROM incidents i
                            JOIN sensors s ON s.id=i.station_id ORDER BY i.created_at DESC,i.id"""):
        incident = dict(row)
        events = event_history(db, incident['id'])
        transitions = [event for event in events if event['event'] in TRANSITIONS]
        latest = transitions[-1] if transitions else None
        recovery = next((event for event in reversed(transitions) if event['event']=='Recovered'), None)
        alerts = [event for event in events if event['alert_id'] is not None]
        manual = [event for event in events if event['event'].startswith('Manual ')]
        tiers = [incident['risk_level']] + [event['tier'] for event in events if event['tier'] in LEVELS]
        known = [tier for tier in tiers if tier in LEVELS]
        incident.update(
            environment_status='Ongoing' if incident['id'] in ongoing else
                'Recovered' if recovery or incident['alert_status']=='Recovered' else 'Unknown',
            episode_tier=latest['tier'] if latest else incident['risk_level'],
            peak_tier=max(known, key=LEVELS.index) if known else 'Unavailable',
            last_change_at=latest['stamp'] if latest else incident['created_at'],
            recovered_at=recovery['stamp'] if recovery else None,
            manual_updated_at=manual[-1]['stamp'] if manual else None,
            alert_count=len(alerts),
            last_alert_at=alerts[-1]['stamp'] if alerts else None,
            latest_evidence=latest['details'] if latest else {},
            latest_reason=(latest['details'].get('reason') if latest else None) or incident['explanation'],
        )
        incidents.append(incident)
    return incidents


def update_manual_status(db, incident_id, new_status, stamp):
    db.execute('BEGIN IMMEDIATE')
    row = db.execute('SELECT resolution_status,risk_level FROM incidents WHERE id=?', (incident_id,)).fetchone()
    if not row:
        return None
    if row['resolution_status'] == new_status:
        return False
    latest = db.execute("""SELECT tier FROM episode_events WHERE episode=?
                           AND event IN ('Confirmed','Escalated','Decreased','Recovered') ORDER BY id DESC LIMIT 1""",
                        (incident_id,)).fetchone()
    db.execute('UPDATE incidents SET resolution_status=? WHERE id=?', (new_status, incident_id))
    record_event(db, incident_id, stamp, 'Manual '+new_status, latest[0] if latest else row['risk_level'],
                 {'reason': f"Administrative status changed from {row['resolution_status']} to {new_status}.",
                  'previous_status': row['resolution_status'], 'resolution_status': new_status})
    return True
