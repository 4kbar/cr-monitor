import json
import re
from collections import defaultdict
from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import TicketSnapshot, WoLog, WorkOrder
from app.schemas import (
    CRDetail,
    AgentRole,
    CRSummary,
    DashboardSummary,
    PhaseCount,
    PhaseSummary,
    ItopLogOut,
    WoLogOut,
    WoLogUpdate,
    WorkOrderOut,
    WorkOrderUpdate,
)
from app.services.phases import PARALLEL, PHASE_LABELS, PHASE_ORDER, PIR

ACTIVE_TICKET_STATUSES = {"assigned", "pending"}


class WorkOrderNotFound(Exception):
    pass


class LogNotFound(Exception):
    pass


def is_overdue(wo: WorkOrder, today: date) -> bool:
    return wo.status == "open" and wo.end_date is not None and wo.end_date < today


def _itop_logs(wo: WorkOrder, limit: int = 2) -> list[ItopLogOut]:
    try:
        items = json.loads(wo.itop_log) if wo.itop_log else []
    except ValueError:
        return []
    return [ItopLogOut(**i) for i in items[:limit] if i.get("message")]


def working_days_overdue(end: date | None, today: date) -> int:
    """Jumlah hari kerja (Senin-Jumat, tanpa libur nasional) setelah `end` sampai `today` (inklusif)."""
    if end is None or end >= today:
        return 0
    full, rem = divmod((today - end).days, 7)
    count = full * 5
    day = end
    for _ in range(rem):
        day += timedelta(days=1)
        count += day.weekday() < 5
    return count


def overdue_days(wo: WorkOrder, today: date) -> int:
    return working_days_overdue(wo.end_date, today) if is_overdue(wo, today) else 0


def to_out(wo: WorkOrder, today: date, logs: list[WoLog] | None = None) -> WorkOrderOut:
    entries = [WoLogOut(id=g.id, created_at=g.created_at, progress=g.progress, notes=g.notes) for g in logs or []]
    if not entries and wo.notes:  # catatan lama (dari iTop/Excel) sebelum ada riwayat
        entries = [WoLogOut(created_at=wo.updated_at, progress=None, notes=wo.notes)]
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
        overdue_days=overdue_days(wo, today),
        logs=entries,
        itop_logs=_itop_logs(wo),
    )


_ORDINAL = re.compile(r"^\s*\d+(st|nd|rd|th)\s+", re.I)
_REVISION = re.compile(r"\s+rev(ision)?\.?\s*\d*\s*$", re.I)  # "FSD Revision.2", "FSD Rev.4"


def _roles(wos: list[WorkOrder]) -> list[AgentRole]:
    """Satu baris per nama WO (tanpa awalan 1st/2nd/… dan akhiran Rev/Revision), agent berbeda digabung."""
    order = {p: i for i, p in enumerate(PHASE_ORDER)}
    groups: dict[str, AgentRole] = {}
    rank: dict[str, int] = {}
    for wo in wos:
        if not wo.agent:
            continue
        label = _REVISION.sub("", _ORDINAL.sub("", wo.name).strip())
        role = groups.setdefault(label.lower(), AgentRole(label=label, agents=[]))
        rank.setdefault(label.lower(), order.get(wo.phase, len(order)))
        if wo.agent not in role.agents:
            role.agents.append(wo.agent)
    return [groups[k] for k in sorted(groups, key=lambda k: rank[k])]


def _build_summary(ticket: str, wos: list[WorkOrder], today: date) -> CRSummary:
    by_phase: dict[str, list[WorkOrder]] = defaultdict(list)
    for wo in wos:
        by_phase[wo.phase].append(wo)

    def has_open(p: str) -> bool:
        return any(w.status == "open" for w in by_phase.get(p, []))

    # QA Preparation dapat berjalan bersama Development; QA Execution dan QC mengikuti urutan fase.
    current = next((p for p in PHASE_ORDER if has_open(p)), PIR)
    # WO "Lainnya" (User Guide dll) tidak menentukan phase, tapi ikut progress & overdue.
    phases: list[PhaseSummary] = []
    for p in PHASE_ORDER:
        items = by_phase.get(p, [])
        if not items:
            state = "none"
        elif all(w.status == "closed" for w in items):
            state = "done"
        elif p == current or (p == "QAP" and current == "DEV" and has_open("QAP")):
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
                parallel=p in PARALLEL,
                wo_total=len(items),
                wo_closed=sum(w.status == "closed" for w in items),
                overdue=any(is_overdue(w, today) for w in items),
                overdue_days=max((overdue_days(w, today) for w in items), default=0),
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
        overdue_days=max((overdue_days(w, today) for w in wos), default=0),
        start_date=min((w.start_date for w in wos if w.start_date), default=None),
        end_date=max((w.end_date for w in wos if w.end_date), default=None),
        agents=agents,
        roles=_roles(wos),
        phases=phases,
    )


def _group(db: Session) -> dict[str, list[WorkOrder]]:
    grouped: dict[str, list[WorkOrder]] = defaultdict(list)
    for wo in db.scalars(select(WorkOrder).order_by(WorkOrder.start_date, WorkOrder.id)):
        grouped[wo.ticket].append(wo)
    return grouped


def _visible(grouped: dict[str, list[WorkOrder]]) -> dict[str, list[WorkOrder]]:
    """Batasi seluruh WO ke agent yang tercantum pada workbook subordinate."""
    # Import lokal menghindari siklus: exporter memakai helper ini untuk export.
    from app.services.exporter import load_staff_users

    allowed = load_staff_users() or {}
    visible: dict[str, list[WorkOrder]] = {}
    for ticket, wos in grouped.items():
        scoped = [w for w in wos if (w.agent or "").strip().lower() in allowed]
        if scoped:
            visible[ticket] = scoped
    return visible


def list_crs(db: Session, today: date | None = None) -> list[CRSummary]:
    today = today or date.today()
    return [_build_summary(t, wos, today) for t, wos in sorted(_visible(_group(db)).items())]


def get_cr(db: Session, ticket: str, today: date | None = None) -> CRDetail | None:
    today = today or date.today()
    wos = _visible(_group(db)).get(ticket)
    if not wos:
        return None
    summary = _build_summary(ticket, wos, today)
    logs: dict[int, list[WoLog]] = defaultdict(list)
    for g in db.scalars(
        select(WoLog).where(WoLog.wo_id.in_([w.id for w in wos])).order_by(WoLog.created_at.desc(), WoLog.id.desc())
    ):
        logs[g.wo_id].append(g)
    return CRDetail(
        **summary.model_dump(), work_orders=[to_out(w, today, logs.get(w.id)) for w in wos]
    )


def dashboard(db: Session, today: date | None = None) -> DashboardSummary:
    today = today or date.today()
    crs = list_crs(db, today)
    counts = {p: 0 for p in [*PHASE_ORDER, PIR]}
    late = {p: 0 for p in counts}
    for cr in crs:
        counts[cr.current_phase] += 1
        late[cr.current_phase] += cr.overdue
    open_wos = [w for ws in _visible(_group(db)).values() for w in ws if w.status == "open"]
    return DashboardSummary(
        total_cr=len(crs),
        overdue_cr=sum(cr.overdue for cr in crs),
        open_wo=len(open_wos),
        overdue_wo=sum(is_overdue(w, today) for w in open_wos),
        per_phase=[PhaseCount(phase=p, label=PHASE_LABELS[p], count=n, overdue=late[p]) for p, n in counts.items()],
    )


def _overlaps(a_start: date, a_end: date, b_start: date, b_end: date) -> bool:
    return a_start <= b_end and b_start <= a_end


def _ticket_span(ticket: TicketSnapshot, today: date) -> tuple[date, date]:
    start = ticket.assignment_date or ticket.start_date or today
    return min(start, today), today


def _ticket_out(ticket: TicketSnapshot, today: date, clash: bool) -> dict:
    start, end = _ticket_span(ticket, today)
    delay = (ticket.synced_at.date() - ticket.assignment_date).days if ticket.assignment_date else None
    return {
        "ref": ticket.ref,
        "type": ticket.type,
        "title": ticket.title,
        "organization": ticket.organization,
        "status": ticket.status,
        "priority": ticket.priority,
        "agent": ticket.agent,
        "team": ticket.team,
        "start_date": ticket.start_date.isoformat() if ticket.start_date else None,
        "assignment_date": ticket.assignment_date.isoformat() if ticket.assignment_date else None,
        "delay_days": delay,
        "ttr_deadline": ticket.ttr_deadline.isoformat() if ticket.ttr_deadline else None,
        "sla_ttr_passed": ticket.sla_ttr_passed,
        "gantt_start": start.isoformat(),
        "gantt_end": end.isoformat(),
        "clash": clash,
        "ttr_overdue": bool(ticket.ttr_deadline and ticket.ttr_deadline < today),
    }


def _project_rows_by_agent(db: Session, agents: set[str], today: date) -> dict[str, list[dict]]:
    """Task Project Timeline yang belum selesai, dikelompokkan ke nama agent kanonik."""
    from app.services.exporter import load_staff_users
    from app.services.projects import open_task_items, person_key

    canon = {person_key(name): name for name in agents}
    for name in (load_staff_users() or {}).values():
        canon.setdefault(person_key(name), name)
    result: dict[str, list[dict]] = defaultdict(list)
    for item in open_task_items(db, today):
        agent = canon.get(person_key(item["assignee"]), item["assignee"])
        result[agent].append({**item, "clash": False})
    return result


def agent_workloads(db: Session) -> list[dict]:
    """WO open + tiket aktif + task project per agent, dengan jadwal yang bertumpuk ditandai bentrok."""
    grouped: dict[str, list[WorkOrder]] = defaultdict(list)
    visible = _visible(_group(db))
    for wos in visible.values():
        for wo in wos:
            if wo.status == "open" and wo.agent and wo.agent.strip():
                grouped[wo.agent].append(wo)

    tickets_by_agent: dict[str, list[TicketSnapshot]] = defaultdict(list)
    for ticket in db.scalars(select(TicketSnapshot)):
        if (ticket.agent or "").strip() and (ticket.status or "").strip().lower() in ACTIVE_TICKET_STATUSES:
            tickets_by_agent[ticket.agent].append(ticket)

    today = date.today()
    projects_by_agent = _project_rows_by_agent(db, set(grouped) | set(tickets_by_agent), today)
    result = []
    for agent in sorted(set(grouped) | set(tickets_by_agent) | set(projects_by_agent), key=str.lower):
        wos = grouped.get(agent, [])
        tickets = tickets_by_agent.get(agent, [])
        project_rows = sorted(projects_by_agent.get(agent, []), key=lambda r: (r["start_date"], r["task_id"]))

        clashes: set[int] = set()
        for i, left in enumerate(wos):
            if not left.start_date or not left.end_date:
                continue
            for right in wos[i + 1:]:
                if (right.start_date and right.end_date
                        and _overlaps(left.start_date, left.end_date, right.start_date, right.end_date)):
                    clashes.update((left.id, right.id))

        # Tiket aktif berjalan dari assignment (fallback start) sampai hari ini.
        spans = {ticket.ref: _ticket_span(ticket, today) for ticket in tickets}
        ticket_clash = {ticket.ref: False for ticket in tickets}

        # Task project vs WO, tiket, dan task project lain milik agent yang sama.
        for i, row in enumerate(project_rows):
            for wo in wos:
                if wo.start_date and wo.end_date and _overlaps(
                        row["start_date"], row["end_date"], wo.start_date, wo.end_date):
                    row["clash"] = True
                    clashes.add(wo.id)
            for ticket in tickets:
                if _overlaps(row["start_date"], row["end_date"], *spans[ticket.ref]):
                    row["clash"] = True
                    ticket_clash[ticket.ref] = True
            for other in project_rows[i + 1:]:
                if _overlaps(row["start_date"], row["end_date"], other["start_date"], other["end_date"]):
                    row["clash"] = other["clash"] = True

        by_ticket: dict[str, list[WorkOrder]] = defaultdict(list)
        for wo in wos:
            by_ticket[wo.ticket].append(wo)
        crs = []
        for ticket, ticket_wos in sorted(by_ticket.items()):
            starts = [wo.start_date for wo in ticket_wos if wo.start_date]
            ends = [wo.end_date for wo in ticket_wos if wo.end_date]
            crs.append({
                "ticket": ticket,
                "description": next((wo.description for wo in ticket_wos if wo.description), None),
                "start_date": min(starts) if starts else None,
                "end_date": max(ends) if ends else None,
                "progress": round(sum(wo.progress for wo in ticket_wos) / len(ticket_wos), 1) if ticket_wos else 0,
                "open_count": len(ticket_wos),
                "clash": any(wo.id in clashes for wo in ticket_wos),
                "work_orders": [to_out(wo, today).model_dump(mode="json") for wo in ticket_wos],
            })

        for cr in crs:
            if not (cr["start_date"] and cr["end_date"]):
                continue
            for ticket in tickets:
                start, end = spans[ticket.ref]
                if _overlaps(cr["start_date"], cr["end_date"], start, end):
                    cr["clash"] = True
                    ticket_clash[ticket.ref] = True
        for i, left in enumerate(tickets):
            left_start, left_end = spans[left.ref]
            for right in tickets[i + 1:]:
                right_start, right_end = spans[right.ref]
                if _overlaps(left_start, left_end, right_start, right_end):
                    ticket_clash[left.ref] = True
                    ticket_clash[right.ref] = True

        ticket_rows = [_ticket_out(ticket, today, ticket_clash[ticket.ref]) for ticket in tickets]
        ticket_rows.sort(key=lambda row: (row["gantt_start"], row["ref"]))
        projects_out = [{
            **{k: v for k, v in row.items() if k not in {"start_date", "end_date"}},
            "start_date": row["start_date"].isoformat(), "end_date": row["end_date"].isoformat(),
        } for row in project_rows]
        result.append({
            "agent": agent,
            "open_count": len(wos),
            "clash_count": len(clashes) + sum(ticket_clash.values()) + sum(r["clash"] for r in project_rows),
            "crs": crs,
            "tickets": ticket_rows,
            "projects": projects_out,
            "ticket_counts": {
                "incident": sum(row["type"] == "Incident" for row in ticket_rows),
                "request": sum(row["type"] == "Request" for row in ticket_rows),
            },
        })
    return result


def update_work_order(
    db: Session, wo_id: int, change: WorkOrderUpdate, today: date | None = None
) -> WorkOrderOut:
    wo = db.get(WorkOrder, wo_id)
    if wo is None or wo not in _visible(_group(db)).get(wo.ticket, []):
        raise WorkOrderNotFound(f"Work order {wo_id} tidak ditemukan")
    note = (change.notes or "").strip() or None
    if note:
        wo.notes = note
    progress_changed = change.progress is not None and change.progress != wo.progress
    if change.progress is not None:
        wo.progress = change.progress
    if note or progress_changed:
        db.add(WoLog(wo_id=wo.id, notes=note, progress=change.progress))
    if change.status is not None:
        wo.status = change.status
        if change.status == "closed":
            wo.progress = 100.0  # WO closed otomatis 100%
    db.commit()
    return to_out(wo, today or date.today())


def _resync_from_logs(db: Session, wo: WorkOrder) -> None:
    """Samakan catatan & progress WO dengan riwayat setelah sebuah log diubah/dihapus."""
    logs = db.scalars(
        select(WoLog).where(WoLog.wo_id == wo.id).order_by(WoLog.created_at.desc(), WoLog.id.desc())
    ).all()
    wo.notes = next((g.notes for g in logs if g.notes), None)
    wo.progress = (
        100.0
        if wo.status == "closed"
        else next((g.progress for g in logs if g.progress is not None), 0.0)
    )


def update_log(db: Session, log_id: int, change: WoLogUpdate, today: date | None = None) -> WorkOrderOut:
    log = db.get(WoLog, log_id)
    wo = db.get(WorkOrder, log.wo_id) if log else None
    if log is None or wo is None or wo not in _visible(_group(db)).get(wo.ticket, []):
        raise LogNotFound(f"Catatan {log_id} tidak ditemukan")
    log.notes = (change.notes or "").strip() or None
    log.progress = change.progress
    db.flush()
    _resync_from_logs(db, wo)
    db.commit()
    return _out_with_logs(db, wo, today)


def delete_log(db: Session, log_id: int, today: date | None = None) -> WorkOrderOut:
    log = db.get(WoLog, log_id)
    wo = db.get(WorkOrder, log.wo_id) if log else None
    if log is None or wo is None or wo not in _visible(_group(db)).get(wo.ticket, []):
        raise LogNotFound(f"Catatan {log_id} tidak ditemukan")
    db.delete(log)
    db.flush()
    _resync_from_logs(db, wo)
    db.commit()
    return _out_with_logs(db, wo, today)


def _out_with_logs(db: Session, wo: WorkOrder, today: date | None) -> WorkOrderOut:
    logs = db.scalars(
        select(WoLog).where(WoLog.wo_id == wo.id).order_by(WoLog.created_at.desc(), WoLog.id.desc())
    ).all()
    return to_out(wo, today or date.today(), list(logs))
