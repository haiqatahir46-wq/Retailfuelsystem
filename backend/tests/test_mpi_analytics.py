"""The MPI analysis (mpi_analytics): its work functions, and a real run
under mpiexec with made-up data when MS-MPI and mpi4py are installed."""
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from mpi_analytics.work import PERIODS, aggregate, merge, replay_tank, sale_total_c, split, tank_ok

TODAY = 740_000  # a day number (date.toordinal())


def test_split_makes_equal_shares_that_cover_everything():
    for n, parts in [(10, 3), (7300, 4), (3, 4), (0, 2), (5, 1)]:
        pieces = split(list(range(n)), parts)
        assert len(pieces) == parts
        assert [x for p in pieces for x in p] == list(range(n))  # nothing lost, nothing twice, in order
        assert max(map(len, pieces)) - min(map(len, pieces)) <= 1
    with pytest.raises(ValueError):
        split([1], 0)


def test_sale_total_rounds_half_up_to_the_paisa():
    assert sale_total_c(1001, 4999) == 50040  # 10.01 L x 49.99 = 500.3999 -> 500.40
    assert sale_total_c(2540, 5000) == 127000  # 25.40 L x 50 = 1,270.00
    assert sale_total_c(1, 5) == 0  # 0.01 x 0.05 = 0.0005 -> 0.00
    assert sale_total_c(10, 5) == 1  # 0.10 x 0.05 = 0.005 -> 0.01 (half up)


def test_aggregate_puts_each_sale_in_every_period_it_belongs_to():
    rows = [
        (1, "Petrol", TODAY, 1000, 5000, 50000),       # today
        (1, "Petrol", TODAY - 6, 2000, 5000, 100000),  # in 7 days
        (1, "Petrol", TODAY - 7, 400, 5000, 20000),    # 28 days, not 7
        (1, "Petrol", TODAY - 300, 100, 5000, 5000),   # all time only
        (2, "Diesel", TODAY, 1000, 4800, 48001),       # a wrong total (should be 48000)
        (1, "Petrol", TODAY + 1, 100, 5000, 5000),     # dated after today: in no period
    ]
    totals, seen, bad = aggregate(rows, TODAY)
    petrol = totals[(1, "Petrol")]
    assert petrol["today"] == [1000, 50000, 1]
    assert petrol["7 days"] == [3000, 150000, 2]
    assert petrol["28 days"] == [3400, 170000, 3]
    assert petrol["all time"] == [3500, 175000, 4]
    assert totals[(2, "Diesel")]["today"] == [1000, 48001, 1]
    assert (seen, bad) == (6, 1)


def test_merging_the_shares_gives_the_same_as_one_process():
    rows = [(s, g, TODAY - d, 100 + d, 5000, (100 + d) * 50) for s in (1, 2) for g in ("Petrol", "Diesel")
            for d in range(40)]
    whole, seen, bad = aggregate(rows, TODAY)
    for parts in (1, 2, 3, 4, 7):
        shares = [aggregate(piece, TODAY) for piece in split(rows, parts)]
        assert merge(s[0] for s in shares) == whole
        assert sum(s[1] for s in shares) == seen and sum(s[2] for s in shares) == bad


def test_repeat_scales_every_total_exactly():
    rows = [(1, "Petrol", TODAY, 1000, 5000, 50000), (1, "Diesel", TODAY - 3, 200, 4800, 9600)]
    once, seen1, _ = aggregate(rows, TODAY)
    thrice, seen3, _ = aggregate(rows, TODAY, repeat=3)
    assert seen3 == 3 * seen1
    for key, periods in once.items():
        assert thrice[key] == {p: [v * 3 for v in vals] for p, vals in periods.items()}


def test_replaying_a_tank_finds_its_opening_lowest_and_highest_level():
    # Level now 600 after +500, -800, +300: it opened at 600, fell to 300 and peaked at 1100.
    result = replay_tank(7, capacity_c=1000, level_c=600, changes_c=[500, -800, 300])
    assert result == (7, 600, 300, 1100, 3)
    assert not tank_ok(1000, result)  # 1,100 is over the 1,000 capacity
    assert tank_ok(2000, result)
    assert replay_tank(8, 1000, 400, []) == (8, 400, 400, 400, 0)
    assert replay_tank(7, 1000, 600, [500, -800, 300], repeat=5) == result


def test_every_period_is_named():
    assert list(PERIODS) == ["today", "7 days", "28 days", "all time"]


MPIEXEC = shutil.which("mpiexec") or (r"C:\Program Files\Microsoft MPI\Bin\mpiexec.exe"
                                      if Path(r"C:\Program Files\Microsoft MPI\Bin\mpiexec.exe").exists() else None)


@pytest.mark.skipif(MPIEXEC is None, reason="MS-MPI isn't installed")
@pytest.mark.parametrize("processes", [1, 2])
def test_a_real_mpi_run_gives_the_same_answer_as_one_process(processes):
    pytest.importorskip("mpi4py")
    done = subprocess.run([MPIEXEC, "-n", str(processes), sys.executable, "-m", "mpi_analytics", "--selftest"],
                          cwd=Path(__file__).resolve().parent.parent, capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stdout + done.stderr
    assert "VERIFIED" in done.stdout and "NOT VERIFIED" not in done.stdout
    assert f"{processes} process(es)" in done.stdout
