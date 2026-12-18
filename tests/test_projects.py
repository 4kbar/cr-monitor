from datetime import date, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app import models
from app.db import Base, get_db
from app.main import app
from app.schemas import DependencyIn, ProjectIn, TaskIn, TaskPatch
from app.services import projects as svc

# 2026-12-14 = Senin
MON, TUE, WED, THU, FRI = (date(2026, 12, d) for d in range(14, 19))
MON2, TUE2 = date(2026, 12, 21), date(2026, 12, 22)


@pytest.fixture()
def db(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 't.db'}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, expire_on_commit=False)
    session = Session()
    session.maker = Session
    yield session
    session.close()


def _new_project(db, **kw):
    return svc.create_project(db, ProjectIn(name="Migrasi server", **kw))["project"]["id"]


def _add(db, pid, name, kind="task", start=None, end=None, **kw):
    detail = svc.create_task(db, pid, TaskIn(kind=kind, name=name, start_date=start, end_date=end, **kw))
    return next(t for t in detail["tasks"] if t["name"] == name)


def _tasks(db, pid):
    return {t["name"]: t for t in svc.get_project(db, pid)["tasks"]}


def test_kode_otomatis_dan_unik(db):
    pid = _new_project(db)
    code = svc.get_project(db, pid)["project"]["code"]
    assert code.startswith(f"PRJ-{date.today().year}-")
    with pytest.raises(svc.ProjectError):
        svc.create_project(db, ProjectIn(name="Lain", code=code))


def test_wbs_rollup_group_dan_project(db):
    pid = _new_project(db)
    g = _add(db, pid, "Persiapan", kind="group")
    _add(db, pid, "A", start=MON, end=WED, parent_id=g["id"], progress=100)  # 3 hk
    _add(db, pid, "B", start=THU, end=FRI, parent_id=g["id"])                 # 2 hk
    _add(db, pid, "Go-live", kind="milestone", start=MON2)
    t = _tasks(db, pid)
    assert [t[n]["wbs"] for n in ("Persiapan", "A", "B", "Go-live")] == ["1", "1.1", "1.2", "2"]
    assert (t["Persiapan"]["start_date"], t["Persiapan"]["end_date"]) == (MON, FRI)
    assert t["Persiapan"]["progress"] == 60  # (3*100 + 2*0) / 5
    assert t["Go-live"]["end_date"] == MON2 and t["Go-live"]["duration"] == 0
    proj = svc.get_project(db, pid)["project"]
    assert (proj["start_date"], proj["end_date"], proj["task_count"]) == (MON, MON2, 3)


def test_validasi(db):
    pid = _new_project(db)
    with pytest.raises(svc.ProjectError):
        _add(db, pid, "X", start=WED, end=MON)
    with pytest.raises(svc.ProjectError):
        _add(db, pid, "X")  # task tanpa tanggal
    g = _add(db, pid, "G", kind="group")
    with pytest.raises(svc.ProjectError):
        _add(db, pid, "G2", kind="group", parent_id=g["id"])  # maksimal 2 level
    a = _add(db, pid, "A", start=MON, end=MON)
    with pytest.raises(svc.ProjectError):
        _add(db, pid, "B", start=MON, end=MON, parent_id=a["id"])  # parent harus group


def test_dependency_mendorong_dan_menarik_maju(db):
    pid = _new_project(db)
    a = _add(db, pid, "A", start=MON, end=TUE)
    b = _add(db, pid, "B", start=MON, end=TUE, predecessors=[DependencyIn(pred_id=a["id"])])
    assert (b["start_date"], b["end_date"]) == (WED, THU)

    d = svc.update_task(db, a["id"], TaskPatch(end_date=THU))  # A mundur 2 hari
    t = {x["name"]: x for x in d["tasks"]}
    assert (t["B"]["start_date"], t["B"]["end_date"]) == (FRI, MON2)
    assert d["shifted"] == [b["id"]]

    svc.update_task(db, a["id"], TaskPatch(end_date=MON))  # A selesai lebih cepat → B ikut maju
    t = _tasks(db, pid)
    assert (t["B"]["start_date"], t["B"]["end_date"]) == (TUE, WED)


def test_geser_manual_task_dependent_disimpan_sebagai_lag(db):
    pid = _new_project(db)
    a = _add(db, pid, "A", start=MON, end=MON)
    b = _add(db, pid, "B", start=TUE, end=TUE, predecessors=[DependencyIn(pred_id=a["id"])])
    svc.update_task(db, b["id"], TaskPatch(start_date=THU))
    t = _tasks(db, pid)
    assert t["B"]["start_date"] == THU and t["B"]["predecessors"][0]["lag_days"] == 2
    svc.update_task(db, b["id"], TaskPatch(start_date=MON))  # lebih awal dari batas → mentok di batas
    t = _tasks(db, pid)
    assert t["B"]["start_date"] == TUE and t["B"]["predecessors"][0]["lag_days"] == 0


def test_siklus_ditolak(db):
    pid = _new_project(db)
    a = _add(db, pid, "A", start=MON, end=MON)
    b = _add(db, pid, "B", start=TUE, end=TUE, predecessors=[DependencyIn(pred_id=a["id"])])
    with pytest.raises(svc.ProjectError):
        svc.update_task(db, a["id"], TaskPatch(predecessors=[DependencyIn(pred_id=b["id"])]))
    assert _tasks(db, pid)["A"]["predecessors"] == []


def test_baseline_variance_dan_alasan_wajib(db):
    pid = _new_project(db)
    a = _add(db, pid, "A", start=MON, end=TUE)
    b = _add(db, pid, "B", start=WED, end=WED, predecessors=[DependencyIn(pred_id=a["id"])])
    svc.update_task(db, a["id"], TaskPatch(end_date=WED))  # sebelum baseline: alasan tidak wajib
    svc.set_baseline(db, pid)

    with pytest.raises(svc.ProjectError):
        svc.update_task(db, a["id"], TaskPatch(end_date=FRI))
    assert _tasks(db, pid)["A"]["end_date"] == WED  # dibatalkan seluruhnya

    d = svc.update_task(db, a["id"], TaskPatch(end_date=FRI, reason="Menunggu akses VPN"))
    t = {x["name"]: x for x in d["tasks"]}
    assert t["A"]["variance"] == 2 and t["B"]["variance"] == 2
    assert d["project"]["variance"] == 2
    latest = d["replans"][:2]
    assert {r["task_id"]: (r["reason"], r["auto"]) for r in latest} == {
        a["id"]: ("Menunggu akses VPN", False), b["id"]: (svc.AUTO_REASON, True)}

    svc.update_task(db, a["id"], TaskPatch(progress=50))  # tanpa ubah tanggal: alasan tidak perlu
    rid = latest[0]["id"]
    d = svc.update_replan_reason(db, rid, "Revisi alasan")
    assert next(r for r in d["replans"] if r["id"] == rid)["reason"] == "Revisi alasan"


def test_hapus_group_dan_predecessor(db):
    pid = _new_project(db)
    g = _add(db, pid, "G", kind="group")
    a = _add(db, pid, "A", start=MON, end=WED, parent_id=g["id"])
    b = _add(db, pid, "B", start=MON, end=MON, predecessors=[DependencyIn(pred_id=a["id"])])
    assert b["start_date"] == THU
    d = svc.delete_task(db, g["id"])
    assert [t["name"] for t in d["tasks"]] == ["B"]
    assert d["tasks"][0]["predecessors"] == [] and d["tasks"][0]["start_date"] == THU  # tanpa predecessor: tetap


def test_urutan(db):
    pid = _new_project(db)
    a = _add(db, pid, "A", start=MON, end=MON)
    _add(db, pid, "B", start=MON, end=MON)
    d = svc.move_task(db, a["id"], 1)
    assert [t["name"] for t in d["tasks"]] == ["B", "A"]


def test_bentrok_pic_dengan_wo_tiket_dan_task_lain(db):
    pid = _new_project(db)
    a = _add(db, pid, "A", start=MON, end=WED, assignee="Budi Santoso")
    _add(db, pid, "B", start=FRI, end=FRI, assignee="budi  santoso")
    _add(db, pid, "C", start=MON, end=FRI, assignee="Vendor X")
    db.add(models.WorkOrder(source_key="k1", ticket="R-1", name="Development", phase="DEV",
                            agent="EXT Budi Santoso", status="open", start_date=TUE, end_date=TUE))
    db.add(models.TicketSnapshot(ref="I-9", type="Incident", title="Gagal kirim", agent="EXT Budi Santoso",
                                 status="assigned", assignment_date=THU, synced_at=datetime(2026, 12, 18)))
    db.commit()
    t = {x["name"]: x for x in svc.get_project(db, pid, today=FRI)["tasks"]}
    assert t["A"]["clash_with"] == ["R-1 · Development"]  # tiket mulai Kamis: tidak beririsan
    assert t["B"]["clash_with"] == ["I-9 · Gagal kirim"]  # tiket aktif berjalan sampai hari ini
    assert t["C"]["clash_with"] == []
    assert svc.list_projects(db, today=FRI)[0]["clash_count"] == 2

    svc.update_task(db, a["id"], TaskPatch(progress=100))  # task selesai tidak dihitung
    assert _tasks(db, pid)["A"]["clash_with"] == []


# ---------------------------------------------------------------------------
# API
# ---------------------------------------------------------------------------

@pytest.fixture()
def client(db):
    def override():
        s = db.maker()
        try:
            yield s
        finally:
            s.close()

    app.dependency_overrides[get_db] = override
    c = TestClient(app)
    assert c.post("/api/auth/login", json={"username": "admin", "password": "admin!"}).status_code == 200
    yield c
    app.dependency_overrides.clear()


def test_api_wajib_login():
    c = TestClient(app)
    assert c.get("/api/projects").status_code == 401
    assert c.patch("/api/project-tasks/1", json={}).status_code == 401


def test_api_alur_lengkap(client):
    r = client.post("/api/projects", json={"name": "SOP L1", "status": "active", "owner": "Sari"})
    assert r.status_code == 201
    pid = r.json()["project"]["id"]
    a = client.post(f"/api/projects/{pid}/tasks", json={"name": "Draft", "start_date": "2026-12-14",
                                                       "end_date": "2026-12-15", "assignee": "Sari"})
    assert a.status_code == 201
    aid = a.json()["tasks"][0]["id"]
    b = client.post(f"/api/projects/{pid}/tasks", json={
        "name": "Review", "start_date": "2026-12-14", "end_date": "2026-12-14",
        "predecessors": [{"pred_id": aid, "type": "FS", "lag_days": 0}]}).json()
    bid = next(t["id"] for t in b["tasks"] if t["name"] == "Review")
    assert next(t for t in b["tasks"] if t["id"] == bid)["start_date"] == "2026-12-16"

    assert client.post(f"/api/projects/{pid}/baseline").json()["project"]["baseline_at"]
    r = client.patch(f"/api/project-tasks/{aid}", json={"end_date": "2026-12-16"})
    assert r.status_code == 422 and "alasan" in r.json()["detail"].lower()
    r = client.patch(f"/api/project-tasks/{aid}", json={"end_date": "2026-12-16", "reason": "Data telat"})
    assert r.status_code == 200 and r.json()["shifted"] == [bid]

    assert client.get(f"/api/projects/{pid}").json()["project"]["variance"] == 1
    assert [p["id"] for p in client.get("/api/projects").json()] == [pid]
    assert client.patch(f"/api/projects/{pid}", json={"status": "done"}).json()["project"]["status"] == "done"
    assert client.get("/api/projects/999").status_code == 404
    assert client.patch("/api/project-tasks/999", json={"name": "x"}).status_code == 404
    assert client.delete(f"/api/projects/{pid}").status_code == 204
    assert client.get("/api/projects").json() == []


def test_workload_agent_memuat_task_project_semua_status(db, monkeypatch):
    from app.services import cr_service

    monkeypatch.setattr("app.services.exporter.load_staff_users",
                        lambda: {"ext budi santoso": "EXT Budi Santoso", "ext sari": "EXT Sari"})
    monkeypatch.setattr(cr_service, "date", type("D", (), {"today": staticmethod(lambda: FRI)}))
    monkeypatch.setattr(svc, "date", type("D", (), {"today": staticmethod(lambda: FRI)}))
    p1 = _new_project(db, status="active")
    p2 = svc.create_project(db, ProjectIn(name="Audit", status="done"))["project"]["id"]
    _add(db, p1, "Instalasi", start=MON, end=WED, assignee="Budi Santoso")
    _add(db, p2, "Evidence", start=MON2, end=TUE2, assignee="Sari")        # project selesai tetap tampil
    _add(db, p1, "Selesai", start=MON, end=MON, assignee="Sari", progress=100)  # task selesai tidak
    db.add(models.WorkOrder(source_key="k1", ticket="R-1", name="Development", phase="DEV",
                            agent="EXT Budi Santoso", status="open", start_date=TUE, end_date=TUE))
    db.commit()

    rows = {a["agent"]: a for a in cr_service.agent_workloads(db)}
    budi, sari = rows["EXT Budi Santoso"], rows["EXT Sari"]
    assert [r["name"] for r in budi["projects"]] == ["Instalasi"] and budi["projects"][0]["clash"]
    assert budi["crs"][0]["clash"] and budi["clash_count"] == 2
    assert [r["name"] for r in sari["projects"]] == ["Evidence"] and sari["clash_count"] == 0
    assert sari["projects"][0]["start_date"] == "2026-12-21"
