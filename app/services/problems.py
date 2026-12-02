"""iTop Problem snapshots and template based export."""
import html
import io
import json
import math
import re
from copy import copy
from datetime import date, datetime
from pathlib import Path

import httpx
from openpyxl import load_workbook
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.config import ItopConfig
from app.models import ProblemSnapshot, SyncMeta
from app.services.exporter import load_staff_map
from app.services.sources import ItopSource, SourceError

EXPORT_TEMPLATE = Path(__file__).resolve().parents[2] / "data" / "templates" / "problem_list_template.xlsx"
EXPORT_HEADERS = ["Ref", "Title", "Start date", "Status", "Priority", "Agent->Full name", "Product", "CR", "Remarks"]


class ProblemSyncError(Exception):
    pass


def _priority(value: object) -> str:
    raw = str(value or "").strip()
    return {"1": "Critical", "2": "High", "3": "Medium", "4": "Low"}.get(raw, raw.title())


def _logs(value: object) -> list[dict]:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            value = {}
    entries = value.get("entries", []) if isinstance(value, dict) else []
    result = [
        {"date": row.get("date"), "user": row.get("user_login"), "message": (row.get("message") or "").strip()}
        for row in entries if isinstance(row, dict) and (row.get("message") or "").strip()
    ]
    result.sort(key=lambda row: row["date"] or "", reverse=True)
    return result


def _plain_log(value: str) -> str:
    value = html.unescape(value or "")
    value = re.sub(r"(?i)<br\s*/?>|</p>|</li>", "\n", value)
    return re.sub(r"<[^>]*>", "", value).strip()


def _remark(log: dict) -> str:
    message = _plain_log(log.get("message", ""))
    stamp = log.get("date")
    if stamp:
        try:
            parsed = datetime.fromisoformat(stamp[:19].replace(" ", "T"))
            return f"{parsed.day}/{parsed.month} : {message}"
        except ValueError:
            pass
    return message


def sync_snapshot(db: Session) -> int:
    """Fetch active/resolved Problem rows and linked details, then replace the snapshot."""
    try:
        cfg = ItopConfig.from_env()
    except ValueError as exc:
        raise ProblemSyncError("ITOP_FIELD_MAP bukan JSON yang valid") from exc
    if cfg is None:
        raise ProblemSyncError("iTop belum dikonfigurasi (isi ITOP_URL di .env)")
    allowed = load_staff_map() or {}
    if not allowed:
        raise ProblemSyncError("File pemetaan Subordinate MDS Support Team.xlsm tidak ditemukan/kosong")

    fields = [
        "ref", "title", "status", "priority", "service_id_friendlyname", "servicesubcategory_id_friendlyname",
        "related_change_ref", "start_date", "assignment_date", "agent_id_friendlyname", "description", "impact", "urgency", "private_log",
    ]
    try:
        source = ItopSource(cfg)
        with httpx.Client(verify=cfg.verify_ssl, timeout=60) as client:
            rows = source._query(client, "SELECT Problem WHERE status IN ('new', 'assigned', 'resolved', 'closed')", fields, cls="Problem")
            scoped = [
                row for row in rows
                if (row.get("agent_id_friendlyname") or "").strip().lower() in allowed
                and str(row.get("status") or "").strip().lower() in {"new", "assigned", "resolved", "closed"}
                and str(row.get("_key") or "").isdigit()
            ]
            child_workorders: dict[str, list[dict]] = {}
            child_requests: dict[str, list[dict]] = {}
            child_incidents: dict[str, list[dict]] = {}
            ids = [str(row["_key"]) for row in scoped]
            for offset in range(0, len(ids), 50):
                id_list = ",".join(ids[offset:offset + 50])
                queries = (
                    (f"SELECT WorkOrder WHERE ticket_id IN ({id_list})", ["ticket_id", "name", "status", "start_date", "end_date", "agent_id_friendlyname"], "WorkOrder", child_workorders, "ticket_id"),
                    (f"SELECT UserRequest WHERE parent_problem_id IN ({id_list})", ["parent_problem_id", "ref", "title", "status"], "UserRequest", child_requests, "parent_problem_id"),
                    (f"SELECT Incident WHERE parent_problem_id IN ({id_list})", ["parent_problem_id", "ref", "title", "status"], "Incident", child_incidents, "parent_problem_id"),
                )
                for oql, output_fields, klass, grouped, parent_field in queries:
                    for item in source._query(client, oql, output_fields, cls=klass):
                        grouped.setdefault(str(item.get(parent_field) or ""), []).append(item)
    except SourceError as exc:
        raise ProblemSyncError(str(exc)) from exc

    now = datetime.now()
    snapshots = []
    for row in scoped:
        agent = (row.get("agent_id_friendlyname") or "").strip()
        key = str(row["_key"])
        priority = _priority(row.get("priority"))
        related_change = row.get("related_change_ref") or ""
        problem = {
            "ref": row.get("ref") or "", "title": row.get("title") or "", "status": str(row.get("status") or "").title(),
            "priority": priority,
            "service_category": row.get("servicesubcategory_id_friendlyname") or row.get("service_id_friendlyname") or "",
            "related_change": related_change, "assignment_date": (row.get("assignment_date") or "")[:10],
            "start_date": (row.get("start_date") or "")[:10], "agent": agent,
            "product": allowed[agent.lower()][0],
        }
        impact, urgency = str(row.get("impact") or ""), str(row.get("urgency") or "")
        detail = {
            "ref": problem["ref"], "title": problem["title"], "description": row.get("description") or "", "priority": priority,
            "impact": {"1": "Person", "2": "Service", "3": "Department"}.get(impact, impact),
            "urgency": {"1": "Critical", "2": "High", "3": "Medium", "4": "Low"}.get(urgency, urgency),
            "related_change": related_change,
            "work_orders": [
                {"ref": "", "title": item.get("name") or "", "status": item.get("status") or "", "agent": item.get("agent_id_friendlyname") or "",
                 "start_date": (item.get("start_date") or "")[:10], "end_date": (item.get("end_date") or "")[:10]}
                for item in child_workorders.get(key, [])
            ],
            "related_tickets": [
                {"type": "Request", "ref": item.get("ref") or "", "title": item.get("title") or "", "status": item.get("status") or ""}
                for item in child_requests.get(key, [])
            ] + [
                {"type": "Incident", "ref": item.get("ref") or "", "title": item.get("title") or "", "status": item.get("status") or ""}
                for item in child_incidents.get(key, [])
            ],
            "logs": _logs(row.get("private_log"))[:2],
            "remarks": "\n".join(_remark(log) for log in _logs(row.get("private_log")) if log.get("message")),
        }
        snapshots.append(ProblemSnapshot(
            ref=problem["ref"], agent=agent, payload=json.dumps({"list": problem, "detail": detail}, ensure_ascii=False), synced_at=now,
        ))

    db.execute(delete(ProblemSnapshot))
    db.add_all(snapshots)
    db.merge(SyncMeta(source="problems", synced_at=now))
    db.commit()
    return len(snapshots)


def list_snapshot(db: Session) -> dict:
    allowed = load_staff_map() or {}
    rows = db.scalars(select(ProblemSnapshot).order_by(ProblemSnapshot.ref.desc())).all()
    problems = [json.loads(row.payload)["list"] for row in rows if row.agent.strip().lower() in allowed]
    meta = db.get(SyncMeta, "problems")
    open_items = [item for item in problems if str(item["status"]).lower() in {"new", "assigned"}]
    resolved_items = [item for item in problems if str(item["status"]).lower() in {"resolved", "closed"}]
    return {"total": len(open_items), "problems": open_items, "resolved_closed": resolved_items, "synced_at": meta.synced_at if meta else None}


def detail_snapshot(db: Session, ref: str) -> dict:
    row = db.get(ProblemSnapshot, ref)
    allowed = load_staff_map() or {}
    if row is None or row.agent.strip().lower() not in allowed:
        raise ProblemSyncError(f"Problem {ref} tidak ditemukan")
    return json.loads(row.payload)["detail"]


def export_snapshot(db: Session, today: date | None = None) -> bytes:
    """Populate the supplied two-section workbook template from the saved snapshot."""
    if not EXPORT_TEMPLATE.exists():
        raise ProblemSyncError(f"Template export tidak ditemukan: {EXPORT_TEMPLATE.name}")
    if db.get(SyncMeta, "problems") is None:
        raise ProblemSyncError("Belum ada snapshot Problem. Jalankan Sync dari iTop terlebih dahulu.")
    today = today or date.today()
    wb = load_workbook(EXPORT_TEMPLATE)
    ws = wb.worksheets[0]

    style_rows = {r: [copy(ws.cell(r, c)._style) for c in range(1, 10)] for r in (1, 3, 4, 9, 11, 12)}
    row_heights = {r: ws.row_dimensions[r].height for r in (1, 3, 4, 9, 11, 12)}
    if "A9:B9" in {str(m) for m in ws.merged_cells.ranges}:
        ws.unmerge_cells("A9:B9")
    # Remove sample rows but retain the template sheet, widths, colors, and print layout.
    if ws.max_row > 3:
        ws.delete_rows(4, ws.max_row - 3)
    if "A1:B1" not in {str(m) for m in ws.merged_cells.ranges}:
        ws.merge_cells("A1:B1")
    ws.title = f"{today.day} {today.strftime('%b %y')}"[:31]
    ws["A1"] = "Problem Open"
    for col, value in enumerate(EXPORT_HEADERS, 1):
        ws.cell(3, col).value = value

    allowed = load_staff_map() or {}
    records = [
        json.loads(row.payload) for row in db.scalars(select(ProblemSnapshot)).all()
        if row.agent.strip().lower() in allowed
    ]
    open_items = [record for record in records if str(record["list"].get("status", "")).lower() in {"new", "assigned"}]
    closed_items = [record for record in records if str(record["list"].get("status", "")).lower() in {"resolved", "closed"}]
    open_items.sort(key=lambda record: (record["list"].get("start_date") or "", record["list"].get("ref") or ""), reverse=True)
    closed_items.sort(key=lambda record: (record["list"].get("start_date") or "", record["list"].get("ref") or ""), reverse=True)

    def style_row(row_number: int, source_row: int) -> None:
        for column, style in enumerate(style_rows[source_row], 1):
            ws.cell(row_number, column)._style = copy(style)
        if row_heights[source_row] is not None:
            ws.row_dimensions[row_number].height = row_heights[source_row]

    def excel_date(value: str | None):
        try:
            return date.fromisoformat(value[:10]) if value else None
        except ValueError:
            return None

    def wrapped_lines(value: str | None, width: int) -> int:
        return sum(max(1, math.ceil(len(line) / width)) for line in (value or "").splitlines()) or 1

    def write_records(records: list[dict], first_row: int, style_source: int) -> None:
        for offset, record in enumerate(records):
            item, detail = record["list"], record["detail"]
            row_number = first_row + offset
            style_row(row_number, style_source)
            values = [
                item.get("ref"), item.get("title"), excel_date(item.get("start_date")), item.get("status"),
                item.get("priority"), item.get("agent"), item.get("product"), item.get("related_change"), detail.get("remarks"),
            ]
            for column, value in enumerate(values, 1):
                cell = ws.cell(row_number, column)
                cell.value = value
                if isinstance(value, str):
                    cell.data_type = "s"  # Keep iTop text from being interpreted as an Excel formula.
            ws.cell(row_number, 3).number_format = "d-mmm-yy"
            title_cell = ws.cell(row_number, 2)
            title_alignment = copy(title_cell.alignment)
            title_alignment.wrap_text, title_alignment.vertical = True, "top"
            title_cell.alignment = title_alignment
            remark_cell = ws.cell(row_number, 9)
            alignment = copy(remark_cell.alignment)
            alignment.wrap_text, alignment.vertical = True, "top"
            remark_cell.alignment = alignment
            title = str(item.get("title") or "")
            remarks = str(detail.get("remarks") or "")
            title_width = max(15, int(ws.column_dimensions["B"].width or 35))
            remarks_width = max(20, int(ws.column_dimensions["I"].width or 45))
            lines = max(wrapped_lines(title, title_width), wrapped_lines(remarks, remarks_width))
            ws.row_dimensions[row_number].height = max(row_heights[style_source] or 0, 15 * lines)

    write_records(open_items, 4, 4)
    closed_title_row = 4 + len(open_items) + 1
    style_row(closed_title_row, 9)
    ws.merge_cells(start_row=closed_title_row, start_column=1, end_row=closed_title_row, end_column=2)
    ws.cell(closed_title_row, 1).value = "Problem Resolved/Closed"
    closed_header_row = closed_title_row + 2
    style_row(closed_header_row, 11)
    for column, value in enumerate(EXPORT_HEADERS, 1):
        ws.cell(closed_header_row, column).value = value
    write_records(closed_items, closed_header_row + 1, 12)

    buffer = io.BytesIO()
    wb.save(buffer)
    return buffer.getvalue()
