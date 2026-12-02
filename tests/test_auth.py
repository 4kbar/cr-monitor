from fastapi.testclient import TestClient

from app import auth
from app.main import app


def test_api_butuh_login():
    c = TestClient(app)
    assert c.get("/api/summary").status_code == 401
    assert c.get("/api/auth/me").status_code == 401
    assert c.get("/").status_code == 200  # halaman (berisi form login) tetap bisa dibuka


def test_login_salah_dan_benar():
    c = TestClient(app)
    assert c.post("/api/auth/login", json={"username": "admin", "password": "salah"}).status_code == 401
    r = c.post("/api/auth/login", json={"username": "admin", "password": "admin!"})
    assert r.status_code == 200 and c.get("/api/auth/me").json() == {"user": "admin"}
    c.post("/api/auth/logout")
    assert c.get("/api/auth/me").status_code == 401


def test_token_dipalsukan_atau_kedaluwarsa():
    tok = auth.make_token("admin", now=1000)
    assert auth.verify_token(tok, now=1001) == "admin"
    assert auth.verify_token(tok, now=1000 + auth.SESSION_SECONDS + 5) is None
    assert auth.verify_token(tok[:-1] + ("0" if tok[-1] != "0" else "1")) is None
    assert auth.verify_token("sampah") is None and auth.verify_token(None) is None
