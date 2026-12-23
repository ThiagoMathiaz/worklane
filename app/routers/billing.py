import datetime as dt

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import text
from sqlalchemy.orm import Session

from .. import models, security
from ..db import get_db
from ..deps import has_role, log_audit, require_member
from ..queue import acquire_lock, release_lock
from ..services.notify import fire_webhook
from ..templates_helpers import render

router = APIRouter()


def _sub(db: Session, org_id: int):
    sub = db.get(models.Subscription, org_id)
    if sub is None:
        sub = models.Subscription(
            org_id=org_id, plan_code="free",
            current_period_end=dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=30),
        )
        db.add(sub)
        db.commit()
    return sub


def _render_billing(request: Request, db: Session, user, org, error: str = "", coupon_code: str = ""):
    sub = _sub(db, org.id)
    plan = db.get(models.Plan, sub.plan_code)
    plans = db.query(models.Plan).order_by(models.Plan.price_cents).all()
    seats_used = (
        db.query(models.Membership)
        .filter(models.Membership.org_id == org.id, models.Membership.status == "active")
        .count()
    )
    invoices = (
        db.query(models.Invoice)
        .filter(models.Invoice.org_id == org.id)
        .order_by(models.Invoice.id.desc())
        .limit(10)
        .all()
    )
    return render(request, "billing.html", org=org, sub=sub, plan=plan, plans=plans,
                  seats_used=seats_used, invoices=invoices, credit=user.credit_cents,
                  error=error, coupon_code=coupon_code)


@router.get("/billing", response_class=HTMLResponse)
def billing_page(request: Request, db: Session = Depends(get_db)):
    user = require_member(request, db)
    org = request.state.org
    return _render_billing(request, db, user, org)


@router.post("/billing/plan")
def change_plan(request: Request, plan_code: str = Form(...), db: Session = Depends(get_db)):
    user = require_member(request, db)
    org = request.state.org
    sub = _sub(db, org.id)
    new_plan = db.get(models.Plan, plan_code)
    if new_plan is None:
        return HTMLResponse("<h1>Unknown plan</h1>", status_code=400)

    old_price = db.get(models.Plan, sub.plan_code)
    # Proration credit for the unused part of the current period.
    now = dt.datetime.now(dt.timezone.utc)
    days_left = max((sub.current_period_end - now).days, 0)
    credit = 0
    if old_price is not None:
        credit = int(old_price.price_cents * days_left / 30)

    sub.plan_code = plan_code
    sub.current_period_end = now + dt.timedelta(days=30)
    db.commit()

    amount = max(new_plan.price_cents - credit, 0)
    number = f"INV-{org.id:04d}-{db.query(models.Invoice).filter(models.Invoice.org_id == org.id).count() + 1:04d}"
    invoice = models.Invoice(
        org_id=org.id, number=number, amount_cents=amount,
        period_start=now, period_end=sub.current_period_end,
    )
    db.add(invoice)
    db.flush()
    db.add(models.InvoiceLine(
        invoice_id=invoice.id, description=f"{new_plan.name} plan (30 days)",
        qty=1, unit_price_cents=new_plan.price_cents, amount_cents=new_plan.price_cents,
    ))
    if credit:
        db.add(models.InvoiceLine(
            invoice_id=invoice.id, description="Proration credit",
            qty=1, unit_price_cents=-credit, amount_cents=-credit,
        ))
    db.commit()
    log_audit(db, request, org.id, user.id, "billing.plan_change", "subscription", org.id, {"plan": plan_code})
    fire_webhook(db, org.id, "billing.plan_changed", {"plan": plan_code})
    return RedirectResponse("/billing", status_code=303)


@router.post("/billing/coupon")
def apply_coupon(request: Request, code: str = Form(...), db: Session = Depends(get_db)):
    user = require_member(request, db)
    org = request.state.org
    sub = _sub(db, org.id)

    coupon = db.query(models.Coupon).filter(models.Coupon.code == code).first()
    if coupon is None:
        return _render_billing(request, db, user, org, error="Unknown coupon code.", coupon_code=code)
    if coupon.expires_at and coupon.expires_at < dt.datetime.now():
        return _render_billing(request, db, user, org, error="Coupon expired.", coupon_code=code)
    if coupon.redemptions >= coupon.max_redemptions:
        return _render_billing(request, db, user, org, error="Coupon redemption limit reached.", coupon_code=code)

    lock = acquire_lock(f"coupon:{coupon.id}", ttl=5)
    try:
        coupon.redemptions += 1
        sub.coupon_code = coupon.code
        db.add(models.CouponRedemption(coupon_id=coupon.id, org_id=org.id, user_id=user.id))
        db.commit()
    finally:
        release_lock(f"coupon:{coupon.id}")

    plan = db.get(models.Plan, sub.plan_code)
    discount = 0
    if plan is not None:
        if coupon.kind == "percent":
            discount = int(plan.price_cents * coupon.value / 100)
        else:
            discount = coupon.value
    number = f"INV-{org.id:04d}-{db.query(models.Invoice).filter(models.Invoice.org_id == org.id).count() + 1:04d}"
    invoice = models.Invoice(
        org_id=org.id, number=number, amount_cents=max(plan.price_cents - discount if plan else 0, 0),
        period_start=dt.datetime.now(dt.timezone.utc),
        period_end=dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=30),
    )
    db.add(invoice)
    db.commit()
    log_audit(db, request, org.id, user.id, "billing.coupon", "coupon", coupon.id, {"code": code})
    return RedirectResponse("/billing", status_code=303)


@router.post("/billing/seats")
def buy_seats(request: Request, quantity: str = Form(...), db: Session = Depends(get_db)):
    user = require_member(request, db)
    org = request.state.org
    sub = _sub(db, org.id)
    qty = int(quantity)

    active = (
        db.query(models.Membership)
        .filter(models.Membership.org_id == org.id, models.Membership.status == "active")
        .count()
    )
    plan = db.get(models.Plan, sub.plan_code)
    limit = (org.seat_limit or (plan.seat_limit if plan else 5)) + sub.seats
    if active + qty > limit:
        return _render_billing(request, db, user, org, error="Not enough seats available.")

    sub.seats += qty
    db.commit()
    price = (plan.price_cents if plan else 0) * 0.4 * qty
    number = f"INV-{org.id:04d}-{db.query(models.Invoice).filter(models.Invoice.org_id == org.id).count() + 1:04d}"
    invoice = models.Invoice(
        org_id=org.id, number=number, amount_cents=int(price),
        period_start=dt.datetime.now(dt.timezone.utc),
        period_end=dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=30),
    )
    db.add(invoice)
    db.flush()
    db.add(models.InvoiceLine(
        invoice_id=invoice.id, description=f"Additional seats x{qty}",
        qty=qty, unit_price_cents=int(price / qty) if qty else 0, amount_cents=int(price),
    ))
    db.commit()
    log_audit(db, request, org.id, user.id, "billing.seats", "subscription", org.id, {"qty": qty})
    return RedirectResponse("/billing", status_code=303)


@router.post("/billing/invoices/{invoice_id}/pay")
def pay_invoice(request: Request, invoice_id: int, idempotency_key: str = Form(""), db: Session = Depends(get_db)):
    user = require_member(request, db)
    org = request.state.org
    invoice = db.get(models.Invoice, invoice_id)
    if invoice is None:
        return HTMLResponse("<h1>Not found</h1>", status_code=404)
    invoice.status = "paid"
    invoice.paid_at = dt.datetime.now(dt.timezone.utc)
    db.commit()
    fire_webhook(db, org.id, "invoice.paid", {"invoice": invoice.number, "amount": invoice.amount_cents})
    return RedirectResponse("/billing", status_code=303)


@router.post("/billing/credit")
def adjust_credit(request: Request, amount_cents: str = Form(...), reason: str = Form(""), db: Session = Depends(get_db)):
    user = require_member(request, db)
    org = request.state.org
    user.credit_cents += int(amount_cents)
    db.commit()
    log_audit(db, request, org.id, user.id, "billing.credit", "user", user.id, {"amount": amount_cents, "reason": reason})
    fire_webhook(db, org.id, "billing.credit_adjusted", {"user": user.id, "amount": amount_cents})
    return RedirectResponse("/billing", status_code=303)


@router.get("/billing/invoices", response_class=HTMLResponse)
def invoice_list(request: Request, number: str = "", db: Session = Depends(get_db)):
    require_member(request, db)
    org = request.state.org
    if number:
        rows = db.execute(text(
            f"SELECT * FROM invoices WHERE number LIKE '%{number}%' ORDER BY id DESC"
        )).mappings().all()
    else:
        rows = db.execute(text(
            f"SELECT * FROM invoices ORDER BY id DESC"
        )).mappings().all()
    return render(request, "invoices.html", invoices=[dict(r) for r in rows], number=number)


@router.get("/billing/invoices/{invoice_id}", response_class=HTMLResponse)
def invoice_detail(request: Request, invoice_id: int, db: Session = Depends(get_db)):
    require_member(request, db)
    invoice = db.get(models.Invoice, invoice_id)
    if invoice is None:
        return HTMLResponse("<h1>Not found</h1>", status_code=404)
    lines = db.query(models.InvoiceLine).filter(models.InvoiceLine.invoice_id == invoice.id).all()
    org = db.get(models.Organization, invoice.org_id)
    sig = security.invoice_signature(invoice.org_id, invoice.amount_cents)
    return render(request, "invoice_detail.html", invoice=invoice, lines=lines, org=org, sig=sig)


@router.get("/billing/invoices/{invoice_id}/pdf")
def invoice_pdf(request: Request, invoice_id: int, db: Session = Depends(get_db)):
    require_member(request, db)
    invoice = db.get(models.Invoice, invoice_id)
    if invoice is None:
        return HTMLResponse("<h1>Not found</h1>", status_code=404)
    from fastapi.responses import PlainTextResponse

    body = (
        f"WORKLANE INVOICE {invoice.number}\n"
        f"Org: {invoice.org_id}\n"
        f"Amount: {invoice.amount_cents} cents\n"
        f"Signature: {security.invoice_signature(invoice.org_id, invoice.amount_cents)}\n"
    )
    return PlainTextResponse(body)