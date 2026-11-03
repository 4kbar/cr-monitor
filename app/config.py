import json
import os
from dataclasses import dataclass, field
from pathlib import Path

_ENV_FILE = Path(__file__).resolve().parent.parent / ".env"

# Pemetaan field WorkOrder -> nama field di iTop. Default mengikuti header export Excel
# ("Agent->Full name" = friendlyname dari external key agent_id, dst). Ubah lewat ITOP_FIELD_MAP.
DEFAULT_FIELD_MAP: dict[str, str] = {
    "team": "team_id_friendlyname",
    "agent": "agent_id_friendlyname",
    "ticket": "ticket_ref",  # terkonfirmasi dari collection Postman (class WorkOrder)
    "name": "name",
    "description": "description",
    "status": "status",
    "start_date": "start_date",
    "end_date": "end_date",
    # Notes & progress di Excel kemungkinan diisi manual, bukan field iTop.
    # String kosong = tidak diambil dari iTop (tetap diisi dari aplikasi).
    "notes": "",
    "progress": "",
}


def load_env_file(path: Path = _ENV_FILE) -> None:
    """Loader .env sederhana (KEY=VALUE); env OS yang sudah ada tidak ditimpa."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


@dataclass
class ItopConfig:
    base_url: str
    user: str | None = None
    password: str | None = None
    token: str | None = None
    itop_class: str = "WorkOrder"
    oql: str | None = None
    field_map: dict[str, str] = field(default_factory=lambda: dict(DEFAULT_FIELD_MAP))
    closed_statuses: tuple[str, ...] = ("closed", "resolved")
    verify_ssl: bool = True
    api_version: str = "1.3"
    page_size: int = 500

    @property
    def query(self) -> str:
        return self.oql or f"SELECT {self.itop_class}"

    @classmethod
    def from_env(cls) -> "ItopConfig | None":
        """None kalau iTop belum dikonfigurasi (ITOP_URL kosong)."""
        url = os.getenv("ITOP_URL", "").strip().rstrip("/")
        if not url:
            return None
        field_map = dict(DEFAULT_FIELD_MAP)
        raw_map = os.getenv("ITOP_FIELD_MAP", "").strip()
        if raw_map:
            field_map.update(json.loads(raw_map))
        closed = os.getenv("ITOP_CLOSED_STATUSES", "closed,resolved")
        return cls(
            base_url=url,
            user=os.getenv("ITOP_USER") or None,
            password=os.getenv("ITOP_PASSWORD") or None,
            token=os.getenv("ITOP_TOKEN") or None,
            itop_class=os.getenv("ITOP_CLASS", "WorkOrder"),
            oql=os.getenv("ITOP_OQL") or None,
            field_map=field_map,
            closed_statuses=tuple(s.strip().lower() for s in closed.split(",") if s.strip()),
            verify_ssl=os.getenv("ITOP_VERIFY_SSL", "true").lower() != "false",
            api_version=os.getenv("ITOP_API_VERSION", "1.3"),
        )
