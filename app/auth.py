"""Login sederhana: satu akun dari env (APP_USER / APP_PASSWORD), sesi lewat cookie bertanda tangan HMAC."""
import hashlib
import hmac
import os
import time

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel

COOKIE = "pd_session"
SESSION_SECONDS = 12 * 3600


def _user() -> str:
    return os.getenv("APP_USER", "admin")


def _password() -> str:
    return os.getenv("APP_PASSWORD", "admin!")


def _key() -> bytes:
    # APP_SECRET bisa diisi agar sesi tetap valid walau password diganti; default diturunkan dari password
    return (os.getenv("APP_SECRET") or "pd|" + _password()).encode()


def _sign(payload: str) -> str:
    return hmac.new(_key(), payload.encode(), hashlib.sha256).hexdigest()


def make_token(user: str, now: float | None = None) -> str:
    exp = int((now or time.time()) + SESSION_SECONDS)
    payload = f"{user}|{exp}"
    return f"{payload}|{_sign(payload)}"


def verify_token(token: str | None, now: float | None = None) -> str | None:
    """Kembalikan nama user bila token sah dan belum kedaluwarsa."""
    try:
        user, exp, sig = (token or "").rsplit("|", 2)
        if not hmac.compare_digest(sig, _sign(f"{user}|{exp}")) or int(exp) < (now or time.time()):
            return None
    except ValueError:
        return None
    return user


def require_login(request: Request) -> str:
    user = verify_token(request.cookies.get(COOKIE))
    if user is None:
        raise HTTPException(401, "Silakan login terlebih dahulu")
    return user


class LoginBody(BaseModel):
    username: str
    password: str


router = APIRouter(prefix="/api/auth")


@router.post("/login")
def login(body: LoginBody, response: Response) -> dict:
    ok_user = hmac.compare_digest(body.username.encode(), _user().encode())
    ok_pass = hmac.compare_digest(body.password.encode(), _password().encode())
    if not (ok_user and ok_pass):
        time.sleep(0.5)  # perlambat tebak-tebakan password
        raise HTTPException(401, "Username atau password salah")
    response.set_cookie(COOKIE, make_token(_user()), max_age=SESSION_SECONDS, httponly=True, samesite="lax")
    return {"user": _user()}


@router.post("/logout")
def logout(response: Response) -> dict:
    response.delete_cookie(COOKIE)
    return {"ok": True}


@router.get("/me")
def me(user: str = Depends(require_login)) -> dict:
    return {"user": user}
