"""Notification records and optional AWS SNS publishing."""
import logging
import os

logger = logging.getLogger(__name__)


def _truthy(value):
    return str(value).strip().lower() in ("1", "true", "yes")


class NotificationService:
    def publish_sns(self, db, incident, station, stamp, tier, message, simulated):
        topic_arn = os.getenv("SNS_TOPIC_ARN", "").strip()
        if not topic_arn:
            return False
        if simulated and not _truthy(os.getenv("SNS_ALLOW_SIMULATED", "")):
            return False

        region = os.getenv("AWS_REGION") or os.getenv("AWS_DEFAULT_REGION")
        sensor = db.get("sensors", id=station)
        station_name = sensor["station_name"] if sensor else station
        mode = "SIMULATED" if simulated else "LIVE"
        subject = f"[EnviroWatch] {tier} Alert - {station_name} ({station})"[:100]
        body = (
            f"EnviroWatch Alert Notification ({mode})\n"
            f"Station: {station_name} ({station})\n"
            f"Risk Tier: {tier}\n"
            f"Incident ID: {incident}\n"
            f"Timestamp: {stamp}\n"
            f"Details: {message}\n\n"
            f"Note: Educational prototype alert (not an official disaster warning)."
        )
        try:
            import boto3
            from botocore.exceptions import BotoCoreError, ClientError

            client = boto3.client("sns", region_name=region)
            client.publish(TopicArn=topic_arn, Subject=subject, Message=body)
            return True
        except Exception as exc:
            logger.warning("Failed to publish SNS alert for %s (%s): %s", incident, station, exc)
            return False

    def log(self, db, incident, station, stamp, tier, message, simulated):
        if any(row['risk_level'] in (tier, 'Critical') for row in db.list('alerts', incident_id=incident)):
            return None
        alert_id = db.insert(
            'alerts',
            incident_id=incident,
            station_id=station,
            created_at=stamp,
            risk_level=tier,
            message=message,
            status='SIMULATED' if simulated else 'LOGGED',
        )['id']
        self.publish_sns(db, incident, station, stamp, tier, message, simulated)
        return alert_id


notifications = NotificationService()
