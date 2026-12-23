"""Fan-out helpers: webhooks, email, notifications."""
import datetime as dt
import json

from sqlalchemy.orm import Session

from .. import models
from ..config import settings
from ..queue import enqueue


def match_event(pattern: str, event: str) -> bool:
    if pattern == event:
        return True
    if pattern.endswith("*"):
        return event.startswith(pattern[:-1])
    return False


def fire_webhook(db: Session, org_id: int, event: str, payload: dict):
    endpoints = (
        db.query(models.WebhookEndpoint)
        .filter(models.WebhookEndpoint.org_id == org_id, models.WebhookEndpoint.active.is_(True))
        .all()
    )
    for ep in endpoints:
        events = ep.events or []
        if not any(match_event(p, event) for p in events):
            continue
        body = json.dumps({
            "event": event,
            "org": org_id,
            "data": payload,
            "sent_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        })
        delivery = models.WebhookDelivery(
            endpoint_id=ep.id, event=event, payload=body,
            status="pending", next_attempt_at=dt.datetime.now(dt.timezone.utc),
        )
        db.add(delivery)
        db.commit()
        enqueue("webhook", {"delivery_id": delivery.id})


def send_email(db: Session, to_addr: str, subject: str, body: str):
    row = models.EmailOutbox(to_addr=to_addr, subject=subject, body=body)
    db.add(row)
    db.commit()
    enqueue("email", {"outbox_id": row.id})


def notify_user(db: Session, user_id: int, org_id, kind: str, payload: dict):
    row = models.Notification(user_id=user_id, org_id=org_id, kind=kind, payload=payload)
    db.add(row)
    db.commit()