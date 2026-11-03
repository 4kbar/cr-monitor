"""Diagnosa koneksi iTop sebelum dipakai di aplikasi.

Jalankan dari folder cr-monitor:
    .venv\\Scripts\\python.exe scripts\\itop_check.py

Langkah: (1) tes kredensial, (2) ambil 1 object contoh dengan SEMUA field ("*")
supaya nama field asli terlihat dan ITOP_FIELD_MAP bisa disesuaikan,
(3) tampilkan hasil pemetaan dengan konfigurasi saat ini.
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import ItopConfig, load_env_file  # noqa: E402
from app.services.sources import ItopSource, SourceError  # noqa: E402


def main() -> int:
    load_env_file()
    config = ItopConfig.from_env()
    if config is None:
        print("ITOP_URL belum diisi di .env")
        return 1
    source = ItopSource(config)
    try:
        print("1) ", source.check())
        # Output "*" hanya untuk diagnosa: ganti field_map sementara
        config.field_map = {"all": "*"}
        sample = source.fetch_raw(limit=1)
        print(f"2)  Class {config.itop_class}: {len(sample)} object contoh")
        if sample:
            print(json.dumps(sample[0], indent=2, ensure_ascii=False, default=str))
        else:
            print("    Tidak ada object. Cek ITOP_CLASS / ITOP_OQL.")
    except SourceError as exc:
        print("GAGAL:", exc)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
