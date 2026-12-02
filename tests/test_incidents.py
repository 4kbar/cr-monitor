from datetime import date

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app import models  # noqa: F401
from app.db import Base
from app.services import incidents as inc


@pytest.fixture()
def db():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with sessionmaker(bind=engine)() as session:
        yield session


def row(ref, title, org, agent, start):
    return {"ref": ref, "title": title, "org_name": org, "agent_id_friendlyname": agent,
            "start_date": start, "status": "closed"}


def test_clean_batch_title():
    assert inc.clean_batch_title("module MPP_CHECK_ITEMHOSPITAL aborted") == "MPP_CHECK_ITEMHOSPITAL"
    assert inc.clean_batch_title("MFP_D_START_LISTENERS Long Running") == "MFP_D_START_LISTENERS"
    assert inc.clean_batch_title("Info Module POST_X aborted") == "POST_X"


def test_dual_team_rule():
    m = {"ext hasto harpanto": "RSIM", "ext budi": "OFA"}
    assert inc.auto_team("EXT HASTO HARPANTO", "Bazar report tidak muncul", m) == "Surround Apps"
    assert inc.auto_team("EXT HASTO HARPANTO", "Error PO di RSIM", m) == "RSIM"
    assert inc.auto_team("EXT JAGAD KUSUMAYUDHA", "TMS tidak sinkron", {}) == "Surround Apps"
    for title in ("ST tidak bisa dibuat", "Approval PP belum muncul", "Selisih BZ369202608", "ST328202607 error",
                  "PP123456 pending", "BZ adjustment", "Brand Unpaused", "Brand kena penalty",
                  "Supplier tidak bisa Create item", "Penggabungan sales bazaar"):
        assert inc.auto_team("EXT JAGAD KUSUMAYUDHA", title, m) == "Surround Apps", title
    for title in ("Error PO di RSIM", "Test status", "Upload happy file"):  # 'st'/'pp' di dalam kata tidak dihitung
        assert inc.auto_team("EXT JAGAD KUSUMAYUDHA", title, m) == "RSIM", title
    assert inc.auto_team("EXT BUDI", "eBazaar error", m) == "OFA"  # bukan agent rangkap
    assert inc.auto_team("EXT LAIN", "x", m) == ""


def test_tickets_override_and_summary(db):
    rows = [
        row("I-1", "module A_JOB aborted", "DCU", "EXT BUDI", "2026-08-30 10:00:00"),
        row("I-2", "eBazaar report", "Toko 1", "EXT HASTO HARPANTO", "2026-09-02 10:00:00"),
        row("I-3", "lain", "Toko 2", "ORANG LUAR", "2026-09-02 10:00:00"),
    ]
    m = {"ext budi": "OFA", "ext hasto harpanto": "RSIM"}
    inc.set_override(db, "I-2", "RSIM", "Bazaar Report")
    ts = inc.build_tickets(db, rows, m)
    assert [t.ref for t in ts] == ["I-1", "I-2"]  # agent di luar pemetaan dibuang
    assert ts[0].batch and ts[0].title == "A_JOB" and ts[0].team == "OFA"
    assert ts[1].team == "RSIM" and ts[1].team_edited and ts[1].title == "Bazaar Report"
    # grafik hanya dua bulan yang dipilih: Agustus (pembanding) vs September (saat ini)
    prev_t = [t for t in ts if t.start_date.startswith("2026-08")]
    cur_t = [t for t in ts if t.start_date.startswith("2026-09")]
    s = inc.summarize(prev_t, cur_t, date(2026, 8, 1), date(2026, 9, 1))
    assert [(x["month"], x["batch"], x["non_batch"]) for x in s["months"]] == [("2026-08", 1, 0), ("2026-09", 0, 1)]
    assert s["prev_month"] == "Aug 2026" and s["cur_month"] == "Sep 2026"
    inc.set_override(db, "I-2", None, None)  # reset ke otomatis
    assert inc.build_tickets(db, rows, m)[1].team == "Surround Apps"


def test_extract_issue_from_solution_template():
    ok = "Error Kriteria: Bazaar Report\r\nRoot Couse: data sama\r\nSolution: -"
    assert inc.extract_issue(ok) == "Bazaar Report"
    assert inc.extract_issue("Error kriteria: Selisih SOH\r\nRoot cause: x\r\nSolution: cek") == "Selisih SOH"
    multi = "Error Kriteria: PO\r\nRoot Couse: a\r\n- b\r\n- c\r\nSolution: d"
    assert inc.extract_issue(multi) == "PO"
    assert inc.extract_issue("Error Kriteria : PO - RMS\r\nRoot Cause : x\r\nResolved : y") == ""  # bukan template
    assert inc.extract_issue("Error rkiteria: RTV\r\nRoot cause: x\r\nSolution: y") == ""
    assert inc.extract_issue("Error Kriteria: -\r\nRoot Couse: x\r\nSolution: y") == ""
    assert inc.extract_issue("") == "" and inc.extract_issue(None) == ""


def test_non_batch_label_from_solution_and_insights(db):
    tpl = "Error Kriteria: Bazaar Report\r\nRoot Couse: x\r\nSolution: y"
    rows = [
        dict(row("I-1", "judul a", "Toko", "EXT BUDI", "2026-08-10 10:00:00"), solution=tpl),
        dict(row("I-2", "judul b", "Toko", "EXT BUDI", "2026-09-02 10:00:00"), solution=tpl),
        dict(row("I-3", "judul c", "Toko", "EXT BUDI", "2026-09-03 10:00:00"), solution="bebas"),
        dict(row("I-4", "module J1 aborted", "DCU", "EXT BUDI", "2026-09-04 10:00:00"), solution=""),
    ]
    ts = inc.build_tickets(db, rows, {"ext budi": "OFA"}, {"ext budi": "SPV A"})
    assert [t.title for t in ts] == ["Bazaar Report", "Bazaar Report", "", "J1"]
    assert ts[0].supervisor == "SPV A"
    prev_t = [t for t in ts if t.start_date.startswith("2026-08")]
    cur_t = [t for t in ts if t.start_date.startswith("2026-09")]
    s = inc.summarize(prev_t, cur_t, date(2026, 8, 1), date(2026, 9, 1))
    assert s["non_batch"]["top"] == [{"label": "Bazaar Report", "count": 1}] and s["non_batch"]["no_issue"] == 1
    text = " ".join(s["summary_auto"])
    assert "compared to Aug 2026" in text and "Bazaar Report" in text and "J1" in text


def test_saved_summary_roundtrip(db):
    a, b = "2026-09", "2026-10"
    assert inc.get_saved_summary(db, a, b) is None
    inc.save_summary(db, a, b, "poin saya")
    assert inc.get_saved_summary(db, a, b) == "poin saya"
    inc.save_summary(db, a, b, "  ")  # kosong = reset
    assert inc.get_saved_summary(db, a, b) is None


def test_parse_month_dan_validasi():
    assert inc.parse_month("2026-10") == date(2026, 10, 1)
    assert inc.month_end(date(2026, 2, 1)) == date(2026, 2, 28)
    assert inc.month_end(date(2026, 12, 1)) == date(2026, 12, 31)
    for bad in ("", "2026-13", "10-2026", None):
        with pytest.raises(inc.IncidentError):
            inc.parse_month(bad)


def test_sla_ttr_dan_solution_asli(db):
    rows = [
        dict(row("I-1", "a", "Toko", "EXT BUDI", "2026-10-02 10:00:00"), solution="bebas", sla_ttr_passed="yes"),
        dict(row("I-2", "b", "Toko", "EXT BUDI", "2026-10-03 10:00:00"), solution="", sla_ttr_passed="no"),
    ]
    ts = inc.build_tickets(db, rows, {"ext budi": "OFA"})
    assert [(t.sla_ttr_passed, t.solution) for t in ts] == [(True, "bebas"), (False, "")]
    s = inc.summarize([], ts, date(2026, 9, 1), date(2026, 10, 1))
    assert any("1 tickets passed the SLA TTR" in x for x in s["summary_auto"])

