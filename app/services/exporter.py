import io
from datetime import date

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import WorkOrder

# Urutan & judul kolom mengikuti file "Listing_Pekerjaan_Team_Minggu_Ini"
HEADERS = [
    "Team", "Agent->Full name", "Ticket->Ref", "Name", "Description", "Status",
    "Start date", "End date", "Plan Before", "Notes", "Progress (%)",
]
_WIDTHS = [28, 28, 12, 22, 45, 9, 12, 12, 18, 45, 12]


def build_workbook(db: Session, today: date | None = None) -> bytes:
    today = today or date.today()
    wos = db.scalars(
        select(WorkOrder).order_by(
            WorkOrder.agent, WorkOrder.ticket, WorkOrder.start_date, WorkOrder.id
        )
    ).all()

    wb = Workbook()
    ws = wb.active
    ws.title = f"{today.day} {today.strftime('%b %y')} (Updated)"
    ws.append(HEADERS)
    for wo in wos:
        ws.append([
            wo.team, wo.agent, wo.ticket, wo.name, wo.description, wo.status,
            wo.start_date, wo.end_date,
            None,  # "Plan Before" diisi manual di Excel, tidak ada di iTop
            wo.notes,
            wo.progress / 100,  # Excel menyimpan persen sebagai pecahan
        ])

    header_fill = PatternFill("solid", fgColor="1F5FBF")
    for cell in ws[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = header_fill
    for col, width in enumerate(_WIDTHS, start=1):
        ws.column_dimensions[ws.cell(row=1, column=col).column_letter].width = width
    for row in ws.iter_rows(min_row=2):
        row[6].number_format = row[7].number_format = "dd-mmm-yy"
        row[10].number_format = "0%"
        row[9].alignment = Alignment(wrap_text=True, vertical="top")
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
