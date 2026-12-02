"""Sumber data work order.

Semua sumber (Excel sekarang, API iTop nanti) menghasilkan `WorkOrderRecord`,
sehingga logika merge di importer.py tidak peduli asal datanya.
"""
import io
import json
from dataclasses import dataclass
from datetime import date, datetime
from typing import Protocol

import httpx
from openpyxl import load_workbook

from app.config import ItopConfig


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
    external_id: str | None = None  # id di sistem asal (iTop), kunci merge yang stabil
    itop_log: str | None = None  # JSON [{date, user, message}] dari case log iTop (None = sumber tanpa log)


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
        value = value.strip()[:10] if value.strip()[:4].isdigit() else value  # "2026-10-29 00:00:00"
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


class SourceUnavailable(SourceError):
    """Server sumber (iTop) tidak bisa dihubungi atau menolak request."""


def _log_json(log: object) -> str:
    """Case log iTop ({"entries": [...]}) -> JSON ringkas, entri terbaru dulu."""
    entries = log.get("entries") if isinstance(log, dict) else None
    items = [
        {"date": e.get("date"), "user": e.get("user_login"), "message": (e.get("message") or "").strip()}
        for e in entries or []
        if isinstance(e, dict)
    ]
    items.sort(key=lambda i: i["date"] or "", reverse=True)
    return json.dumps(items, ensure_ascii=False)


class ItopSource:
    """iTop 3.2.x lewat REST: POST {url}/webservices/rest.php, operation core/get."""

    def __init__(self, config: ItopConfig, client: httpx.Client | None = None) -> None:
        self._cfg = config
        self._client = client

    def _call(self, client: httpx.Client, payload: dict) -> dict:
        cfg = self._cfg
        data = {"json_data": json.dumps(payload)}
        headers: dict[str, str] = {}
        if cfg.token:
            headers["Authorization"] = f"Bearer {cfg.token}"
        elif cfg.user and cfg.password:
            data["auth_user"], data["auth_pwd"] = cfg.user, cfg.password
        else:
            raise SourceError("Kredensial iTop belum diisi (ITOP_USER/ITOP_PASSWORD atau ITOP_TOKEN)")
        try:
            res = client.post(
                f"{cfg.base_url}/webservices/rest.php",
                params={"version": cfg.api_version},
                data=data,
                headers=headers,
            )
            res.raise_for_status()
            body = res.json()
        except httpx.HTTPError as exc:
            raise SourceUnavailable(f"Tidak bisa menghubungi iTop: {type(exc).__name__}") from exc
        except ValueError as exc:
            raise SourceUnavailable("Respons iTop bukan JSON (cek ITOP_URL)") from exc
        if body.get("code", 0) != 0:
            raise SourceUnavailable(f"iTop menolak request: {body.get('message', 'tanpa pesan')}")
        return body

    def _query(
        self, client: httpx.Client, oql: str, fields: list[str], limit: int | None = None, cls: str | None = None
    ) -> list[dict]:
        """Jalankan satu OQL dengan paging; return fields tiap object (+ _key)."""
        objects: list[dict] = []
        page = 1
        while True:
            body = self._call(client, {
                "operation": "core/get",
                "class": cls or self._cfg.itop_class,
                "key": oql,
                "output_fields": ",".join(fields),
                "limit": self._cfg.page_size,
                "page": page,
            })
            batch = [o["fields"] | {"_key": o.get("key")} for o in (body.get("objects") or {}).values()]
            objects.extend(batch)
            if len(batch) < self._cfg.page_size or (limit and len(objects) >= limit):
                break
            page += 1
        return objects[:limit] if limit else objects

    def fetch_raw(self, limit: int | None = None) -> list[dict]:
        """Ambil object mentah (field iTop), dipakai fetch() dan skrip diagnosa.

        Tanpa ITOP_OQL: ambil WO yang belum closed, lalu SEMUA WO dari tiket-tiket itu
        (supaya phase yang sudah selesai tetap tampil di stepper). Dengan ITOP_OQL
        atau `limit`: jalankan query itu apa adanya.
        """
        cfg = self._cfg
        client = self._client or httpx.Client(verify=cfg.verify_ssl, timeout=30)
        try:
            fields = sorted({f for f in cfg.field_map.values() if f} | {"log"})
            if cfg.oql or limit:
                return self._query(client, cfg.query, fields, limit)

            open_wos = self._query(
                client, f"SELECT {cfg.itop_class} WHERE status != 'closed'", ["ticket_id"]
            )
            ids = sorted({str(o["ticket_id"]) for o in open_wos if str(o.get("ticket_id", "")).isdigit()})
            result: list[dict] = []
            for n in range(0, len(ids), 50):
                chunk = ",".join(ids[n:n + 50])
                result += self._query(
                    client, f"SELECT {cfg.itop_class} WHERE ticket_id IN ({chunk})", fields
                )
            return result
        finally:
            if self._client is None:
                client.close()

    def check(self) -> str:
        """Tes kredensial; return pesan sukses atau raise SourceError."""
        cfg = self._cfg
        client = self._client or httpx.Client(verify=cfg.verify_ssl, timeout=30)
        try:
            self._call(client, {"operation": "list_operations"})
            return "Koneksi & kredensial iTop OK"
        finally:
            if self._client is None:
                client.close()

    def fetch(self) -> tuple[list[WorkOrderRecord], list[str]]:
        fm = self._cfg.field_map
        records: list[WorkOrderRecord] = []
        warnings: list[str] = []
        for obj in self.fetch_raw():
            ticket, name = _text(obj.get(fm["ticket"])), _text(obj.get(fm["name"]))
            if not ticket or not name:
                warnings.append(f"WO iTop #{obj.get('_key')} dilewati: ticket/nama kosong")
                continue
            status = (_text(obj.get(fm["status"])) or "open").lower()
            records.append(
                WorkOrderRecord(
                    ticket=ticket,
                    name=name,
                    description=_text(obj.get(fm["description"])),
                    agent=_text(obj.get(fm["agent"])),
                    team=_text(obj.get(fm["team"])),
                    status="closed" if status in self._cfg.closed_statuses else "open",
                    start_date=_to_date(obj.get(fm["start_date"])),
                    end_date=_to_date(obj.get(fm["end_date"])),
                    notes=_text(obj.get(fm["notes"])),
                    progress=_to_progress(obj.get(fm["progress"])),
                    external_id=str(obj["_key"]) if obj.get("_key") else None,
                    itop_log=_log_json(obj.get("log")),
                )
            )
        return records, warnings
