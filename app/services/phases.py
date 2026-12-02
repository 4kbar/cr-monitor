import re

# Siklus Work Order. Development dan QA Preparation ditampilkan satu kolom bila jadwalnya bertumpuk.
# PIR hanya penanda "siap ditutup", bukan fase.
PHASE_ORDER: list[str] = ["FSD", "TSD", "RDD", "DEV", "QAP", "QAE", "QC", "SIT", "UAT", "DEPLOY"]
PARALLEL = {"QAP"}
PIR = "PIR"
OTHER = "OTHER"  # User Guide dll yang tidak masuk cycle di atas

PHASE_LABELS: dict[str, str] = {
    "FSD": "FSD",
    "TSD": "TSD",
    "RDD": "RDD",
    "DEV": "Development",
    "QAP": "QA Preparation",
    "QAE": "QA Execution",
    "QC": "QC",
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
    (re.compile(r"\bqa\b.*prepar|prepar.*\bqa\b", re.I), "QAP"),
    (re.compile(r"\bqa\b", re.I), "QAE"),
    (re.compile(r"\bqc\b", re.I), "QC"),
    (re.compile(r"\bsit\b", re.I), "SIT"),
    (re.compile(r"\buat\b", re.I), "UAT"),
    (re.compile(r"deploy", re.I), "DEPLOY"),
    (re.compile(r"\b(?:re[ -]?development|development|dev|fix(?:ing)?|bug[ -]?fix(?:ing)?|perbaikan)\b", re.I), "DEV"),
]


def classify_phase(wo_name: str) -> str:
    """Petakan variasi nama WO ke fase pada siklus CR yang baku."""
    for pattern, phase in _RULES:
        if pattern.search(wo_name):
            return phase
    return OTHER
