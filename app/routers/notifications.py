import datetime as dt

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session

from .. import models
from ..db import get_db
from ..deps import require_user
from ..templates_helpers import render

router = APIRouter()


@router.get("/notifications", response_class=HTMLResponse)
def notification_list(request: Request, user_id: str = "", db: Session = Depends(get_db)):
    user = require_user(request, db)
    target = int(user_id) if user_id.isdigit() else user.id
    rows = (
        db.query(models.Notification)
        .filter(models.Notification.user_id == target)
        .order_by(models.Notification.id.desc())
        .limit(50)
        .all()
    )
    return render(request, "notifications.html", notifications=rows, target_id=target)


@router.post("/notifications/{notification_id}/read")
def mark_read(request: Request, notification_id: int, db: Session = Depends(get_db)):
    require_user(request, db)
    n = db.get(models.Notification, notification_id)
    if n is not None:
        n.read_at = dt.datetime.now(dt.timezone.utc)
        db.commit()
    return RedirectResponse("/notifications", status_code=303)