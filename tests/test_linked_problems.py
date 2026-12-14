import json
from datetime import date, datetime

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import models
from app.db import Base, get_db
from app.services import linked_problems


@pytest.fixture()
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, expire_on_commit=False)()
    yield session
    session.close()


@pytest.fixture()
def itop_env(monkeypatch):
    monkeypatch.setenv("ITOP_URL", "https://itop.test")
    monkeypatch.setenv("ITOP_USER", "u")
    monkeypatch.setenv("ITOP_PASSWORD", "p")


def problem_obj(ref, **extra):
    fields = {
        "ref": ref, "title": "eBazaar: perbaikan reminder", "org_name": "VISIONET DATA INTERNATIONAL, PT",
        "status": "new", "priority": "3", "service_id_friendlyname": "Application (Incident)",
        "servicesubcategory_id_friendlyname": "eBazaar", "product": "eBazaar",
        "start_date": "2026-12-03 14:27:15", "last_update": "2026-12-08 12:28:30",
        "caller_id_friendlyname": "EXT FADIL", "related_change_ref": "C-266068",
        "impact": "2", "urgency": "3", "description": "<p>Bug A</p>",
        "private_log": {"entries": [
            {"date": "2026-12-04 09:00:00", "user_login": "EXT A", "message": "<p>Log 1</p>"},
            {"date": "2026-12-06 10:00:00", "user_login": "EXT B", "message": "<p>Log 2</p>"},
            {"date": "2026-12-08 12:28:30", "user_login": "EXT A", "message": "<p>Log 3</p>"}]},
    } | extra
    return {"key": f"Problem::{ref}", "fields": fields}


def make_client(rows, queries):
    def handler(request: httpx.Request) -> httpx.Response:
        form = dict(x.split("=", 1) for x in request.content.decode().split("&"))
        payload = json.loads(httpx.QueryParams("a=" + form["json_data"])["a"])
        queries.append(payload)
        return httpx.Response(200, json={"code": 0, "objects": {r["key"]: r for r in rows}})
    return httpx.Client(transport=httpx.MockTransport(handler))


def add_ticket(db, ref, problem_ref):
    db.add(models.TicketSnapshot(ref=ref, type="Incident", title="t", agent="EXT A", status="assigned",
                                 problem_ref=problem_ref, synced_at=datetime(2026, 12, 10)))


def test_sync_fetches_only_problems_linked_to_tickets(db, itop_env):
    add_ticket(db, "I-1", "P-265812")
    add_ticket(db, "I-2", "P-265812")           # Problem yang sama: diambil sekali
    add_ticket(db, "I-3", None)
    add_ticket(db, "I-4", "P-1' OR 1=1")        # ref aneh tidak masuk OQL
    db.commit()
    queries = []
    assert linked_problems.sync_snapshot(db, make_client([problem_obj("P-265812")], queries)) == 1
    assert len(queries) == 1 and queries[0]["class"] == "Problem"
    assert queries[0]["key"] == "SELECT Problem WHERE ref IN ('P-265812')"

    out = linked_problems.detail(db, "P-265812")
    assert out["status"] == "New" and out["priority"] == "Medium"
    assert out["impact"] == "A service" and out["urgency"] == "medium"
    assert out["organization"] == "VISIONET DATA INTERNATIONAL, PT" and out["product"] == "eBazaar"
    assert out["caller"] == "EXT FADIL" and out["related_change"] == "C-266068"
    assert out["start_date"] == "2026-12-03 14:27:15" and out["last_update"] == "2026-12-08 12:28:30"
    assert [log["message"] for log in out["logs"]] == ["<p>Log 3</p>", "<p>Log 2</p>"]  # 2 terbaru


def test_sync_without_linked_problems_skips_itop_and_clears_snapshot(db, itop_env):
    db.add(models.LinkedProblemSnapshot(ref="P-OLD", payload="{}", synced_at=datetime(2026, 12, 1)))
    add_ticket(db, "I-1", None)
    db.commit()
    queries = []
    assert linked_problems.sync_snapshot(db, make_client([], queries)) == 0
    assert queries == [] and db.get(models.LinkedProblemSnapshot, "P-OLD") is None


def test_detail_endpoint_returns_snapshot_or_404(db):
    from app import auth
    from app.main import app
    db.add(models.LinkedProblemSnapshot(ref="P-1", payload=json.dumps({"ref": "P-1", "logs": []}),
                                        synced_at=datetime(2026, 12, 10, 8, 0)))
    db.commit()
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[auth.require_login] = lambda: None
    try:
        client = TestClient(app)
        ok = client.get("/api/ticket-problems/P-1")
        assert ok.status_code == 200 and ok.json()["ref"] == "P-1"
        assert ok.json()["synced_at"].startswith("2026-12-10T08:00")
        missing = client.get("/api/ticket-problems/P-404")
        assert missing.status_code == 404 and "Sync dari iTop" in missing.json()["detail"]
    finally:
        app.dependency_overrides.clear()
