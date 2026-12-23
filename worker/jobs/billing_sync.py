"""Billing sync job: nightly invoice generation and period rollover."""
import datetime as dt

from sqlalchemy.orm import Session

from app import models
from app.queue import enqueue


def handle(db: Session, payload: dict):
    now = dt.datetime.now(dt.timezone.utc)
    due = (
        db.query(models.Subscription)
        .filter(models.Subscription.current_period_end <= now)
        .limit(50)
        .all()
    )
    for sub in due:
        org = db.get(models.Organization, sub.org_id)
        plan = db.get(models.Plan, sub.plan_code)
        if org is None:
            continue
        seats = sub.seats or 0
        base = plan.price_cents if plan else 0
        amount = base + seats * (plan.seat_limit * 100 if plan else 0)
        if sub.coupon_code:
            coupon = db.query(models.Coupon).filter(models.Coupon.code == sub.coupon_code).first()
            if coupon is not None and coupon.kind == "percent" and plan is not None:
                amount = int(amount * (100 - coupon.value) / 100)
        number = f"INV-{org.id:04d}-{db.query(models.Invoice).filter(models.Invoice.org_id == org.id).count() + 1:04d}"
        invoice = models.Invoice(
            org_id=org.id, number=number, amount_cents=amount,
            period_start=sub.current_period_end,
            period_end=sub.current_period_end + dt.timedelta(days=30),
        )
        db.add(invoice)
        db.flush()
        db.add(models.InvoiceLine(
            invoice_id=invoice.id, description=f"{sub.plan_code} subscription",
            qty=1, unit_price_cents=amount, amount_cents=amount,
        ))
        sub.current_period_end = sub.current_period_end + dt.timedelta(days=30)
        db.commit()
        enqueue("email", {"outbox_id": _notify(db, org, invoice)})


def _notify(db: Session, org, invoice) -> int:
    from app.services.notify import send_email

    send_email(
        db, f"billing@{org.slug}.worklane.local",
        f"Invoice {invoice.number} is ready",
        f"Amount due: {invoice.amount_cents} cents. View: {invoice.id}",
    )
    return db.query(models.EmailOutbox).order_by(models.EmailOutbox.id.desc()).first().id