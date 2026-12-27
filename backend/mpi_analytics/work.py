"""The work each MPI process does, as plain functions with no MPI in them, so
they can be unit-tested and run serially for comparison.

Amounts travel as whole numbers, never floating point: litres and prices
in hundredths (12.34 L -> 1234), so every sum is exact and the parallel
answer can be compared with PostgreSQL's to the paisa.

A sale row is (station_id, grade, day, litres_c, price_c, total_c), where
day is the sale's station-local date as a day number (date.toordinal()).
"""
from __future__ import annotations

from collections import defaultdict
from typing import Iterable, Sequence

# Report periods: name -> how many days before today the period starts
# (0 = today only, None = all time).
PERIODS: dict[str, int | None] = {"today": 0, "7 days": 6, "28 days": 27, "all time": None}

Row = tuple[int, str, int, int, int, int]
# (station, grade) -> period -> [litres_c, revenue_c, sales]
Totals = dict[tuple[int, str], dict[str, list[int]]]


def split(items: Sequence, parts: int) -> list[list]:
    """[items] cut into [parts] contiguous pieces whose sizes differ by at
    most one (the first len % parts pieces get the extra item)."""
    if parts < 1:
        raise ValueError("parts must be at least 1")
    base, extra = divmod(len(items), parts)
    pieces, start = [], 0
    for i in range(parts):
        size = base + (1 if i < extra else 0)
        pieces.append(list(items[start:start + size]))
        start += size
    return pieces


def sale_total_c(litres_c: int, price_c: int) -> int:
    """litres x price rounded half up to the paisa, in hundredths: the
    same rule as PostgreSQL's round(liters * unit_price, 2) for these
    positive amounts."""
    return (litres_c * price_c + 50) // 100


def aggregate(rows: Iterable[Row], today: int, repeat: int = 1) -> tuple[Totals, int, int]:
    """One process's share of the sales analysis: litres, revenue and the
    number of sales per (station, grade) for each period, plus how many
    rows were looked at and how many have a total that isn't litres x
    price. [repeat] processes the same rows that many times, standing in
    for that much more data (benchmarks only; results scale exactly)."""
    totals: Totals = defaultdict(lambda: {p: [0, 0, 0] for p in PERIODS})
    starts = {p: (None if back is None else today - back) for p, back in PERIODS.items()}
    rows = list(rows)
    seen = bad = 0
    for _ in range(repeat):
        for station, grade, day, litres_c, price_c, total_c in rows:
            seen += 1
            if total_c != sale_total_c(litres_c, price_c):
                bad += 1
            cell = totals[(station, grade)]
            for period, start in starts.items():
                if (start is None or day >= start) and day <= today:
                    acc = cell[period]
                    acc[0] += litres_c
                    acc[1] += total_c
                    acc[2] += 1
    return dict(totals), seen, bad


def merge(partials: Iterable[Totals]) -> Totals:
    """Adds the processes' partial totals together (the reduce step)."""
    merged: Totals = {}
    for part in partials:
        for key, periods in part.items():
            into = merged.setdefault(key, {p: [0, 0, 0] for p in PERIODS})
            for period, (litres_c, revenue_c, sales) in periods.items():
                acc = into[period]
                acc[0] += litres_c
                acc[1] += revenue_c
                acc[2] += sales
    return merged


def replay_tank(tank_id: int, capacity_c: int, level_c: int, changes_c: Sequence[int],
                repeat: int = 1) -> tuple[int, int, int, int, int]:
    """Replays one tank's stock movements, oldest first. The tank's opening
    stock is its level now minus every movement; from there the level must
    stay between 0 and the capacity. Returns (tank_id, opening_c, lowest_c,
    highest_c, movements). [repeat]: benchmarks only, as in aggregate."""
    opening = lowest = highest = level_c - sum(changes_c)
    for _ in range(repeat):
        level = opening
        lowest = highest = opening
        for change in changes_c:
            level += change
            if level < lowest:
                lowest = level
            if level > highest:
                highest = level
    return tank_id, opening, lowest, highest, len(changes_c)


def tank_ok(capacity_c: int, result: tuple[int, int, int, int, int]) -> bool:
    _, opening, lowest, highest, _ = result
    return 0 <= opening <= capacity_c and lowest >= 0 and highest <= capacity_c
