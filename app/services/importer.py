from collections import Counter

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.models import WoLog, WorkOrder
from app.schemas import ImportResult
from app.services.phases import classify_phase
from app.services.sources import WorkOrderRecord, WorkOrderSource


def _source_keys(records: list[WorkOrderRecord]) -> list[str]:
    """Kunci unik per baris: ticket|nama|urutan, supaya WO kembar tidak saling timpa."""
    seen: Counter[str] = Counter()
    keys = []
    for r in records:
        if r.external_id:
            keys.append(f"itop:{r.external_id}")
            continue
        base = f"{r.ticket}|{r.name}".lower()
        seen[base] += 1
        keys.append(f"{base}|{seen[base]}")
    return keys


def merge_records(db: Session, source: WorkOrderSource, prune: bool = False) -> ImportResult:
    """Gabungkan data terbaru ke database.

    - Field dari sumber (tanggal, agent, deskripsi, status) selalu diperbarui.
    - Notes & progress yang sudah diisi di aplikasi TIDAK ditimpa.
    - WO yang sudah di-close di aplikasi tidak dibuka kembali oleh sumber.
    - WO yang tidak ada di sumber dibiarkan, kecuali prune=True (mode cermin):
      WO yang hilang dari sumber (tiket sudah selesai/dihapus) ikut dihapus.
    """
    records, warnings = source.fetch()
    existing = {wo.source_key: wo for wo in db.scalars(select(WorkOrder))}
    created = updated = unchanged = removed = 0

    keys = _source_keys(records)
    for key, rec in zip(keys, records):
        wo = existing.get(key)
        if wo is None:
            db.add(
                WorkOrder(
                    source_key=key,
                    ticket=rec.ticket,
                    name=rec.name,
                    phase=classify_phase(rec.name),
                    description=rec.description,
                    agent=rec.agent,
                    team=rec.team,
                    status=rec.status,
                    start_date=rec.start_date,
                    end_date=rec.end_date,
                    notes=rec.notes,
                    itop_log=rec.itop_log,
                    progress=100.0 if rec.status == "closed" else rec.progress,
                )
            )
            created += 1
            continue

        incoming = {
            "ticket": rec.ticket,
            "name": rec.name,
            "phase": classify_phase(rec.name),
            "description": rec.description,
            "agent": rec.agent,
            "team": rec.team or wo.team,
            "start_date": rec.start_date,
            "end_date": rec.end_date,
            "status": "closed" if wo.status == "closed" else rec.status,
        }
        if rec.itop_log is not None:
            incoming["itop_log"] = rec.itop_log
        if not wo.notes and rec.notes:
            incoming["notes"] = rec.notes
        if not wo.progress and rec.progress:
            incoming["progress"] = rec.progress

        changed = False
        for field, value in incoming.items():
            if getattr(wo, field) != value:
                setattr(wo, field, value)
                changed = True
        if changed:
            updated += 1
        else:
            unchanged += 1

    if prune:
        seen = set(keys)
        for key, wo in existing.items():
            if key not in seen:
                db.execute(delete(WoLog).where(WoLog.wo_id == wo.id))
                db.delete(wo)
                removed += 1

    db.commit()
    return ImportResult(
        created=created,
        updated=updated,
        unchanged=unchanged,
        removed=removed,
        skipped=len(warnings),
        warnings=warnings,
    )
