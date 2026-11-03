from collections import Counter

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import WorkOrder
from app.schemas import ImportResult
from app.services.phases import classify_phase
from app.services.sources import WorkOrderRecord, WorkOrderSource


def _source_keys(records: list[WorkOrderRecord]) -> list[str]:
    """Kunci unik per baris: ticket|nama|urutan, supaya WO kembar tidak saling timpa."""
    seen: Counter[str] = Counter()
    keys = []
    for r in records:
        base = f"{r.ticket}|{r.name}".lower()
        seen[base] += 1
        keys.append(f"{base}|{seen[base]}")
    return keys


def merge_records(db: Session, source: WorkOrderSource) -> ImportResult:
    """Gabungkan data terbaru ke database.

    - Field dari sumber (tanggal, agent, deskripsi, status) selalu diperbarui.
    - Notes & progress yang sudah diisi di aplikasi TIDAK ditimpa.
    - WO yang sudah di-close di aplikasi tidak dibuka kembali oleh sumber.
    - WO yang tidak ada di sumber dibiarkan (tidak dihapus).
    """
    records, warnings = source.fetch()
    existing = {wo.source_key: wo for wo in db.scalars(select(WorkOrder))}
    created = updated = unchanged = 0

    for key, rec in zip(_source_keys(records), records):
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
                    progress=100.0 if rec.status == "closed" else rec.progress,
                )
            )
            created += 1
            continue

        incoming = {
            "description": rec.description,
            "agent": rec.agent,
            "team": rec.team or wo.team,
            "start_date": rec.start_date,
            "end_date": rec.end_date,
            "status": "closed" if wo.status == "closed" else rec.status,
        }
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

    db.commit()
    return ImportResult(
        created=created,
        updated=updated,
        unchanged=unchanged,
        skipped=len(warnings),
        warnings=warnings,
    )
