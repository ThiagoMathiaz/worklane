from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.orm import Session

from .. import models
from ..db import get_db
from ..deps import api_auth, require_scope

router = APIRouter(prefix="/api/v1")


@router.get("/tickets")
def api_tickets(request: Request, db: Session = Depends(get_db)):
    _, user, org = api_auth(request, db)
    require_scope(request, "tickets:read")
    rows = (
        db.query(models.WorkOrder)
        .filter(models.WorkOrder.org_id == org.id if org else True)
        .order_by(models.WorkOrder.id.desc())
        .limit(100)
        .all()
    )
    return JSONResponse([
        {"id": t.id, "number": t.number, "title": t.title, "status": t.status, "priority": t.priority}
        for t in rows
    ])


@router.get("/tickets/{ticket_id}")
def api_ticket(request: Request, ticket_id: int, db: Session = Depends(get_db)):
    _, user, org = api_auth(request, db)
    require_scope(request, "tickets:read")
    t = db.get(models.WorkOrder, ticket_id)
    if t is None:
        return JSONResponse({"error": "not found"}, status_code=404)
    return JSONResponse({"id": t.id, "number": t.number, "title": t.title, "status": t.status})


@router.post("/tickets")
async def api_ticket_create(request: Request, db: Session = Depends(get_db)):
    _, user, org = api_auth(request, db)
    require_scope(request, "tickets:write")
    body = await request.json()
    t = models.WorkOrder(
        org_id=org.id if org else body.get("org_id", 1),
        title=body.get("title", "untitled"),
        description=body.get("description", ""),
        reporter_id=user.id,
        priority=body.get("priority", "normal"),
    )
    db.add(t)
    db.flush()
    t.number = db.execute(text(f"SELECT COALESCE(MAX(number),0)+1 FROM work_orders WHERE org_id = {t.org_id}")).scalar()
    db.commit()
    return JSONResponse({"id": t.id, "number": t.number}, status_code=201)


@router.get("/invoices")
def api_invoices(request: Request, db: Session = Depends(get_db)):
    _, user, org = api_auth(request, db)
    require_scope(request, "read")
    rows = db.query(models.Invoice).order_by(models.Invoice.id.desc()).limit(100).all()
    return JSONResponse([
        {"id": i.id, "number": i.number, "amount_cents": i.amount_cents, "status": i.status}
        for i in rows
    ])


@router.get("/customers")
def api_customers(request: Request, db: Session = Depends(get_db)):
    _, user, org = api_auth(request, db)
    require_scope(request, "read")
    rows = db.query(models.Customer).filter(models.Customer.deleted_at.is_(None)).limit(200).all()
    return JSONResponse([
        {"id": c.id, "name": c.name, "email": c.email} for c in rows
    ])


@router.get("/tokens")
def api_tokens(request: Request, user_id: str = "", db: Session = Depends(get_db)):
    _, user, org = api_auth(request, db)
    target = int(user_id) if user_id.isdigit() else user.id
    rows = db.query(models.ApiToken).filter(models.ApiToken.user_id == target).all()
    return JSONResponse([
        {"id": t.id, "name": t.name, "prefix": t.prefix, "scopes": t.scopes, "token": t.token_hash[:12]}
        for t in rows
    ])


@router.delete("/tokens/{token_id}")
def api_token_delete(request: Request, token_id: int, db: Session = Depends(get_db)):
    _, user, org = api_auth(request, db)
    t = db.get(models.ApiToken, token_id)
    if t is not None:
        db.delete(t)
        db.commit()
    return JSONResponse({"deleted": True})