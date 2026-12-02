import io
from datetime import date

import pytest
from openpyxl import Workbook
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app import models  # noqa: F401
from app.db import Base
from app.schemas import WorkOrderUpdate
from app.services import cr_service
from app.services.importer import merge_records
from app.services.phases import classify_phase
from app.services.sources import ExcelSource, SourceError

HEADER = ["Team", "Agent->Full name", "Ticket->Ref", "Name", "Description", "Status",
          "Start date", "End date", "Plan Before", "Notes", "Progress (%)"]


def make_xlsx(rows: list[list]) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.append(HEADER)
    for r in rows:
        ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def row(ticket, name, status="open", start=date(2026, 11, 1), end=date(2026, 11, 5),
        notes=None, progress=None, agent="EXT A"):
    return [None, agent, ticket, name, f"Desc {ticket}", status, start, end, None, notes, progress]


@pytest.fixture()
def db(monkeypatch):
    # Test harus lepas dari isi workbook subordinate di data/.
    monkeypatch.setattr("app.services.exporter.load_staff_users", lambda: {"ext a": "EXT A", "ext b": "EXT B"})
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, expire_on_commit=False)()
    yield session
    session.close()


@pytest.mark.parametrize("name,expected", [
    ("FSD Rev.1", "FSD"), ("TSD", "TSD"), ("RDD", "RDD"), ("Development RMS", "DEV"),
    ("3rd Development eSpace", "DEV"), ("SIT rms - Espace", "SIT"), ("UAT v.1", "UAT"),
    ("Deployment BIP", "DEPLOY"), ("QA Preparation", "QAP"), ("QA Execute", "QAE"), ("QA RMS", "QAE"), ("QA", "QAE"), ("2nd QA Preparation eSpace", "QAP"), ("QC Execution", "QC"), ("QC SP", "QC"), ("User Guide", "OTHER"),
    ("Re-development RMS", "DEV"), ("Development ke 2", "DEV"), ("Fixing CR", "DEV"), ("Bug fixing", "DEV"),
    ("Position", "OTHER"),  # "sit" di dalam kata tidak boleh dianggap SIT
])
def test_classify_phase(name, expected):
    assert classify_phase(name) == expected


def test_excel_progress_and_missing_column():
    rec, _ = ExcelSource(make_xlsx([row("C-1", "Development", progress=0.2)])).fetch()
    assert rec[0].progress == 20.0
    wb = Workbook()
    wb.active.append(["Foo"])
    buf = io.BytesIO()
    wb.save(buf)
    with pytest.raises(SourceError):
        ExcelSource(buf.getvalue()).fetch()
    with pytest.raises(SourceError):
        ExcelSource(b"bukan excel").fetch()


def test_merge_keeps_local_notes_and_closed(db):
    merge_records(db, ExcelSource(make_xlsx([row("C-1", "Development", notes="dari excel")])))
    wo = cr_service.list_crs(db) and db.query(models.WorkOrder).one()
    cr_service.update_work_order(db, wo.id, WorkOrderUpdate(notes="catatan saya", status="closed"))

    result = merge_records(db, ExcelSource(make_xlsx(
        [row("C-1", "Development", notes="excel baru", end=date(2026, 11, 9))])))
    assert (result.created, result.updated) == (0, 1)
    wo = db.query(models.WorkOrder).one()
    assert wo.notes == "catatan saya"          # tidak ditimpa
    assert wo.status == "closed"               # tidak dibuka lagi
    assert wo.progress == 100.0
    assert wo.end_date == date(2026, 11, 9)    # tanggal ikut sumber

    again = merge_records(db, ExcelSource(make_xlsx(
        [row("C-1", "Development", notes="excel baru", end=date(2026, 11, 9))])))
    assert again.unchanged == 1


def test_duplicate_names_not_overwritten(db):
    merge_records(db, ExcelSource(make_xlsx([row("C-1", "UAT"), row("C-1", "UAT")])))
    assert db.query(models.WorkOrder).count() == 2


def test_current_phase_overdue_and_close(db):
    merge_records(db, ExcelSource(make_xlsx([
        row("C-1", "FSD", status="closed"),
        row("C-1", "Development", end=date(2026, 10, 1)),
        row("C-1", "UAT"),
        row("C-1", "Deployment"),
    ])))
    today = date(2026, 11, 3)
    cr = cr_service.get_cr(db, "C-1", today)
    assert cr.current_phase == "DEV"
    assert cr.overdue is True
    states = {p.phase: p.state for p in cr.phases}
    assert states == {"FSD": "done", "TSD": "none", "RDD": "none", "DEV": "current",
                      "QAP": "none", "QAE": "none", "QC": "none", "SIT": "none", "UAT": "pending", "DEPLOY": "pending"}

    for w in cr.work_orders:
        cr_service.update_work_order(db, w.id, WorkOrderUpdate(status="closed"))
    cr = cr_service.get_cr(db, "C-1", today)
    assert cr.current_phase == "PIR" and cr.overdue is False
    assert cr_service.get_cr(db, "tidak-ada") is None


def test_update_missing_wo(db):
    with pytest.raises(cr_service.WorkOrderNotFound):
        cr_service.update_work_order(db, 999, WorkOrderUpdate(progress=10))


def test_qa_parallel_dan_qc_setelah_development(db):
    merge_records(db, ExcelSource(make_xlsx([
        row("C-2", "Development"), row("C-2", "QA Preparation"),
        row("C-2", "QC Execution"), row("C-2", "UAT"),
    ])))
    today = date(2026, 11, 3)
    cr = cr_service.get_cr(db, "C-2", today)
    states = {p.phase: p.state for p in cr.phases}
    assert cr.current_phase == "DEV"
    assert states["QAP"] == "current" and states["QC"] == "pending"
    ids = {w.name: w.id for w in cr.work_orders}
    assert {w.phase for w in cr.work_orders if w.name != "UAT"} == {"DEV", "QAP", "QC"}
    cr_service.update_work_order(db, ids["Development"], WorkOrderUpdate(status="closed"))
    assert cr_service.get_cr(db, "C-2", today).current_phase == "QAP"
    for n in ("QC Execution", "UAT"):
        cr_service.update_work_order(db, ids[n], WorkOrderUpdate(status="closed"))
    assert cr_service.get_cr(db, "C-2", today).current_phase == "QAP"


def test_update_menyimpan_riwayat(db):
    merge_records(db, ExcelSource(make_xlsx([row("C-1", "Development")])))
    wo = db.query(models.WorkOrder).one()
    cr_service.update_work_order(db, wo.id, WorkOrderUpdate(notes="mulai", progress=20))
    cr_service.update_work_order(db, wo.id, WorkOrderUpdate(progress=20))  # tidak berubah -> tanpa log
    cr_service.update_work_order(db, wo.id, WorkOrderUpdate(progress=50))
    logs = cr_service.get_cr(db, "C-1").work_orders[0].logs
    assert [(g.progress, g.notes) for g in logs] == [(50, None), (20, "mulai")]  # terbaru dulu


def test_cr_tanpa_agent_ext_tidak_ditampilkan(db):
    merge_records(db, ExcelSource(make_xlsx([
        row("C-1", "Development", agent="EXT A"),
        row("C-2", "Development", agent="BUDI"),
        row("C-3", "FSD", agent="BUDI"), row("C-3", "TSD", agent="EXT B"),
    ])))
    assert [c.ticket for c in cr_service.list_crs(db)] == ["C-1", "C-3"]


def test_edit_dan_hapus_riwayat_menyinkronkan_wo(db):
    from app.schemas import WoLogUpdate

    merge_records(db, ExcelSource(make_xlsx([row("C-1", "Development")])))
    wo = db.query(models.WorkOrder).one()
    cr_service.update_work_order(db, wo.id, WorkOrderUpdate(notes="a", progress=20))
    cr_service.update_work_order(db, wo.id, WorkOrderUpdate(notes="b", progress=50))
    first, last = sorted(db.query(models.WoLog).all(), key=lambda g: g.id)

    out = cr_service.update_log(db, last.id, WoLogUpdate(notes="b2", progress=60))
    assert (out.notes, out.progress) == ("b2", 60)
    out = cr_service.delete_log(db, last.id)
    assert (out.notes, out.progress, len(out.logs)) == ("a", 20, 1)
    out = cr_service.delete_log(db, first.id)
    assert (out.notes, out.progress, out.logs) == (None, 0.0, [])
    with pytest.raises(cr_service.LogNotFound):
        cr_service.delete_log(db, first.id)


def test_working_days_overdue():
    from datetime import date

    wd = cr_service.working_days_overdue
    assert wd(date(2026, 11, 6), date(2026, 11, 10)) == 2     # Jum -> Sel: Sen, Sel
    assert wd(date(2026, 11, 6), date(2026, 11, 8)) == 0      # Jum -> Min: hanya akhir pekan
    assert wd(date(2026, 11, 2), date(2026, 11, 3)) == 1
    assert wd(date(2026, 11, 2), date(2026, 11, 16)) == 10    # dua minggu penuh
    assert wd(date(2026, 11, 3), date(2026, 11, 3)) == 0 and wd(None, date(2026, 11, 3)) == 0


def test_overdue_days_di_wo_phase_dan_cr(db):
    merge_records(db, ExcelSource(make_xlsx([
        row("C-9", "FSD", end=date(2026, 11, 2)), row("C-9", "TSD", end=date(2026, 11, 20)),
    ])))
    cr = cr_service.get_cr(db, "C-9", date(2026, 11, 4))   # Rabu; deadline FSD Senin 2 Nov
    phases = {p.phase: p for p in cr.phases}
    assert phases["FSD"].overdue_days == 2 and phases["TSD"].overdue_days == 0
    assert cr.overdue_days == 2
    assert {w.name: w.overdue_days for w in cr.work_orders} == {"FSD": 2, "TSD": 0}


def test_migrasi_fase_qa_lama(db):
    from sqlalchemy import text

    merge_records(db, ExcelSource(make_xlsx([row("C-8", "QA Preparation"), row("C-8", "QA RMS")])))
    db.execute(text("UPDATE work_orders SET phase = 'QA'"))  # kondisi database lama
    db.commit()
    from app import db as dbmod

    class _E:  # engine uji: pakai koneksi sesi yang sama
        pass

    dbmod.engine, orig = db.get_bind(), dbmod.engine
    try:
        dbmod._migrate_qa_phase()
    finally:
        dbmod.engine = orig
    db.expire_all()
    assert {w.name: w.phase for w in db.query(models.WorkOrder)} == {"QA Preparation": "QAP", "QA RMS": "QAE"}
