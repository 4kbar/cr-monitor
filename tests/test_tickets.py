import json
from datetime import date, datetime, timedelta

import httpx
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app import models  # noqa: F401
from app.db import Base
from app.services import cr_service, incident_requests, tickets

STAFF = {"ext a": ("RMS", "Sup A"), "ext b": ("SA", "Sup B")}


@pytest.fixture()
def db(monkeypatch):
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, expire_on_commit=False)()
    monkeypatch.setattr("app.services.exporter.load_staff_users", lambda: {k: k.upper() for k in STAFF})
    yield session
    session.close()


def ticket_obj(ref, kind, agent="EXT A", status="assigned", assignment="2026-11-05", ttr="2026-12-01",
               problem=None):
    fields = {
        "ref": ref, "title": f"Title {ref}", "org_name": "Org", "caller_id_friendlyname": "Caller Name",
        "agent_id_friendlyname": agent,
        "start_date": "2026-11-01 00:00:00", "assignment_date": f"{assignment} 00:00:00",
        "end_date": "2026-11-12 00:00:00", "resolution_date": "2026-11-11 00:00:00",
        "ttr_escalation_deadline": f"{ttr} 00:00:00", "priority": "2", "status": status,
        "solution": "Resolved as requested", "sla_ttr_passed": "no", "description": "<p>Desc</p>",
        "parent_problem_id": "77" if problem else "0", "parent_problem_id_friendlyname": problem or "",
        "public_log": {"entries": [
            {"date": "2026-11-06 09:00:00", "user_login": "EXT A", "message": "<p>Public update</p>"},
            {"date": "2026-11-07 10:00:00", "user_login": "EXT A", "message": "<p>Public follow up</p>"}]},
        "private_log": {"entries": [
            {"date": "2026-11-06 11:00:00", "user_login": "EXT A", "message": "<p>Private note</p>"}]},
    }
    if kind == "Incident":
        fields["sla_ttr_passed"] = "yes"
    klass = "Incident" if kind == "Incident" else "UserRequest"
    return {"key": f"{klass}::{ref}", "fields": fields}


def make_client(rows, queries=None):
    def handler(request: httpx.Request) -> httpx.Response:
        form = dict(x.split("=", 1) for x in request.content.decode().split("&"))
        payload = json.loads(httpx.QueryParams("a=" + form["json_data"])["a"])
        if queries is not None:
            queries.append(payload["key"])
        klass = payload["class"]
        picked = [r for r in rows if r["key"].startswith(klass + "::")]
        return httpx.Response(200, json={"code": 0, "objects": {r["key"]: r for r in picked}})
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_sync_snapshot_keeps_routine_sync_limited_to_active_subordinates(db, monkeypatch):
    monkeypatch.setenv("ITOP_URL", "https://itop.test")
    monkeypatch.setenv("ITOP_USER", "u")
    monkeypatch.setenv("ITOP_PASSWORD", "p")
    monkeypatch.setattr(tickets, "load_staff_map", lambda: STAFF)

    rows = [
        ticket_obj("I-1", "Incident", problem="P-000077"),
        ticket_obj("R-1", "Request", ttr="2026-11-02"),
        ticket_obj("I-2", "Incident", agent="EXT Z"),        # bukan staff -> diabaikan
        ticket_obj("R-2", "Request", status="resolved"),     # histori diambil terpisah saat ekspor
    ]
    queries = []
    assert tickets.sync_snapshot(db, make_client(rows, queries)) == 2
    assert len(queries) == 2
    assert all("status IN ('assigned', 'pending')" in oql for oql in queries)
    stored = {r.ref: r for r in db.query(tickets.TicketSnapshot)}
    assert set(stored) == {"I-1", "R-1"}
    assert stored["I-1"].type == "Incident" and stored["I-1"].team == "RMS"
    assert stored["I-1"].assignment_date == date(2026, 11, 5)
    assert stored["I-1"].sla_ttr_passed is True
    assert stored["I-1"].caller == "Caller Name"
    assert stored["I-1"].end_date == date(2026, 11, 12)
    assert stored["I-1"].resolution_date == date(2026, 11, 11)
    assert stored["I-1"].solution == "Resolved as requested"
    assert "Public follow up" in stored["I-1"].public_log and "Private note" in stored["I-1"].private_log
    assert stored["R-1"].sla_ttr_passed is False
    assert stored["I-1"].problem_ref == "P-000077" and stored["R-1"].problem_ref is None
    assert "parent_problem_id_friendlyname" in tickets.INCIDENT_FIELDS
    assert "parent_problem_id_friendlyname" in tickets.REQUEST_FIELDS
    assert db.get(models.SyncMeta, "tickets") is not None

    # Sync berikutnya mengganti snapshot (mirror), bukan menambah.
    assert tickets.sync_snapshot(db, make_client([ticket_obj("I-9", "Incident")])) == 1
    assert [r.ref for r in db.query(tickets.TicketSnapshot)] == ["I-9"]


def test_problem_ref_ignores_empty_parent():
    assert tickets._problem_ref({"parent_problem_id": "0", "parent_problem_id_friendlyname": ""}) is None
    assert tickets._problem_ref({}) is None
    assert tickets._problem_ref({"parent_problem_id": "12", "parent_problem_id_friendlyname": " P-12 "}) == "P-12"
    assert tickets._problem_ref({"parent_problem_id": 12, "parent_problem_id_friendlyname": None}) is None


def test_dump_log_raw_html_becomes_single_entry():
    dumped = tickets._dump_log("<p>catatan html</p>")
    assert tickets._logs(dumped) == [{"date": None, "user": None, "message": "<p>catatan html</p>"}]
    assert tickets._dump_log({"entries": []}) == '{"entries": []}' and tickets._dump_log(None) is None


def test_detail_returns_snapshot_and_404(db):
    logs = json.dumps({"entries": [
        {"date": "2026-11-10 08:00:00", "user_login": "EXT A", "message": "<p>Log lama</p>"},
        {"date": "2026-11-12 09:30:00", "user_login": "EXT B", "message": "<p>Log baru</p>"}]})
    db.add(models.TicketSnapshot(
        ref="R-1", type="Request", title="Akses", agent="EXT A", status="pending",
        priority="3", organization="Org", start_date=date(2026, 11, 1),
        assignment_date=date(2026, 11, 2), ttr_deadline=date(2026, 11, 9),
        sla_ttr_passed=False, description="Desc", public_log=logs, private_log=logs,
        synced_at=datetime(2026, 11, 20, 8, 30)))
    db.commit()
    out = tickets.detail(db, "R-1")
    assert out["type"] == "Request" and out["assignment_date"] == "2026-11-02"
    assert out["delay_days"] == 18
    assert out["ttr_deadline"] == "2026-11-09" and out["sla_ttr_passed"] is False
    assert [g["message"] for g in out["public_logs"]] == ["<p>Log baru</p>", "<p>Log lama</p>"]
    assert out["private_logs"] == out["public_logs"]
    assert out["synced_at"].startswith("2026-11-20T08:30")
    with pytest.raises(tickets.TicketSyncError, match="tidak ditemukan"):
        tickets.detail(db, "tidak-ada")


def test_agent_workloads_tickets_clash_and_ttr(db):
    db.add(models.WorkOrder(
        source_key="itop:1", ticket="C-1", name="Development", phase="DEV",
        agent="EXT A", team="RMS", status="open",
        start_date=date(2026, 11, 1), end_date=date(2026, 11, 10), progress=40.0))
    db.add_all([
        models.TicketSnapshot(
            ref="I-1", type="Incident", title="Jaringan down", agent="EXT A", team="RMS",
            status="assigned", priority="1", assignment_date=date(2026, 11, 5),
            ttr_deadline=date(2026, 11, 6), synced_at=datetime.now()),
        models.TicketSnapshot(
            ref="R-1", type="Request", title="Akses aplikasi", agent="EXT A", team="RMS",
            status="pending", priority="3", assignment_date=date(2026, 11, 8),
            ttr_deadline=date.today() + timedelta(days=30), synced_at=datetime.now()),
        models.TicketSnapshot(
            ref="I-CLOSED", type="Incident", title="Selesai", agent="EXT A", team="RMS",
            status="resolved", start_date=date(2026, 11, 4), synced_at=datetime.now()),
        models.TicketSnapshot(  # agent tanpa WO open tetap tampil
            ref="I-2", type="Incident", title="Printer", agent="EXT B", team="SA",
            status="assigned", assignment_date=date(2026, 11, 3),
            ttr_deadline=date(2026, 11, 4), synced_at=datetime.now()),
    ])
    db.commit()

    today = date.today().isoformat()
    rows = {r["agent"]: r for r in cr_service.agent_workloads(db)}
    a = rows["EXT A"]
    assert a["open_count"] == 1 and len(a["crs"]) == 1 and len(a["tickets"]) == 2
    assert a["ticket_counts"] == {"incident": 1, "request": 1}
    by_ref = {t["ref"]: t for t in a["tickets"]}
    assert set(by_ref) == {"I-1", "R-1"}  # snapshot all status, Gantt tetap tiket aktif saja
    assert by_ref["I-1"]["gantt_start"] == "2026-11-05" and by_ref["I-1"]["gantt_end"] == today
    assert by_ref["I-1"]["delay_days"] == (date.today() - date(2026, 11, 5)).days
    assert by_ref["I-1"]["clash"] is True and a["crs"][0]["clash"] is True   # CR vs tiket
    assert by_ref["I-1"]["ttr_overdue"] is True and by_ref["R-1"]["ttr_overdue"] is False
    assert by_ref["R-1"]["clash"] is True                                    # tiket vs tiket

    b = rows["EXT B"]
    assert b["open_count"] == 0 and b["crs"] == [] and [t["ref"] for t in b["tickets"]] == ["I-2"]


def test_monitoring_reads_latest_snapshot(db, monkeypatch):
    monkeypatch.setattr(incident_requests, "load_staff_map", lambda: STAFF)
    monkeypatch.setattr(incident_requests, "load_staff_users", lambda: {k: k.upper() for k in STAFF})
    assert incident_requests.monitoring_data(db)["synced_at"] is None  # tanpa snapshot & tanpa iTop

    synced = datetime(2026, 11, 20, 9, 0)
    db.add_all([
        models.TicketSnapshot(
            ref="I-1", type="Incident", title="Jaringan", agent="EXT A", team="RMS",
            status="assigned", priority="2", organization="Org",
            assignment_date=date(2026, 11, 5), ttr_deadline=date(2026, 11, 6),
            sla_ttr_passed=True, problem_ref="P-000077", synced_at=synced),
        models.TicketSnapshot(
            ref="R-1", type="Request", title="Akses", agent="EXT A", team="RMS",
            status="pending", priority="3", assignment_date=date(2026, 11, 10),
            ttr_deadline=date(2026, 12, 1), synced_at=synced),
        models.TicketSnapshot(  # bukan staff -> diabaikan
            ref="I-2", type="Incident", title="Luar", agent="EXT Z", team="X",
            status="assigned", synced_at=synced),
    ])
    db.merge(models.SyncMeta(source="tickets", synced_at=synced))
    db.commit()

    out = incident_requests.monitoring_data(db)
    assert out["total"] == 2 and out["assigned"] == 1 and out["pending"] == 1
    assert out["incident_count"] == 1 and out["request_count"] == 1 and out["sla_ttr_passed"] == 1
    assert out["synced_at"].startswith("2026-11-20T09:00")
    assert [t["ref"] for t in out["tickets"]] == ["I-1", "R-1"]  # delay terbesar dulu
    assert out["tickets"][0]["delay_time"] == (date.today() - date(2026, 11, 5)).days
    assert [t["problem_ref"] for t in out["tickets"]] == ["P-000077", ""]
    rms = next(t for t in out["teams"] if t["team"] == "RMS")
    assert rms["total"] == 2 and rms["agent_count"] == 1
    assert any(a["agent"] == "EXT B" and a["team"] == "SA" and a["total"] == 0 for a in out["agents"])


def test_extra_fields_for_itop_style_detail(db):
    row = ticket_obj("R-7", "Request", problem="P-7")["fields"] | {
        "origin": "portal", "impact": "3", "urgency": "3", "request_type": "service_request",
        "team_id_friendlyname": "L2 - SP TEAM", "approver_id_friendlyname": "",
        "service_id_friendlyname": "Service (Request)", "servicesubcategory_id_friendlyname": "Supplier Portal",
        "last_update": "2026-12-14 12:57:47", "sla_tto_passed": "no", "sla_tto_over": "0",
        "parent_incident_id_friendlyname": "", "parent_change_id_friendlyname": "C-9",
    }
    db.add(tickets._snapshot("Request", row, "SA", datetime(2026, 12, 14, 13)))
    db.commit()
    out = tickets.detail(db, "R-7")
    extra = out["extra"]
    assert extra["origin"] == "portal" and extra["request_type"] == "Service request"
    assert extra["impact"] == "A person" and extra["urgency"] == "medium" and out["priority_label"] == "high"
    assert extra["itop_team"] == "L2 - SP TEAM" and extra["approver"] == ""
    assert extra["start_datetime"] == "2026-11-01 00:00:00" and extra["last_update"] == "2026-12-14 12:57:47"
    assert extra["parent_change"] == "C-9" and extra["parent_incident"] == ""
    assert extra["sla_tto_passed"] == "no" and extra["sla_tto_over"] == "0s"
    assert tickets._seconds("80400") == "22h 20min"


def test_sync_falls_back_when_itop_rejects_extra_fields(db, monkeypatch):
    monkeypatch.setattr(tickets, "load_staff_map", lambda: STAFF)
    monkeypatch.setenv("ITOP_URL", "https://itop.example/webservices/rest.php")
    fields_seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        form = dict(x.split("=", 1) for x in request.content.decode().split("&"))
        payload = json.loads(httpx.QueryParams("a=" + form["json_data"])["a"])
        fields_seen.append(payload["output_fields"])
        if "origin" in payload["output_fields"]:
            return httpx.Response(200, json={"code": 100, "message": "Invalid attribute code 'origin'"})
        obj = ticket_obj("I-1", "Incident") if payload["class"] == "Incident" else ticket_obj("R-1", "Request")
        return httpx.Response(200, json={"code": 0, "objects": {obj["key"]: obj}})

    warnings: list[str] = []
    client = httpx.Client(transport=httpx.MockTransport(handler))
    assert tickets.sync_snapshot(db, client, warnings) == 2
    assert len(warnings) == 2 and "field tambahan" in warnings[0]
    assert tickets.detail(db, "I-1")["extra"]["origin"] == ""
