"""Laporan Team Performance: tiket incident iTop per periode, hanya agent di file pemetaan."""
import re
import time
from collections import Counter
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import ItopConfig
from app.models import IncidentOverride, ReportSummary
from app.services.exporter import load_staff_map
from app.services.sources import ItopSource, SourceError

BATCH_ORG = "DCU"  # Organization->Name untuk tiket Batch
FIELDS = ["ref", "title", "org_name", "agent_id_friendlyname", "start_date", "status", "solution", "sla_ttr_passed"]
TOP_N = 4

# Agent yang merangkap dua team: Surround Apps bila judul cocok kata kunci, selain itu RSIM
DUAL_AGENTS = {"ext hasto harpanto", "ext jagad kusumayudha"}
DUAL_DEFAULT, DUAL_KEYWORD_TEAM = "RSIM", "Surround Apps"
SURROUND_KEYWORDS = (
    r"bazaa?r",  # ebazaar, e-bazaar, bazaar, dan ejaan "bazar"
    r"espa[cz]e",
    r"pemindahan sales",
    r"penggabungan sales",
    r"supplier portal",
    r"\btams\b",
    r"\btms\b",
    r"lucky draw",
    r"\bpca\b",
    r"\b(?:st|pp|bz)\b",  # kode dokumen berdiri sendiri: ST, PP, BZ
    r"\b(?:st|pp|bz)\d+",  # ST328202607, PP123456, BZ369202608
    r"adjustment",
    r"unpause[d]?",
    r"penalty",
    r"create item",
)
SURROUND_RE = re.compile("|".join(SURROUND_KEYWORDS), re.I)

_CLEAN_RE = [
    re.compile(p, re.I) for p in (r"\binfo\s+module\b", r"\bmodule\b", r"\baborted\b", r"\blong\s+running\b")
]

# Template kolom solution (tiket Non Batch):
#   Error Kriteria: <isu> / Root Couse: <...> / Solution: <...>
# Selain template ini, isu dikosongkan.
_TEMPLATE_RE = re.compile(
    r"^\s*error\s+kriteria\s*:(?P<issue>.*?)\r?\n\s*root\s+c[ao]u?se\s*:.*?\r?\n\s*solution\s*:",
    re.I | re.S,
)
_WRONG_TICKET_RE = re.compile(r"salah\s+ticket|harusnya\s+request", re.I)

_CACHE: dict[tuple[date, date], tuple[float, list[dict]]] = {}
CACHE_TTL = 120  # detik; supaya edit team/judul tidak menarik ulang dari iTop


class IncidentError(Exception):
    pass


@dataclass
class Ticket:
    ref: str
    raw_title: str
    title: str  # label untuk laporan: Batch = judul bersih, Non Batch = Error Kriteria dari solution
    org: str
    batch: bool
    agent: str
    supervisor: str
    team: str
    auto_team: str
    start_date: str
    status: str
    team_edited: bool
    title_edited: bool
    solution: str  # isi kolom solution asli di iTop
    sla_ttr_passed: bool  # sla_ttr_passed = yes


def clean_batch_title(title: str) -> str:
    """Buang kata 'info module', 'module', 'aborted', 'long running' dari judul tiket Batch."""
    out = title
    for pattern in _CLEAN_RE:
        out = pattern.sub(" ", out)
    return re.sub(r"\s+", " ", out).strip(" -:,;")


def extract_issue(solution: str | None) -> str:
    """Ambil 'Error Kriteria' dari solution; kosong bila tidak sesuai template."""
    m = _TEMPLATE_RE.search(solution or "")
    if not m:
        return ""
    issue = re.sub(r"\s+", " ", m.group("issue")).strip()
    return "" if issue in {"", "-"} else issue


def auto_team(agent: str, title: str, team_map: dict[str, str]) -> str:
    key = agent.strip().lower()
    if key in DUAL_AGENTS:
        return DUAL_KEYWORD_TEAM if SURROUND_RE.search(title) else DUAL_DEFAULT
    return team_map.get(key, "")


def parse_month(value: str | None) -> date:
    """'YYYY-MM' -> tanggal 1 bulan itu."""
    m = re.fullmatch(r"(\d{4})-(\d{2})", (value or "").strip())
    if not m or not 1 <= int(m.group(2)) <= 12:
        raise IncidentError("Bulan harus berformat YYYY-MM")
    return date(int(m.group(1)), int(m.group(2)), 1)


def month_end(first: date) -> date:
    return (first.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)


def fetch_incidents(start: date, end: date) -> list[dict]:
    cached = _CACHE.get((start, end))
    if cached and time.time() - cached[0] < CACHE_TTL:
        return cached[1]
    try:
        cfg = ItopConfig.from_env()
    except ValueError as exc:
        raise IncidentError("ITOP_FIELD_MAP bukan JSON yang valid") from exc
    if cfg is None:
        raise IncidentError("iTop belum dikonfigurasi (isi ITOP_URL di .env)")
    oql = (
        f"SELECT Incident WHERE start_date >= '{start:%Y-%m-%d} 00:00:00' "
        f"AND start_date <= '{end:%Y-%m-%d} 23:59:59'"
    )
    src = ItopSource(cfg)
    with httpx.Client(verify=cfg.verify_ssl, timeout=60) as client:
        rows = src._query(client, oql, FIELDS, cls="Incident")
    _CACHE[(start, end)] = (time.time(), rows)
    return rows


def build_tickets(
    db: Session,
    rows: list[dict],
    team_map: dict[str, str],
    supervisors: dict[str, str] | None = None,
) -> list[Ticket]:
    overrides = {o.ref: o for o in db.scalars(select(IncidentOverride))}
    supervisors = supervisors or {}
    tickets: list[Ticket] = []
    for r in rows:
        agent = (r.get("agent_id_friendlyname") or "").strip()
        if agent.lower() not in team_map:  # hanya agent di file pemetaan
            continue
        raw = (r.get("title") or "").strip()
        org = (r.get("org_name") or "").strip()
        batch = org.upper() == BATCH_ORG
        ov = overrides.get(r.get("ref") or "")
        auto = auto_team(agent, raw, team_map)
        default_title = clean_batch_title(raw) if batch else extract_issue(r.get("solution"))
        tickets.append(
            Ticket(
                ref=r.get("ref") or "",
                raw_title=raw,
                title=ov.title if ov and ov.title else default_title,
                org=org,
                batch=batch,
                agent=agent,
                supervisor=supervisors.get(agent.lower(), ""),
                team=ov.team if ov and ov.team else auto,
                auto_team=auto,
                start_date=(r.get("start_date") or "")[:10],
                status=r.get("status") or "",
                team_edited=bool(ov and ov.team),
                title_edited=bool(ov and ov.title),
                solution=(r.get("solution") or "").strip(),
                sla_ttr_passed=str(r.get("sla_ttr_passed") or "").strip().lower() == "yes",
            )
        )
    tickets.sort(key=lambda t: (t.start_date, t.ref))
    return tickets


def _top(counter: Counter, n: int = TOP_N) -> list[dict]:
    items = counter.most_common()
    top = [{"label": k, "count": v} for k, v in items[:n]]
    rest = sum(v for _, v in items[n:])
    return top + ([{"label": "Lainnya", "count": rest}] if rest else [])


def _month_name(d: date) -> str:
    return d.strftime("%b %Y")


def _pct(cur: int, prev: int) -> int | None:
    return round((cur - prev) / prev * 100) if prev else None


def _change(cur: int, prev: int) -> str:
    p = _pct(cur, prev)
    word = "increased" if cur > prev else "decreased" if cur < prev else "remained flat"
    return f"{word} by {abs(p)}% ({prev} to {cur})" if p is not None and cur != prev else f"{word} ({prev} to {cur})"


def _share(n: int, total: int) -> str:
    return f"{round(n / total * 100)}%" if total else "0%"


def build_insights(prev: list[Ticket], cur: list[Ticket], prev_name: str, cur_name: str) -> list[str]:
    """Poin ringkasan otomatis dari data yang berulang muncul (bahasa Inggris seperti laporan)."""
    pb, cb = [t for t in prev if t.batch], [t for t in cur if t.batch]
    pn, cn = [t for t in prev if not t.batch], [t for t in cur if not t.batch]
    lines: list[str] = []

    if prev:
        lines.append(
            f"Batch incident tickets {_change(len(cb), len(pb))}, while non batch incident tickets "
            f"{_change(len(cn), len(pn))} compared to {prev_name}."
        )
    else:
        lines.append(f"{len(cb)} Batch and {len(cn)} Non Batch incident tickets were raised in {cur_name}.")

    # Non Batch: team pendorong perubahan
    if cn:
        teams_p, teams_c = Counter(t.team or "No team" for t in pn), Counter(t.team or "No team" for t in cn)
        sign = (len(cn) > len(pn)) - (len(cn) < len(pn))
        if prev and sign:
            team = max(teams_c.keys() | teams_p.keys(), key=lambda k: (teams_c[k] - teams_p[k]) * sign)
            delta = (teams_c[team] - teams_p[team]) * sign
            if delta > 0:
                p = _pct(teams_c[team], teams_p[team])
                lines.append(
                    f"The NON BATCH {'increase' if sign > 0 else 'decrease'} was primarily driven by {team} "
                    f"({teams_p[team]} to {teams_c[team]} tickets" + (f"; {p:+d}%" if p is not None else "") + ")."
                )
        else:
            team, n = teams_c.most_common(1)[0]
            lines.append(f"{team} handled the most NON BATCH tickets ({n} of {len(cn)}; {_share(n, len(cn))}).")

        # Non Batch: isu yang berulang (dari Error Kriteria)
        issues = Counter(t.title for t in cn if t.title)
        if issues:
            top = ", ".join(f"{k} ({n}, {_share(n, len(cn))})" for k, n in issues.most_common(3))
            lines.append(f"Most recurring NON BATCH issues: {top}.")
        lines.append(
            f"Error Kriteria is filled for {sum(1 for t in cn if t.title)} of {len(cn)} NON BATCH tickets."
        )

        # Tiket yang salah dibuat sebagai incident (seharusnya request)
        wc, wp = sum(bool(_WRONG_TICKET_RE.search(t.title)) for t in cn), sum(bool(_WRONG_TICKET_RE.search(t.title)) for t in pn)
        if wc or wp:
            lines.append(
                f"Tickets wrongly raised as incidents (should have been requests) "
                + (f"{_change(wc, wp)}." if prev else f"totaled {wc}.")
            )

    # SLA TTR yang terlewat
    sc, sp = sum(t.sla_ttr_passed for t in cur), sum(t.sla_ttr_passed for t in prev)
    if sc or sp:
        lines.append(
            f"Tickets that passed the SLA TTR {_change(sc, sp)}."
            if prev
            else f"{sc} tickets passed the SLA TTR."
        )

    # Batch: job yang berulang
    if cb:
        jobs = Counter(t.title for t in cb)
        top = ", ".join(f"{k} ({n}, {_share(n, len(cb))})" for k, n in jobs.most_common(3))
        repeat = sum(1 for n in jobs.values() if n >= 3)
        lines.append(
            f"Batch incidents involved {len(jobs)} distinct jobs; most recurring: {top}"
            + (f". {repeat} jobs recurred 3 times or more." if repeat else ".")
        )
        by_team = Counter(t.team or "No team" for t in cb).most_common(2)
        lines.append("Batch tickets were handled mainly by " + " and ".join(f"{k} ({n})" for k, n in by_team) + ".")
    return lines


def summarize(prev: list[Ticket], cur: list[Ticket], prev_first: date, cur_first: date) -> dict:
    """prev/cur = tiket bulan pembanding dan bulan saat ini (sudah difilter agent).

    Grafik membandingkan dua bulan itu; pie/tabel/ringkasan memakai bulan saat ini.
    """
    months = [
        {
            "month": f"{f.year}-{f.month:02d}",
            "batch": sum(t.batch for t in ts),
            "non_batch": sum(not t.batch for t in ts),
        }
        for f, ts in ((prev_first, prev), (cur_first, cur))
    ]
    batch = [t for t in cur if t.batch]
    non_batch = [t for t in cur if not t.batch]
    titles_b = Counter(t.title for t in batch if t.title)
    issues_n = Counter(t.title for t in non_batch if t.title)
    return {
        "months": months,
        "prev_month": _month_name(prev_first),
        "cur_month": _month_name(cur_first),
        # pie Batch hanya 4 teratas (seperti contoh laporan), tanpa irisan "Lainnya"
        "batch": {"total": len(batch), "pie": _top(titles_b)[:TOP_N], "top": _top(titles_b)[:TOP_N]},
        "non_batch": {
            "total": len(non_batch),
            "by_team": _top(Counter(t.team or "Tanpa team" for t in non_batch), 10),
            "top": _top(issues_n)[:TOP_N],  # dari Error Kriteria; tiket tanpa template tidak dihitung
            "no_issue": sum(1 for t in non_batch if not t.title),
        },
        "summary_auto": build_insights(prev, cur, _month_name(prev_first), _month_name(cur_first)),
    }


def _summary_key(prev: str, cur: str) -> str:
    return f"{prev}|{cur}"


def get_saved_summary(db: Session, prev: str, cur: str) -> str | None:
    row = db.get(ReportSummary, _summary_key(prev, cur))
    return row.text if row else None


def save_summary(db: Session, prev: str, cur: str, text: str | None) -> None:
    """Simpan ringkasan hasil edit; teks kosong = hapus (kembali ke ringkasan otomatis)."""
    key, text = _summary_key(prev, cur), (text or "").strip()
    row = db.get(ReportSummary, key)
    if not text:
        if row:
            db.delete(row)
    elif row:
        row.text = text
    else:
        db.add(ReportSummary(key=key, text=text))
    db.commit()


def team_performance(db: Session, prev: str, cur: str) -> dict:
    """Bandingkan dua bulan: `prev` (pembanding) dan `cur` (bulan laporan). Hanya dua bulan itu yang ditarik."""
    prev_first, cur_first = parse_month(prev), parse_month(cur)
    if prev_first == cur_first:
        raise IncidentError("Periode sebelumnya dan periode saat ini harus bulan yang berbeda")
    staff = load_staff_map()
    if not staff:
        raise IncidentError("File pemetaan 'Subordinate MDS Support Team.xlsm' tidak ditemukan/kosong")
    team_map = {k: v[0] for k, v in staff.items()}
    supervisors = {k: v[1] for k, v in staff.items()}
    try:
        per_month = [
            build_tickets(db, fetch_incidents(f, month_end(f)), team_map, supervisors)
            for f in (prev_first, cur_first)
        ]
    except SourceError as exc:
        raise IncidentError(str(exc)) from exc
    summary = summarize(per_month[0], per_month[1], prev_first, cur_first)
    prev_key, cur_key = f"{prev_first:%Y-%m}", f"{cur_first:%Y-%m}"
    # SLA TTR passed di paling atas, lalu tiket terbaru dulu
    tickets = sorted(per_month[0] + per_month[1], key=lambda t: (t.sla_ttr_passed, t.start_date, t.ref), reverse=True)
    return {
        "prev": prev_key,
        "cur": cur_key,
        "teams": sorted({*team_map.values(), DUAL_DEFAULT, DUAL_KEYWORD_TEAM}),
        "supervisors": sorted({s for s in supervisors.values() if s}),
        "total": len(tickets),
        "fetched_at": datetime.now().isoformat(timespec="seconds"),
        "tickets": [asdict(t) for t in tickets],
        "summary_saved": get_saved_summary(db, prev_key, cur_key),
        **summary,
    }


def set_override(db: Session, ref: str, team: str | None, title: str | None) -> None:
    """Simpan koreksi; nilai kosong = kembali ke otomatis. Baris dihapus bila keduanya kosong."""
    team, title = (team or "").strip() or None, (title or "").strip() or None
    ov = db.get(IncidentOverride, ref)
    if not team and not title:
        if ov:
            db.delete(ov)
    elif ov:
        ov.team, ov.title = team, title
    else:
        db.add(IncidentOverride(ref=ref, team=team, title=title))
    db.commit()
