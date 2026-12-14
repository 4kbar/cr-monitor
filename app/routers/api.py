from datetime import date, datetime

from fastapi import APIRouter, Depends, File, HTTPException, Response, UploadFile
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import SyncMeta
from app.schemas import (
    CRDetail,
    CRSummary,
    DashboardSummary,
    ErrorResponse,
    ImportResult,
    SyncStatus,
    WoLogUpdate,
    WorkOrderOut,
    WorkOrderUpdate,
)
from app.config import ItopConfig
from app.services import cr_service, improvements, incidents, incident_requests, linked_problems, problems, tickets
from app.services.exporter import build_workbook, load_staff_map, load_staff_users
from app.services import agent_workload_export
from app.services.importer import merge_records
from app.services.sources import ExcelSource, ItopSource, SourceError, SourceUnavailable

router = APIRouter(prefix="/api")

MAX_UPLOAD_BYTES = 10 * 1024 * 1024


@router.get("/summary", response_model=DashboardSummary)
def get_summary(db: Session = Depends(get_db)) -> DashboardSummary:
    return cr_service.dashboard(db)


@router.get("/agent-workloads")
def get_agent_workloads(db: Session = Depends(get_db)) -> list[dict]:
    allowed_agents = load_staff_users() or {}
    staff_map = load_staff_map() or {}
    return [
        {**workload, "team": staff_map.get((workload.get("agent") or "").strip().lower(), (None, ""))[0]}
        for workload in cr_service.agent_workloads(db)
        if (workload.get("agent") or "").strip().lower() in allowed_agents
    ]


@router.get("/agent-workloads/export.xlsx", responses={400: {"model": ErrorResponse}})
def export_agent_workloads(
    start_date: date, end_date: date, db: Session = Depends(get_db)
) -> Response:
    try:
        content = agent_workload_export.build_workload_export(db, start_date, end_date)
    except agent_workload_export.WorkloadExportError as exc:
        raise HTTPException(400, str(exc)) from exc
    except agent_workload_export.WorkloadExportUnavailable as exc:
        raise HTTPException(502, str(exc)) from exc
    filename = f"Workload_Agen_{start_date:%Y%m%d}_{end_date:%Y%m%d}.xlsx"
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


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


@router.patch(
    "/work-order-logs/{log_id}",
    response_model=WorkOrderOut,
    responses={404: {"model": ErrorResponse}},
)
def update_log(log_id: int, change: WoLogUpdate, db: Session = Depends(get_db)) -> WorkOrderOut:
    try:
        return cr_service.update_log(db, log_id, change)
    except cr_service.LogNotFound as exc:
        raise HTTPException(404, str(exc)) from exc


@router.delete(
    "/work-order-logs/{log_id}",
    response_model=WorkOrderOut,
    responses={404: {"model": ErrorResponse}},
)
def delete_log(log_id: int, db: Session = Depends(get_db)) -> WorkOrderOut:
    try:
        return cr_service.delete_log(db, log_id)
    except cr_service.LogNotFound as exc:
        raise HTTPException(404, str(exc)) from exc


class OverrideBody(BaseModel):
    team: str | None = None
    title: str | None = None


@router.get("/team-performance", responses={400: {"model": ErrorResponse}})
def team_performance(prev: str, cur: str, db: Session = Depends(get_db)) -> dict:
    try:
        return incidents.team_performance(db, prev, cur)
    except incidents.IncidentError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.get("/incident-request-monitoring", responses={400: {"model": ErrorResponse}})
def incident_request_monitoring(db: Session = Depends(get_db)) -> dict:
    try:
        return incident_requests.monitoring_data(db)
    except incident_requests.MonitoringError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.get("/problem-list-open", responses={400: {"model": ErrorResponse}})
def get_problem_list_open(db: Session = Depends(get_db)) -> dict:
    return problems.list_snapshot(db)


@router.get("/problem-list-open/export.xlsx", responses={400: {"model": ErrorResponse}})
def export_problem_list(db: Session = Depends(get_db)) -> Response:
    try:
        content = problems.export_snapshot(db)
    except problems.ProblemSyncError as exc:
        raise HTTPException(400, str(exc)) from exc
    filename = f"Listing_MDS_Problem_{date.today():%d%m%y}.xlsx"
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/ticket-problems/{ref}", responses={404: {"model": ErrorResponse}})
def get_ticket_problem(ref: str, db: Session = Depends(get_db)) -> dict:
    """Problem induk sebuah tiket (popup di Incident & Request Monitoring), dari snapshot."""
    try:
        return linked_problems.detail(db, ref)
    except linked_problems.LinkedProblemError as exc:
        raise HTTPException(404, str(exc)) from exc


@router.get("/problem-list-open/{ref}", responses={400: {"model": ErrorResponse}, 404: {"model": ErrorResponse}})
def get_problem_detail(ref: str, db: Session = Depends(get_db)) -> dict:
    try:
        return problems.detail_snapshot(db, ref)
    except problems.ProblemSyncError as exc:
        status = 404 if "tidak ditemukan" in str(exc) else 400
        raise HTTPException(status, str(exc)) from exc


@router.get("/active-tickets/{ref}", responses={404: {"model": ErrorResponse}})
def get_active_ticket(ref: str, db: Session = Depends(get_db)) -> dict:
    try:
        return tickets.detail(db, ref)
    except tickets.TicketSyncError as exc:
        raise HTTPException(404, str(exc)) from exc


class SummaryBody(BaseModel):
    prev: str
    cur: str
    text: str | None = None


@router.put("/team-performance/summary")
def put_summary(body: SummaryBody, db: Session = Depends(get_db)) -> dict:
    incidents.save_summary(db, body.prev, body.cur, body.text)
    return {"ok": True}


class ImprovementBody(BaseModel):
    month: str
    text: str | None = None


@router.get("/improvements")
def get_improvements(month: str, db: Session = Depends(get_db)) -> dict:
    try:
        return improvements.get_improvements(db, month)
    except incidents.IncidentError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.put("/improvements")
def put_improvements(body: ImprovementBody, db: Session = Depends(get_db)) -> dict:
    try:
        improvements.save_improvements(db, body.month, body.text)
    except incidents.IncidentError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"ok": True}


@router.put("/incident-overrides/{ref}")
def put_override(ref: str, body: OverrideBody, db: Session = Depends(get_db)) -> dict:
    incidents.set_override(db, ref, body.team, body.title)
    return {"ref": ref}


@router.get("/export.xlsx")
def export_excel(db: Session = Depends(get_db)) -> Response:
    name = f"Listing_Pekerjaan_CR_{date.today():%d%b%y}.xlsx"
    return Response(
        content=build_workbook(db),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{name}"'},
    )


@router.get("/sync/status", response_model=SyncStatus)
def sync_status(db: Session = Depends(get_db)) -> SyncStatus:
    meta = db.get(SyncMeta, "itop")
    iso = meta.synced_at.isocalendar() if meta else None
    return SyncStatus(
        itop_configured=ItopConfig.from_env() is not None,
        last_sync=meta.synced_at if meta else None,
        sync_week=iso.week if iso else None,
        sync_year=iso.year if iso else None,
    )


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
        # prune: database mencerminkan iTop (WO/tiket yang sudah tidak ada ikut dihapus)
        result = merge_records(db, ItopSource(config), prune=True)
        try:
            problems.sync_snapshot(db)
        except problems.ProblemSyncError as exc:
            # Keep the previous problem snapshot and report a partial sync to the UI.
            result.warnings.append(f"Snapshot Problem tidak diperbarui: {exc}")
        try:
            tickets.sync_snapshot(db, warnings=result.warnings)
        except tickets.TicketSyncError as exc:
            # Keep the previous ticket snapshot and report a partial sync to the UI.
            result.warnings.append(f"Snapshot tiket tidak diperbarui: {exc}")
        try:
            linked_problems.sync_snapshot(db)
        except linked_problems.LinkedProblemError as exc:
            result.warnings.append(f"Info Problem tiket tidak diperbarui: {exc}")
        db.merge(SyncMeta(source="itop", synced_at=datetime.now()))
        db.commit()
        return result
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
