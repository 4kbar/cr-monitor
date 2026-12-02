"""Improvement Suggestion: CR (iTop class Change) berstatus closed pada bulan terpilih.

Tiap CR dibuat satu draf kalimat: "<Judul>, <tujuan dari description>. Requested by <organisasi caller>".
Draf bisa diedit pengguna (disimpan per bulan) sebelum dicetak ke PDF.
"""
import html
import re
import time
from dataclasses import asdict, dataclass

import httpx
from sqlalchemy.orm import Session

from app.config import ItopConfig
from app.models import ReportSummary
from app.services.incidents import IncidentError, month_end, parse_month
from app.services.sources import ItopSource, SourceError

FIELDS = ["ref", "title", "org_name", "description", "close_date"]
MAX_DESC = 220
CACHE_TTL = 120
_CACHE: dict[str, tuple[float, list[dict]]] = {}

_TAG = re.compile(r"<[^>]+>")
_TITLE_PREFIX = re.compile(r"^\s*(?:FX|FS|CR)\s*[-:]\s*", re.I)
# label bagian template description yang tidak perlu ikut dibaca sebagai tujuan
_LABELS = re.compile(
    r"^(?:description|deskripsi|issue\s*/\s*current condition|current condition|background|latar belakang|root cause|"
    r"problem|requirement|objective|tujuan)\s*[:\-]?\s*", re.I)


@dataclass
class Item:
    ref: str
    title: str
    org: str
    purpose: str
    text: str


def clean_html(raw: str | None) -> str:
    # description iTop kadang ter-encode dua kali (&amp;lt;p&amp;gt;): unescape, buang tag, unescape lagi
    text = html.unescape(_TAG.sub(" ", html.unescape(raw or ""))).replace("\xa0", " ")
    return re.sub(r"\s+", " ", text).strip()


def clean_title(title: str | None) -> str:
    return _TITLE_PREFIX.sub("", (title or "").strip()).strip()


def purpose_of(description: str | None, limit: int = MAX_DESC) -> str:
    """Ambil tujuan CR dari awal description: buang label template, potong di batas kalimat."""
    text = clean_html(description)
    prev = None
    while prev != text:  # label bisa berurutan ("Description Current Condition ...")
        prev, text = text, _LABELS.sub("", text)
    if len(text) <= limit:
        return text.rstrip(" .")
    cut = text[:limit]
    end = max(cut.rfind(". "), cut.rfind("; "))
    if end >= limit // 2:
        return cut[:end].rstrip(" .;")
    return cut[: cut.rfind(" ")].rstrip(" ,.;:") + "…"


def compose(title: str, purpose: str, org: str) -> str:
    head = clean_title(title)
    if purpose and purpose.lower().rstrip(" .") != head.lower().rstrip(" ."):
        head += ", " + purpose
    return f"{head}. Requested by {org}" if org else head + "."


def fetch_closed_changes(first, last) -> list[dict]:
    key = f"{first:%Y-%m}"
    cached = _CACHE.get(key)
    if cached and time.time() - cached[0] < CACHE_TTL:
        return cached[1]
    try:
        cfg = ItopConfig.from_env()
    except ValueError as exc:
        raise IncidentError("ITOP_FIELD_MAP bukan JSON yang valid") from exc
    if cfg is None:
        raise IncidentError("iTop belum dikonfigurasi (isi ITOP_URL di .env)")
    oql = (f"SELECT Change WHERE status = 'closed' AND close_date >= '{first:%Y-%m-%d} 00:00:00' "
           f"AND close_date <= '{last:%Y-%m-%d} 23:59:59'")
    try:
        with httpx.Client(verify=cfg.verify_ssl, timeout=60) as client:
            rows = ItopSource(cfg)._query(client, oql, FIELDS, cls="Change")
    except SourceError as exc:
        raise IncidentError(str(exc)) from exc
    _CACHE[key] = (time.time(), rows)
    return rows


def build_items(rows: list[dict]) -> list[Item]:
    items = []
    for r in sorted(rows, key=lambda r: r.get("close_date") or "", reverse=True):
        purpose, org = purpose_of(r.get("description")), (r.get("org_name") or "").strip()
        items.append(Item(r.get("ref") or "", clean_title(r.get("title")), org, purpose,
                          compose(r.get("title") or "", purpose, org)))
    return items


def _key(month: str) -> str:
    return f"imp|{month}"


def get_improvements(db: Session, month: str) -> dict:
    first = parse_month(month)
    items = build_items(fetch_closed_changes(first, month_end(first)))
    row = db.get(ReportSummary, _key(month))
    return {
        "month": month,
        "items": [asdict(i) for i in items],
        "auto": "\n".join(i.text for i in items),
        "saved": row.text if row else None,
    }


def save_improvements(db: Session, month: str, text: str | None) -> None:
    """Simpan hasil edit; teks kosong = hapus (kembali ke draf otomatis)."""
    parse_month(month)
    key, text = _key(month), (text or "").strip()
    row = db.get(ReportSummary, key)
    if not text:
        if row:
            db.delete(row)
    elif row:
        row.text = text
    else:
        db.add(ReportSummary(key=key, text=text))
    db.commit()
