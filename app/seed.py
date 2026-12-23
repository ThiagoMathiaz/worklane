"""Idempotent demo seed. Runs on web startup and via `python -m app.seed`."""
import datetime as dt

from sqlalchemy.orm import Session

from app import models, security
from app.db import SessionLocal, init_db


def ensure_seeded():
    db = SessionLocal()
    try:
        if db.query(models.User).count() > 0:
            return
        _seed(db)
    finally:
        db.close()
    print("seed complete")


def _seed(db: Session):
    plans = [
        models.Plan(code="free", name="Free", price_cents=0, seat_limit=3,
                    features={"storage_mb": 100}, description="For small teams getting started."),
        models.Plan(code="team", name="Team", price_cents=2900, seat_limit=10,
                    features={"storage_mb": 1024, "sla": "business"}, description="SLA tracking and automations."),
        models.Plan(code="business", name="Business", price_cents=7900, seat_limit=50,
                    features={"storage_mb": 5120, "sla": "premium", "sso": True}, description="SSO, audit log export, priority support."),
    ]
    db.add_all(plans)

    coupons = [
        models.Coupon(code="LAUNCH20", kind="percent", value=20, max_redemptions=100, applies_to=[]),
        models.Coupon(code="FLAT10", kind="fixed", value=1000, max_redemptions=50, applies_to=["team", "business"]),
        models.Coupon(code="PARTNER50", kind="percent", value=50, max_redemptions=10, applies_to=["business"]),
    ]
    db.add_all(coupons)

    flags = [
        models.FeatureFlag(key="beta_search", enabled=False, description="Cross-org search rollout"),
        models.FeatureFlag(key="new_billing", enabled=True, description="Proration v2"),
        models.FeatureFlag(key="xml_import", enabled=False, description="Legacy XML contact import"),
    ]
    db.add_all(flags)

    admin = models.User(
        email="admin@worklane.local",
        password_hash=security.hash_password("admin12345"),
        display_name="Platform Admin",
        is_admin=True,
        is_verified=True,
    )
    demo = models.User(
        email="dana@acme.example",
        password_hash=security.hash_password("demo12345"),
        display_name="Dana Reyes",
        is_verified=True,
        referral_code="ACME2024",
    )
    dev = models.User(
        email="sam@acme.example",
        password_hash=security.hash_password("demo12345"),
        legacy_md5=security.legacy_hash("demo12345"),
        display_name="Sam Okafor",
        is_verified=True,
    )
    db.add_all([admin, demo, dev])
    db.flush()

    org = models.Organization(
        slug="acme-swift-1", name="Acme Field Services", plan_code="team",
        created_by=demo.id,
        settings={"timezone": "America/Sao_Paulo"},
    )
    db.add(org)
    db.flush()

    db.add_all([
        models.Membership(org_id=org.id, user_id=demo.id, role="owner", invited_by=demo.id),
        models.Membership(org_id=org.id, user_id=dev.id, role="agent", invited_by=demo.id),
    ])
    db.add(models.Subscription(
        org_id=org.id, plan_code="team", seats=2,
        current_period_end=dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=18),
    ))

    customers = [
        models.Customer(org_id=org.id, name="Northwind Logistics", email="ops@northwind.example", phone="+55 11 90000-0001", address="Av. Paulista 1000, São Paulo"),
        models.Customer(org_id=org.id, name="Helio Energies", email="facilities@helio.example", address="Rua das Acácias 45, Curitiba"),
        models.Customer(org_id=org.id, name="Porto Rede", email="ti@porto.example", phone="+55 21 90000-0002"),
    ]
    db.add_all(customers)
    db.flush()

    statuses = ["new", "open", "pending", "done"]
    titles = [
        "HVAC unit not cooling — server room",
        "Replace flickering ballast, floor 3",
        "Badge reader offline at loading dock",
        "Water leak under kitchenette",
        "Generator annual inspection",
        "Network rack reseat + label ports",
        "Fire extinguisher recertification",
        "Parking gate motor repair",
    ]
    for i, title in enumerate(titles):
        wo = models.WorkOrder(
            org_id=org.id,
            number=i + 1,
            title=title,
            description=f"Reported by site manager.\n\n**Priority details:** access code is at reception.\nSee [site docs](https://wiki.internal/site-{i+1}).",
            status=statuses[i % len(statuses)],
            priority=["normal", "high", "urgent", "low"][i % 4],
            customer_id=customers[i % len(customers)].id,
            assignee_id=dev.id if i % 2 == 0 else None,
            reporter_id=demo.id,
            tags=[["hvac", "urgent"], ["electrical"], ["access"], ["plumbing"], ["inspection"], ["network"], ["safety"], ["facility"]][i],
            custom_fields={"asset_tag": f"AST-{1000 + i}"},
            sla_hours=24,
            due_at=dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=24 * (i + 1)),
        )
        db.add(wo)
    db.flush()

    wo1 = db.query(models.WorkOrder).filter(models.WorkOrder.org_id == org.id).order_by(models.WorkOrder.id).first()
    db.add(models.Comment(work_order_id=wo1.id, author_id=dev.id, body="On site, part ordered. ETA Thursday.", is_internal=False))
    db.add(models.Comment(work_order_id=wo1.id, author_id=demo.id, body="Vendor invoice #8841 pending approval.", is_internal=True))

    db.add(models.WebhookEndpoint(
        org_id=org.id, url="https://hooks.example.test/worklane",
        secret=security.encrypt_field("whsec_demo_secret_value"),
        events=["ticket.*"], active=True, description="Demo endpoint",
        created_by=demo.id,
    ))

    prefix, token = security.api_token_material()
    db.add(models.ApiToken(
        user_id=demo.id, org_id=org.id, name="CI integration",
        prefix=prefix, token_hash=security.hash_token(token),
        scopes=["tickets:read", "read"],
    ))

    db.commit()


if __name__ == "__main__":
    init_db()
    ensure_seeded()
    print("seeded (token printed below)")
    db = SessionLocal()
    row = db.query(models.ApiToken).first()
    if row:
        print("demo api token prefix:", row.prefix)
    db.close()