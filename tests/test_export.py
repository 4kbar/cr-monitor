import io
from datetime import date

from openpyxl import load_workbook
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app import models
from app.db import Base
from app.services.exporter import HEADERS, build_workbook


def test_export_matches_listing_format(monkeypatch):
    monkeypatch.setattr("app.services.exporter.load_staff_users", lambda: {"ext a": "EXT A"})
    monkeypatch.setattr("app.services.exporter.load_team_map", lambda: None)
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    db.add(models.WorkOrder(
        source_key="itop:1", ticket="C-1", name="Development", phase="DEV", description="Desc",
        agent="EXT A", team="RMS", status="open", start_date=date(2026, 11, 1),
        end_date=date(2026, 11, 5), notes="catatan", progress=20.0))
    db.commit()

    wb = load_workbook(io.BytesIO(build_workbook(db, date(2026, 11, 3))))
    ws = wb.active
    assert ws.title == "3 Nov 26 (Updated)"
    assert [c.value for c in ws[1]] == HEADERS
    row = [c.value for c in ws[2]]
    assert row[1:4] == ["EXT A", "C-1", "Development"]
    assert row[8] is None and row[9] == "catatan" and row[10] == 0.2
    assert ws["G2"].value.date() == date(2026, 11, 1)
