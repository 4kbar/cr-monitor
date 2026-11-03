from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, Field

WoStatus = Literal["open", "closed"]
PhaseState = Literal["done", "current", "pending", "none"]


class ErrorResponse(BaseModel):
    detail: str


class WorkOrderOut(BaseModel):
    id: int
    ticket: str
    name: str
    phase: str
    description: str | None
    agent: str | None
    team: str | None
    status: WoStatus
    start_date: date | None
    end_date: date | None
    notes: str | None
    progress: float
    overdue: bool


class WorkOrderUpdate(BaseModel):
    # Semua opsional: hanya field yang dikirim yang diubah
    notes: str | None = None
    progress: float | None = Field(default=None, ge=0, le=100)
    status: WoStatus | None = None


class PhaseSummary(BaseModel):
    phase: str
    label: str
    state: PhaseState
    parallel: bool = False
    wo_total: int
    wo_closed: int
    overdue: bool
    start_date: date | None
    end_date: date | None


class CRSummary(BaseModel):
    ticket: str
    description: str | None
    current_phase: str
    current_phase_label: str
    progress: float
    overdue: bool
    agents: list[str]
    phases: list[PhaseSummary]


class CRDetail(CRSummary):
    work_orders: list[WorkOrderOut]


class PhaseCount(BaseModel):
    phase: str
    label: str
    count: int


class DashboardSummary(BaseModel):
    total_cr: int
    overdue_cr: int
    open_wo: int
    overdue_wo: int
    per_phase: list[PhaseCount]


class SyncStatus(BaseModel):
    itop_configured: bool
    last_sync: datetime | None = None


class ImportResult(BaseModel):
    created: int
    updated: int
    unchanged: int
    removed: int = 0
    skipped: int
    warnings: list[str]
