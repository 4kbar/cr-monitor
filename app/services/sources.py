"""Sumber data work order.

Semua sumber (Excel sekarang, API iTop nanti) menghasilkan `WorkOrderRecord`,
sehingga logika merge di importer.py tidak peduli asal datanya.
"""
import io
from dataclasses import dataclass
from datetime import date, datetime
from typing import Protocol

from openpyxl import load_workbook


class SourceError(Exception):
    """File/sumber tidak bisa dibaca atau formatnya tidak sesuai."""


@dataclass
class WorkOrderRecord:
    ticket: str
    name: str
    description: str | None
    agent: str | None
    team: str | None
    status: str  # open | closed
    start_date: date | None
    end_date: date | None
    notes: str | None
    progress: float  # 0-100


class WorkOrderSource(Protocol):
    def fetch(self) -> tuple[list[WorkOrderRecord], list[str]]:
        """Return (records, warnings)."""
        ...


# Nama kolom yang diterima (huruf kecil). Header Excel saat ini mengikuti
# export iTop ("Agent->Full name", "Ticket->Ref"), jadi alias iTop ikut didaftarkan.
_ALIASES: dict[str, tuple[str, ...]] = {
    "team": ("team",),
    "agent": ("agent->full name", "agent", "assignee"),
    "ticket": ("ticket->ref", "ticket", "ref"),
    "name": ("name", "work order", "wo"),
    "description": ("description", "ticket->title"),
    "status": ("status",),
    "start_date": ("start date", "start_date"),
    "end_date": ("end date", "end_date"),
    "notes": ("notes", "note"),
    "progress": ("progress (%)", "progress", "progress %"),
}
_REQUIRED = ("ticket", "name")


def _to_date(value: object) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str) and value.strip():
        for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%b-%y", "%d-%b-%Y"):
            try:
                return datetime.strptime(value.strip(), fmt).date()
            except ValueError:
                continue
    return None


def _to_progress(value: object) -> float:
    # Excel menyimpan persen sebagai pecahan (0.2 = 20%)
    if isinstance(value, (int, float)):
        pct = value * 100 if value <= 1 else value
        return max(0.0, min(100.0, float(pct)))
    return 0.0


def _text(value: object) -> str | None:
    if value is None:
        return None
    s = str(value).strip()
    return s or None


class ExcelSource:
    def __init__(self, content: bytes) -> None:
        self._content = content

    def fetch(self) -> tuple[list[WorkOrderRecord], list[str]]:
        try:
            wb = load_workbook(io.BytesIO(self._content), read_only=True, data_only=True)
        except Exception as exc:  # file bukan xlsx / korup
            raise SourceError("File tidak bisa dibaca sebagai Excel (.xlsx)") from exc

        ws = wb.worksheets[0]
        rows = ws.iter_rows(values_only=True)
        header = next(rows, None)
        if not header:
            raise SourceError("Sheet pertama kosong")

        index: dict[str, int] = {}
        for pos, title in enumerate(header):
            key = str(title).strip().lower() if title else ""
            for field, names in _ALIASES.items():
                if key in names and field not in index:
                    index[field] = pos
        missing = [f for f in _REQUIRED if f not in index]
        if missing:
            raise SourceError(f"Kolom wajib tidak ditemukan: {', '.join(missing)}")

        def cell(row: tuple, field: str) -> object:
            pos = index.get(field)
            return row[pos] if pos is not None and pos < len(row) else None

        records: list[WorkOrderRecord] = []
        warnings: list[str] = []
        for line_no, row in enumerate(rows, start=2):
            if not any(row):
                continue
            ticket, name = _text(cell(row, "ticket")), _text(cell(row, "name"))
            if not ticket or not name:
                warnings.append(f"Baris {line_no} dilewati: ticket/nama WO kosong")
                continue
            status = (_text(cell(row, "status")) or "open").lower()
            records.append(
                WorkOrderRecord(
                    ticket=ticket,
                    name=name,
                    description=_text(cell(row, "description")),
                    agent=_text(cell(row, "agent")),
                    team=_text(cell(row, "team")),
                    status="closed" if status == "closed" else "open",
                    start_date=_to_date(cell(row, "start_date")),
                    end_date=_to_date(cell(row, "end_date")),
                    notes=_text(cell(row, "notes")),
                    progress=_to_progress(cell(row, "progress")),
                )
            )
        return records, warnings


class ItopSource:
    """Placeholder integrasi iTop 3.2.3 (REST: /webservices/rest.php, operation core/get).

    Belum diimplementasikan. Saat dibuat, cukup mengembalikan WorkOrderRecord
    dari OQL `SELECT UserRequest/WorkOrder ...`; importer & UI tidak perlu berubah.
    """

    def __init__(self, base_url: str, user: str, password: str) -> None:
        self.base_url, self.user, self.password = base_url, user, password

    def fetch(self) -> tuple[list[WorkOrderRecord], list[str]]:
        raise NotImplementedError("Integrasi iTop belum tersedia")
