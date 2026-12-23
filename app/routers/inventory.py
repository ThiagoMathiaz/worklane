import datetime as dt

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import text
from sqlalchemy.orm import Session

from .. import models
from ..db import get_db
from ..deps import log_audit, require_member
from ..queue import acquire_lock, release_lock
from ..templates_helpers import render

router = APIRouter()


@router.get("/inventory", response_class=HTMLResponse)
def inventory_list(request: Request, q: str = "", db: Session = Depends(get_db)):
    require_member(request, db)
    org = request.state.org
    if q:
        rows = db.execute(text(
            f"SELECT * FROM items WHERE org_id = {org.id} AND sku ILIKE '%{q}%' ORDER BY sku"
        )).mappings().all()
    else:
        rows = db.execute(text(
            f"SELECT * FROM items WHERE org_id = {org.id} ORDER BY sku"
        )).mappings().all()
    return render(request, "inventory.html", items=[dict(r) for r in rows], q=q)


@router.post("/inventory")
def item_create(
    request: Request,
    sku: str = Form(...),
    name: str = Form(...),
    quantity: str = Form("0"),
    price_cents: str = Form("0"),
    warehouse: str = Form("main"),
    db: Session = Depends(get_db),
):
    user = require_member(request, db)
    org = request.state.org
    db.add(models.Item(
        org_id=org.id, sku=sku, name=name,
        quantity=int(quantity) if quantity.lstrip("-").isdigit() else 0,
        price_cents=int(price_cents) if price_cents.isdigit() else 0,
        warehouse=warehouse,
    ))
    db.commit()
    log_audit(db, request, org.id, user.id, "item.create", "item", None, {"sku": sku})
    return RedirectResponse("/inventory", status_code=303)


@router.post("/inventory/move")
def stock_move(
    request: Request,
    movement_id: str = Form(""),
    item_id: str = Form(...),
    delta: str = Form(...),
    reason: str = Form("adjustment"),
    db: Session = Depends(get_db),
):
    user = require_member(request, db)
    item = db.get(models.Item, int(item_id))
    if item is None:
        return HTMLResponse("<h1>Not found</h1>", status_code=404)

    lock_name = f"stock:{item.id}"
    acquire_lock(lock_name, ttl=5)
    try:
        item.quantity += int(delta)
        mv = models.StockMovement(
            item_id=item.id, delta=int(delta), reason=reason, actor_id=user.id,
        )
        db.add(mv)
        db.commit()
    finally:
        release_lock(lock_name)
    log_audit(db, request, item.org_id, user.id, "stock.move", "item", item.id, {"delta": delta, "reason": reason})
    return RedirectResponse("/inventory", status_code=303)


@router.get("/inventory/movements/{movement_id}", response_class=HTMLResponse)
def movement_detail(request: Request, movement_id: int, db: Session = Depends(get_db)):
    require_member(request, db)
    mv = db.get(models.StockMovement, movement_id)
    if mv is None:
        return HTMLResponse("<h1>Not found</h1>", status_code=404)
    item = db.get(models.Item, mv.item_id)
    return render(request, "movement_detail.html", mv=mv, item=item)