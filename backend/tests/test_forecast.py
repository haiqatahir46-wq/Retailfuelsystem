"""The sales forecast (app/forecast.py): examples, the split by time, the
check against simple rules, the tank outlook and the once-a-day network."""
import asyncio
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import numpy as np
import pytest

from app import forecast as fc

TODAY = date(2026, 12, 27)  # a Sunday


def _series(values, product="Petrol", station=1):
    values = np.asarray(values, dtype=float)
    return fc.Series(station, product, TODAY - timedelta(days=len(values)), values)


def demo_like_rows(days=365, seed=1):
    """Like seed/demo.sql: two stations, each grade's nozzles selling
    85-115% of a usual volume, times the weekly pattern (Saturday 110%,
    Friday 95%, Sunday 85%)."""
    rng = np.random.default_rng(seed)
    weekly = {5: 0.95, 6: 1.10, 7: 0.85}
    base = {"Petrol": 18000.0, "Diesel": 9000.0, "Hi-Octane": 3000.0}
    nozzles = {1: {"Petrol": 6, "Diesel": 4, "Hi-Octane": 2}, 2: {"Petrol": 4, "Diesel": 2, "Hi-Octane": 2}}
    scale = {1: 1.0, 2: 0.5}
    rows = []
    for station, grades in nozzles.items():
        for product, count in grades.items():
            for k in range(days, 0, -1):
                day = TODAY - timedelta(days=k)
                f = weekly.get(day.isoweekday(), 1.0)
                litres = sum(base[product] * scale[station] * f * (0.85 + 0.3 * rng.random()) / count
                             for _ in range(count))
                rows.append((station, product, day, Decimal(str(round(litres, 2)))))
    return rows


# ---- Building the examples --------------------------------------------------------

def test_series_run_from_the_first_sale_to_yesterday_with_quiet_days_as_zero():
    rows = [(1, "Petrol", TODAY - timedelta(days=5), Decimal("100.5")),
            (1, "Petrol", TODAY - timedelta(days=2), Decimal("80")),
            (1, "Petrol", TODAY, Decimal("999")),                  # today isn't over: left out
            (1, "Kerosene", TODAY - timedelta(days=3), Decimal("5")),  # not one of the three grades
            (2, "Diesel", TODAY - timedelta(days=1), Decimal("40"))]
    series = fc.build_series(rows, TODAY)
    assert [(s.station_id, s.product, s.start, list(s.values)) for s in series] == [
        (1, "Petrol", TODAY - timedelta(days=5), [100.5, 0.0, 0.0, 80.0, 0.0]),
        (2, "Diesel", TODAY - timedelta(days=1), [40.0]),
    ]


def test_the_inputs_are_the_window_over_its_average_and_the_weekday():
    window = np.array([50.0] * 14 + [150.0] * 14)   # average 100
    x, scale = fc.inputs_for(window, TODAY)
    assert scale == 100.0
    assert len(x) == fc.N_INPUTS == 35
    assert list(x[:28]) == [0.5] * 14 + [1.5] * 14
    assert list(x[28:]) == [0, 0, 0, 0, 0, 0, 1]     # Sunday
    assert fc.inputs_for(np.zeros(28), TODAY) is None  # nothing sold: no level to scale by


def test_examples_are_split_by_time_so_no_test_day_is_trained_on():
    values = np.arange(1.0, 201.0)                     # 200 days, all different
    split = fc.make_samples([_series(values)])
    # test period: the last 28 days (172-199); validation: the 28 before (144-171)
    assert (len(split.train), len(split.validation), len(split.test)) == (110, 22, 22)
    trained_on = {round(float(v), 6) for y, s in zip(split.train.Y, split.train.scale) for v in y * s}
    validated_on = {round(float(v), 6) for y, s in zip(split.validation.Y, split.validation.scale) for v in y * s}
    tested_on = {float(v) for y in split.test_actual for v in y}
    assert max(trained_on) < 145 and min(validated_on) >= 145 and max(validated_on) <= 172
    assert min(tested_on) >= 173
    # The two simple rules, for the first test example (last known day d = 171):
    assert list(split.test_last_week[0]) == list(values[165:172])
    assert list(split.test_average[0]) == [values[144:172].mean()] * 7


def test_a_short_series_only_adds_training_examples():
    split = fc.make_samples([_series(np.full(60, 100.0))])
    assert (len(split.train), len(split.validation), len(split.test)) == (60 - 28 - 7 + 1, 0, 0)


def test_wape_is_the_share_of_the_litres_got_wrong():
    assert fc.wape([np.array([90.0, 110.0])], [np.array([100.0, 100.0])]) == pytest.approx(0.1)
    assert fc.wape([np.array([5.0])], [np.array([0.0])]) is None


# ---- Training -------------------------------------------------------------------------

def test_the_network_beats_both_simple_rules_on_demo_like_sales():
    series = fc.build_series(demo_like_rows(), TODAY)
    model = fc.train_model(series, TODAY)
    e = model.test_error
    assert model.series_count == 6 and model.test_samples == 6 * 22
    assert e["network"] < e["lastWeek"] and e["network"] < e["average"]
    assert e["network"] < 0.05                         # off by under 5% of the litres sold


def test_too_little_history_is_refused_with_a_reason():
    with pytest.raises(fc.NotEnoughHistory, match="35 days"):
        fc.train_model([_series(np.full(40, 100.0))], TODAY)


# ---- Forecasting a station ----------------------------------------------------------

@pytest.fixture(scope="module")
def trained():
    return fc.train_model(fc.build_series(demo_like_rows(days=200, seed=2), TODAY), TODAY).network


def test_a_station_gets_seven_days_per_grade_or_a_reason(trained):
    series = {"Petrol": _series(np.full(60, 1000.0)), "Diesel": _series(np.full(10, 500.0), "Diesel"),
              "Hi-Octane": _series(np.r_[np.full(30, 100.0), np.zeros(28)], "Hi-Octane")}
    petrol, diesel, octane = fc.forecast_grades(trained, series, ["Petrol", "Diesel", "Hi-Octane"], TODAY)
    assert len(petrol.litres) == 7 and all(v >= 0 for v in petrol.litres)
    assert petrol.total == pytest.approx(sum(petrol.litres), abs=0.01)
    assert (diesel.litres, diesel.reason) == (None, "Needs 28 days of sales history; has 10.")
    assert (octane.litres, octane.reason) == (None, "No sales in the last 28 days.")
    (none,) = fc.forecast_grades(trained, {}, ["Petrol"], TODAY)
    assert none.reason == "No sales yet."


def test_a_station_twice_the_size_gets_twice_the_forecast(trained):
    history = demo_like_rows(days=60, seed=3)
    small = [float(r[3]) for r in history if r[0] == 1 and r[1] == "Petrol"]
    one = fc.forecast_grades(trained, {"Petrol": _series(small)}, ["Petrol"], TODAY)[0]
    two = fc.forecast_grades(trained, {"Petrol": _series(np.array(small) * 2)}, ["Petrol"], TODAY)[0]
    assert np.allclose(np.array(two.litres), np.array(one.litres) * 2, atol=0.02)


def _tank(tank_id, fuel, volume, threshold):
    return {"id": tank_id, "fuelName": fuel, "currentVolume": volume, "threshold": threshold}


def test_the_tank_outlook_finds_the_day_it_falls_below_its_threshold():
    grades = [fc.GradeForecast("Petrol", [1000.0] * 7), fc.GradeForecast("Diesel", [500.0] * 7),
              fc.GradeForecast("Hi-Octane", None, "No sales yet.")]
    # Petrol: 600 L already sold today, so 400 more are expected today:
    # 10,000 -> 9,600, 8,600, 7,600, 6,600, then 5,600 (below 6,500) on day 4.
    tanks = [_tank("1", "Petrol", 10000.0, 6500.0),
             _tank("2", "Diesel", 3000.0, 4000.0),       # below already
             _tank("3", "Diesel", 20000.0, 1000.0),
             _tank("4", "Hi-Octane", 900.0, 500.0)]
    out = fc.tank_outlook(tanks, grades, {"Petrol": 600.0}, TODAY)
    assert [(t["tankId"], t["belowThresholdOn"], t["alreadyBelow"], t["known"]) for t in out] == [
        ("1", (TODAY + timedelta(days=4)).isoformat(), False, True),
        ("2", TODAY.isoformat(), True, True),
        ("3", None, False, True),        # two Diesel tanks share its 500 L a day: 250 L each
        ("4", None, False, False),       # no forecast for its grade
    ]


# ---- The API's network: one a day ------------------------------------------------------

class FakeStore:
    def __init__(self, rows):
        self.rows, self.saved, self.reads = rows, [], 0

    async def local_now(self):
        return datetime(2026, 12, 27, 15, 0)

    async def daily_sales(self, *, since, before, station_id=None):
        self.reads += 1
        return [r for r in self.rows if since <= r[2] < before and station_id in (None, r[0])]

    async def latest_forecast_model(self):
        return self.saved[-1] if self.saved else None

    async def newest_forecast_model_id(self):
        return self.saved[-1]["model_id"] if self.saved else None

    async def save_forecast_model(self, columns):
        row = {**columns, "model_id": len(self.saved) + 1, "trained_at": datetime(2026, 12, 27, 10, tzinfo=timezone.utc)}
        self.saved.append(row)
        return row["model_id"], row["trained_at"]

    async def tanks(self, station_id):
        return [_tank("100", "Petrol", 30000.0, 18000.0)] if station_id == 1 else []


def test_the_service_trains_once_a_day_and_saves_the_network():
    store = FakeStore(demo_like_rows(days=120, seed=4) + [(1, "Petrol", TODAY, Decimal("2000"))])
    service = fc.ForecastService()
    first = asyncio.run(service.station_forecast(store, 1))
    assert first["available"] is True
    assert first["days"][0] == "2026-12-27" and len(first["days"]) == 7
    assert [p["fuelName"] for p in first["products"]] == ["Petrol"]
    assert first["products"][0]["ready"] and len(first["products"][0]["litres"]) == 7
    assert first["model"]["id"] == "1" and first["model"]["parameters"] == 695
    assert first["tanks"][0]["tankId"] == "100"
    assert len(store.saved) == 1
    asyncio.run(service.station_forecast(store, 1))
    assert len(store.saved) == 1                              # not trained again the same day

    # Another server process (or python -m app.forecast) uses the saved one too.
    other = fc.ForecastService()
    again = asyncio.run(other.station_forecast(store, 1))
    assert len(store.saved) == 1 and again["products"] == first["products"]


def test_a_network_saved_elsewhere_or_deleted_replaces_the_one_in_memory():
    store = FakeStore(demo_like_rows(days=120, seed=4))
    service = fc.ForecastService()
    assert asyncio.run(service.station_forecast(store, 1))["model"]["id"] == "1"
    # python -m app.forecast trains and saves another one the same day: the server uses it at once.
    store.saved.append({**store.saved[0], "model_id": 2, "epochs": 1})
    second = asyncio.run(service.station_forecast(store, 1))
    assert second["model"]["id"] == "2" and second["model"]["epochs"] == 1 and len(store.saved) == 2
    # The demo data is reloaded (python -m app.migrate deletes the saved networks): a new one is trained.
    store.saved.clear()
    third = asyncio.run(service.station_forecast(store, 1))
    assert third["available"] is True and len(store.saved) == 1 and third["model"]["epochs"] > 1


def test_the_service_says_why_when_there_is_too_little_history():
    out = asyncio.run(fc.ForecastService().station_forecast(FakeStore([]), 1))
    assert out["available"] is False and "Not enough sales history" in out["reason"]


def test_the_network_still_works_when_the_table_is_missing():
    store = FakeStore(demo_like_rows(days=120, seed=5))

    async def no_table(columns):
        return None, None

    store.save_forecast_model = no_table
    out = asyncio.run(fc.ForecastService().station_forecast(store, 1))
    assert out["available"] is True and out["model"]["id"] is None


def test_a_saved_row_reads_back_as_the_same_network():
    model = fc.train_model(fc.build_series(demo_like_rows(days=100, seed=6), TODAY), TODAY)
    row = {**fc.model_row(model), "model_id": 3, "trained_at": datetime(2026, 12, 27, tzinfo=timezone.utc)}
    saved = fc.saved_from_row(row)
    X = np.random.default_rng(1).normal(size=(3, fc.N_INPUTS))
    assert np.array_equal(saved.model.network.predict(X), model.network.predict(X))
    assert saved.model.test_error == model.test_error
