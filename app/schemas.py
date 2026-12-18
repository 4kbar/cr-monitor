from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, Field

WoStatus = Literal["open", "closed"]
PhaseState = Literal["done", "current", "pending", "none"]


class ErrorResponse(BaseModel):
    detail: str


class WoLogOut(BaseModel):
    id: int | None = None  # None = catatan lama dari iTop/Excel (tidak bisa diedit)
    created_at: datetime
    progress: float | None
    notes: str | None


class ItopLogOut(BaseModel):
    date: str | None
    user: str | None
    message: str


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
    overdue_days: int = 0  # hari kerja (Sen-Jum) sejak lewat deadline
    logs: list[WoLogOut] = []
    itop_logs: list[ItopLogOut] = []  # 2 log terakhir dari iTop


class WoLogUpdate(BaseModel):
    notes: str | None = None
    progress: float | None = Field(default=None, ge=0, le=100)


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
    overdue_days: int = 0
    start_date: date | None
    end_date: date | None


class AgentRole(BaseModel):
    label: str
    agents: list[str]


class CRSummary(BaseModel):
    ticket: str
    description: str | None
    current_phase: str
    current_phase_label: str
    progress: float
    overdue: bool
    overdue_days: int = 0
    start_date: date | None = None
    end_date: date | None = None
    agents: list[str]
    roles: list[AgentRole] = []
    phases: list[PhaseSummary]


class CRDetail(CRSummary):
    work_orders: list[WorkOrderOut]


class PhaseCount(BaseModel):
    phase: str
    label: str
    count: int
    overdue: int = 0


class DashboardSummary(BaseModel):
    total_cr: int
    overdue_cr: int
    open_wo: int
    overdue_wo: int
    per_phase: list[PhaseCount]


class SyncStatus(BaseModel):
    itop_configured: bool
    last_sync: datetime | None = None
    sync_week: int | None = None  # minggu ISO saat sync terakhir
    sync_year: int | None = None  # tahun ISO saat sync terakhir


class ImportResult(BaseModel):
    created: int
    updated: int
    unchanged: int
    removed: int = 0
    skipped: int
    warnings: list[str]


# ---------------------------------------------------------------------------
# Project Timeline
# ---------------------------------------------------------------------------

ProjectStatus = Literal["planned", "active", "on_hold", "done", "cancelled"]
TaskKind = Literal["group", "task", "milestone"]
DepType = Literal["FS", "SS", "FF", "SF"]


class ProjectIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    code: str | None = Field(default=None, max_length=30)
    description: str | None = None
    owner: str | None = Field(default=None, max_length=200)
    team: str | None = Field(default=None, max_length=100)
    category: str = Field(default="Internal", max_length=50)
    status: ProjectStatus = "planned"


class ProjectPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    code: str | None = Field(default=None, min_length=1, max_length=30)
    description: str | None = None
    owner: str | None = Field(default=None, max_length=200)
    team: str | None = Field(default=None, max_length=100)
    category: str | None = Field(default=None, max_length=50)
    status: ProjectStatus | None = None


class DependencyIn(BaseModel):
    pred_id: int
    type: DepType = "FS"
    lag_days: int = Field(default=0, ge=-365, le=365)


class TaskIn(BaseModel):
    kind: TaskKind = "task"
    name: str = Field(min_length=1, max_length=200)
    parent_id: int | None = None
    assignee: str | None = Field(default=None, max_length=200)
    start_date: date | None = None
    end_date: date | None = None
    progress: float = Field(default=0, ge=0, le=100)
    notes: str | None = None
    predecessors: list[DependencyIn] = []


class TaskPatch(BaseModel):
    """Hanya field yang dikirim yang diubah (parent_id: null = pindah ke level atas)."""

    name: str | None = Field(default=None, min_length=1, max_length=200)
    parent_id: int | None = None
    assignee: str | None = Field(default=None, max_length=200)
    start_date: date | None = None
    end_date: date | None = None
    progress: float | None = Field(default=None, ge=0, le=100)
    notes: str | None = None
    predecessors: list[DependencyIn] | None = None
    reason: str | None = Field(default=None, max_length=1000)


class TaskMove(BaseModel):
    direction: Literal[-1, 1]


class ReplanReason(BaseModel):
    reason: str = Field(min_length=1, max_length=1000)
