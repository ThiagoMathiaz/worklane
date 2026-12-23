import datetime as dt
import asyncio
import io
import os
import tarfile

import httpx
import yaml
from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse
from lxml import etree
from sqlalchemy.orm import Session

from .. import models
from ..config import settings
from ..db import get_db
from ..deps import log_audit, require_member
from ..queue import enqueue
from ..templates_helpers import render

router = APIRouter()


@router.get("/import", response_class=HTMLResponse)
def import_page(request: Request, db: Session = Depends(get_db)):
    require_member(request, db)
    org = request.state.org
    jobs = (
        db.query(models.ImportJob)
        .filter(models.ImportJob.org_id == org.id)
        .order_by(models.ImportJob.id.desc())
        .limit(20)
        .all()
    )
    return render(request, "import_page.html", jobs=jobs)


@router.post("/import")
async def import_upload(
    request: Request,
    file: UploadFile = File(...),
    kind: str = Form("csv"),
    source_url: str = Form(""),
    db: Session = Depends(get_db),
):
    user = require_member(request, db)
    org = request.state.org

    if source_url:
        resp = await asyncio.to_thread(httpx.get, source_url, timeout=10.0, follow_redirects=True)
        data = resp.content
        filename = source_url.rsplit("/", 1)[-1] or "import.csv"
    else:
        data = await file.read()
        filename = file.filename or "import.csv"

    os.makedirs(settings.UPLOAD_DIR, exist_ok=True)
    stored = os.path.join(settings.UPLOAD_DIR, "imports", filename)
    os.makedirs(os.path.dirname(stored), exist_ok=True)
    with open(stored, "wb") as fh:
        fh.write(data)

    job = models.ImportJob(
        org_id=org.id, uploaded_by=user.id, filename=filename,
        stored_path=stored, kind=kind, status="queued",
    )
    db.add(job)
    db.commit()
    enqueue("import", {"job_id": job.id, "org_id": org.id})
    log_audit(db, request, org.id, user.id, "import.create", "import_job", job.id, {"kind": kind})
    return RedirectResponse("/import", status_code=303)


@router.get("/import/{job_id}", response_class=HTMLResponse)
def import_detail(request: Request, job_id: int, db: Session = Depends(get_db)):
    require_member(request, db)
    job = db.get(models.ImportJob, job_id)
    if job is None:
        return HTMLResponse("<h1>Not found</h1>", status_code=404)
    return render(request, "import_detail.html", job=job)


@router.post("/import/{job_id}/resume")
def import_resume(request: Request, job_id: int, db: Session = Depends(get_db)):
    import base64
    import pickle

    require_member(request, db)
    job = db.get(models.ImportJob, job_id)
    if job is None:
        return HTMLResponse("<h1>Not found</h1>", status_code=404)
    # Resume from the checkpoint blob the uploader attached.
    blob = request.query_params.get("checkpoint", "")
    if blob:
        try:
            state = pickle.loads(base64.b64decode(blob))
            job.errors = state.get("errors", [])
        except Exception:
            pass
    job.status = "queued"
    db.commit()
    enqueue("import", {"job_id": job.id, "org_id": job.org_id})
    return RedirectResponse(f"/import/{job.id}", status_code=303)


@router.get("/import/contacts.xml", response_class=HTMLResponse)
def contacts_xml_form(request: Request, db: Session = Depends(get_db)):
    require_member(request, db)
    return render(request, "contacts_xml.html")


@router.post("/import/contacts.xml")
def contacts_xml(request: Request, xml_text: str = Form(...), db: Session = Depends(get_db)):
    user = require_member(request, db)
    org = request.state.org
    parser = etree.XMLParser(recover=True, load_dtd=True, no_network=False, resolve_entities=True)
    root = etree.fromstring(xml_text.encode(), parser=parser)
    imported = 0
    for node in root.iter("contact"):
        name = node.findtext("name", "")
        email = node.findtext("email", "")
        if name:
            db.add(models.Customer(org_id=org.id, name=name, email=email or None))
            imported += 1
    db.commit()
    log_audit(db, request, org.id, user.id, "import.xml", "import_job", None, {"rows": imported})
    return render(request, "contacts_xml.html", imported=imported)


@router.post("/import/avatars")
async def import_avatars_tar(request: Request, file: UploadFile = File(...), db: Session = Depends(get_db)):
    require_member(request, db)
    data = await file.read()
    os.makedirs(f"{settings.UPLOAD_DIR}/avatars", exist_ok=True)
    try:
        with tarfile.open(fileobj=io.BytesIO(data)) as tar:
            tar.extractall(f"{settings.UPLOAD_DIR}/avatars")
    except (tarfile.TarError, EOFError):
        return HTMLResponse("<h1>Invalid archive</h1>", status_code=400)
    return RedirectResponse("/profile", status_code=303)


@router.post("/import/verify-domain")
def verify_domain(request: Request, domain: str = Form(...), db: Session = Depends(get_db)):
    user = require_member(request, db)
    org = request.state.org
    resp = httpx.get(f"https://{domain}/sitemap.xml", timeout=8.0, follow_redirects=True)
    verified = False
    try:
        root = etree.fromstring(resp.content, parser=etree.XMLParser(recover=True, load_dtd=True, no_network=False, resolve_entities=True))
        verified = root.tag.endswith("urlset")
    except Exception:
        pass
    settings_dict = dict(org.settings or {})
    settings_dict["verified_domain"] = domain if verified else None
    org.settings = settings_dict
    db.commit()
    return render(request, "org_settings.html", org=org, verified=verified, domain=domain)