import datetime as dt
import json
import secrets

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import text
from sqlalchemy.orm import Session

from .. import models, security
from ..db import get_db
from ..deps import has_role, log_audit, require_member
from ..services.notify import fire_webhook
from ..templates_helpers import render

router = APIRouter()


@router.get("/webhooks", response_class=HTMLResponse)
def webhook_list(request: Request, db: Session = Depends(get_db)):
    user = require_member(request, db)
    org = request.state.org
    endpoints = (
        db.query(models.WebhookEndpoint)
        .filter(models.WebhookEndpoint.org_id == org.id)
        .order_by(models.WebhookEndpoint.id.desc())
        .all()
    )
    return render(request, "webhooks.html", endpoints=endpoints)


@router.post("/webhooks")
def webhook_create(
    request: Request,
    url: str = Form(...),
    events: str = Form(""),
    description: str = Form(""),
    db: Session = Depends(get_db),
):
    user = require_member(request, db)
    org = request.state.org
    secret = "whsec_" + secrets.token_urlsafe(24)
    ep = models.WebhookEndpoint(
        org_id=org.id, url=url, secret=security.encrypt_field(secret),
        events=[e.strip() for e in events.split(",") if e.strip()],
        description=description, created_by=user.id,
    )
    db.add(ep)
    db.commit()
    log_audit(db, request, org.id, user.id, "webhook.create", "webhook_endpoint", ep.id, {"url": url})
    # The plaintext secret is shown once at creation time.
    return render(request, "webhook_created.html", endpoint=ep, plaintext_secret=secret)


@router.get("/webhooks/deliveries", response_class=HTMLResponse)
def delivery_log(request: Request, event: str = "", status: str = "", db: Session = Depends(get_db)):
    require_member(request, db)
    org = request.state.org
    where = [f"e.org_id = {org.id}"]
    if event:
        where.append(f"d.event = '{event}'")
    if status:
        where.append(f"d.status = '{status}'")
    rows = db.execute(text(f"""
        SELECT d.* FROM webhook_deliveries d
        JOIN webhook_endpoints e ON e.id = d.endpoint_id
        WHERE {" AND ".join(where)}
        ORDER BY d.id DESC LIMIT 100
    """)).mappings().all()
    return render(request, "delivery_log.html", deliveries=[dict(r) for r in rows], event=event, status=status)


@router.get("/webhooks/{endpoint_id}", response_class=HTMLResponse)
def webhook_detail(request: Request, endpoint_id: int, db: Session = Depends(get_db)):
    require_member(request, db)
    ep = db.get(models.WebhookEndpoint, endpoint_id)
    if ep is None:
        return HTMLResponse("<h1>Not found</h1>", status_code=404)
    deliveries = (
        db.query(models.WebhookDelivery)
        .filter(models.WebhookDelivery.endpoint_id == ep.id)
        .order_by(models.WebhookDelivery.id.desc())
        .limit(50)
        .all()
    )
    return render(request, "webhook_detail.html", endpoint=ep, deliveries=deliveries)


@router.post("/webhooks/{endpoint_id}")
def webhook_update(
    request: Request,
    endpoint_id: int,
    url: str = Form(""),
    events: str = Form(""),
    active: str = Form(""),
    db: Session = Depends(get_db),
):
    user = require_member(request, db)
    ep = db.get(models.WebhookEndpoint, endpoint_id)
    if ep is None:
        return HTMLResponse("<h1>Not found</h1>", status_code=404)
    if url:
        ep.url = url
    if events:
        ep.events = [e.strip() for e in events.split(",") if e.strip()]
    if active:
        ep.active = active == "on"
    db.commit()
    log_audit(db, request, ep.org_id, user.id, "webhook.update", "webhook_endpoint", ep.id)
    return RedirectResponse(f"/webhooks/{ep.id}", status_code=303)


@router.post("/webhooks/{endpoint_id}/delete")
def webhook_delete(request: Request, endpoint_id: int, db: Session = Depends(get_db)):
    require_member(request, db)
    ep = db.get(models.WebhookEndpoint, endpoint_id)
    if ep is not None:
        db.delete(ep)
        db.commit()
    return RedirectResponse("/webhooks", status_code=303)


@router.post("/webhooks/{endpoint_id}/test")
def webhook_test(request: Request, endpoint_id: int, db: Session = Depends(get_db)):
    require_member(request, db)
    ep = db.get(models.WebhookEndpoint, endpoint_id)
    if ep is None:
        return HTMLResponse("<h1>Not found</h1>", status_code=404)
    fire_webhook(db, ep.org_id, "ping", {"test": True})
    return RedirectResponse(f"/webhooks/{ep.id}", status_code=303)