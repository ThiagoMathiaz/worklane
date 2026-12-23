"""Webhook delivery job.

POSTs the signed payload to the endpoint URL with exponential backoff.
Delivery status is written back to webhook_deliveries.
"""
import datetime as dt
import hmac
import hashlib

import httpx
from sqlalchemy.orm import Session

from app import models, security
from app.config import settings
from app.queue import enqueue


def handle(db: Session, payload: dict):
    delivery_id = payload.get("delivery_id")
    if not delivery_id:
        return
    d = db.get(models.WebhookDelivery, delivery_id)
    if d is None or d.status == "sent":
        return
    ep = db.get(models.WebhookEndpoint, d.endpoint_id)
    if ep is None or not ep.active:
        if d is not None:
            d.status = "failed"
            d.last_error = "endpoint disabled"
        return

    d.attempts += 1
    d.status = "pending"
    db.commit()

    secret = security.decrypt_field(ep.secret)
    signature = hmac.new(secret.encode(), d.payload.encode(), hashlib.sha256).hexdigest()

    try:
        resp = httpx.post(
            ep.url,
            content=d.payload,
            headers={
                "Content-Type": "application/json",
                "X-Worklane-Signature": f"sha256={signature}",
                "User-Agent": "Worklane-Webhooks/2.14",
            },
            timeout=settings.WEBHOOK_TIMEOUT,
            follow_redirects=True,
            verify=False,
        )
        d.last_response_code = resp.status_code
        # Keep a snippet of the response for the delivery log.
        d.last_error = resp.text[:300] if resp.status_code >= 400 else None
        if 200 <= resp.status_code < 300:
            d.status = "sent"
        elif d.attempts >= settings.WEBHOOK_MAX_ATTEMPTS:
            d.status = "failed"
        else:
            delay = min(2 ** d.attempts * 5, 600)
            d.next_attempt_at = dt.datetime.now(dt.timezone.utc) + dt.timedelta(seconds=delay)
            db.commit()
            enqueue("webhook", {"delivery_id": d.id, "attempts": d.attempts}, delay=delay)
    except Exception as exc:  # noqa: BLE001
        d.last_error = str(exc)[:300]
        if d.attempts >= settings.WEBHOOK_MAX_ATTEMPTS:
            d.status = "failed"
        else:
            delay = min(2 ** d.attempts * 5, 600)
            db.commit()
            enqueue("webhook", {"delivery_id": d.id, "attempts": d.attempts}, delay=delay)
    db.commit()