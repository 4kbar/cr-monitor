import re

# Urutan cycle CR. PIR hanya penanda "siap ditutup", progresnya tidak ditampilkan.
PHASE_ORDER: list[str] = ["FSD", "TSD", "RDD", "DEV", "SIT", "UAT", "DEPLOY"]
PIR = "PIR"
OTHER = "OTHER"  # QA/QC/User Guide dll yang tidak masuk cycle di atas

PHASE_LABELS: dict[str, str] = {
    "FSD": "FSD",
    "TSD": "TSD",
    "RDD": "RDD",
    "DEV": "Development",
    "SIT": "SIT",
    "UAT": "UAT",
    "DEPLOY": "Deployment",
    PIR: "PIR",
    OTHER: "Lainnya",
}

# Urutan penting: pola pertama yang cocok yang dipakai
_RULES: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\bfsd\b", re.I), "FSD"),
    (re.compile(r"\btsd\b", re.I), "TSD"),
    (re.compile(r"\brdd\b", re.I), "RDD"),
    (re.compile(r"\bpir\b", re.I), PIR),
    (re.compile(r"\bsit\b", re.I), "SIT"),
    (re.compile(r"\buat\b", re.I), "UAT"),
    (re.compile(r"deploy", re.I), "DEPLOY"),
    (re.compile(r"develop|\bdev\b", re.I), "DEV"),
]


def classify_phase(wo_name: str) -> str:
    """Petakan nama WO bebas ("Deployment RMS", "FSD Rev.1") ke kode phase baku."""
    for pattern, phase in _RULES:
        if pattern.search(wo_name):
            return phase
    return OTHER
