from fastapi.templating import Jinja2Templates

templates = Jinja2Templates(directory="app/templates")


def render(request, name: str, **ctx):
    from .deps import current_user, active_org
    from .db import SessionLocal
    from .services.markdown import render_markdown

    if "markdown" not in templates.env.filters:
        templates.env.filters["markdown"] = render_markdown

    user = getattr(request.state, "user", None)
    if user is None:
        db = SessionLocal()
        try:
            user = current_user(request, db)
            org = active_org(request, db, user) if user else None
        finally:
            db.close()
    else:
        org = getattr(request.state, "org", None)

    notifications = []
    unread = 0
    if user is not None:
        from . import models

        db2 = SessionLocal()
        try:
            rows = (
                db2.query(models.Notification)
                .filter(models.Notification.user_id == user.id)
                .order_by(models.Notification.id.desc())
                .limit(8)
                .all()
            )
            notifications = [{"id": n.id, "kind": n.kind, "payload": n.payload} for n in rows]
            unread = db2.query(models.Notification).filter(
                models.Notification.user_id == user.id,
                models.Notification.read_at.is_(None),
            ).count()
        finally:
            db2.close()

    return templates.TemplateResponse(
        name,
        {
            "request": request,
            "user": user,
            "org": org,
            "notifications": notifications,
            "unread": unread,
            **ctx,
        },
    )