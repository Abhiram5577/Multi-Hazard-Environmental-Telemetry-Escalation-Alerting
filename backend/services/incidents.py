"""Incident lifecycle and immutable transition evidence for the local prototype."""
import json
from uuid import uuid4
from backend.modules.risk_engine import LEVELS
from backend.adapters.notifications import notifications
from backend.adapters.repository import station_details

HAZARD_TIERS = ('High', 'Critical')
TRANSITIONS = ('Confirmed', 'Escalated', 'Decreased', 'Recovered')


def record_event(db, episode, stamp, event, tier, details, reading_id=None, alert_id=None):
    db.insert('episode_events',episode=episode,stamp=stamp,event=event,tier=tier,
              reading_id=reading_id,alert_id=alert_id,details_json=json.dumps(details))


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
            db.insert('incidents', id=episode, station_id=station, created_at=received,
                      hazard_type='Environmental', risk_level=tier, sensor_status='Active',
                      alert_status='Monitoring', resolution_status='Open', explanation=assessment['explanation'])
        else:
            transition = 'Escalated' if LEVELS.index(tier) > LEVELS.index(previous) else 'Decreased'
            db.update('incidents', {'id':episode}, risk_level=tier, explanation=assessment['explanation'])
    else:
        transition = 'Recovered'
        db.update('incidents', {'id':episode}, alert_status='Recovered')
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
    for row in sorted(db.list('episode_events', episode=incident), key=lambda row:row['id']):
        event = dict(row)
        payload = event.pop('details_json')
        event['details'] = json.loads(payload) if payload else {}
        event['legacy'] = payload is None
        events.append(event)
    linked = {event['alert_id'] for event in events if event['alert_id'] is not None}
    # Retain old notification records without inventing missing transition evidence.
    for alert in sorted(db.list('alerts', incident_id=incident), key=lambda row:row['id']):
        if alert['id'] not in linked:
            events.append(dict(id=None, episode=incident, stamp=alert['created_at'],
                               event='Alert logged', tier=alert['risk_level'], reading_id=None,
                               alert_id=alert['id'], legacy=True,
                               details={'reason': alert['message'], 'notification_reason': alert['status']}))
    return sorted(events, key=lambda e: (e['stamp'], e['id'] if e['id'] is not None else float('inf'), e['alert_id'] or 0))


def incident_history(db):
    ongoing = {row['episode'] for row in db.list('confirmation') if row['episode'] is not None}
    incidents = []
    for row in sorted(station_details(db, 'incidents'), key=lambda row:row['created_at'], reverse=True):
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
    row = db.get('incidents', id=incident_id)
    if not row:
        return None
    if row['resolution_status'] == new_status:
        return False
    latest = max((event for event in db.list('episode_events', episode=incident_id) if event['event'] in TRANSITIONS),
                 key=lambda event:event['id'], default=None)
    db.update('incidents', {'id':incident_id}, resolution_status=new_status)
    record_event(db, incident_id, stamp, 'Manual '+new_status, latest['tier'] if latest else row['risk_level'],
                 {'reason': f"Administrative status changed from {row['resolution_status']} to {new_status}.",
                  'previous_status': row['resolution_status'], 'resolution_status': new_status})
    return True
