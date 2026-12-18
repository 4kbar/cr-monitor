from datetime import date

import pytest

from app.services.scheduling import (
    Link,
    Slot,
    add_workdays,
    creates_cycle,
    schedule,
    shift_lags,
    workday_diff,
    workdays_between,
)

# 2026-12-14 = Senin
MON, TUE, WED, THU, FRI = (date(2026, 12, d) for d in range(14, 19))
SAT, SUN, MON2 = date(2026, 12, 19), date(2026, 12, 20), date(2026, 12, 21)


def test_hari_kerja():
    assert workdays_between(MON, FRI) == 5
    assert workdays_between(FRI, MON2) == 2
    assert workdays_between(SAT, SUN) == 0
    assert workdays_between(FRI, MON) == 0
    assert add_workdays(FRI, 1) == MON2
    assert add_workdays(MON2, -1) == FRI
    assert add_workdays(SAT, 0) == MON2
    assert workday_diff(THU, MON2) == 2 and workday_diff(MON2, THU) == -2 and workday_diff(MON, MON) == 0


def test_fs_mendorong_maju_dan_menarik_maju():
    s = {1: Slot(1, "task", MON, WED), 2: Slot(2, "task", MON, TUE)}
    links = [Link(1, 2, "FS")]
    assert schedule(s, links) == {2}
    assert (s[2].start, s[2].end) == (THU, FRI)  # durasi 2 hari kerja tetap

    s[1].end = MON  # predecessor selesai lebih cepat → successor ikut maju
    schedule(s, links)
    assert (s[2].start, s[2].end) == (TUE, WED)


def test_durasi_melewati_akhir_pekan():
    s = {1: Slot(1, "task", MON, THU), 2: Slot(2, "task", MON, WED)}
    schedule(s, [Link(1, 2, "FS")])
    assert (s[2].start, s[2].end) == (FRI, date(2026, 12, 22))


@pytest.mark.parametrize("typ,lag,expected", [
    ("SS", 2, (WED, THU)),
    ("FF", 0, (TUE, WED)),
    ("SF", 0, (FRI, MON2)),  # selesai ≥ mulai predecessor; mulai = 1 hari kerja sebelumnya
    ("FS", -1, (WED, THU)),
])
def test_jenis_dependency(typ, lag, expected):
    pred = Slot(1, "task", MON, WED) if typ != "SF" else Slot(1, "task", MON2, MON2)
    s = {1: pred, 2: Slot(2, "task", MON, TUE)}
    schedule(s, [Link(1, 2, typ, lag)])
    assert (s[2].start, s[2].end) == expected


def test_milestone():
    s = {1: Slot(1, "task", MON, WED), 2: Slot(2, "milestone", MON, MON), 3: Slot(3, "task", MON, MON)}
    schedule(s, [Link(1, 2), Link(2, 3)])
    assert (s[2].start, s[2].end) == (THU, THU)
    assert s[3].start == THU  # FS dari milestone boleh di hari yang sama


def test_beberapa_predecessor_ambil_yang_paling_lambat():
    s = {1: Slot(1, "task", MON, TUE), 2: Slot(2, "task", MON, THU), 3: Slot(3, "task", MON, MON)}
    schedule(s, [Link(1, 3), Link(2, 3)])
    assert s[3].start == FRI


def test_task_tanpa_predecessor_tidak_digeser():
    s = {1: Slot(1, "task", FRI, FRI)}
    assert schedule(s, []) == set() and s[1].start == FRI


def test_siklus():
    links = [Link(1, 2), Link(2, 3)]
    assert creates_cycle(links, 3, 1)
    assert creates_cycle(links, 1, 1)
    assert not creates_cycle(links, 1, 3)
    with pytest.raises(ValueError):
        schedule({i: Slot(i, "task", MON, MON) for i in (1, 2)}, [Link(1, 2), Link(2, 1)])


def test_geser_manual_task_dependent_lewat_lag():
    links = [Link(1, 2, "FS", 0)]
    shift_lags(links, 2)
    assert links[0].lag == 2
    shift_lags(links, -5)  # tidak bisa ditarik melewati batas dependency
    assert links[0].lag == 0
    neg = [Link(1, 2, "FS", -2)]
    shift_lags(neg, -1)
    assert neg[0].lag == -2
