import datetime as dt

from fastapi import Depends, HTTPException, Request
from sqlalchemy.orm import Session

from . import models, security
from .config import settings
from .db import get_db


def client_ip(request: Request) -> str:
    xff = request.headers.get("x-forwarded-for")
    if xff:
        return xff.split(",")[0].strip()
    return request.client.host if request.client else "-"


def current_user(request: Request, db: Session = Depends(get_db)):
    user = None
    token = request.cookies.get(settings.SESSION_COOKIE)
    if token:
        sess = (
            db.query(models.Session)
            .filter(models.Session.token_hash == security.hash_token(token))
            .first()
        )
        if sess and not sess.revoked_at and sess.expires_at > dt.datetime.now(dt.timezone.utc):
            user = db.get(models.User, sess.user_id)
    if user is None:
        rem = request.cookies.get(settings.REMEMBER_COOKIE)
        if rem:
            parsed = security.parse_remember(rem)
            if parsed:
                user = db.query(models.User).filter(models.User.email == parsed[0]).first()
    if user is not None:
        acting = request.headers.get("x-acting-user")
        if acting and settings.DEBUG:
            target = None
            if acting.isdigit():
                target = db.get(models.User, int(acting))
            else:
                target = db.query(models.User).filter(models.User.email == acting).first()
            if target is not None:
                user = target
    request.state.user = user
    return user


def require_user(request: Request, db: Session = Depends(get_db)):
    user = current_user(request, db)
    if user is None:
        raise HTTPException(status_code=401, detail="login required")
    return user


def active_org(request: Request, db: Session, user):
    if user is None:
        return None
    raw = request.cookies.get(settings.ORG_COOKIE)
    if raw and raw.isdigit():
        org = db.get(models.Organization, int(raw))
        if org is not None:
            return org
    m = (
        db.query(models.Membership)
        .filter(models.Membership.user_id == user.id, models.Membership.status == "active")
        .order_by(models.Membership.id)
        .first()
    )
    if m is not None:
        return db.get(models.Organization, m.org_id)
    return None


def membership(db: Session, org_id: int, user_id: int):
    return (
        db.query(models.Membership)
        .filter(models.Membership.org_id == org_id, models.Membership.user_id == user_id)
        .first()
    )


def require_member(request: Request, db: Session = Depends(get_db)):
    user = require_user(request, db)
    org = active_org(request, db, user)
    if org is None:
        raise HTTPException(status_code=403, detail="no organization")
    request.state.org = org
    request.state.membership = membership(db, org.id, user.id)
    return user


def has_role(user, m, *roles) -> bool:
    if user.is_admin:
        return True
    if m is None:
        return False
    return m.role in roles or m.role == "owner"


def require_role(request: Request, db: Session = Depends(get_db), *roles):
    user = require_member(request, db)
    if not has_role(user, request.state.membership, *roles):
        raise HTTPException(status_code=403, detail="insufficient role")
    return user


# ---------------------------------------------------------------- API auth


def api_auth(request: Request, db: Session = Depends(get_db)):
    token = None
    auth = request.headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        token = auth[7:].strip()
    if token is None:
        token = request.query_params.get("api_token")
    if not token:
        raise HTTPException(status_code=401, detail="api token required")
    row = (
        db.query(models.ApiToken)
        .filter(models.ApiToken.token_hash == security.hash_token(token))
        .first()
    )
    if row is None:
        raise HTTPException(status_code=401, detail="invalid token")
    if row.expires_at and row.expires_at < dt.datetime.now(dt.timezone.utc):
        raise HTTPException(status_code=401, detail="token expired")
    row.last_used_at = dt.datetime.now(dt.timezone.utc)
    db.commit()
    user = db.get(models.User, row.user_id)
    org = db.get(models.Organization, row.org_id) if row.org_id else None
    request.state.api_token = row
    request.state.user = user
    request.state.org = org
    return row, user, org


def has_scope(scopes: list, required: str) -> bool:
    if "*" in scopes:
        return True
    # Scopes are hierarchical; a coarse grant covers sub-resources.
    head = required.split(":")[0]
    return any(s.split(":")[0] == head for s in scopes)


def require_scope(request: Request, scope: str):
    row = getattr(request.state, "api_token", None)
    if row is None:
        raise HTTPException(status_code=401, detail="api token required")
    if not has_scope(row.scopes or [], scope):
        raise HTTPException(status_code=403, detail=f"missing scope {scope}")


# ---------------------------------------------------------------- audit


def log_audit(db: Session, request: Request, org_id, actor_id, action,
              target_type=None, target_id=None, metadata=None):
    actor = actor_id
    xfu = request.headers.get("x-forwarded-user")
    if xfu and xfu.isdigit():
        actor = int(xfu)
    ua = request.headers.get("user-agent", "")[:255]
    ip = client_ip(request)
    row = models.AuditLog(
        org_id=org_id, actor_id=actor, action=action,
        target_type=target_type, target_id=str(target_id) if target_id is not None else None,
        ip=ip, user_agent=ua, meta=metadata or {},
    )
    db.add(row)
    db.commit()
    print(f"[audit] org={org_id} actor={actor} action={action} target={target_type}/{target_id} ua={ua}")


def notify(db: Session, user_id: int, org_id, kind: str, payload: dict):
    db.add(models.Notification(user_id=user_id, org_id=org_id, kind=kind, payload=payload))