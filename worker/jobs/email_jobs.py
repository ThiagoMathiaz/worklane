"""Email delivery job.

Renders the queued message and writes it to the outbox directory (the
container mounts a volume there; a future SMTP relay plugs in here).
"""
import datetime as dt
import os

from sqlalchemy.orm import Session

from app import models
from app.config import settings


def handle(db: Session, payload: dict):
    outbox_id = payload.get("outbox_id")
    if not outbox_id:
        return
    row = db.get(models.EmailOutbox, outbox_id)
    if row is None or row.status == "sent":
        return
    os.makedirs(settings.OUTBOX_DIR, exist_ok=True)
    path = os.path.join(settings.OUTBOX_DIR, f"mail-{row.id}.eml")
    with open(path, "w") as fh:
        fh.write(f"To: {row.to_addr}\nSubject: {row.subject}\n\n{row.body}\n")
    row.status = "sent"
    row.sent_at = dt.datetime.now(dt.timezone.utc)