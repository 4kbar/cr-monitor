"""Info Problem induk untuk tiket Incident/Request (popup di Incident & Request Monitoring).

Snapshot Problem biasa hanya memuat Problem milik agent tim; Problem yang ditautkan ke
tiket bisa milik siapa saja atau belum punya agent, jadi disimpan terpisah di sini.
"""
import json
import re
from datetime import datetime

import httpx
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.config import ItopConfig
from app.models import LinkedProblemSnapshot, TicketSnapshot
from app.services.problems import _logs, _priority
from app.services.sources import ItopSource, SourceError

FIELDS = [
    "ref", "title", "org_name", "status", "priority", "service_id_friendlyname",
    "servicesubcategory_id_friendlyname", "product", "start_date", "last_update",
    "caller_id_friendlyname", "related_change_ref", "impact", "urgency", "description",
    "private_log",
]
IMPACT = {"1": "A department", "2": "A service", "3": "A person"}
URGENCY = {"1": "critical", "2": "high", "3": "medium", "4": "low"}
_SAFE_REF = re.compile(r"^[A-Za-z0-9_-]{1,50}$")
CHUNK = 50


class LinkedProblemError(Exception):
    pass


def _text(row: dict, key: str) -> str:
    return str(row.get(key) or "").strip()


def payload(row: dict) -> dict:
    status = _text(row, "status")
    impact, urgency = _text(row, "impact"), _text(row, "urgency")
    return {
        "ref": _text(row, "ref"),
        "title": _text(row, "title"),
        "organization": _text(row, "org_name"),
        "status": status.title() if status else "",
        "priority": _priority(row.get("priority")),
        "service": _text(row, "service_id_friendlyname"),
        "service_subcategory": _text(row, "servicesubcategory_id_friendlyname"),
        "product": _text(row, "product"),
        "start_date": _text(row, "start_date"),
        "last_update": _text(row, "last_update"),
        "caller": _text(row, "caller_id_friendlyname"),
        "related_change": _text(row, "related_change_ref"),
        "impact": IMPACT.get(impact, impact),
        "urgency": URGENCY.get(urgency, urgency),
        "description": row.get("description") or "",
        "logs": _logs(row.get("private_log"))[:2],
    }


def sync_snapshot(db: Session, client: httpx.Client | None = None) -> int:
    """Ambil Problem induk dari tiket di snapshot tiket, lalu ganti seluruh snapshot (mirror)."""
    try:
        cfg = ItopConfig.from_env()
    except ValueError as exc:
        raise LinkedProblemError("ITOP_FIELD_MAP bukan JSON yang valid") from exc
    if cfg is None:
        raise LinkedProblemError("iTop belum dikonfigurasi (isi ITOP_URL di .env)")

    refs = sorted({
        ref for ref in db.scalars(select(TicketSnapshot.problem_ref)).all()
        if ref and _SAFE_REF.match(ref)
    })
    own_client = client is None
    client = client or httpx.Client(verify=cfg.verify_ssl, timeout=60)
    rows: list[dict] = []
    try:
        source = ItopSource(cfg)
        for offset in range(0, len(refs), CHUNK):
            ref_list = ", ".join(f"'{ref}'" for ref in refs[offset:offset + CHUNK])
            rows += source._query(client, f"SELECT Problem WHERE ref IN ({ref_list})", FIELDS, cls="Problem")
    except SourceError as exc:
        raise LinkedProblemError(str(exc)) from exc
    finally:
        if own_client:
            client.close()

    now = datetime.now()
    records = {}
    for row in rows:
        data = payload(row)
        if data["ref"]:
            records[data["ref"]] = LinkedProblemSnapshot(
                ref=data["ref"], payload=json.dumps(data, ensure_ascii=False), synced_at=now)
    db.execute(delete(LinkedProblemSnapshot))
    db.add_all(records.values())
    db.commit()
    return len(records)


def detail(db: Session, ref: str) -> dict:
    row = db.get(LinkedProblemSnapshot, ref)
    if row is None:
        raise LinkedProblemError(f"Problem {ref} tidak ditemukan. Jalankan Sync dari iTop.")
    return json.loads(row.payload) | {"synced_at": row.synced_at.isoformat(timespec="seconds")}
