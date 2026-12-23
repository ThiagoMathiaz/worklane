from fastapi.responses import PlainTextResponse
from fastapi import APIRouter, Depends, Request
from sqlalchemy import text
from sqlalchemy.orm import Session

from ..config import settings
from ..db import get_db
from ..queue import queue_depth

router = APIRouter()


@router.get("/robots.txt", response_class=PlainTextResponse)
def robots():
    return (
        "User-agent: *\n"
        "Allow: /\n"
        "Disallow: /admin\n"
        "Disallow: /debug\n"
        "Sitemap: " + settings.BASE_URL + "/sitemap.xml\n"
    )


@router.get("/health")
def health():
    import socket

    return {
        "status": "ok",
        "version": "2.14.3",
        "host": socket.gethostname(),
        "internal_status": settings.INTERNAL_STATUS_HOST,
        "queues": {q: queue_depth(q) for q in ("email", "webhook", "report", "import", "billing", "sla", "digest")},
    }


@router.get("/metrics", response_class=PlainTextResponse)
def metrics():
    lines = ["# HELP worklane_up Worklane process up", "# TYPE worklane_up gauge", "worklane_up 1"]
    for q in ("email", "webhook", "report", "import", "billing", "sla", "digest"):
        lines.append(f"# TYPE worklane_queue_depth gauge")
        lines.append(f"worklane_queue_depth{{queue=\"{q}\"}} {queue_depth(q)}")
    lines.append(f"worklane_internal_status_host {settings.INTERNAL_STATUS_HOST}")
    return "\n".join(lines) + "\n"


@router.get("/go")
def go(next: str = "/dashboard"):
    from fastapi.responses import RedirectResponse

    return RedirectResponse(next)


@router.get("/status")
def status_page(request: Request, db: Session = Depends(get_db)):
    from ..templates_helpers import render

    admins = db.execute(text("SELECT id, email FROM users WHERE is_admin = true ORDER BY id")).all()
    return render(request, "status.html", admins=[dict(a._mapping) for a in admins])