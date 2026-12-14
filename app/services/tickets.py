"""Snapshot tiket Incident/UserRequest aktif (assigned/pending) untuk Workload Agent."""
import json
from datetime import datetime

import httpx
from sqlalchemy import delete
from sqlalchemy.orm import Session

from app.config import ItopConfig
from app.models import SyncMeta, TicketSnapshot
from app.services.exporter import load_staff_map
from app.services.sources import ItopSource, SourceError, _to_date

ACTIVE_STATUSES = ("assigned", "pending")
COMMON_FIELDS = [
    "ref", "title", "org_name", "caller_id_friendlyname", "agent_id_friendlyname",
    "start_date", "assignment_date", "end_date", "resolution_date",
    "ttr_escalation_deadline", "priority", "status", "solution", "sla_ttr_passed",
    "parent_problem_id", "parent_problem_id_friendlyname",
    "description", "public_log", "private_log",
]
INCIDENT_FIELDS = COMMON_FIELDS
REQUEST_FIELDS = COMMON_FIELDS


class TicketSyncError(Exception):
    pass


def _sla(value: object) -> bool | None:
    if value is None:
        return None
    return str(value).strip().lower() == "yes"


def _dump_log(value: object) -> str | None:
    if not value:
        return None
    if not isinstance(value, str):
        return json.dumps(value)
    try:
        return json.dumps(json.loads(value))
    except ValueError:  # HTML mentah: jadikan satu entri log
        return json.dumps({"entries": [{"message": value}]})


def _logs(value: str | None) -> list[dict]:
    """Entri log iTop ({"entries": [...]}) -> list terbaru dulu."""
    if not value:
        return []
    try:
        data = json.loads(value)
    except ValueError:
        return []
    entries = data.get("entries", []) if isinstance(data, dict) else []
    rows = [
        {
            "date": row.get("date"),
            "user": row.get("user_login"),
            "message": (row.get("message") or "").strip(),
        }
        for row in entries if isinstance(row, dict) and (row.get("message") or "").strip()
    ]
    rows.sort(key=lambda row: row["date"] or "", reverse=True)
    return rows


def _problem_ref(row: dict) -> str | None:
    """Ref Problem induk; iTop mengisi parent_problem_id=0 bila tiket tidak punya Problem."""
    if str(row.get("parent_problem_id") or "0").strip() in ("", "0"):
        return None
    return (row.get("parent_problem_id_friendlyname") or "").strip() or None


def _delay_days(assignment: object, synced_at: datetime) -> int | None:
    start = _to_date(assignment)
    return (synced_at.date() - start).days if start else None


def _snapshot(kind: str, row: dict, team: str | None, now: datetime) -> TicketSnapshot:
    return TicketSnapshot(
        ref=str(row.get("ref") or "").strip(),
        type=kind,
        title=(row.get("title") or "").strip(),
        organization=(row.get("org_name") or "").strip() or None,
        caller=(row.get("caller_id_friendlyname") or "").strip() or None,
        agent=(row.get("agent_id_friendlyname") or "").strip(),
        team=team,
        status=(row.get("status") or "").strip(),
        priority=(row.get("priority") or "").strip() or None,
        start_date=_to_date(row.get("start_date")),
        assignment_date=_to_date(row.get("assignment_date")),
        end_date=_to_date(row.get("end_date")),
        resolution_date=_to_date(row.get("resolution_date")),
        ttr_deadline=_to_date(row.get("ttr_escalation_deadline")),
        sla_ttr_passed=_sla(row.get("sla_ttr_passed")),
        problem_ref=_problem_ref(row),
        description=(row.get("description") or "").strip() or None,
        solution=(row.get("solution") or "").strip() or None,
        public_log=_dump_log(row.get("public_log")),
        private_log=_dump_log(row.get("private_log")),
        synced_at=now,
    )


def sync_snapshot(db: Session, client: httpx.Client | None = None) -> int:
    """Tarik tiket aktif dari iTop lalu ganti seluruh snapshot (mirror)."""
    try:
        cfg = ItopConfig.from_env()
    except ValueError as exc:
        raise TicketSyncError("ITOP_FIELD_MAP bukan JSON yang valid") from exc
    if cfg is None:
        raise TicketSyncError("iTop belum dikonfigurasi (isi ITOP_URL di .env)")
    staff = load_staff_map() or {}
    if not staff:
        raise TicketSyncError("File pemetaan Subordinate MDS Support Team.xlsm tidak ditemukan/kosong")

    own_client = client is None
    client = client or httpx.Client(verify=cfg.verify_ssl, timeout=60)
    rows: list[tuple[str, dict]] = []
    try:
        source = ItopSource(cfg)
        for kind, klass, fields in (
            ("Incident", "Incident", INCIDENT_FIELDS),
            ("Request", "UserRequest", REQUEST_FIELDS),
        ):
            statuses = ", ".join(repr(status) for status in ACTIVE_STATUSES)
            oql = f"SELECT {klass} WHERE status IN ({statuses})"
            rows += [(kind, row) for row in source._query(client, oql, fields, cls=klass)]
    except SourceError as exc:
        raise TicketSyncError(str(exc)) from exc
    finally:
        if own_client:
            client.close()

    now = datetime.now()
    records: dict[str, TicketSnapshot] = {}
    for kind, row in rows:
        agent = (row.get("agent_id_friendlyname") or "").strip()
        status = str(row.get("status") or "").strip().lower()
        if agent.lower() not in staff or status not in ACTIVE_STATUSES:
            continue
        snapshot = _snapshot(kind, row, staff[agent.lower()][0], now)
        if snapshot.ref:
            records[snapshot.ref] = snapshot

    db.execute(delete(TicketSnapshot))
    db.add_all(records.values())
    db.merge(SyncMeta(source="tickets", synced_at=now))
    db.commit()
    return len(records)


def detail(db: Session, ref: str) -> dict:
    row = db.get(TicketSnapshot, ref)
    if row is None:
        raise TicketSyncError(f"Tiket {ref} tidak ditemukan")
    return {
        "ref": row.ref,
        "type": row.type,
        "title": row.title,
        "organization": row.organization,
        "caller": row.caller,
        "agent": row.agent,
        "team": row.team,
        "status": row.status,
        "priority": row.priority,
        "start_date": row.start_date.isoformat() if row.start_date else None,
        "assignment_date": row.assignment_date.isoformat() if row.assignment_date else None,
        "end_date": row.end_date.isoformat() if row.end_date else None,
        "resolution_date": row.resolution_date.isoformat() if row.resolution_date else None,
        "delay_days": _delay_days(row.assignment_date, row.synced_at),
        "ttr_deadline": row.ttr_deadline.isoformat() if row.ttr_deadline else None,
        "sla_ttr_passed": row.sla_ttr_passed,
        "problem_ref": row.problem_ref,
        "description": row.description,
        "solution": row.solution,
        "public_logs": _logs(row.public_log),
        "private_logs": _logs(row.private_log),
        "synced_at": row.synced_at.isoformat(timespec="seconds"),
    }
