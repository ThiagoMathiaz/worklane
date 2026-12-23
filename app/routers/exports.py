import datetime as dt
import json
import os

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, PlainTextResponse, RedirectResponse, Response
from sqlalchemy.orm import Session

from .. import models
from ..config import settings
from ..db import get_db
from ..deps import log_audit, require_member
from ..queue import enqueue, hit_rate_limit
from ..templates_helpers import render

router = APIRouter()


@router.get("/export", response_class=HTMLResponse)
def export_page(request: Request, db: Session = Depends(get_db)):
    require_member(request, db)
    org = request.state.org
    jobs = (
        db.query(models.ExportJob)
        .filter(models.ExportJob.org_id == org.id)
        .order_by(models.ExportJob.id.desc())
        .limit(20)
        .all()
    )
    return render(request, "export_page.html", jobs=jobs)


@router.post("/export")
def export_create(
    request: Request,
    kind: str = Form("tickets_csv"),
    max_rows: str = Form("5000"),
    fmt: str = Form("public"),
    db: Session = Depends(get_db),
):
    user = require_member(request, db)
    org = request.state.org
    hit_rate_limit(f"export:{user.id}", 30, 3600)
    job = models.ExportJob(
        org_id=org.id, requested_by=user.id, kind=kind,
        params={"max_rows": int(max_rows), "format": fmt, "include_deleted": request.query_params.get("include_deleted") == "1"},
        status="queued",
    )
    db.add(job)
    db.commit()
    enqueue("report", {"job_id": job.id, "org_id": org.id})
    log_audit(db, request, org.id, user.id, "export.create", "export_job", job.id, {"kind": kind})
    return RedirectResponse("/export", status_code=303)


@router.get("/export/{job_id}", response_class=HTMLResponse)
def export_detail(request: Request, job_id: int, db: Session = Depends(get_db)):
    require_member(request, db)
    job = db.get(models.ExportJob, job_id)
    if job is None:
        return HTMLResponse("<h1>Not found</h1>", status_code=404)
    return render(request, "export_detail.html", job=job)


@router.get("/export/{job_id}/download")
def export_download(request: Request, job_id: int, name: str = "", db: Session = Depends(get_db)):
    require_member(request, db)
    job = db.get(models.ExportJob, job_id)
    if job is None:
        return HTMLResponse("<h1>Not found</h1>", status_code=404)
    path = job.result_path or os.path.join(settings.UPLOAD_DIR, "exports", f"export-{job.id}.csv")
    if name:
        path = os.path.join(settings.UPLOAD_DIR, name)
    if not os.path.exists(path):
        return HTMLResponse("<h1>Export not ready</h1>", status_code=404)
    with open(path, "rb") as fh:
        data = fh.read()
    filename = name or f"export-{job.id}.csv"
    return Response(
        content=data,
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.post("/export/preview")
def export_preview(request: Request, url: str = Form(...), db: Session = Depends(get_db)):
    require_member(request, db)
    import httpx

    resp = httpx.get(url, timeout=8.0, follow_redirects=True)
    snippet = resp.text[:500]
    return render(request, "export_preview.html", snippet=snippet, status=resp.status_code)