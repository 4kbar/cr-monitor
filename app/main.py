from contextlib import asynccontextmanager
from collections.abc import AsyncIterator
from pathlib import Path

from fastapi import Depends, FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app.config import load_env_file

load_env_file()  # harus sebelum modul lain yang membaca env (mis. app.db)

from app import auth  # noqa: E402
from app.db import init_db  # noqa: E402
from app.routers import api, projects
from app.schemas import ErrorResponse

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    init_db()
    yield


app = FastAPI(title="Performance Dashboard", lifespan=lifespan)
app.include_router(auth.router)
app.include_router(api.router, dependencies=[Depends(auth.require_login)])
app.include_router(projects.router, dependencies=[Depends(auth.require_login)])
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


@app.exception_handler(Exception)
async def unhandled(_: Request, exc: Exception) -> JSONResponse:
    # Jangan bocorkan detail exception ke client
    return JSONResponse(
        status_code=500, content=ErrorResponse(detail="Terjadi kesalahan pada server").model_dump()
    )


@app.get("/", include_in_schema=False)
def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html", headers={"Cache-Control": "no-store"})
