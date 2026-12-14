"""Excel export for subordinate tickets and work orders in a date range."""
import io
from datetime import date

import httpx
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import WorkOrder
from app.config import ItopConfig
from app.services.exporter import load_staff_map, load_staff_users
from app.services.sources import ItopSource, SourceError, _to_date

TICKET_HEADERS = [
    "Ref", "Title", "Organization->Name", "Caller->Full name", "Agent->Full name",
    "Status", "Start date", "Assignment date", "End date", "Resolution date",
    "Priority", "Solution", "SLA ttr passed",
]
WORK_ORDER_HEADERS = [
    "Team", "Agent->Full name", "Ticket->Ref", "Name", "Phase", "Description",
    "Status", "Start date", "End date", "Notes", "Progress (%)", "Updated at",
]
DATE_FORMAT = "dd-mmm-yyyy"
TICKET_EXPORT_FIELDS = [
    "ref", "title", "org_name", "caller_id_friendlyname", "agent_id_friendlyname",
    "status", "start_date", "assignment_date", "end_date", "resolution_date",
    "priority", "solution", "sla_ttr_passed",
]


class WorkloadExportError(ValueError):
    """Permintaan ekspor tidak dapat dipenuhi dengan aman."""


class WorkloadExportUnavailable(RuntimeError):
    """Data iTop untuk ekspor tidak dapat diambil."""


def _fetch_ticket_rows(start_date: date, end_date: date) -> list[tuple[str, dict]]:
    """Read only tickets in the requested period from iTop, without status filters."""
    try:
        config = ItopConfig.from_env()
    except ValueError as exc:
        raise WorkloadExportError("Konfigurasi field iTop tidak valid") from exc
    if config is None:
        raise WorkloadExportError("iTop belum dikonfigurasi")

    source = ItopSource(config)
    rows: list[tuple[str, dict]] = []
    with httpx.Client(verify=config.verify_ssl, timeout=60) as client:
        try:
            for kind, klass in (("Incident", "Incident"), ("Request", "UserRequest")):
                oql = (
                    f"SELECT {klass} WHERE start_date >= '{start_date:%Y-%m-%d} 00:00:00' "
                    f"AND start_date <= '{end_date:%Y-%m-%d} 23:59:59'"
                )
                rows.extend(
                    (kind, row)
                    for row in source._query(client, oql, TICKET_EXPORT_FIELDS, cls=klass)
                )
        except SourceError as exc:
            raise WorkloadExportUnavailable(
                "Tidak dapat mengambil tiket dari iTop; periksa koneksi dan akses baca."
            ) from exc
    return rows


def _safe_cell(value):
    """Treat externally sourced strings as text instead of Excel formulas."""
    if isinstance(value, str) and value.startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


def _style_sheet(ws, widths: list[int]) -> None:
    fill = PatternFill("solid", fgColor="1F5FBF")
    for cell in ws[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = fill
    for index, width in enumerate(widths, start=1):
        ws.column_dimensions[ws.cell(row=1, column=index).column_letter].width = width
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions
    for row in ws.iter_rows(min_row=2):
        for cell in row:
            if cell.is_date:
                cell.number_format = DATE_FORMAT
            if cell.column in (10, 12):
                cell.alignment = Alignment(wrap_text=True, vertical="top")


def build_workload_export(db: Session, start_date: date, end_date: date) -> bytes:
    """Build a three-sheet workbook; ticket reads are date-bounded and read-only."""
    if start_date > end_date:
        raise WorkloadExportError("Tanggal mulai tidak boleh melewati tanggal akhir")

    allowed = load_staff_users()
    if not allowed:
        raise WorkloadExportError("File pemetaan subordinate tidak ditemukan, kosong, atau tidak dapat dibaca")
    allowed_keys = set(allowed)
    staff_map = load_staff_map() or {}

    tickets = _fetch_ticket_rows(start_date, end_date)

    work_orders = db.scalars(
        select(WorkOrder)
        .where(
            WorkOrder.start_date >= start_date,
            WorkOrder.start_date <= end_date,
        )
        .order_by(WorkOrder.agent, WorkOrder.ticket, WorkOrder.start_date, WorkOrder.id)
    ).all()
    work_orders = [row for row in work_orders if (row.agent or "").strip().lower() in allowed_keys]

    workbook = Workbook()
    incident_ws = workbook.active
    incident_ws.title = "Incident"
    request_ws = workbook.create_sheet("Request")
    work_order_ws = workbook.create_sheet("Work Order")
    for ws in (incident_ws, request_ws):
        ws.append(TICKET_HEADERS)
    work_order_ws.append(WORK_ORDER_HEADERS)

    for kind, ticket in tickets:
        agent = (ticket.get("agent_id_friendlyname") or "").strip()
        start = _to_date(ticket.get("start_date"))
        if agent.lower() not in allowed_keys or start is None or not start_date <= start <= end_date:
            continue
        ws = incident_ws if kind == "Incident" else request_ws if kind == "Request" else None
        if ws is None:
            continue
        ws.append([_safe_cell(value) for value in (
            ticket.get("ref"), ticket.get("title"), ticket.get("org_name"),
            ticket.get("caller_id_friendlyname"), agent, ticket.get("status"), start,
            _to_date(ticket.get("assignment_date")), _to_date(ticket.get("end_date")),
            _to_date(ticket.get("resolution_date")), ticket.get("priority"),
            ticket.get("solution"),
            None if ticket.get("sla_ttr_passed") is None else str(ticket["sla_ttr_passed"]).strip().lower() == "yes",
        )])

    for wo in work_orders:
        team, _supervisor = staff_map.get((wo.agent or "").strip().lower(), (wo.team, ""))
        work_order_ws.append([_safe_cell(value) for value in (
            team, wo.agent, wo.ticket, wo.name, wo.phase, wo.description, wo.status,
            wo.start_date, wo.end_date, wo.notes, wo.progress / 100, wo.updated_at,
        )])

    _style_sheet(incident_ws, [16, 34, 24, 24, 24, 14, 15, 18, 15, 20, 12, 50, 18])
    _style_sheet(request_ws, [16, 34, 24, 24, 24, 14, 15, 18, 15, 20, 12, 50, 18])
    _style_sheet(work_order_ws, [24, 24, 16, 30, 14, 45, 14, 15, 15, 45, 16, 22])
    for ws in (incident_ws, request_ws):
        for row in range(2, ws.max_row + 1):
            ws.cell(row, 12).alignment = Alignment(wrap_text=True, vertical="top")
    for row in range(2, work_order_ws.max_row + 1):
        work_order_ws.cell(row, 6).alignment = Alignment(wrap_text=True, vertical="top")
        work_order_ws.cell(row, 10).alignment = Alignment(wrap_text=True, vertical="top")
        work_order_ws.cell(row, 11).number_format = "0%"

    output = io.BytesIO()
    workbook.save(output)
    return output.getvalue()
