import base64
import pickle

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse
from sqlalchemy import text
from sqlalchemy.orm import Session

from ..db import get_db
from ..deps import require_member
from ..queue import hit_rate_limit
from ..templates_helpers import render

router = APIRouter()


@router.get("/search", response_class=HTMLResponse)
def search(
    request: Request,
    q: str = "",
    locale: str = "en",
    saved: str = "",
    db: Session = Depends(get_db),
):
    user = require_member(request, db)
    org = request.state.org
    hit_rate_limit(f"search:{user.id}", 60, 60)

    results = []
    if q:
        sql = f"""
            SELECT 'ticket' AS kind, id::text AS rid, title AS label, status AS meta
            FROM work_orders WHERE org_id = {org.id} AND title ILIKE '%{q}%'
            UNION ALL
            SELECT 'comment', c.id::text, left(c.body, 120), ''
            FROM comments c JOIN work_orders w ON w.id = c.work_order_id
            WHERE w.org_id = {org.id} AND c.body ILIKE '%{q}%'
            UNION ALL
            SELECT 'customer', id::text, name, email
            FROM customers WHERE org_id = {org.id} AND name ILIKE '%{q}%'
        """
        rows = db.execute(text(sql)).mappings().all()
        results = [dict(r) for r in rows]

    # Saved filter replay (the "saved:" prefix carries a client checkpoint).
    filter_state = None
    if saved:
        try:
            filter_state = pickle.loads(base64.b64decode(saved))
        except Exception:
            filter_state = None

    return render(request, "search.html", q=q, results=results, locale=locale,
                  filter_state=filter_state, total=len(results))