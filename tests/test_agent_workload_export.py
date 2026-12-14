import io
from datetime import date, datetime
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from openpyxl import load_workbook
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app import models  # noqa: F401
from app.db import Base
from app.routers.api import export_agent_workloads
from app.services import agent_workload_export


def ticket_row(ref, kind, agent="EXT A", status="assigned", start="2026-12-01"):
    return {
        "ref": ref,
        "title": f"Title {ref}",
        "org_name": "Org",
        "caller_id_friendlyname": "Caller Name",
        "agent_id_friendlyname": agent,
        "status": status,
        "start_date": start,
        "assignment_date": "2026-12-02 10:00:00",
        "end_date": "2026-12-03 10:00:00",
        "resolution_date": "2026-12-04 10:00:00",
        "priority": "2",
        "solution": "Fixed",
        "sla_ttr_passed": "yes" if kind == "Incident" else "no",
    }


@pytest.fixture()
def db(monkeypatch):
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, expire_on_commit=False)()
    session.info["itop_rows"] = []
    monkeypatch.setattr(
        agent_workload_export, "load_staff_users", lambda: {"ext a": "EXT A"}
    )
    monkeypatch.setattr(
        agent_workload_export, "load_staff_map", lambda: {"ext a": ("Support", "Lead")}
    )
    monkeypatch.setattr(
        agent_workload_export, "_fetch_ticket_rows",
        lambda start, end: session.info["itop_rows"],
    )
    yield session
    session.close()
    engine.dispose()


def test_export_has_three_sheets_and_requested_ticket_fields(db):
    db.info["itop_rows"].extend([
        ("Incident", ticket_row("INC-1", "Incident")),
        ("Request", ticket_row("REQ-1", "Request", status="pending")),
        ("Incident", ticket_row("INC-CLOSED", "Incident", status="resolved")),
    ])
    db.add(models.WorkOrder(
        source_key="wo:1", ticket="CR-1", name="Development", phase="DEV",
        description="Build", agent="EXT A", team="Support", status="open",
        start_date=date(2026, 12, 1), end_date=date(2026, 12, 8), notes="Note",
        progress=50, updated_at=datetime(2026, 12, 5, 10)))
    db.commit()

    content = agent_workload_export.build_workload_export(
        db, date(2026, 12, 1), date(2026, 12, 1)
    )
    workbook = load_workbook(io.BytesIO(content), data_only=False)

    assert workbook.sheetnames == ["Incident", "Request", "Work Order"]
    expected_ticket_headers = [
        "Ref", "Title", "Organization->Name", "Caller->Full name",
        "Agent->Full name", "Status", "Start date", "Assignment date", "End date",
        "Resolution date", "Priority", "Solution", "SLA ttr passed",
    ]
    assert [cell.value for cell in workbook["Incident"][1]] == expected_ticket_headers
    assert [cell.value for cell in workbook["Request"][1]] == expected_ticket_headers
    incident_values = [cell.value.date() if cell.is_date else cell.value for cell in workbook["Incident"][2]]
    assert incident_values == [
        "INC-1", "Title INC-1", "Org", "Caller Name", "EXT A", "assigned",
        date(2026, 12, 1), date(2026, 12, 2), date(2026, 12, 3),
        date(2026, 12, 4), "2", "Fixed", True,
    ]
    assert workbook["Request"][2][12].value is False
    assert workbook["Incident"].cell(3, 6).value == "resolved"
    assert [cell.value for cell in workbook["Work Order"][1]] == [
        "Team", "Agent->Full name", "Ticket->Ref", "Name", "Phase", "Description",
        "Status", "Start date", "End date", "Notes", "Progress (%)", "Updated at",
    ]
    assert workbook["Work Order"].max_row == 2


def test_export_filters_selected_period_and_subordinate_but_keeps_all_statuses(db):
    db.info["itop_rows"].extend([
        ("Incident", ticket_row("IN-RANGE", "Incident", start="2026-12-02")),
        ("Incident", ticket_row("OUTSIDE", "Incident", start="2026-11-30")),
        ("Request", ticket_row("OTHER", "Request", agent="EXT B", start="2026-12-02")),
        ("Request", ticket_row("CLOSED", "Request", status="resolved", start="2026-12-02")),
    ])
    db.add(models.WorkOrder(
        source_key="wo:2", ticket="CR-2", name="Closed", phase="DEV", agent="EXT A",
        status="closed", start_date=date(2026, 12, 2), progress=100))
    db.commit()
    workbook = load_workbook(io.BytesIO(agent_workload_export.build_workload_export(
        db, date(2026, 12, 1), date(2026, 12, 3)
    )))

    assert [workbook["Incident"].cell(row, 1).value for row in range(2, workbook["Incident"].max_row + 1)] == ["IN-RANGE"]
    assert workbook["Request"].max_row == 2
    assert workbook["Request"].cell(2, 1).value == "CLOSED"
    assert workbook["Work Order"].max_row == 2
    assert workbook["Work Order"].cell(2, 7).value == "closed"


def test_live_ticket_fetch_uses_bounded_oql_and_does_not_filter_status(monkeypatch):
    calls = []

    class FakeSource:
        def __init__(self, config):
            self.config = config

        def _query(self, client, oql, fields, cls):
            calls.append((oql, fields, cls))
            return []

    class FakeClient:
        def __init__(self, **kwargs):
            self.kwargs = kwargs

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    monkeypatch.setattr(agent_workload_export.ItopConfig, "from_env", lambda: SimpleNamespace(verify_ssl=True))
    monkeypatch.setattr(agent_workload_export, "ItopSource", FakeSource)
    monkeypatch.setattr(agent_workload_export.httpx, "Client", FakeClient)

    rows = agent_workload_export._fetch_ticket_rows(date(2026, 12, 1), date(2026, 12, 31))

    assert rows == []
    assert [call[2] for call in calls] == ["Incident", "UserRequest"]
    assert all("start_date >= '2026-12-01 00:00:00'" in call[0] for call in calls)
    assert all("start_date <= '2026-12-31 23:59:59'" in call[0] for call in calls)
    assert all("status" not in call[0].lower() for call in calls)


def test_export_fails_closed_if_subordinate_list_is_unavailable(db, monkeypatch):
    monkeypatch.setattr(agent_workload_export, "load_staff_users", lambda: None)

    with pytest.raises(agent_workload_export.WorkloadExportError, match="pemetaan"):
        agent_workload_export.build_workload_export(db, date(2026, 12, 1), date(2026, 12, 2))


def test_export_rejects_reversed_date_range(db):
    with pytest.raises(agent_workload_export.WorkloadExportError, match="Tanggal mulai"):
        agent_workload_export.build_workload_export(db, date(2026, 12, 3), date(2026, 12, 1))


def test_export_route_returns_downloadable_xlsx(db):
    response = export_agent_workloads(date(2026, 12, 1), date(2026, 12, 3), db)

    assert response.media_type == "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    assert response.headers["content-disposition"] == 'attachment; filename="Workload_Agen_20261201_20261203.xlsx"'
    assert response.body[:2] == b"PK"


def test_export_route_maps_invalid_range_to_400(db):
    with pytest.raises(HTTPException) as error:
        export_agent_workloads(date(2026, 12, 3), date(2026, 12, 1), db)

    assert error.value.status_code == 400


def test_export_treats_external_formula_text_as_literal(db):
    row = ticket_row("INC-FORMULA", "Incident")
    row["caller_id_friendlyname"] = "=1+1"
    db.info["itop_rows"].append(("Incident", row))

    workbook = load_workbook(io.BytesIO(agent_workload_export.build_workload_export(
        db, date(2026, 12, 1), date(2026, 12, 1)
    )), data_only=False)

    assert workbook["Incident"].cell(2, 4).value == "'=1+1"
    assert workbook["Incident"].cell(2, 4).data_type == "s"
