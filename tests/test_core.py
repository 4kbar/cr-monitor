import io
from datetime import date

import pytest
from openpyxl import Workbook
from sqlalchemy import create_engine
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
def db():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, expire_on_commit=False)()
    yield session
    session.close()


@pytest.mark.parametrize("name,expected", [
    ("FSD Rev.1", "FSD"), ("TSD", "TSD"), ("RDD", "RDD"), ("Development RMS", "DEV"),
    ("3rd Development eSpace", "DEV"), ("SIT rms - Espace", "SIT"), ("UAT v.1", "UAT"),
    ("Deployment BIP", "DEPLOY"), ("QA Preparation", "QA"), ("QC Execution", "QC"), ("QC SP", "QC"), ("User Guide", "OTHER"),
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
                      "QA": "none", "QC": "none", "SIT": "none", "UAT": "pending", "DEPLOY": "pending"}

    for w in cr.work_orders:
        cr_service.update_work_order(db, w.id, WorkOrderUpdate(status="closed"))
    cr = cr_service.get_cr(db, "C-1", today)
    assert cr.current_phase == "PIR" and cr.overdue is False
    assert cr_service.get_cr(db, "tidak-ada") is None


def test_update_missing_wo(db):
    with pytest.raises(cr_service.WorkOrderNotFound):
        cr_service.update_work_order(db, 999, WorkOrderUpdate(progress=10))


def test_qa_parallel_and_qc_after_dev(db):
    merge_records(db, ExcelSource(make_xlsx([
        row("C-2", "Development"), row("C-2", "QA Preparation"),
        row("C-2", "QC Execution"), row("C-2", "UAT"),
    ])))
    today = date(2026, 11, 3)
    cr = cr_service.get_cr(db, "C-2", today)
    states = {p.phase: p.state for p in cr.phases}
    assert cr.current_phase == "DEV"
    assert states["QA"] == "current" and states["QC"] == "pending"   # QA paralel dengan DEV
    ids = {w.name: w.id for w in cr.work_orders}
    cr_service.update_work_order(db, ids["Development"], WorkOrderUpdate(status="closed"))
    assert cr_service.get_cr(db, "C-2", today).current_phase == "QC"  # QC setelah DEV
    for n in ("QC Execution", "UAT"):
        cr_service.update_work_order(db, ids[n], WorkOrderUpdate(status="closed"))
    assert cr_service.get_cr(db, "C-2", today).current_phase == "QA"  # tinggal QA
