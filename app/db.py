import os
from collections.abc import Iterator
from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

# Lokasi database bisa diganti lewat env CR_DB_URL (mis. untuk test)
_DEFAULT_PATH = Path(__file__).resolve().parent.parent / "data" / "cr_monitor.db"
DATABASE_URL = os.getenv("CR_DB_URL", f"sqlite:///{_DEFAULT_PATH}")

engine = create_engine(DATABASE_URL, connect_args={"check_same_thread": False})
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


def init_db() -> None:
    from app import models  # noqa: F401  (daftarkan tabel ke metadata)

    Base.metadata.create_all(engine)
    _add_missing_columns()
    _migrate_work_order_phases()


def _migrate_work_order_phases() -> None:
    """Peta ulang fase tersimpan dari nama WO menurut workflow yang berlaku."""
    from sqlalchemy import text

    from app.services.phases import classify_phase

    with engine.begin() as conn:
        rows = conn.execute(text("SELECT id, name, phase FROM work_orders")).all()
        for wo_id, name, old_phase in rows:
            phase = classify_phase(name or "")
            if phase != old_phase:
                conn.execute(text("UPDATE work_orders SET phase = :p WHERE id = :i"),
                             {"p": phase, "i": wo_id})


# Nama lama dipertahankan agar pemanggil migrasi internal yang sudah ada tetap kompatibel.
_migrate_qa_phase = _migrate_work_order_phases


def _add_missing_columns() -> None:
    """create_all tidak menambah kolom di tabel lama; tambahkan yang baru secara manual."""
    from sqlalchemy import inspect, text

    insp = inspect(engine)
    for table in Base.metadata.sorted_tables:
        have = {c["name"] for c in insp.get_columns(table.name)}
        for col in table.columns:
            if col.name not in have:
                ddl = col.type.compile(engine.dialect)
                with engine.begin() as conn:
                    conn.execute(text(f'ALTER TABLE {table.name} ADD COLUMN {col.name} {ddl}'))


def get_db() -> Iterator[Session]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
