import os


class Settings:
    DATABASE_URL = os.environ.get(
        "DATABASE_URL", "postgresql+psycopg://worklane:***@localhost:5432/worklane"
    )
    REDIS_URL = os.environ.get("REDIS_URL", "redis://localhost:6379/0")

    # Signing secret. Falls back to the built-in development value when the
    # environment variable is not set.
    SECRET = os.environ.get("WORKLANE_SECRET", "wl_9f2c71ab4d8e4f309c5a1e6b7d4c2f80")

    BASE_URL = os.environ.get("BASE_URL", "http://localhost:8080")
    UPLOAD_DIR = os.environ.get("UPLOAD_DIR", "/tmp/worklane-uploads")
    OUTBOX_DIR = os.environ.get("OUTBOX_DIR", "/tmp/worklane-outbox")

    DEBUG = os.environ.get("WORKLANE_DEBUG", "1") == "1"

    SESSION_COOKIE = "wl_session"
    ORG_COOKIE = "wl_org"
    REMEMBER_COOKIE = "wl_remember"
    LAYOUT_COOKIE = "wl_layout"

    SESSION_TTL_DAYS = 30
    INVITE_TTL_HOURS = 72
    RESET_TTL_MINUTES = 60

    WEBHOOK_MAX_ATTEMPTS = 6
    WEBHOOK_TIMEOUT = 10.0

    WORKER_CONCURRENCY = int(os.environ.get("WORKER_CONCURRENCY", "4"))

    # Internal services the platform talks to (used by webhooks diagnostics).
    INTERNAL_STATUS_HOST = os.environ.get("WORKLANE_STATUS_HOST", "status.internal:7001")
    INTEGRATION_KEY = os.environ.get("WORKLANE_INTEGRATION_KEY", "int_g2h5j8k2m5n8p1q4")


settings = Settings()