"""Every business calculation of the PARCO Fuel System backend.

They are pure functions: no database, no network. Each one is unit-tested
on its own (tests/test_calculations.py), and the audit (audit/audit.py)
recomputes the API's figures from the raw tables with its own code, so a
mistake here can't hide behind the same mistake there.

Money and litres are Decimal throughout. A float can't hold 0.1 exactly,
and a till that drifts by a paisa every few thousand sales is wrong;
Decimal matches PostgreSQL's numeric columns digit for digit.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import ROUND_FLOOR, ROUND_HALF_UP, Decimal
from typing import Iterable

GRADES = ("Petrol", "Diesel", "Hi-Octane")

# The limits the Flutter app's forms enforce (lib/models/station.dart), so
# the API accepts exactly what the app lets an owner type.
MAX_SIGNUP_STATIONS = 20
# An owner's password, chosen at sign-up (the app checks the same).
MIN_PASSWORD_LENGTH = 8
MAX_NOZZLES_PER_GRADE = 40
MAX_CAPACITY_LITRES = Decimal(1_000_000)

# The vehicle log (the app's Logs tab, lib/models/log_entry.dart): the most
# litres one entry may record (VehicleLogEntry.maxLitres), who carried the
# fuel (DeliveryVehicle) and the entry's state (LogStatus).
MAX_LOG_LITRES = Decimal(50_000)
LOG_VEHICLES = ("self", "carriage")
LOG_STATUSES = ("completed", "pending")

# A new tank's reorder threshold, until the owner sets one: a quarter of
# the tank (Station.defaultThresholdFraction in the app).
DEFAULT_THRESHOLD_FRACTION = Decimal("0.25")

SALES_PERIODS = ("today", "weekly", "monthly", "yearly")

CENT = Decimal("0.01")
ZERO = Decimal(0)
ONE = Decimal(1)


# ---- Rounding and formatting ------------------------------------------------

def money(value: Decimal) -> Decimal:
    """Rounds to 2 decimal places, halves away from zero: exactly what
    PostgreSQL's round(numeric, 2) does and what numeric(..., 2) stores."""
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def stored_litres(value: Decimal) -> Decimal:
    """Litres as the numeric(..., 2) columns store them, rounded the same
    way as money. The API rounds a typed amount with this before checking
    it, so the figure it checks is exactly the figure it saves."""
    return money(value)


def format_thousands(value: Decimal | int | float) -> str:
    """'1,512,000'. Rounded DOWN to whole litres/rupees, so a limit named in
    a message ("Only 3,000 L of space left") always passes the check."""
    whole = int(Decimal(str(value)).to_integral_value(rounding=ROUND_FLOOR))
    return f"{whole:,}"


# ---- Sales ------------------------------------------------------------------

def sale_total(litres: Decimal, unit_price: Decimal) -> Decimal:
    """What a sale costs the customer: litres x price per litre, rounded to
    the paisa. The sales table's CHECK (sales_total_matches_liters) holds
    every stored total to this same rule."""
    return money(litres * unit_price)


# ---- Tanks and reorders -----------------------------------------------------

def default_threshold(capacity: Decimal) -> Decimal:
    """A new tank's low-stock threshold: a quarter of its capacity."""
    return money(capacity * DEFAULT_THRESHOLD_FRACTION)


def space_left(capacity: Decimal, current_volume: Decimal) -> Decimal:
    """How much more the tank can physically take right now."""
    return max(capacity - current_volume, ZERO)


def room_to_order(capacity: Decimal, current_volume: Decimal, pending: Decimal) -> Decimal:
    """How much may still be ordered: the space left minus what is already
    on order (pending purchase orders). Otherwise an 18,000 L gap could be
    ordered twice."""
    return max(space_left(capacity, current_volume) - pending, ZERO)


def reorder_problem(
    capacity: Decimal, current_volume: Decimal, pending: Decimal, litres: Decimal
) -> str | None:
    """Why an order of [litres] can't be placed, or None when it fits. The
    messages are the ones the app's Create Reorder screen shows."""
    if space_left(capacity, current_volume) < ONE:
        return "Tank is full."
    room = room_to_order(capacity, current_volume, pending)
    if room < ONE:
        return "Already fully on order."
    if litres > room:
        on_order = f" ({format_thousands(pending)} L already on order)" if pending > 0 else ""
        return f"Only {format_thousands(room)} L of space left{on_order}."
    return None


def tank_health(current_volume: Decimal, threshold: Decimal, capacity: Decimal) -> str:
    """'healthy' at or above the threshold, 'low' from half the threshold,
    'critical' below that (or for a tank with no capacity): the app's
    TankStock.health rule."""
    if capacity <= 0:
        return "critical"
    if current_volume >= threshold:
        return "healthy"
    if current_volume >= threshold / 2:
        return "low"
    return "critical"


# ---- Setting up stations ----------------------------------------------------

def signup_stations(station_name: str, count: int) -> list[tuple[str, str]]:
    """(name, status) for each station a new account starts with: the named
    one active, the rest of [count] (clamped to 1..MAX_SIGNUP_STATIONS)
    pending as 'Station N' until set up."""
    total = min(max(count, 1), MAX_SIGNUP_STATIONS)
    return [(station_name, "active")] + [(f"Station {i}", "pending") for i in range(2, total + 1)]


@dataclass(frozen=True)
class NozzleSlot:
    grade: str
    pump_number: int
    nozzle_number: int


def nozzle_layout(nozzle_counts: dict[str, int]) -> list[NozzleSlot]:
    """Where each nozzle of a new station goes: two nozzles to a pump, one
    grade per pump, pumps numbered from 1 across the grades in GRADES
    order (the app's Station.fromSetup layout)."""
    slots: list[NozzleSlot] = []
    pump = 0
    for grade in GRADES:
        for i in range(nozzle_counts.get(grade, 0)):
            if i % 2 == 0:
                pump += 1
            slots.append(NozzleSlot(grade, pump, 1 if i % 2 == 0 else 2))
    return slots


# ---- Report periods ---------------------------------------------------------

@dataclass(frozen=True)
class Bucket:
    """One row of a sales report: [start, end) in station-local time."""

    label: str
    start: datetime
    end: datetime


def add_months(moment: datetime, months: int) -> datetime:
    """The same day-of-month [months] later (used on the 1st, which every
    month has)."""
    index = moment.month - 1 + months
    return moment.replace(year=moment.year + index // 12, month=index % 12 + 1)


def period_buckets(period: str, now: datetime) -> list[Bucket]:
    """A period's report rows, oldest first, as of [now] (station-local):
    - today: midnight to midnight;
    - weekly: the last 7 days, the last one being today;
    - monthly: the last 4 seven-day weeks, the last one being the last 7 days;
    - yearly: the last 12 calendar months, the last one being this month.
    So the periods nest: today is the last weekly row, and the last monthly
    row covers exactly the weekly rows."""
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    day = timedelta(days=1)
    if period == "today":
        return [Bucket("Today", today, today + day)]
    if period == "weekly":
        return [Bucket(f"Day {i + 1}", today - (6 - i) * day, today - (5 - i) * day) for i in range(7)]
    if period == "monthly":
        first = today - 27 * day
        return [Bucket(f"Week {i + 1}", first + 7 * i * day, first + 7 * (i + 1) * day) for i in range(4)]
    if period == "yearly":
        this_month = today.replace(day=1)
        return [
            Bucket(f"Month {i + 1}", add_months(this_month, i - 11), add_months(this_month, i - 10))
            for i in range(12)
        ]
    raise ValueError(f"Unknown period {period!r}")


def period_window(period: str, now: datetime) -> tuple[datetime, datetime]:
    """The whole span a period covers: its first row's start to its last
    row's end."""
    buckets = period_buckets(period, now)
    return buckets[0].start, buckets[-1].end


# ---- Cost and profit --------------------------------------------------------

def weighted_average_cost(deliveries: Iterable[tuple[Decimal, Decimal]]) -> Decimal | None:
    """The average cost of a litre in stock: every delivery's (litres,
    cost per litre) weighted by its litres, so 20,000 L at 45 and 5,000 L
    at 50 average 46, not 47.5. None when nothing has been delivered."""
    total_litres = ZERO
    total_cost = ZERO
    for litres, cost_per_litre in deliveries:
        total_litres += litres
        total_cost += litres * cost_per_litre
    if total_litres <= 0:
        return None
    return total_cost / total_litres


@dataclass(frozen=True)
class Profit:
    """Gross profit for some litres sold: revenue minus what the fuel cost."""

    litres: Decimal
    revenue: Decimal
    average_price: Decimal | None
    cost_per_litre: Decimal | None
    cogs: Decimal | None
    gross_profit: Decimal | None
    margin_percent: Decimal | None


def gross_profit(litres: Decimal, revenue: Decimal, cost_per_litre: Decimal | None) -> Profit:
    """- average price = revenue / litres;
    - COGS (cost of goods sold) = litres x weighted average cost;
    - gross profit = revenue - COGS;
    - margin = gross profit / revenue x 100.
    Money is rounded to the paisa and the margin to 2 decimals; the
    unknowns (no litres, no cost, no revenue) are None, never a made-up 0."""
    average_price = money(revenue / litres) if litres > 0 else None
    cogs = money(litres * cost_per_litre) if cost_per_litre is not None else None
    profit = revenue - cogs if cogs is not None else None
    margin = money(profit / revenue * 100) if profit is not None and revenue > 0 else None
    return Profit(
        litres=litres,
        revenue=revenue,
        average_price=average_price,
        cost_per_litre=cost_per_litre.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
        if cost_per_litre is not None
        else None,
        cogs=cogs,
        gross_profit=profit,
        margin_percent=margin,
    )


def total_profit(grades: list[Profit]) -> Profit:
    """The station's totals across grades. COGS (and so profit and margin)
    is only totalled when every grade that sold anything has a known cost."""
    litres = sum((g.litres for g in grades), ZERO)
    revenue = sum((g.revenue for g in grades), ZERO)
    costs_known = all(g.cogs is not None for g in grades if g.litres > 0)
    cogs = sum((g.cogs for g in grades if g.cogs is not None), ZERO) if costs_known else None
    profit = revenue - cogs if cogs is not None else None
    return Profit(
        litres=litres,
        revenue=revenue,
        average_price=money(revenue / litres) if litres > 0 else None,
        cost_per_litre=None,
        cogs=cogs,
        gross_profit=profit,
        margin_percent=money(profit / revenue * 100) if profit is not None and revenue > 0 else None,
    )
