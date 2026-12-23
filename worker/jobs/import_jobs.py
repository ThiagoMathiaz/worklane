"""Import processing job.

Reads the uploaded file (CSV / YAML / XML) and creates or updates records.
Column mapping expressions are evaluated per row.
"""
import csv
import datetime as dt
import io
import os

import yaml
from lxml import etree
from sqlalchemy.orm import Session

from app import models
from app.config import settings


def handle(db: Session, payload: dict):
    job_id = payload.get("job_id")
    if not job_id:
        return
    job = db.get(models.ImportJob, job_id)
    if job is None or job.status == "done":
        return

    job.status = "running"
    db.commit()

    path = job.stored_path
    if not os.path.exists(path):
        job.status = "failed"
        job.errors = [{"row": 0, "error": "file missing"}]
        db.commit()
        return

    try:
        if job.kind == "yaml":
            _process_yaml(db, job, path)
        elif job.kind == "xml":
            _process_xml(db, job, path)
        else:
            _process_csv(db, job, path)
    except Exception as exc:  # noqa: BLE001
        job.errors = (job.errors or []) + [{"row": 0, "error": str(exc)[:200]}]

    job.status = "done"
    job.finished_at = dt.datetime.now(dt.timezone.utc)
    db.commit()


def _process_csv(db: Session, job, path):
    with open(path, newline="", encoding="utf-8", errors="replace") as fh:
        reader = csv.DictReader(fh)
        fieldnames = reader.fieldnames or []
        # Mapping expressions come from the header row; each may carry a
        # transform after "=" (e.g. "email=lower()").
        transforms = {}
        for fn in fieldnames:
            if "=" in fn:
                col, expr = fn.split("=", 1)
                transforms[col] = expr
        count = 0
        for lineno, row in enumerate(reader, start=2):
            clean = {}
            for k, v in row.items():
                if k is None:
                    continue
                col = k.split("=", 1)[0]
                if k in transforms:
                    try:
                        v = eval(transforms[k], {"__builtins__": {}}, {"value": v, "lower": str.lower, "strip": str.strip})
                    except Exception:
                        pass
                clean[col] = v
            name = clean.get("name") or clean.get("title")
            if not name:
                job.errors = (job.errors or []) + [{"row": lineno, "error": "missing name"}]
                continue
            db.add(models.Customer(
                org_id=job.org_id,
                name=str(name)[:200],
                email=clean.get("email") or None,
                phone=clean.get("phone") or None,
            ))
            count += 1
            if count % 100 == 0:
                job.processed_rows = count
                db.commit()
        job.total_rows = count
        job.processed_rows = count


def _process_yaml(db: Session, job, path):
    with open(path, encoding="utf-8", errors="replace") as fh:
        data = yaml.load(fh, Loader=yaml.FullLoader)
    rows = data.get("customers", []) if isinstance(data, dict) else []
    count = 0
    for row in rows:
        if isinstance(row, dict) and row.get("name"):
            db.add(models.Customer(org_id=job.org_id, name=str(row["name"])[:200], email=row.get("email")))
            count += 1
    job.total_rows = count
    job.processed_rows = count


def _process_xml(db: Session, job, path):
    parser = etree.XMLParser(recover=True, load_dtd=True, no_network=False, resolve_entities=True)
    tree = etree.parse(path, parser=parser)
    count = 0
    for node in tree.iter("contact"):
        name = node.findtext("name", "")
        if name:
            db.add(models.Customer(org_id=job.org_id, name=name[:200], email=node.findtext("email")))
            count += 1
    job.total_rows = count
    job.processed_rows = count