"""Every business calculation, checked against figures worked out by hand."""
from datetime import datetime, timedelta
from decimal import Decimal as D

import pytest

from app import calculations as calc


# ---- Rounding and formatting ---------------------------------------------------

@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("2.345", "2.35"),    # a half rounds up, like PostgreSQL's round(x, 2)
        ("2.344", "2.34"),
        ("-2.345", "-2.35"),  # and away from zero below it
        ("0.005", "0.01"),
        ("1666.5", "1666.50"),
    ],
)
def test_money_rounds_half_away_from_zero(value, expected):
    assert calc.money(D(value)) == D(expected)
    assert str(calc.money(D(value))) == expected


def test_stored_litres_matches_a_numeric_2_column():
    assert calc.stored_litres(D("100.005")) == D("100.01")
    assert calc.stored_litres(D("1234.564")) == D("1234.56")


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (1512000, "1,512,000"),
        (D("999.99"), "999"),      # rounded down, never up
        (D("6000.5"), "6,000"),
        (0, "0"),
        (25000.0, "25,000"),
        (D("-1.5"), "-2"),         # floor, as the Dart formatter does
    ],
)
def test_format_thousands(value, expected):
    assert calc.format_thousands(value) == expected


# ---- Sales ------------------------------------------------------------------------

@pytest.mark.parametrize(
    ("litres", "price", "total"),
    [
        ("33.33", "50.00", "1666.50"),
        ("10.01", "49.99", "500.40"),  # 500.3999
        ("0.5", "0.01", "0.01"),       # 0.005, a half
        ("18000", "50", "900000.00"),
    ],
)
def test_sale_total_is_litres_times_price_to_the_paisa(litres, price, total):
    assert calc.sale_total(D(litres), D(price)) == D(total)


# ---- Tanks and reorders -----------------------------------------------------------

@pytest.mark.parametrize(
    ("capacity", "threshold"),
    [("25000", "6250.00"), ("10001", "2500.25"), ("3", "0.75"), ("0.03", "0.01")],
)
def test_default_threshold_is_a_quarter(capacity, threshold):
    assert calc.default_threshold(D(capacity)) == D(threshold)


def test_space_left_and_room_to_order():
    assert calc.space_left(D(25000), D(7000)) == D(18000)
    assert calc.space_left(D(25000), D(26000)) == 0  # never negative
    assert calc.room_to_order(D(25000), D(7000), D(2000)) == D(16000)
    assert calc.room_to_order(D(25000), D(7000), D(20000)) == 0


@pytest.mark.parametrize(
    ("capacity", "current", "pending", "litres", "problem"),
    [
        (25000, 25000, 0, 1, "Tank is full."),
        (25000, "24999.5", 0, 1, "Tank is full."),              # under 1 L of space
        (25000, 5000, "19999.5", 1, "Already fully on order."),  # under 1 L of room
        (25000, 7000, 2000, "16000.01", "Only 16,000 L of space left (2,000 L already on order)."),
        (25000, 7000, 0, 18001, "Only 18,000 L of space left."),
        # The figure named is rounded down, so ordering exactly it passes.
        (25000, "23999.25", 0, 1001, "Only 1,000 L of space left."),
        (25000, 7000, 2000, 16000, None),
        (25000, 7000, 0, 18000, None),
        (25000, "23999.25", 0, 1000, None),
    ],
)
def test_reorder_problem(capacity, current, pending, litres, problem):
    assert calc.reorder_problem(D(capacity), D(current), D(pending), D(litres)) == problem


@pytest.mark.parametrize(
    ("current", "threshold", "capacity", "health"),
    [
        (18000, 18000, 25000, "healthy"),   # at the threshold is healthy
        ("17999.99", 18000, 25000, "low"),
        (9000, 18000, 25000, "low"),        # half the threshold is still low
        ("8999.99", 18000, 25000, "critical"),
        (0, 0, 25000, "healthy"),           # no threshold set
        (100, 50, 0, "critical"),           # a tank with no capacity
    ],
)
def test_tank_health(current, threshold, capacity, health):
    assert calc.tank_health(D(current), D(threshold), D(capacity)) == health


# ---- Setting up stations ------------------------------------------------------------

def test_signup_stations():
    assert calc.signup_stations("Main", 3) == [
        ("Main", "active"),
        ("Station 2", "pending"),
        ("Station 3", "pending"),
    ]
    assert calc.signup_stations("Main", 0) == [("Main", "active")]
    assert len(calc.signup_stations("Main", 50)) == calc.MAX_SIGNUP_STATIONS


def test_nozzle_layout_two_per_pump_one_grade_per_pump():
    slots = calc.nozzle_layout({"Petrol": 3, "Diesel": 2, "Hi-Octane": 1})
    assert [(s.grade, s.pump_number, s.nozzle_number) for s in slots] == [
        ("Petrol", 1, 1),
        ("Petrol", 1, 2),
        ("Petrol", 2, 1),
        ("Diesel", 3, 1),
        ("Diesel", 3, 2),
        ("Hi-Octane", 4, 1),
    ]
    assert calc.nozzle_layout({"Petrol": 0}) == []


# ---- Report periods ----------------------------------------------------------------

NOW = datetime(2026, 3, 15, 14, 30)


def _spans(period, now=NOW):
    return [(b.label, b.start, b.end) for b in calc.period_buckets(period, now)]


def test_today_is_midnight_to_midnight():
    assert _spans("today") == [("Today", datetime(2026, 3, 15), datetime(2026, 3, 16))]


def test_weekly_is_the_last_seven_days_ending_today():
    spans = _spans("weekly")
    assert len(spans) == 7
    assert spans[0] == ("Day 1", datetime(2026, 3, 9), datetime(2026, 3, 10))
    assert spans[-1] == ("Day 7", datetime(2026, 3, 15), datetime(2026, 3, 16))


def test_monthly_is_four_weeks_the_last_being_the_last_seven_days():
    # 2026 is not a leap year: 15 March - 27 days = 16 February.
    assert _spans("monthly") == [
        ("Week 1", datetime(2026, 2, 16), datetime(2026, 2, 23)),
        ("Week 2", datetime(2026, 2, 23), datetime(2026, 3, 2)),
        ("Week 3", datetime(2026, 3, 2), datetime(2026, 3, 9)),
        ("Week 4", datetime(2026, 3, 9), datetime(2026, 3, 16)),
    ]


def test_monthly_in_a_leap_year():
    spans = _spans("monthly", datetime(2028, 3, 1, 10))
    assert spans[0][1] == datetime(2028, 2, 3)  # 29 days in February 2028
    assert spans[-1][1:] == (datetime(2028, 2, 24), datetime(2028, 3, 2))


def test_yearly_is_twelve_calendar_months_ending_this_month():
    spans = _spans("yearly")
    assert spans[0] == ("Month 1", datetime(2025, 4, 1), datetime(2025, 5, 1))
    assert spans[-1] == ("Month 12", datetime(2026, 3, 1), datetime(2026, 4, 1))


def test_yearly_across_new_year():
    spans = _spans("yearly", datetime(2026, 1, 10))
    assert spans[-2][1:] == (datetime(2025, 12, 1), datetime(2026, 1, 1))
    assert spans[-1][1:] == (datetime(2026, 1, 1), datetime(2026, 2, 1))
    assert spans[0][1] == datetime(2025, 2, 1)


def test_every_period_is_gapless_and_the_periods_nest_on_every_day_of_two_years():
    day = datetime(2027, 1, 1, 23, 59)
    while day.year < 2029:  # includes 29 February 2028
        buckets = {p: calc.period_buckets(p, day) for p in calc.SALES_PERIODS}
        for rows in buckets.values():
            for earlier, later in zip(rows, rows[1:]):
                assert earlier.end == later.start
            assert all(b.start < b.end for b in rows)
        today = buckets["today"][0]
        assert (buckets["weekly"][-1].start, buckets["weekly"][-1].end) == (today.start, today.end)
        assert buckets["monthly"][-1].start == buckets["weekly"][0].start
        assert buckets["monthly"][-1].end == today.end
        assert buckets["yearly"][-1].start <= today.start < buckets["yearly"][-1].end
        day += timedelta(days=1)


def test_period_window_and_unknown_period():
    assert calc.period_window("monthly", NOW) == (datetime(2026, 2, 16), datetime(2026, 3, 16))
    with pytest.raises(ValueError):
        calc.period_buckets("daily", NOW)


def test_add_months():
    assert calc.add_months(datetime(2026, 11, 1), 2) == datetime(2027, 1, 1)
    assert calc.add_months(datetime(2026, 1, 1), -1) == datetime(2025, 12, 1)
    assert calc.add_months(datetime(2026, 1, 1), -13) == datetime(2024, 12, 1)


# ---- Cost and profit --------------------------------------------------------------

def test_weighted_average_cost_weights_by_litres():
    assert calc.weighted_average_cost([(D(20000), D(45)), (D(5000), D(50))]) == D(46)  # not 47.5
    assert calc.weighted_average_cost([(D(1000), D("45.00")), (D(3000), D("47.00"))]) == D("46.5")
    assert calc.weighted_average_cost([]) is None
    assert calc.weighted_average_cost([(D(0), D(50))]) is None


def test_gross_profit_round_numbers():
    p = calc.gross_profit(D(1000), D("50000.00"), D(46))
    assert (p.average_price, p.cogs, p.gross_profit, p.margin_percent) == (
        D("50.00"), D("46000.00"), D("4000.00"), D("8.00"),
    )


def test_gross_profit_rounds_each_figure_once():
    # COGS = 333.33 x 44.123456 = 14,707.67158848 -> 14,707.67
    # profit = 16,666.50 - 14,707.67 = 1,958.83
    # margin = 1,958.83 / 16,666.50 x 100 = 11.7530... -> 11.75
    p = calc.gross_profit(D("333.33"), D("16666.50"), D("44.123456"))
    assert p.average_price == D("50.00")
    assert p.cost_per_litre == D("44.1235")
    assert p.cogs == D("14707.67")
    assert p.gross_profit == D("1958.83")
    assert p.margin_percent == D("11.75")


def test_gross_profit_unknowns_are_none_not_zero():
    nothing_sold = calc.gross_profit(D(0), D(0), D(46))
    assert nothing_sold.average_price is None
    assert nothing_sold.cogs == 0 and nothing_sold.gross_profit == 0
    assert nothing_sold.margin_percent is None  # 0 / 0 is not 0%
    no_cost = calc.gross_profit(D(10), D(500), None)
    assert (no_cost.cost_per_litre, no_cost.cogs, no_cost.gross_profit, no_cost.margin_percent) == (
        None, None, None, None,
    )


def test_total_profit():
    a = calc.gross_profit(D(1000), D(50000), D(46))  # COGS 46,000
    b = calc.gross_profit(D(500), D(24000), D(44))   # COGS 22,000
    t = calc.total_profit([a, b])
    assert (t.litres, t.revenue, t.cogs, t.gross_profit) == (D(1500), D(74000), D("68000.00"), D("6000.00"))
    assert t.average_price == D("49.33")    # 74,000 / 1,500 = 49.333...
    assert t.margin_percent == D("8.11")    # 6,000 / 74,000 = 8.108...%
    # A grade that sold with no known cost makes the total cost unknown...
    unknown = calc.total_profit([a, calc.gross_profit(D(10), D(500), None)])
    assert unknown.cogs is None and unknown.gross_profit is None
    # ...but one that sold nothing doesn't.
    assert calc.total_profit([a, calc.gross_profit(D(0), D(0), None)]).cogs == D("46000.00")
