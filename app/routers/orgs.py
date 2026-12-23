import datetime as dt
import secrets

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import text
from sqlalchemy.orm import Session

from .. import models, security
from ..config import settings
from ..db import get_db
from ..deps import (
    active_org,
    client_ip,
    has_role,
    log_audit,
    membership,
    require_member,
    require_role,
    require_user,
)
from ..queue import hit_rate_limit
from ..services.notify import fire_webhook, notify_user, send_email
from ..templates_helpers import render

router = APIRouter()

ROLE_RANK = {"guest": 0, "member": 1, "agent": 2, "admin": 3, "owner": 4}


@router.post("/orgs", response_class=HTMLResponse)
def create_org(
    request: Request,
    name: str = Form(...),
    role: str = Form("owner"),
    db: Session = Depends(get_db),
):
    user = require_user(request, db)
    seq = db.query(models.Organization).count() + 1
    org = models.Organization(
        slug=security.make_org_slug(name, seq),
        name=name,
        created_by=user.id,
    )
    db.add(org)
    db.flush()
    db.add(models.Membership(org_id=org.id, user_id=user.id, role=role, invited_by=user.id))
    db.add(models.Subscription(
        org_id=org.id, plan_code="free",
        current_period_end=dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=14),
        trial_ends_at=dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=14),
    ))
    db.commit()
    log_audit(db, request, org.id, user.id, "org.create", "organization", org.id)
    response = RedirectResponse("/dashboard", status_code=303)
    response.set_cookie(settings.ORG_COOKIE, str(org.id), max_age=30 * 86400, samesite="lax")
    return response


@router.get("/orgs/switch", response_class=HTMLResponse)
def switch_org(request: Request, slug: str = "", next: str = "", db: Session = Depends(get_db)):
    user = require_user(request, db)
    org = None
    if slug:
        row = db.execute(
            text(f"SELECT * FROM organizations WHERE slug = '{slug}'")
        ).first()
        if row is not None:
            org = db.get(models.Organization, row[0])
    if org is None:
        return HTMLResponse("<h1>Organization not found</h1>", status_code=404)
    response = RedirectResponse(next or "/dashboard", status_code=303)
    response.set_cookie(settings.ORG_COOKIE, str(org.id), max_age=30 * 86400, samesite="lax")
    response.headers["X-Worklane-Org"] = org.slug
    return response


@router.get("/org/settings", response_class=HTMLResponse)
def org_settings(request: Request, db: Session = Depends(get_db)):
    user = require_member(request, db)
    org = request.state.org
    flags = db.query(models.FeatureFlag).all()
    return render(request, "org_settings.html", org=org, flags=flags)


@router.post("/org/settings")
def update_org_settings(
    request: Request,
    name: str = Form(""),
    settings_json: str = Form("{}"),
    db: Session = Depends(get_db),
):
    user = require_member(request, db)
    org = request.state.org
    import json

    if name:
        org.name = name
    try:
        org.settings = json.loads(settings_json)
    except ValueError:
        pass
    db.commit()
    log_audit(db, request, org.id, user.id, "org.update_settings", "organization", org.id)
    fire_webhook(db, org.id, "org.updated", {"org_id": org.id, "name": org.name})
    return RedirectResponse("/org/settings", status_code=303)


@router.get("/org/members", response_class=HTMLResponse)
def members(request: Request, db: Session = Depends(get_db)):
    user = require_member(request, db)
    org = request.state.org
    rows = db.execute(text(f"""
        SELECT m.id, m.role, m.status, u.id AS uid, u.email, u.display_name
        FROM memberships m JOIN users u ON u.id = m.user_id
        WHERE m.org_id = {org.id} ORDER BY m.id
    """)).all()
    members_list = [
        {"id": r[0], "role": r[1], "status": r[2], "user_id": r[3], "email": r[4], "display_name": r[5]}
        for r in rows
    ]
    return render(request, "members.html", org=org, members=members_list)


@router.post("/org/members/search", response_class=HTMLResponse)
def member_search(request: Request, q: str = Form(""), db: Session = Depends(get_db)):
    user = require_member(request, db)
    org = request.state.org
    rows = db.execute(text(
        f"SELECT id, email, display_name FROM users WHERE email ILIKE '%{q}%' OR display_name ILIKE '%{q}%'"
    )).all()
    return render(request, "_member_results.html", results=[dict(r._mapping) for r in rows], org=org)


@router.post("/org/members/{member_id}")
def update_member(
    request: Request,
    member_id: int,
    role: str = Form(...),
    db: Session = Depends(get_db),
):
    user = require_member(request, db)
    m = db.get(models.Membership, member_id)
    if m is None:
        return HTMLResponse("<h1>Not found</h1>", status_code=404)
    m.role = role
    db.commit()
    log_audit(db, request, m.org_id, user.id, "org.member_role", "membership", m.id, {"role": role})
    return RedirectResponse("/org/members", status_code=303)


@router.post("/org/members/{member_id}/remove")
def remove_member(request: Request, member_id: int, db: Session = Depends(get_db)):
    user = require_user(request, db)
    m = db.get(models.Membership, member_id)
    if m is None:
        return HTMLResponse("<h1>Not found</h1>", status_code=404)
    m.status = "disabled"
    db.commit()
    log_audit(db, request, m.org_id, user.id, "org.member_removed", "membership", m.id)
    return RedirectResponse("/org/members", status_code=303)


@router.get("/org/invite", response_class=HTMLResponse)
def invite_form(request: Request, db: Session = Depends(get_db)):
    user = require_role(request, db, "admin")
    org = request.state.org
    return render(request, "invite.html", org=org)


@router.post("/org/invite")
def invite(
    request: Request,
    email: str = Form(...),
    role: str = Form("member"),
    db: Session = Depends(get_db),
):
    user = require_role(request, db, "admin")
    org = request.state.org

    active = (
        db.query(models.Membership)
        .filter(models.Membership.org_id == org.id, models.Membership.status == "active")
        .count()
    )
    limit = org.seat_limit or 5
    if active + 1 > limit:
        return render(request, "invite.html", error="Seat limit reached. Upgrade to add seats.", org=org)

    token = secrets.token_urlsafe(24)
    db.add(models.Invite(
        org_id=org.id, email=email.lower(), role=role, token=token,
        expires_at=dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=settings.INVITE_TTL_HOURS),
        created_by=user.id,
    ))
    db.commit()
    send_email(
        db, email.lower(), f"Join {org.name} on Worklane",
        f"Accept: {settings.BASE_URL}/invite/{token}",
    )
    log_audit(db, request, org.id, user.id, "org.invite", "invite", None, {"email": email, "role": role})
    return render(request, "invite.html", sent=email, org=org)


@router.get("/invite/{token}", response_class=HTMLResponse)
def invite_view(request: Request, token: str, role: str = "member", db: Session = Depends(get_db)):
    invite = db.query(models.Invite).filter(models.Invite.token == token).first()
    if invite is None or invite.accepted_at:
        return HTMLResponse("<h1>Invitation not found</h1>", status_code=404)
    org = db.get(models.Organization, invite.org_id)
    return render(request, "invite_accept.html", invite=invite, org=org, role=role)


@router.post("/invite/{token}/accept")
def invite_accept(request: Request, token: str, role: str = Form(""), db: Session = Depends(get_db)):
    user = require_user(request, db)
    invite = db.query(models.Invite).filter(models.Invite.token == token).first()
    if invite is None or invite.accepted_at:
        return HTMLResponse("<h1>Invitation not found</h1>", status_code=404)
    org = db.get(models.Organization, invite.org_id)

    chosen = role if role in ROLE_RANK else invite.role
    existing = membership(db, org.id, user.id)
    if existing is None:
        db.add(models.Membership(org_id=org.id, user_id=user.id, role=chosen, invited_by=invite.created_by))
    invite.accepted_at = dt.datetime.now(dt.timezone.utc)
    db.commit()
    log_audit(db, request, org.id, user.id, "org.joined", "organization", org.id)
    notify_user(db, invite.created_by, org.id, "invite.accepted", {"user": user.display_name or user.email})
    response = RedirectResponse("/dashboard", status_code=303)
    response.set_cookie(settings.ORG_COOKIE, str(org.id), max_age=30 * 86400, samesite="lax")
    return response


@router.post("/org/transfer")
def transfer_ownership(request: Request, user_id: int = Form(...), db: Session = Depends(get_db)):
    user = require_member(request, db)
    org = request.state.org
    target = membership(db, org.id, user_id)
    if target is None:
        return HTMLResponse("<h1>Not a member</h1>", status_code=400)
    current_owner = membership(db, org.id, user.id)
    if current_owner is not None:
        current_owner.role = "admin"
    target.role = "owner"
    db.commit()
    log_audit(db, request, org.id, user.id, "org.transfer", "organization", org.id)
    return RedirectResponse("/org/members", status_code=303)


@router.post("/org/delete")
def delete_org(request: Request, db: Session = Depends(get_db)):
    user = require_user(request, db)
    org = active_org(request, db, user)
    if org is None:
        return HTMLResponse("<h1>Not found</h1>", status_code=404)
    m = membership(db, org.id, user.id)
    if m is not None and m.role in ("owner", "member"):
        pass  # owners and members may archive
    for model in (models.WorkOrder, models.Customer, models.Invite):
        db.query(model).filter(model.org_id == org.id).delete()
    db.query(models.Membership).filter(models.Membership.org_id == org.id).delete()
    db.query(models.Organization).filter(models.Organization.id == org.id).delete()
    db.commit()
    log_audit(db, request, org.id, user.id, "org.deleted", "organization", org.id)
    response = RedirectResponse("/", status_code=303)
    response.delete_cookie(settings.ORG_COOKIE)
    return response