"""Project Timeline: project & task di luar CR iTop (CRUD, WBS, rollup, baseline, riwayat, bentrok PIC)."""
import re
from collections import defaultdict
from datetime import date, datetime

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.models import (
    Project,
    ProjectTask,
    TaskDependency,
    TaskReplan,
    TicketSnapshot,
    WorkOrder,
)
from app.schemas import DependencyIn, ProjectIn, ProjectPatch, TaskIn, TaskPatch
from app.services import scheduling as sch

AUTO_REASON = "Otomatis: mengikuti dependency"
REPLAN_LIMIT = 100


class ProjectNotFound(Exception):
    pass


class TaskNotFound(Exception):
    pass


class ReplanNotFound(Exception):
    pass


class ProjectError(ValueError):
    """Input valid secara format tetapi melanggar aturan (→ 422)."""


def person_key(name: str | None) -> str:
    """Kunci pencocokan nama PIC: huruf kecil, spasi dirapikan, prefix 'EXT ' diabaikan."""
    key = re.sub(r"\s+", " ", (name or "").strip().lower())
    return key[4:] if key.startswith("ext ") else key


# ---------------------------------------------------------------------------
# Bacaan & turunan
# ---------------------------------------------------------------------------

def _project(db: Session, pid: int) -> Project:
    p = db.get(Project, pid)
    if p is None:
        raise ProjectNotFound(f"Project {pid} tidak ditemukan")
    return p


def _task(db: Session, tid: int) -> ProjectTask:
    t = db.get(ProjectTask, tid)
    if t is None:
        raise TaskNotFound(f"Task {tid} tidak ditemukan")
    return t


def _tasks(db: Session, pid: int) -> list[ProjectTask]:
    return list(db.scalars(select(ProjectTask).where(ProjectTask.project_id == pid)))


def _deps(db: Session, task_ids: set[int]) -> list[TaskDependency]:
    if not task_ids:
        return []
    return list(db.scalars(select(TaskDependency).where(TaskDependency.succ_id.in_(task_ids))))


def _is_late(t: ProjectTask, today: date) -> bool:
    return t.kind != "group" and t.progress < 100 and t.end_date is not None and t.end_date < today


def _weighted_progress(items: list[ProjectTask]) -> float:
    """Rata-rata progress dibobot durasi hari kerja; milestone hanya dipakai bila tidak ada task."""
    tasks = [t for t in items if t.kind == "task" and t.start_date and t.end_date]
    if not tasks:
        ms = [t for t in items if t.kind == "milestone"]
        return round(sum(t.progress >= 100 for t in ms) / len(ms) * 100) if ms else 0
    total = sum(sch.duration(t.start_date, t.end_date) for t in tasks)
    return round(sum(sch.duration(t.start_date, t.end_date) * t.progress for t in tasks) / total, 1)


def _span(items: list[ProjectTask]) -> dict:
    dated = [t for t in items if t.start_date and t.end_date]
    bl = [t for t in items if t.baseline_start and t.baseline_end]
    return {
        "start_date": min((t.start_date for t in dated), default=None),
        "end_date": max((t.end_date for t in dated), default=None),
        "baseline_start": min((t.baseline_start for t in bl), default=None),
        "baseline_end": max((t.baseline_end for t in bl), default=None),
        "progress": _weighted_progress(items),
    }


def _variance(end: date | None, baseline_end: date | None) -> int | None:
    """Selisih tanggal selesai vs baseline dalam hari kerja (+ = mundur)."""
    if end is None or baseline_end is None:
        return None
    return sch.workday_diff(baseline_end, end)


def _wbs_rows(tasks: list[ProjectTask]) -> list[tuple[ProjectTask, str, int]]:
    children: dict[int | None, list[ProjectTask]] = defaultdict(list)
    for t in tasks:
        children[t.parent_id].append(t)
    for lst in children.values():
        lst.sort(key=lambda t: (t.sort_order, t.id))
    out: list[tuple[ProjectTask, str, int]] = []

    def walk(parent: int | None, prefix: str, depth: int) -> None:
        for i, t in enumerate(children.get(parent, []), start=1):
            wbs = f"{prefix}.{i}" if prefix else str(i)
            out.append((t, wbs, depth))
            if t.kind == "group":
                walk(t.id, wbs, depth + 1)

    walk(None, "", 0)
    return out


def open_task_items(db: Session, today: date | None = None) -> list[dict]:
    """Task project yang belum selesai (semua project) untuk Workload Agent & cek bentrok."""
    today = today or date.today()
    projects = {p.id: p for p in db.scalars(select(Project))}
    rows = db.scalars(select(ProjectTask).where(
        ProjectTask.kind == "task", ProjectTask.progress < 100,
        ProjectTask.start_date.is_not(None), ProjectTask.end_date.is_not(None)))
    items = []
    for t in rows:
        p = projects.get(t.project_id)
        if p is None or not (t.assignee or "").strip():
            continue
        items.append({
            "task_id": t.id, "project_id": p.id, "project_code": p.code, "project_name": p.name,
            "project_status": p.status, "name": t.name, "assignee": t.assignee.strip(),
            "start_date": t.start_date, "end_date": t.end_date, "progress": t.progress,
            "late": _is_late(t, today),
        })
    return items


def _clash_map(db: Session, today: date) -> dict[int, list[str]]:
    """{task_id: [label item lain milik PIC yang sama dan tanggalnya beririsan]}."""
    from app.services.cr_service import ACTIVE_TICKET_STATUSES, _ticket_span

    by_person: dict[str, list[tuple[int | None, str, date, date]]] = defaultdict(list)
    for it in open_task_items(db, today):
        by_person[person_key(it["assignee"])].append(
            (it["task_id"], f'{it["project_code"]} · {it["name"]}', it["start_date"], it["end_date"]))
    if not by_person:
        return {}
    for wo in db.scalars(select(WorkOrder).where(WorkOrder.status == "open")):
        key = person_key(wo.agent)
        if key in by_person and wo.start_date and wo.end_date:
            by_person[key].append((None, f"{wo.ticket} · {wo.name}", wo.start_date, wo.end_date))
    for tk in db.scalars(select(TicketSnapshot)):
        key = person_key(tk.agent)
        if key in by_person and (tk.status or "").strip().lower() in ACTIVE_TICKET_STATUSES:
            start, end = _ticket_span(tk, today)
            by_person[key].append((None, f"{tk.ref} · {tk.title}", start, end))

    result: dict[int, list[str]] = defaultdict(list)
    for items in by_person.values():
        for i, (tid, label, s, e) in enumerate(items):
            for tid2, label2, s2, e2 in items[i + 1:]:
                if s <= e2 and s2 <= e:
                    if tid is not None:
                        result[tid].append(label2)
                    if tid2 is not None:
                        result[tid2].append(label)
    return dict(result)


def _summary(p: Project, tasks: list[ProjectTask], clash: dict[int, list[str]], today: date) -> dict:
    leaves = [t for t in tasks if t.kind != "group"]
    span = _span(leaves)
    return {
        "id": p.id, "code": p.code, "name": p.name, "description": p.description, "owner": p.owner,
        "team": p.team, "category": p.category, "status": p.status,
        "baseline_at": p.baseline_at.isoformat(timespec="minutes") if p.baseline_at else None,
        **span,
        "variance": _variance(span["end_date"], span["baseline_end"]),
        "task_count": len(leaves),
        "late_count": sum(_is_late(t, today) for t in leaves),
        "clash_count": sum(t.id in clash for t in leaves),
    }


def list_projects(db: Session, today: date | None = None) -> list[dict]:
    today = today or date.today()
    clash = _clash_map(db, today)
    by_project: dict[int, list[ProjectTask]] = defaultdict(list)
    for t in db.scalars(select(ProjectTask)):
        by_project[t.project_id].append(t)
    projects = db.scalars(select(Project).order_by(Project.code))
    return [_summary(p, by_project.get(p.id, []), clash, today) for p in projects]


def get_project(db: Session, pid: int, today: date | None = None, shifted: set[int] | None = None) -> dict:
    today = today or date.today()
    p = _project(db, pid)
    tasks = _tasks(db, pid)
    clash = _clash_map(db, today)
    deps = _deps(db, {t.id for t in tasks})
    preds: dict[int, list[dict]] = defaultdict(list)
    for d in deps:
        preds[d.succ_id].append({"id": d.id, "pred_id": d.pred_id, "type": d.type, "lag_days": d.lag_days})
    kids: dict[int, list[ProjectTask]] = defaultdict(list)
    for t in tasks:
        if t.parent_id is not None:
            kids[t.parent_id].append(t)

    rows, wbs_of = [], {}
    for t, wbs, depth in _wbs_rows(tasks):
        wbs_of[t.id] = wbs
        if t.kind == "group":
            span = _span(kids.get(t.id, []))
            late = any(_is_late(c, today) for c in kids.get(t.id, []))
        else:
            span = {"start_date": t.start_date, "end_date": t.end_date, "baseline_start": t.baseline_start,
                    "baseline_end": t.baseline_end, "progress": t.progress}
            late = _is_late(t, today)
        rows.append({
            "id": t.id, "parent_id": t.parent_id, "kind": t.kind, "name": t.name, "assignee": t.assignee,
            "notes": t.notes, "wbs": wbs, "depth": depth, **span,
            "duration": (0 if t.kind == "milestone" else sch.duration(span["start_date"], span["end_date"]))
            if span["start_date"] and span["end_date"] else None,
            "late": late,
            "variance": _variance(span["end_date"], span["baseline_end"]),
            "clash_with": clash.get(t.id, []),
            "predecessors": sorted(preds.get(t.id, []), key=lambda d: d["pred_id"]),
        })

    task_ids = {t.id for t in tasks}
    replans = []
    if task_ids:
        q = (select(TaskReplan).where(TaskReplan.task_id.in_(task_ids))
             .order_by(TaskReplan.changed_at.desc(), TaskReplan.id.desc()).limit(REPLAN_LIMIT))
        names = {t.id: t.name for t in tasks}
        for r in db.scalars(q):
            replans.append({
                "id": r.id, "task_id": r.task_id, "task_name": names.get(r.task_id), "wbs": wbs_of.get(r.task_id),
                "changed_at": r.changed_at.isoformat(timespec="minutes"),
                "old_start": r.old_start, "old_end": r.old_end, "new_start": r.new_start, "new_end": r.new_end,
                "reason": r.reason, "auto": r.auto,
            })
    return {
        "project": _summary(p, tasks, clash, today),
        "tasks": rows,
        "replans": replans,
        "shifted": sorted(shifted or []),
        "today": today,
    }


# ---------------------------------------------------------------------------
# Project
# ---------------------------------------------------------------------------

def _next_code(db: Session) -> str:
    year = date.today().year
    n = db.scalar(select(func.count()).select_from(Project).where(Project.code.like(f"PRJ-{year}-%"))) or 0
    while True:
        n += 1
        code = f"PRJ-{year}-{n:03d}"
        if db.scalar(select(Project.id).where(Project.code == code)) is None:
            return code


def _check_code(db: Session, code: str, pid: int | None = None) -> None:
    other = db.scalar(select(Project.id).where(Project.code == code))
    if other is not None and other != pid:
        raise ProjectError(f"Kode project {code} sudah dipakai")


def create_project(db: Session, body: ProjectIn) -> dict:
    code = (body.code or "").strip() or _next_code(db)
    _check_code(db, code)
    p = Project(code=code, **body.model_dump(exclude={"code"}))
    p.name = p.name.strip()
    db.add(p)
    db.commit()
    return get_project(db, p.id)


def update_project(db: Session, pid: int, change: ProjectPatch) -> dict:
    p = _project(db, pid)
    data = change.model_dump(exclude_unset=True)
    if data.get("code"):
        data["code"] = data["code"].strip()
        _check_code(db, data["code"], pid)
    for k, v in data.items():
        if k in {"name", "code", "category", "status"} and v is None:
            continue
        setattr(p, k, v)
    db.commit()
    return get_project(db, pid)


def delete_project(db: Session, pid: int) -> None:
    p = _project(db, pid)
    ids = [t.id for t in _tasks(db, pid)]
    _delete_tasks(db, ids)
    db.delete(p)
    db.commit()


def set_baseline(db: Session, pid: int) -> dict:
    p = _project(db, pid)
    for t in _tasks(db, pid):
        if t.kind != "group":
            t.baseline_start, t.baseline_end = t.start_date, t.end_date
    p.baseline_at = datetime.now()
    db.commit()
    return get_project(db, pid)


# ---------------------------------------------------------------------------
# Task
# ---------------------------------------------------------------------------

def _snapshot(tasks: list[ProjectTask]) -> dict[int, tuple[date | None, date | None]]:
    return {t.id: (t.start_date, t.end_date) for t in tasks if t.kind != "group"}


def _reschedule(db: Session, pid: int) -> None:
    tasks = [t for t in _tasks(db, pid) if t.kind != "group" and t.start_date and t.end_date]
    slots = {t.id: sch.Slot(t.id, t.kind, t.start_date, t.end_date) for t in tasks}
    links = [sch.Link(d.pred_id, d.succ_id, d.type, d.lag_days) for d in _deps(db, set(slots))]
    for tid in sch.schedule(slots, links):
        t = db.get(ProjectTask, tid)
        t.start_date, t.end_date = slots[tid].start, slots[tid].end


def _log_changes(db: Session, pid: int, before: dict, manual_id: int | None, reason: str | None,
                 require_reason: bool) -> set[int]:
    """Catat perubahan tanggal; kembalikan id task yang digeser otomatis."""
    shifted: set[int] = set()
    now = datetime.now()
    for t in _tasks(db, pid):
        old = before.get(t.id)
        if old is None or old[0] is None or old == (t.start_date, t.end_date):
            continue
        manual = t.id == manual_id
        if manual and require_reason and not (reason or "").strip():
            raise ProjectError("Baseline sudah diset: alasan perubahan jadwal wajib diisi")
        if not manual:
            shifted.add(t.id)
        db.add(TaskReplan(task_id=t.id, changed_at=now, old_start=old[0], old_end=old[1],
                          new_start=t.start_date, new_end=t.end_date,
                          reason=((reason or "").strip() or None) if manual else AUTO_REASON, auto=not manual))
    return shifted


def _validate_parent(db: Session, pid: int, kind: str, parent_id: int | None, self_id: int | None = None) -> None:
    if parent_id is None:
        return
    if kind == "group":
        raise ProjectError("Group hanya boleh di level atas")
    parent = db.get(ProjectTask, parent_id)
    if parent is None or parent.project_id != pid or parent.kind != "group" or parent.id == self_id:
        raise ProjectError("Parent harus group di project yang sama")


def _validate_dates(kind: str, start: date | None, end: date | None) -> tuple[date | None, date | None]:
    if kind == "group":
        return None, None
    if start is None:
        raise ProjectError("Tanggal mulai wajib diisi")
    if kind == "milestone":
        return start, start
    if end is None:
        raise ProjectError("Tanggal selesai wajib diisi")
    if end < start:
        raise ProjectError("Tanggal selesai tidak boleh sebelum tanggal mulai")
    return start, end


def _replace_preds(db: Session, pid: int, task: ProjectTask, preds: list[DependencyIn]) -> None:
    if task.kind == "group" and preds:
        raise ProjectError("Group tidak bisa punya predecessor")
    project_tasks = {t.id: t for t in _tasks(db, pid)}
    existing = _deps(db, set(project_tasks))
    others = [sch.Link(d.pred_id, d.succ_id) for d in existing if d.succ_id != task.id]
    seen = set()
    for d in preds:
        pred = project_tasks.get(d.pred_id)
        if pred is None or pred.kind == "group":
            raise ProjectError("Predecessor harus task/milestone di project yang sama")
        if d.pred_id in seen:
            raise ProjectError(f"Predecessor '{pred.name}' dipilih lebih dari sekali")
        if sch.creates_cycle(others, d.pred_id, task.id):
            raise ProjectError(f"Dependency ke '{pred.name}' membuat siklus")
        seen.add(d.pred_id)
        others.append(sch.Link(d.pred_id, task.id))
    db.execute(delete(TaskDependency).where(TaskDependency.succ_id == task.id))
    for d in preds:
        db.add(TaskDependency(pred_id=d.pred_id, succ_id=task.id, type=d.type, lag_days=d.lag_days))
    db.flush()


def _next_sort(db: Session, pid: int, parent_id: int | None) -> int:
    cond = ProjectTask.parent_id.is_(None) if parent_id is None else ProjectTask.parent_id == parent_id
    current = db.scalar(select(func.max(ProjectTask.sort_order)).where(ProjectTask.project_id == pid, cond))
    return 0 if current is None else current + 1


def _progress(kind: str, value: float) -> float:
    return (100.0 if value >= 100 else 0.0) if kind == "milestone" else float(value)


def create_task(db: Session, pid: int, body: TaskIn) -> dict:
    _project(db, pid)
    try:
        _validate_parent(db, pid, body.kind, body.parent_id)
        start, end = _validate_dates(body.kind, body.start_date, body.end_date)
        t = ProjectTask(
            project_id=pid, parent_id=body.parent_id, kind=body.kind, name=body.name.strip(),
            assignee=((body.assignee or "").strip() or None) if body.kind != "group" else None,
            start_date=start, end_date=end,
            progress=0 if body.kind == "group" else _progress(body.kind, body.progress),
            notes=body.notes, sort_order=_next_sort(db, pid, body.parent_id))
        db.add(t)
        db.flush()
        if body.predecessors:
            _replace_preds(db, pid, t, body.predecessors)
        _reschedule(db, pid)
        db.commit()
    except Exception:
        db.rollback()
        raise
    return get_project(db, pid)


def update_task(db: Session, tid: int, change: TaskPatch) -> dict:
    t = _task(db, tid)
    pid = t.project_id
    p = _project(db, pid)
    fields = change.model_fields_set
    try:
        before = _snapshot(_tasks(db, pid))
        if "name" in fields and change.name:
            t.name = change.name.strip()
        if "notes" in fields:
            t.notes = change.notes
        if t.kind != "group":
            if "assignee" in fields:
                t.assignee = (change.assignee or "").strip() or None
            if "progress" in fields and change.progress is not None:
                t.progress = _progress(t.kind, change.progress)
        if "parent_id" in fields and change.parent_id != t.parent_id:
            _validate_parent(db, pid, t.kind, change.parent_id, t.id)
            t.parent_id = change.parent_id
            t.sort_order = _next_sort(db, pid, change.parent_id)
        if change.predecessors is not None:
            _replace_preds(db, pid, t, change.predecessors)

        if t.kind != "group" and ({"start_date", "end_date"} & fields):
            old_start, old_end = t.start_date, t.end_date
            start = change.start_date or old_start
            if t.kind == "milestone":
                end = start
            elif "end_date" in fields and change.end_date:
                end = change.end_date
            else:  # hanya mulai yang diubah: durasi hari kerja tetap
                end = sch.add_workdays(sch.next_workday(start), sch.duration(old_start, old_end) - 1)
            start, end = _validate_dates(t.kind, start, end)
            if start != old_start and change.predecessors is None:
                # Task dependent digeser manual: simpan jarak barunya sebagai lag agar tidak ditarik balik.
                incoming = _deps(db, {t.id})
                if incoming:
                    links = [sch.Link(d.pred_id, d.succ_id, d.type, d.lag_days) for d in incoming]
                    sch.shift_lags(links, sch.workday_diff(old_start, sch.next_workday(start)))
                    for d, link in zip(incoming, links):
                        d.lag_days = link.lag
            t.start_date, t.end_date = start, end

        db.flush()
        _reschedule(db, pid)
        shifted = _log_changes(db, pid, before, t.id, change.reason, require_reason=p.baseline_at is not None)
        db.commit()
    except Exception:
        db.rollback()
        raise
    return get_project(db, pid, shifted=shifted)


def _delete_tasks(db: Session, ids: list[int]) -> None:
    if not ids:
        return
    db.execute(delete(TaskDependency).where(TaskDependency.pred_id.in_(ids) | TaskDependency.succ_id.in_(ids)))
    db.execute(delete(TaskReplan).where(TaskReplan.task_id.in_(ids)))
    db.execute(delete(ProjectTask).where(ProjectTask.id.in_(ids)))


def delete_task(db: Session, tid: int) -> dict:
    t = _task(db, tid)
    pid = t.project_id
    ids = [t.id]
    if t.kind == "group":
        ids += [c.id for c in db.scalars(select(ProjectTask).where(ProjectTask.parent_id == t.id))]
    try:
        before = _snapshot(_tasks(db, pid))
        _delete_tasks(db, ids)
        db.flush()
        db.expire_all()
        _reschedule(db, pid)
        shifted = _log_changes(db, pid, before, None, None, require_reason=False)
        db.commit()
    except Exception:
        db.rollback()
        raise
    return get_project(db, pid, shifted=shifted)


def move_task(db: Session, tid: int, direction: int) -> dict:
    t = _task(db, tid)
    cond = ProjectTask.parent_id.is_(None) if t.parent_id is None else ProjectTask.parent_id == t.parent_id
    siblings = list(db.scalars(select(ProjectTask).where(ProjectTask.project_id == t.project_id, cond)
                               .order_by(ProjectTask.sort_order, ProjectTask.id)))
    i = siblings.index(t)
    j = i + direction
    if 0 <= j < len(siblings):
        siblings.insert(j, siblings.pop(i))
        for k, s in enumerate(siblings):
            s.sort_order = k
        db.commit()
    return get_project(db, t.project_id)


def update_replan_reason(db: Session, rid: int, reason: str) -> dict:
    r = db.get(TaskReplan, rid)
    if r is None:
        raise ReplanNotFound(f"Riwayat {rid} tidak ditemukan")
    r.reason = reason.strip()
    db.commit()
    return get_project(db, _task(db, r.task_id).project_id)
