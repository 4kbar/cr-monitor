from collections import defaultdict
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import WorkOrder
from app.schemas import (
    CRDetail,
    CRSummary,
    DashboardSummary,
    PhaseCount,
    PhaseSummary,
    WorkOrderOut,
    WorkOrderUpdate,
)
from app.services.phases import OTHER, PHASE_LABELS, PHASE_ORDER, PIR


class WorkOrderNotFound(Exception):
    pass


def is_overdue(wo: WorkOrder, today: date) -> bool:
    return wo.status == "open" and wo.end_date is not None and wo.end_date < today


def to_out(wo: WorkOrder, today: date) -> WorkOrderOut:
    return WorkOrderOut(
        id=wo.id,
        ticket=wo.ticket,
        name=wo.name,
        phase=wo.phase,
        description=wo.description,
        agent=wo.agent,
        team=wo.team,
        status=wo.status,  # type: ignore[arg-type]
        start_date=wo.start_date,
        end_date=wo.end_date,
        notes=wo.notes,
        progress=wo.progress,
        overdue=is_overdue(wo, today),
    )


def _build_summary(ticket: str, wos: list[WorkOrder], today: date) -> CRSummary:
    by_phase: dict[str, list[WorkOrder]] = defaultdict(list)
    for wo in wos:
        by_phase[wo.phase].append(wo)

    # Phase aktif = phase pertama di cycle yang masih punya WO open.
    # Semua WO selesai -> CR siap PIR.
    current = next(
        (p for p in PHASE_ORDER if any(w.status == "open" for w in by_phase.get(p, []))),
        PIR,
    )
    # WO "Lainnya" (QA/QC dll) yang masih open tidak menentukan phase,
    # tapi tetap ikut hitungan progress & overdue.

    phases: list[PhaseSummary] = []
    for p in PHASE_ORDER:
        items = by_phase.get(p, [])
        if not items:
            state = "none"
        elif all(w.status == "closed" for w in items):
            state = "done"
        elif p == current:
            state = "current"
        else:
            state = "pending"
        starts = [w.start_date for w in items if w.start_date]
        ends = [w.end_date for w in items if w.end_date]
        phases.append(
            PhaseSummary(
                phase=p,
                label=PHASE_LABELS[p],
                state=state,  # type: ignore[arg-type]
                wo_total=len(items),
                wo_closed=sum(w.status == "closed" for w in items),
                overdue=any(is_overdue(w, today) for w in items),
                start_date=min(starts) if starts else None,
                end_date=max(ends) if ends else None,
            )
        )

    description = next((w.description for w in wos if w.description), None)
    agents = sorted({w.agent for w in wos if w.agent})
    progress = sum(w.progress for w in wos) / len(wos) if wos else 0.0
    return CRSummary(
        ticket=ticket,
        description=description,
        current_phase=current,
        current_phase_label=PHASE_LABELS[current],
        progress=round(progress, 1),
        overdue=any(is_overdue(w, today) for w in wos),
        agents=agents,
        phases=phases,
    )


def _group(db: Session) -> dict[str, list[WorkOrder]]:
    grouped: dict[str, list[WorkOrder]] = defaultdict(list)
    for wo in db.scalars(select(WorkOrder).order_by(WorkOrder.start_date, WorkOrder.id)):
        grouped[wo.ticket].append(wo)
    return grouped


def list_crs(db: Session, today: date | None = None) -> list[CRSummary]:
    today = today or date.today()
    return [_build_summary(t, wos, today) for t, wos in sorted(_group(db).items())]


def get_cr(db: Session, ticket: str, today: date | None = None) -> CRDetail | None:
    today = today or date.today()
    wos = _group(db).get(ticket)
    if not wos:
        return None
    summary = _build_summary(ticket, wos, today)
    return CRDetail(**summary.model_dump(), work_orders=[to_out(w, today) for w in wos])


def dashboard(db: Session, today: date | None = None) -> DashboardSummary:
    today = today or date.today()
    crs = list_crs(db, today)
    counts = {p: 0 for p in [*PHASE_ORDER, PIR]}
    for cr in crs:
        counts[cr.current_phase] += 1
    open_wos = [w for ws in _group(db).values() for w in ws if w.status == "open"]
    return DashboardSummary(
        total_cr=len(crs),
        overdue_cr=sum(cr.overdue for cr in crs),
        open_wo=len(open_wos),
        overdue_wo=sum(is_overdue(w, today) for w in open_wos),
        per_phase=[PhaseCount(phase=p, label=PHASE_LABELS[p], count=n) for p, n in counts.items()],
    )


def update_work_order(
    db: Session, wo_id: int, change: WorkOrderUpdate, today: date | None = None
) -> WorkOrderOut:
    wo = db.get(WorkOrder, wo_id)
    if wo is None:
        raise WorkOrderNotFound(f"Work order {wo_id} tidak ditemukan")
    if change.notes is not None:
        wo.notes = change.notes.strip() or None
    if change.progress is not None:
        wo.progress = change.progress
    if change.status is not None:
        wo.status = change.status
        if change.status == "closed":
            wo.progress = 100.0  # WO closed otomatis 100%
    db.commit()
    return to_out(wo, today or date.today())
