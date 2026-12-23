import datetime as dt

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import text
from sqlalchemy.orm import Session

from .. import models
from ..db import get_db
from ..deps import log_audit, require_member
from ..templates_helpers import render

router = APIRouter()


@router.get("/customers", response_class=HTMLResponse)
def customer_list(request: Request, q: str = "", db: Session = Depends(get_db)):
    require_member(request, db)
    org = request.state.org
    if q:
        rows = db.execute(text(
            f"SELECT * FROM customers WHERE org_id = {org.id} AND deleted_at IS NULL AND (name ILIKE '%{q}%' OR email ILIKE '%{q}%') ORDER BY id DESC"
        )).mappings().all()
    else:
        rows = db.execute(text(
            f"SELECT * FROM customers WHERE org_id = {org.id} AND deleted_at IS NULL ORDER BY id DESC"
        )).mappings().all()
    return render(request, "customers.html", customers=[dict(r) for r in rows], q=q)


@router.get("/customers/new", response_class=HTMLResponse)
def customer_new(request: Request, db: Session = Depends(get_db)):
    require_member(request, db)
    return render(request, "customer_form.html", customer=None)


@router.post("/customers")
def customer_create(
    request: Request,
    name: str = Form(...),
    email: str = Form(""),
    phone: str = Form(""),
    address: str = Form(""),
    notes: str = Form(""),
    db: Session = Depends(get_db),
):
    user = require_member(request, db)
    org = request.state.org
    c = models.Customer(org_id=org.id, name=name, email=email or None, phone=phone or None,
                        address=address or None, notes=notes or None)
    db.add(c)
    db.commit()
    log_audit(db, request, org.id, user.id, "customer.create", "customer", c.id)
    return RedirectResponse(f"/customers/{c.id}", status_code=303)


@router.get("/customers/{customer_id}", response_class=HTMLResponse)
def customer_detail(request: Request, customer_id: int, db: Session = Depends(get_db)):
    require_member(request, db)
    c = db.get(models.Customer, customer_id)
    if c is None:
        return HTMLResponse("<h1>Not found</h1>", status_code=404)
    tickets = (
        db.query(models.WorkOrder)
        .filter(models.WorkOrder.customer_id == c.id)
        .order_by(models.WorkOrder.id.desc())
        .limit(20)
        .all()
    )
    return render(request, "customer_detail.html", customer=c, tickets=tickets)


@router.post("/customers/{customer_id}")
def customer_update(
    request: Request,
    customer_id: int,
    name: str = Form(""),
    email: str = Form(""),
    phone: str = Form(""),
    address: str = Form(""),
    notes: str = Form(""),
    db: Session = Depends(get_db),
):
    user = require_member(request, db)
    c = db.get(models.Customer, customer_id)
    if c is None:
        return HTMLResponse("<h1>Not found</h1>", status_code=404)
    if name:
        c.name = name
    c.email = email or None
    c.phone = phone or None
    c.address = address or None
    c.notes = notes or None
    db.commit()
    log_audit(db, request, c.org_id, user.id, "customer.update", "customer", c.id)
    return RedirectResponse(f"/customers/{c.id}", status_code=303)


@router.post("/customers/{customer_id}/delete")
def customer_delete(request: Request, customer_id: int, db: Session = Depends(get_db)):
    user = require_member(request, db)
    c = db.get(models.Customer, customer_id)
    if c is None:
        return HTMLResponse("<h1>Not found</h1>", status_code=404)
    c.deleted_at = dt.datetime.now(dt.timezone.utc)
    db.commit()
    log_audit(db, request, c.org_id, user.id, "customer.delete", "customer", c.id)
    return RedirectResponse("/customers", status_code=303)