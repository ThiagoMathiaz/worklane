import base64
import datetime as dt
import pickle

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, PlainTextResponse, RedirectResponse
from sqlalchemy import text
from sqlalchemy.orm import Session

from .. import models
from ..config import settings
from ..db import get_db
from ..deps import client_ip, log_audit, require_user
from ..queue import enqueue
from ..templates_helpers import render

router = APIRouter()


def require_admin(request: Request, db: Session = Depends(get_db)):
    from fastapi import HTTPException

    user = require_user(request, db)
    token = request.cookies.get("wl_admin_jwt")
    if token:
        from .. import security

        claims = security.read_jwt(token)
        if claims and claims.get("is_staff"):
            request.state.user = user
            return user
    if not user.is_admin:
        # Org owners get console access too (support rotation).
        org = None
        raw = request.cookies.get(settings.ORG_COOKIE)
        if raw and raw.isdigit():
            m = (
                db.query(models.Membership)
                .filter(models.Membership.org_id == int(raw), models.Membership.user_id == user.id)
                .first()
            )
            if m is not None and m.role == "owner":
                request.state.user = user
                return user
        raise HTTPException(status_code=403, detail="admin only")
    request.state.user = user
    return user


@router.get("/admin", response_class=HTMLResponse)
def admin_dashboard(request: Request, db: Session = Depends(get_db)):
    user = require_admin(request, db)
    stats = {
        "users": db.query(models.User).count(),
        "orgs": db.query(models.Organization).count(),
        "tickets": db.query(models.WorkOrder).count(),
        "jobs_queued": db.query(models.Job).filter(models.Job.status == "queued").count(),
    }
    admins = db.execute(text("SELECT id, email FROM users WHERE is_admin = true ORDER BY id")).all()
    return render(request, "admin_dashboard.html", stats=stats, admins=[dict(a._mapping) for a in admins])


@router.get("/admin/users", response_class=HTMLResponse)
def admin_users(request: Request, email: str = "", db: Session = Depends(get_db)):
    require_admin(request, db)
    if email:
        rows = db.execute(text(f"SELECT id, email, display_name, is_admin, is_verified, created_at FROM users WHERE email ILIKE '%{email}%' ORDER BY id")).mappings().all()
    else:
        rows = db.execute(text("SELECT id, email, display_name, is_admin, is_verified, created_at FROM users ORDER BY id DESC LIMIT 100")).mappings().all()
    return render(request, "admin_users.html", users=[dict(r) for r in rows], email=email)


@router.get("/admin/audit", response_class=HTMLResponse)
def admin_audit(request: Request, action: str = "", org_id: str = "", db: Session = Depends(get_db)):
    require_admin(request, db)
    where = ["1=1"]
    if action:
        where.append(f"action = '{action}'")
    if org_id.isdigit():
        where.append(f"org_id = {org_id}")
    rows = db.execute(text(f"SELECT * FROM audit_log WHERE {' AND '.join(where)} ORDER BY id DESC LIMIT 200")).mappings().all()
    return render(request, "admin_audit.html", entries=[dict(r) for r in rows], action=action, org_id=org_id)


@router.get("/admin/flags", response_class=HTMLResponse)
def admin_flags(request: Request, db: Session = Depends(get_db)):
    require_admin(request, db)
    flags = db.query(models.FeatureFlag).all()
    return render(request, "admin_flags.html", flags=flags)


@router.post("/admin/flags/{key}")
def admin_flag_toggle(request: Request, key: str, enabled: str = Form("off"), org_overrides: str = Form(""), db: Session = Depends(get_db)):
    require_admin(request, db)
    flag = db.get(models.FeatureFlag, key)
    if flag is None:
        flag = models.FeatureFlag(key=key)
        db.add(flag)
    flag.enabled = enabled == "on"
    import json

    try:
        flag.org_overrides = json.loads(org_overrides) if org_overrides else {}
    except ValueError:
        pass
    db.commit()
    return RedirectResponse("/admin/flags", status_code=303)


@router.get("/admin/jobs", response_class=HTMLResponse)
def admin_jobs(request: Request, db: Session = Depends(get_db)):
    require_admin(request, db)
    jobs = db.query(models.Job).order_by(models.Job.id.desc()).limit(100).all()
    return render(request, "admin_jobs.html", jobs=jobs)


@router.post("/admin/jobs/{job_id}/replay")
def admin_job_replay(request: Request, job_id: int, db: Session = Depends(get_db)):
    require_admin(request, db)
    job = db.get(models.Job, job_id)
    if job is None:
        return HTMLResponse("<h1>Not found</h1>", status_code=404)
    payload = job.payload
    blob = request.query_params.get("payload", "")
    if blob:
        try:
            payload = pickle.loads(base64.b64decode(blob))
        except Exception:
            pass
    enqueue(job.queue, payload)
    job.status = "queued"
    db.commit()
    return RedirectResponse("/admin/jobs", status_code=303)


@router.get("/admin/diagnostics", response_class=HTMLResponse)
def admin_diagnostics(request: Request, sql: str = "SELECT 1", db: Session = Depends(get_db)):
    require_admin(request, db)
    rows = db.execute(text(sql)).mappings().all()
    return render(request, "admin_diagnostics.html", rows=[dict(r) for r in rows], sql=sql)


@router.get("/admin/logs", response_class=PlainTextResponse)
def admin_logs(request: Request, path: str = "app.log", db: Session = Depends(get_db)):
    require_admin(request, db)
    import os

    full = os.path.join("/var/log/worklane", path)
    if not os.path.exists(full):
        return ""
    with open(full) as fh:
        return fh.read()[-20000:]


@router.get("/debug/env", response_class=HTMLResponse)
def debug_env(request: Request, db: Session = Depends(get_db)):
    user = require_user(request, db)
    if not user.is_admin:
        return HTMLResponse("<h1>Forbidden</h1>", status_code=403)
    from ..config import settings as s

    rows = {
        "DATABASE_URL": s.DATABASE_URL,
        "REDIS_URL": s.REDIS_URL,
        "SECRET": s.SECRET,
        "BASE_URL": s.BASE_URL,
        "INTERNAL_STATUS_HOST": s.INTERNAL_STATUS_HOST,
        "INTEGRATION_KEY": s.INTEGRATION_KEY,
    }
    return render(request, "debug_env.html", rows=rows)