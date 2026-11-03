from contextlib import asynccontextmanager
from collections.abc import AsyncIterator
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse

from app.config import load_env_file

load_env_file()  # harus sebelum modul lain yang membaca env (mis. app.db)

from app.db import init_db  # noqa: E402
from app.routers import api
from app.schemas import ErrorResponse

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    init_db()
    yield


# Hook auth: saat butuh login, pasang dependency di include_router(..., dependencies=[...])
app = FastAPI(title="Change Request Management", lifespan=lifespan)
app.include_router(api.router)


@app.exception_handler(Exception)
async def unhandled(_: Request, exc: Exception) -> JSONResponse:
    # Jangan bocorkan detail exception ke client
    return JSONResponse(
        status_code=500, content=ErrorResponse(detail="Terjadi kesalahan pada server").model_dump()
    )


@app.get("/", include_in_schema=False)
def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")
