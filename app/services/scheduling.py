"""Hari kerja (Senin–Jumat) dan penjadwalan dependency untuk Project Timeline.

Murni fungsi, tanpa database. Task dengan predecessor dijadwalkan ASAP: tanggal mulainya
selalu = batas paling awal yang diizinkan semua dependency-nya, jadi ikut maju bila
predecessor selesai lebih cepat dan ikut mundur bila predecessor terlambat. Durasi
(hari kerja) task tidak berubah. Task tanpa predecessor tidak pernah digeser otomatis.
"""
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta

DEP_TYPES = ("FS", "SS", "FF", "SF")


def is_workday(d: date) -> bool:
    return d.weekday() < 5


def next_workday(d: date) -> date:
    while not is_workday(d):
        d += timedelta(days=1)
    return d


def add_workdays(d: date, n: int) -> date:
    """Geser n hari kerja (boleh negatif). n = 0 → hari kerja terdekat ke depan."""
    if n == 0:
        return next_workday(d)
    step = 1 if n > 0 else -1
    while n:
        d += timedelta(days=step)
        if is_workday(d):
            n -= step
    return d


def workdays_between(start: date, end: date) -> int:
    """Jumlah hari kerja start..end inklusif (0 bila end < start)."""
    if end < start:
        return 0
    full, rem = divmod((end - start).days + 1, 7)
    count = full * 5
    for i in range(rem):
        count += is_workday(start + timedelta(days=full * 7 + i))
    return count


def workday_diff(a: date, b: date) -> int:
    """Selisih bertanda hari kerja dari a ke b (b lebih lambat → positif)."""
    if b > a:
        return workdays_between(a + timedelta(days=1), b)
    if b < a:
        return -workdays_between(b + timedelta(days=1), a)
    return 0


def duration(start: date, end: date) -> int:
    """Durasi task dalam hari kerja, minimal 1."""
    return max(1, workdays_between(start, end))


@dataclass
class Slot:
    """Jadwal satu task yang bisa digeser oleh penjadwal."""

    id: int
    kind: str  # task | milestone
    start: date
    end: date


@dataclass
class Link:
    pred: int
    succ: int
    type: str = "FS"
    lag: int = 0


def earliest_start(succ: Slot, pred: Slot, link: Link) -> date:
    """Tanggal mulai paling awal successor menurut satu dependency."""
    dur = 1 if succ.kind == "milestone" else duration(succ.start, succ.end)
    if link.type == "FS":
        # Dari milestone (durasi 0) successor boleh mulai di hari yang sama.
        return add_workdays(pred.end, link.lag + (0 if pred.kind == "milestone" else 1))
    if link.type == "SS":
        return add_workdays(pred.start, link.lag)
    min_end = add_workdays(pred.end if link.type == "FF" else pred.start, link.lag)
    return add_workdays(min_end, -(dur - 1))


def topo_order(ids: list[int], links: list[Link]) -> list[int]:
    succs: dict[int, list[int]] = defaultdict(list)
    indeg = {i: 0 for i in ids}
    for link in links:
        if link.pred in indeg and link.succ in indeg:
            succs[link.pred].append(link.succ)
            indeg[link.succ] += 1
    queue = [i for i in ids if indeg[i] == 0]
    order = []
    while queue:
        n = queue.pop(0)
        order.append(n)
        for s in succs[n]:
            indeg[s] -= 1
            if indeg[s] == 0:
                queue.append(s)
    if len(order) != len(ids):
        raise ValueError("Dependency membentuk siklus")
    return order


def schedule(slots: dict[int, Slot], links: list[Link]) -> set[int]:
    """Jadwalkan ulang ASAP semua task yang punya predecessor. Kembalikan id yang berubah."""
    by_succ: dict[int, list[Link]] = defaultdict(list)
    for link in links:
        if link.pred in slots and link.succ in slots:
            by_succ[link.succ].append(link)
    changed: set[int] = set()
    for tid in topo_order(list(slots), links):
        incoming = by_succ.get(tid)
        if not incoming:
            continue
        s = slots[tid]
        start = max(earliest_start(s, slots[link.pred], link) for link in incoming)
        if s.kind == "milestone":
            new_start = new_end = next_workday(start)
        else:
            dur = duration(s.start, s.end)
            new_start = next_workday(start)
            new_end = add_workdays(new_start, dur - 1)
        if (new_start, new_end) != (s.start, s.end):
            s.start, s.end = new_start, new_end
            changed.add(tid)
    return changed


def creates_cycle(links: list[Link], pred: int, succ: int) -> bool:
    """True bila menambah pred → succ membuat siklus (succ sudah menuju pred)."""
    if pred == succ:
        return True
    nexts: dict[int, list[int]] = defaultdict(list)
    for link in links:
        nexts[link.pred].append(link.succ)
    seen, stack = set(), [succ]
    while stack:
        n = stack.pop()
        if n == pred:
            return True
        if n in seen:
            continue
        seen.add(n)
        stack.extend(nexts[n])
    return False


def shift_lags(incoming: list[Link], delta: int) -> None:
    """Geser manual task yang punya predecessor: ubah lag semua dependency-nya sebesar delta.

    Lag tidak diturunkan di bawah 0 (atau di bawah lag negatif yang memang sudah diset),
    sehingga task tidak bisa ditarik melewati batas dependency-nya.
    """
    for link in incoming:
        link.lag = max(link.lag + delta, min(link.lag, 0))
