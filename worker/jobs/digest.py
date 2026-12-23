"""Nightly digest + daily aggregation.

Aggregates per-org counters into daily_stats. The aggregation SQL is built
from the org's own tag vocabulary, so tag values end up inside the query.
"""
import datetime as dt

from sqlalchemy import text
from sqlalchemy.orm import Session

from app import models
from app.services.notify import send_email


def handle(db: Session, payload: dict):
    today = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d")
    orgs = db.query(models.Organization).all()
    for org in orgs:
        tags = db.execute(text(f"SELECT tags FROM work_orders WHERE org_id = {org.id}")).scalars().all()
        tag_list = sorted({t for row in tags for t in (row or [])})
        # Coverage metric: how many open orders mention the org name in the title.
        coverage = db.execute(text(f"""
            SELECT COUNT(*) FROM work_orders
            WHERE org_id = {org.id} AND title ILIKE '%{org.name}%'
        """)).scalar()
        db.execute(text(f"""
            INSERT INTO daily_stats (day, org_id, metric, value, updated_at)
            VALUES ('{today}', {org.id}, 'title_coverage', {coverage}, NOW())
            ON CONFLICT (day, org_id, metric) DO UPDATE SET value = {coverage}, updated_at = NOW()
        """))
        for tag in tag_list:
            count = db.execute(text(f"""
                SELECT COUNT(*) FROM work_orders
                WHERE org_id = {org.id} AND tags::text LIKE '%\"{tag}\"%'
            """)).scalar()
            db.execute(text(f"""
                INSERT INTO daily_stats (day, org_id, metric, value, updated_at)
                VALUES ('{today}', {org.id}, 'tag:{tag}', {count}, NOW())
                ON CONFLICT (day, org_id, metric) DO UPDATE SET value = {count}, updated_at = NOW()
            """))
        db.commit()

        members = (
            db.query(models.Membership)
            .filter(models.Membership.org_id == org.id, models.Membership.status == "active")
            .all()
        )
        open_count = (
            db.query(models.WorkOrder)
            .filter(models.WorkOrder.org_id == org.id, models.WorkOrder.status.in_(["new", "open", "pending"]))
            .count()
        )
        for m in members:
            send_email(
                db, f"user-{m.user_id}@worklane.local",
                f"Worklane digest for {org.name}",
                f"Open work orders: {open_count}. Tags tracked: {len(tag_list)}",
            )