import json
from datetime import date

import httpx
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app import models  # noqa: F401
from app.config import DEFAULT_FIELD_MAP, ItopConfig
from app.db import Base
from app.services import cr_service
from app.services.importer import merge_records
from app.services.sources import ItopSource, SourceUnavailable


def obj(key, name, ticket="C-1", status="open", end="2026-11-05 00:00:00", progress=0.2):
    return {"key": str(key), "fields": {
        "name": name, "ticket_ref": ticket, "agent_id_friendlyname": "EXT A",
        "team_id_friendlyname": "RMS", "description": "Desc", "status": status,
        "start_date": "2026-11-01 00:00:00", "end_date": end, "notes": "n", "progress": progress}}


def make_client(objects, seen=None, code=0):
    def handler(request: httpx.Request) -> httpx.Response:
        form = dict(x.split("=", 1) for x in request.content.decode().split("&"))
        payload = json.loads(httpx.QueryParams("a=" + form["json_data"])["a"])
        if seen is not None:
            seen.append((payload, form))
        if code:
            return httpx.Response(200, json={"code": code, "message": "Invalid login", "objects": None})
        page = payload.get("page", 1)
        size = payload.get("limit", 500)
        chunk = objects[(page - 1) * size: page * size]
        return httpx.Response(200, json={"code": 0, "objects": {f"WorkOrder::{o['key']}": o for o in chunk}})
    return httpx.Client(transport=httpx.MockTransport(handler))


CFG = dict(base_url="https://itop.test", user="u", password="p", oql="SELECT WorkOrder",
           field_map={**DEFAULT_FIELD_MAP, "notes": "notes", "progress": "progress"})


def test_fetch_maps_fields_and_closed_status():
    src = ItopSource(ItopConfig(**CFG), make_client([obj(1, "Development"), obj(2, "UAT", status="closed")]))
    recs, warnings = src.fetch()
    assert warnings == [] and len(recs) == 2
    assert recs[0].ticket == "C-1" and recs[0].agent == "EXT A"
    assert recs[0].end_date == date(2026, 11, 5) and recs[0].progress == 20.0
    assert recs[1].status == "closed"


def test_pagination_and_request_shape():
    seen: list = []
    cfg = ItopConfig(**CFG, page_size=2)
    src = ItopSource(cfg, make_client([obj(i, f"WO{i}") for i in range(5)], seen))
    assert len(src.fetch()[0]) == 5
    payload, form = seen[0]
    assert payload["operation"] == "core/get" and payload["class"] == "WorkOrder"
    assert form["auth_user"] == "u" and len(seen) == 3


def test_error_from_itop_and_merge_into_db(monkeypatch):
    with pytest.raises(SourceUnavailable, match="Invalid login"):
        ItopSource(ItopConfig(**CFG), make_client([], code=1)).fetch()

    monkeypatch.setattr("app.services.exporter.load_staff_users", lambda: {"ext a": "EXT A"})
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine, expire_on_commit=False)()
    result = merge_records(db, ItopSource(ItopConfig(**CFG), make_client([obj(1, "Development")])))
    assert result.created == 1
    assert cr_service.get_cr(db, "C-1", date(2026, 11, 3)).current_phase == "DEV"


def test_config_from_env(monkeypatch):
    monkeypatch.delenv("ITOP_URL", raising=False)
    assert ItopConfig.from_env() is None
    monkeypatch.setenv("ITOP_URL", "https://x/")
    monkeypatch.setenv("ITOP_FIELD_MAP", '{"agent":"agent_id_name"}')
    cfg = ItopConfig.from_env()
    assert cfg.base_url == "https://x" and cfg.field_map["agent"] == "agent_id_name"
    assert cfg.field_map["ticket"] == "ticket_ref" and cfg.field_map["progress"] == ""


def test_default_scope_fetches_all_wos_of_open_tickets():
    data = [
        {**obj(1, "FSD", "C-1", status="closed"), "ticket_id": "10"},
        {**obj(2, "Development", "C-1"), "ticket_id": "10"},
        {**obj(3, "Development", "C-2", status="closed"), "ticket_id": "20"},  # tiket sudah selesai
    ]
    for d in data:
        d["fields"]["ticket_id"] = d["ticket_id"]
    keys: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        form = dict(x.split("=", 1) for x in request.content.decode().split("&"))
        payload = json.loads(httpx.QueryParams("a=" + form["json_data"])["a"])
        keys.append(payload["key"])
        if "IN (" in payload["key"]:
            ids = payload["key"].split("IN (")[1].rstrip(")").split(",")
            rows = [d for d in data if d["ticket_id"] in ids]
        else:
            rows = [d for d in data if d["fields"]["status"] != "closed"]
        return httpx.Response(200, json={"code": 0, "objects": {f"WorkOrder::{d['key']}": d for d in rows}})

    cfg = ItopConfig(base_url="https://itop.test", user="u", password="p")
    src = ItopSource(cfg, httpx.Client(transport=httpx.MockTransport(handler)))
    recs, _ = src.fetch()
    assert sorted(r.name for r in recs) == ["Development", "FSD"]  # C-2 tidak ikut
    assert "status != 'closed'" in keys[0] and "ticket_id IN (10)" in keys[1]


def test_mirror_sync_prunes_and_uses_itop_id():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine, expire_on_commit=False)()
    src = lambda *objs: ItopSource(ItopConfig(**CFG), make_client(list(objs)))  # noqa: E731
    merge_records(db, src(obj(1, "Development"), obj(2, "UAT")), prune=True)
    # WO 1 diganti nama di iTop (id sama -> bukan duplikat), WO 2 hilang
    result = merge_records(db, src(obj(1, "Development RMS")), prune=True)
    assert (result.created, result.updated, result.removed) == (0, 1, 1)
    rows = db.query(models.WorkOrder).all()
    assert [r.name for r in rows] == ["Development RMS"]


def test_fetch_includes_case_log_newest_first():
    o = obj(1, "FSD")
    o["fields"]["log"] = {"entries": [
        {"date": "2026-10-05 09:35:02", "user_login": "EXT X", "message": "Extend 3 mandays"},
        {"date": "2026-10-06 12:05:35", "user_login": "EXT X", "message": "done"}]}
    seen = []
    recs, _ = ItopSource(ItopConfig(**CFG), make_client([o], seen)).fetch()
    assert "log" in seen[0][0]["output_fields"].split(",")
    logs = json.loads(recs[0].itop_log)
    assert [e["message"] for e in logs] == ["done", "Extend 3 mandays"]
