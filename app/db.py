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


def get_db() -> Iterator[Session]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
