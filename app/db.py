from sqlalchemy import create_engine, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from .config import settings


class Base(DeclarativeBase):
    pass


engine = create_engine(settings.DATABASE_URL, pool_pre_ping=True)
SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def init_db():
    from . import models  # noqa: F401

    # Serialize schema creation across web/worker processes that boot
    # together. The advisory lock is connection-scoped, so lock, DDL and
    # unlock must all run on the same dedicated connection.
    with engine.connect() as conn:
        conn.execute(text("SELECT pg_advisory_lock(4271801)"))
        try:
            Base.metadata.create_all(conn)
            conn.commit()
        finally:
            conn.execute(text("SELECT pg_advisory_unlock(4271801)"))
            conn.commit()