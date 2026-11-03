from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from sqlalchemy.orm import Session

from app.db import get_db
from app.schemas import (
    CRDetail,
    CRSummary,
    DashboardSummary,
    ErrorResponse,
    ImportResult,
    SyncStatus,
    WorkOrderOut,
    WorkOrderUpdate,
)
from app.config import ItopConfig
from app.services import cr_service
from app.services.importer import merge_records
from app.services.sources import ExcelSource, ItopSource, SourceError, SourceUnavailable

router = APIRouter(prefix="/api")

MAX_UPLOAD_BYTES = 10 * 1024 * 1024


@router.get("/summary", response_model=DashboardSummary)
def get_summary(db: Session = Depends(get_db)) -> DashboardSummary:
    return cr_service.dashboard(db)


@router.get("/crs", response_model=list[CRSummary])
def list_crs(db: Session = Depends(get_db)) -> list[CRSummary]:
    return cr_service.list_crs(db)


@router.get("/crs/{ticket}", response_model=CRDetail, responses={404: {"model": ErrorResponse}})
def get_cr(ticket: str, db: Session = Depends(get_db)) -> CRDetail:
    cr = cr_service.get_cr(db, ticket)
    if cr is None:
        raise HTTPException(404, f"CR {ticket} tidak ditemukan")
    return cr


@router.patch(
    "/work-orders/{wo_id}",
    response_model=WorkOrderOut,
    responses={404: {"model": ErrorResponse}},
)
def update_work_order(
    wo_id: int, change: WorkOrderUpdate, db: Session = Depends(get_db)
) -> WorkOrderOut:
    try:
        return cr_service.update_work_order(db, wo_id, change)
    except cr_service.WorkOrderNotFound as exc:
        raise HTTPException(404, str(exc)) from exc


@router.get("/sync/status", response_model=SyncStatus)
def sync_status() -> SyncStatus:
    return SyncStatus(itop_configured=ItopConfig.from_env() is not None)


@router.post(
    "/sync/itop",
    response_model=ImportResult,
    responses={400: {"model": ErrorResponse}, 502: {"model": ErrorResponse}},
)
def sync_itop(db: Session = Depends(get_db)) -> ImportResult:
    try:
        config = ItopConfig.from_env()
    except ValueError as exc:  # ITOP_FIELD_MAP bukan JSON valid
        raise HTTPException(400, "ITOP_FIELD_MAP bukan JSON yang valid") from exc
    if config is None:
        raise HTTPException(400, "iTop belum dikonfigurasi (isi ITOP_URL di .env)")
    try:
        return merge_records(db, ItopSource(config))
    except SourceUnavailable as exc:
        raise HTTPException(502, str(exc)) from exc
    except SourceError as exc:
        raise HTTPException(400, str(exc)) from exc
    except KeyError as exc:  # field_map tidak lengkap
        raise HTTPException(400, f"ITOP_FIELD_MAP kurang kunci: {exc}") from exc


@router.post(
    "/upload",
    response_model=ImportResult,
    responses={400: {"model": ErrorResponse}, 413: {"model": ErrorResponse}},
)
async def upload_work_orders(
    file: UploadFile = File(...), db: Session = Depends(get_db)
) -> ImportResult:
    if not (file.filename or "").lower().endswith(".xlsx"):
        raise HTTPException(400, "Hanya file .xlsx yang didukung")
    content = await file.read()
    if len(content) > MAX_UPLOAD_BYTES:
        raise HTTPException(413, "File terlalu besar (maks 10 MB)")
    try:
        return merge_records(db, ExcelSource(content))
    except SourceError as exc:
        raise HTTPException(400, str(exc)) from exc
