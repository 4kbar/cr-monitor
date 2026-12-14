from datetime import date, datetime

from sqlalchemy import Boolean, Date, DateTime, Float, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base


class WorkOrder(Base):
    __tablename__ = "work_orders"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # Kunci stabil untuk merge saat upload ulang: "<ticket>|<nama WO>|<urutan duplikat>"
    source_key: Mapped[str] = mapped_column(String(300), unique=True, index=True)
    ticket: Mapped[str] = mapped_column(String(50), index=True)
    name: Mapped[str] = mapped_column(String(200))
    phase: Mapped[str] = mapped_column(String(20), index=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    agent: Mapped[str | None] = mapped_column(String(200), nullable=True)
    team: Mapped[str | None] = mapped_column(String(100), nullable=True)
    status: Mapped[str] = mapped_column(String(10), default="open")  # open | closed
    start_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    end_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    itop_log: Mapped[str | None] = mapped_column(Text, nullable=True)  # JSON case log iTop
    progress: Mapped[float] = mapped_column(Float, default=0.0)  # 0-100
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=datetime.now, onupdate=datetime.now
    )


class WoLog(Base):
    """Riwayat update progress/catatan per work order (append-only)."""

    __tablename__ = "wo_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    wo_id: Mapped[int] = mapped_column(Integer, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)
    progress: Mapped[float | None] = mapped_column(Float, nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)


class IncidentOverride(Base):
    """Koreksi manual team/judul per tiket incident (untuk laporan Team Performance)."""

    __tablename__ = "incident_overrides"

    ref: Mapped[str] = mapped_column(String(30), primary_key=True)
    team: Mapped[str | None] = mapped_column(String(100), nullable=True)
    title: Mapped[str | None] = mapped_column(String(500), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now, onupdate=datetime.now)


class ReportSummary(Base):
    """Ringkasan laporan Team Performance hasil edit, per periode (kunci 'mulai|akhir')."""

    __tablename__ = "report_summaries"

    key: Mapped[str] = mapped_column(String(30), primary_key=True)
    text: Mapped[str] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now, onupdate=datetime.now)


class SyncMeta(Base):
    """Catatan sync terakhir per sumber (satu baris per source)."""

    __tablename__ = "sync_meta"

    source: Mapped[str] = mapped_column(String(20), primary_key=True)
    synced_at: Mapped[datetime] = mapped_column(DateTime)




class ProblemSnapshot(Base):
    """Snapshot of active and resolved iTop Problem tickets, refreshed by iTop sync."""

    __tablename__ = "problem_snapshots"

    ref: Mapped[str] = mapped_column(String(50), primary_key=True)
    agent: Mapped[str] = mapped_column(String(200), index=True)
    payload: Mapped[str] = mapped_column(Text)
    synced_at: Mapped[datetime] = mapped_column(DateTime)


class LinkedProblemSnapshot(Base):
    """Problem induk dari tiket Incident/Request di snapshot tiket, refreshed by iTop sync."""

    __tablename__ = "linked_problem_snapshots"

    ref: Mapped[str] = mapped_column(String(50), primary_key=True)
    payload: Mapped[str] = mapped_column(Text)
    synced_at: Mapped[datetime] = mapped_column(DateTime)


class TicketSnapshot(Base):
    """Snapshot tiket Incident/UserRequest aktif, refreshed by iTop sync."""

    __tablename__ = "ticket_snapshots"

    ref: Mapped[str] = mapped_column(String(50), primary_key=True)
    type: Mapped[str] = mapped_column(String(20), index=True)  # Incident | Request
    title: Mapped[str] = mapped_column(String(500))
    organization: Mapped[str | None] = mapped_column(String(200), nullable=True)
    caller: Mapped[str | None] = mapped_column(String(200), nullable=True)
    agent: Mapped[str] = mapped_column(String(200), index=True)
    team: Mapped[str | None] = mapped_column(String(100), nullable=True)
    status: Mapped[str] = mapped_column(String(30))
    priority: Mapped[str | None] = mapped_column(String(30), nullable=True)
    start_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    assignment_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    end_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    resolution_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    ttr_deadline: Mapped[date | None] = mapped_column(Date, nullable=True)
    sla_ttr_passed: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    problem_ref: Mapped[str | None] = mapped_column(String(50), nullable=True)  # parent Problem iTop
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    solution: Mapped[str | None] = mapped_column(Text, nullable=True)
    public_log: Mapped[str | None] = mapped_column(Text, nullable=True)  # JSON entries iTop
    private_log: Mapped[str | None] = mapped_column(Text, nullable=True)  # JSON entries iTop
    extra: Mapped[str | None] = mapped_column(Text, nullable=True)  # JSON field popup ala iTop
    synced_at: Mapped[datetime] = mapped_column(DateTime)
