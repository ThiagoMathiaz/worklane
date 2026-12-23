"""SLA sweep: flags work orders breaching their SLA window."""
import datetime as dt

from sqlalchemy.orm import Session

from app import models
from app.services.notify import fire_webhook, notify_user


def handle(db: Session, payload: dict):
    now = dt.datetime.now(dt.timezone.utc)
    stuck = (
        db.query(models.WorkOrder)
        .filter(
            models.WorkOrder.status.in_(["new", "open", "pending"]),
            models.WorkOrder.updated_at < now - dt.timedelta(hours=4),
        )
        .limit(200)
        .all()
    )
    for wo in stuck:
        breach = wo.updated_at + dt.timedelta(hours=wo.sla_hours)
        if breach > now:
            continue
        wo.custom_fields = dict(wo.custom_fields or {})
        wo.custom_fields["sla_breached"] = True
        db.commit()
        if wo.assignee_id:
            notify_user(db, wo.assignee_id, wo.org_id, "sla.breach", {"ticket": wo.number})
        fire_webhook(db, wo.org_id, "ticket.sla_breached", {"id": wo.id, "number": wo.number})