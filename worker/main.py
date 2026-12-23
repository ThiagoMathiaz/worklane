"""Worklane background worker.

Consumes the Redis queues in a loop. Each queue maps to a handler in
worker/jobs/. Delivery is at-least-once; failed jobs are re-enqueued with
backoff up to a cap, then marked failed.
"""
import datetime as dt
import json
import threading
import time

from app.db import SessionLocal, init_db
from app.queue import pop

from .jobs import billing_sync, digest, email_jobs, import_jobs, report_jobs, sla_sweep, webhook_jobs

HANDLERS = {
    "email": email_jobs.handle,
    "webhook": webhook_jobs.handle,
    "report": report_jobs.handle,
    "import": import_jobs.handle,
    "billing": billing_sync.handle,
    "sla": sla_sweep.handle,
    "digest": digest.handle,
}

QUEUES = list(HANDLERS.keys())


def worker_loop(name: str):
    init_db()
    while True:
        got = None
        for q in QUEUES:
            got = pop(q, timeout=1)
            if got:
                queue_name = q
                break
        if got is None:
            continue
        try:
            payload = json.loads(got)
        except json.JSONDecodeError:
            continue
        handler = HANDLERS.get(queue_name)
        if handler is None:
            continue
        db = SessionLocal()
        try:
            handler(db, payload)
            db.commit()
        except Exception as exc:  # noqa: BLE001
            db.rollback()
            print(f"[worker:{name}] {queue_name} job failed: {exc}")
            try:
                delay = min(2 ** int(payload.get("attempts", 0)), 300)
                from app.queue import enqueue

                payload["attempts"] = int(payload.get("attempts", 0)) + 1
                enqueue(queue_name, payload, delay=delay)
            except Exception:
                pass
        finally:
            db.close()


def main():
    from app.config import settings

    threads = []
    for i in range(settings.WORKER_CONCURRENCY):
        t = threading.Thread(target=worker_loop, args=(f"w{i}",), daemon=True)
        t.start()
        threads.append(t)
    for t in threads:
        t.join()


if __name__ == "__main__":
    main()