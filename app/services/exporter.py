import io
import os
from datetime import date
from pathlib import Path

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import WorkOrder
from app.services.cr_service import _visible

# Urutan & judul kolom mengikuti file "Listing_Pekerjaan_Team_Minggu_Ini"
HEADERS = [
    "Team", "Agent->Full name", "Ticket->Ref", "Name", "Description", "Status",
    "Start date", "End date", "Plan Before", "Notes", "Progress (%)",
]
_WIDTHS = [28, 28, 12, 22, 45, 9, 12, 12, 18, 45, 12]


# Pemetaan Subordinate -> Team untuk kolom Team di export (bisa diganti lewat env TEAM_MAP_FILE)
TEAM_MAP_FILE = Path(
    os.getenv("TEAM_MAP_FILE")
    or Path(__file__).resolve().parent.parent.parent / "data" / "Subordinate MDS Support Team.xlsm"
)


def load_staff_map(path: Path = TEAM_MAP_FILE) -> dict[str, tuple[str, str]] | None:
    """{subordinate (huruf kecil): (team, supervisor)}; None kalau file tidak ada/tidak terbaca."""
    if not path.exists():
        return None
    try:
        wb = load_workbook(path, read_only=True, data_only=True)
        mapping: dict[str, tuple[str, str]] = {}
        for row in wb.worksheets[0].iter_rows(min_row=2, values_only=True):
            if row[0] and len(row) > 2 and row[2]:
                sup = str(row[1]).strip() if len(row) > 1 and row[1] else ""
                mapping[str(row[0]).strip().lower()] = (str(row[2]).strip(), sup)
        wb.close()
        return mapping
    except Exception:
        return None


def load_staff_users(path: Path = TEAM_MAP_FILE) -> dict[str, str] | None:
    """{nama subordinate lowercase: nama asli} dari daftar agent."""
    if not path.exists():
        return None
    try:
        wb = load_workbook(path, read_only=True, data_only=True)
        users = {
            str(row[0]).strip().lower(): str(row[0]).strip()
            for row in wb.worksheets[0].iter_rows(min_row=2, values_only=True)
            if row and row[0] and str(row[0]).strip()
        }
        wb.close()
        return users
    except Exception:
        return None


def load_team_map(path: Path = TEAM_MAP_FILE) -> dict[str, str] | None:
    """{subordinate (huruf kecil): team}; None kalau file pemetaan tidak ada/tidak terbaca."""
    staff = load_staff_map(path)
    return None if staff is None else {k: v[0] for k, v in staff.items()}


def build_workbook(db: Session, today: date | None = None) -> bytes:
    today = today or date.today()
    all_wos = db.scalars(select(WorkOrder)).all()
    by_ticket: dict[str, list[WorkOrder]] = {}
    for wo in all_wos:
        by_ticket.setdefault(wo.ticket, []).append(wo)
    # sama seperti list CR: CR tanpa satu pun agent "EXT ..." tidak ikut diexport
    wos = sorted(
        (w for ws in _visible(by_ticket).values() for w in ws),
        key=lambda w: (w.agent or "", w.ticket, w.start_date or date.max, w.id),
    )

    team_map = load_team_map()

    def team_of(wo: WorkOrder) -> str | None:
        if team_map is None:  # file pemetaan tidak ada: pakai team dari iTop
            return wo.team
        return team_map.get((wo.agent or "").strip().lower())

    wb = Workbook()
    ws = wb.active
    ws.title = f"{today.day} {today.strftime('%b %y')} (Updated)"
    ws.append(HEADERS)
    for wo in wos:
        ws.append([
            team_of(wo), wo.agent, wo.ticket, wo.name, wo.description, wo.status,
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
