"""Sales forecast: a neural network (app/neural_net.py) learns the stations'
daily sales and predicts each grade's next 7 days, plus the day each tank
would fall below its reorder threshold.

    python -m app.forecast              train now, save the network, show how well it did
    python -m app.forecast 1412         also show station 1412's forecast
    python -m app.forecast --no-save    train and show, but save nothing

The API trains a new network once a day by itself, the first time a
forecast is asked for that day (GET /stations/<id>/forecast); this command
is for seeing the details, e.g. in a presentation.

What it learns from
-------------------
Every station's completed sales, added up per grade per day (a "series"),
from the grade's first sale up to yesterday (today isn't over yet). A day
without sales counts as 0 L. One example is 28 days of a series and the 7
days that followed them:

    inputs  (35): the 28 days' litres, each divided by their average (so a
                  big station and a small one look alike), and the day of
                  the week of the first forecast day (7 inputs, one of them 1)
    targets  (7): the next 7 days' litres, divided by the same average

The network's 7 outputs times that average are the forecast in litres. One
network learns from every station and grade together, which gives it far
more examples than any one station has.

How it is checked
-----------------
Each series' last 28 days are kept back as the test period and the 28 days
before them as the validation period; the network never trains on them.
The validation period decides when training stops (early stopping). The
test period compares the finished network with two simple rules:
  - "same day last week": each day sells what it sold 7 days before;
  - "28-day average": each day sells the average of the last 28 days.
The error is the share of the litres the forecast got wrong, sum of
|forecast - actual| / sum of actual (WAPE): 0.06 means off by 6% of what
was really sold. A series shorter than 91 days only adds training examples.
"""
from __future__ import annotations

import asyncio
import json
import logging
import sys
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Iterable

import numpy as np

from . import calculations as calc
from .neural_net import NeuralNetwork

log = logging.getLogger("parco.forecast")

WINDOW_DAYS = 28            # days of sales the network looks at
HORIZON_DAYS = 7            # days it forecasts
HIDDEN_NEURONS = 16
N_INPUTS = WINDOW_DAYS + 7  # the window, and the first forecast day's weekday (one-hot)
TEST_DAYS = 28              # each series' last days, kept back to test the network
VALIDATION_DAYS = 28        # the days before them, kept back to decide when to stop
HISTORY_DAYS = 400          # how far back sales are read
MIN_TRAINING_SAMPLES = 30
LEARNING_RATE = 0.001       # Adam's step size; these three did best in tests on demo-like data
PATIENCE = 60               # epochs without a better validation error before training stops
EPOCHS = 800                # at most; early stopping usually ends it after 200-450
FALLBACK_EPOCHS = 300       # when no series is long enough for a validation period
KEEP_MODELS = 30            # trained networks kept in forecast_models (one a day)
SEED = 7                    # the same data always trains the same network

# A series needs this many days before it adds validation and test examples.
SPLIT_MIN_DAYS = WINDOW_DAYS + HORIZON_DAYS + VALIDATION_DAYS + TEST_DAYS


class NotEnoughHistory(Exception):
    """Too few sales, at every station together, to train the network.
    The message is safe to show the user."""


@dataclass(frozen=True)
class Series:
    """One station's daily litres of one grade, oldest first; the last day is yesterday."""
    station_id: int
    product: str
    start: date
    values: np.ndarray


@dataclass
class Samples:
    X: list[np.ndarray]
    Y: list[np.ndarray]
    scale: list[float]

    @classmethod
    def empty(cls) -> Samples:
        return cls([], [], [])

    def add(self, x: np.ndarray, y: np.ndarray, scale: float) -> None:
        self.X.append(x)
        self.Y.append(y)
        self.scale.append(scale)

    def __len__(self) -> int:
        return len(self.X)

    def arrays(self) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        if not self.X:
            return np.empty((0, N_INPUTS)), np.empty((0, HORIZON_DAYS)), np.empty(0)
        return np.vstack(self.X), np.vstack(self.Y), np.asarray(self.scale)


@dataclass(frozen=True)
class SplitSamples:
    train: Samples
    validation: Samples
    test: Samples
    # For each test example: the actual litres and the two simple rules' forecasts.
    test_actual: list[np.ndarray]
    test_last_week: list[np.ndarray]
    test_average: list[np.ndarray]


@dataclass(frozen=True)
class TrainedModel:
    network: NeuralNetwork
    trained_for: date
    series_count: int
    train_samples: int
    validation_samples: int
    test_samples: int
    epochs: int
    test_error: dict[str, float] | None


# ---- Building the examples ----------------------------------------------------

def build_series(rows: Iterable[tuple[int, str, date, Decimal | float]], today: date) -> list[Series]:
    """Each (station, grade)'s litres per day from its first sale to
    yesterday, a day without sales as 0. Rows from today on are ignored."""
    by_key: dict[tuple[int, str], dict[date, float]] = {}
    for station_id, product, day, litres in rows:
        if product in calc.GRADES and day < today:
            by_key.setdefault((station_id, product), {})[day] = float(litres)
    series = []
    yesterday = today - timedelta(days=1)
    for (station_id, product), days in sorted(by_key.items()):
        start = min(days)
        length = (yesterday - start).days + 1
        values = np.zeros(length)
        for day, litres in days.items():
            values[(day - start).days] = litres
        series.append(Series(station_id, product, start, values))
    return series


def weekday_one_hot(day: date) -> np.ndarray:
    one_hot = np.zeros(7)
    one_hot[day.weekday()] = 1.0
    return one_hot


def inputs_for(window: np.ndarray, first_forecast_day: date) -> tuple[np.ndarray, float] | None:
    """The network's 35 inputs for 28 days of litres, and the scale (their
    average) that turns its outputs back into litres. None when those 28
    days sold nothing: there is no level to scale by."""
    scale = float(window.mean())
    if scale <= 0:
        return None
    return np.concatenate([window / scale, weekday_one_hot(first_forecast_day)]), scale


def make_samples(series: list[Series]) -> SplitSamples:
    """Every 28-day stretch of every series with the 7 days after it, split
    by time into training, validation and test examples (see the module
    docstring). An example is named by its last known day d."""
    train, validation, test = Samples.empty(), Samples.empty(), Samples.empty()
    actual, last_week, average = [], [], []
    for s in series:
        values, n = s.values, len(s.values)
        test_start = n - TEST_DAYS
        val_start = test_start - VALIDATION_DAYS
        split = n >= SPLIT_MIN_DAYS
        for d in range(WINDOW_DAYS - 1, n - HORIZON_DAYS):
            window = values[d - WINDOW_DAYS + 1:d + 1]
            made = inputs_for(window, s.start + timedelta(days=d + 1))
            if made is None:
                continue
            x, scale = made
            target = values[d + 1:d + 1 + HORIZON_DAYS]
            if not split or d + HORIZON_DAYS < val_start:
                train.add(x, target / scale, scale)
            elif d >= test_start - 1:
                test.add(x, target / scale, scale)
                actual.append(target)
                last_week.append(values[d - 6:d + 1])
                average.append(np.full(HORIZON_DAYS, window.mean()))
            elif d >= val_start - 1 and d + HORIZON_DAYS < test_start:
                validation.add(x, target / scale, scale)
            # Examples whose 7 days straddle two periods are left out, so no
            # validation or test day is ever a training target.
    return SplitSamples(train, validation, test, actual, last_week, average)


def wape(forecasts: list[np.ndarray], actuals: list[np.ndarray]) -> float | None:
    """Sum of |forecast - actual| / sum of actual; None when nothing was sold."""
    sold = float(np.sum(actuals)) if actuals else 0.0
    if sold <= 0:
        return None
    return float(np.sum(np.abs(np.asarray(forecasts) - np.asarray(actuals)))) / sold


# ---- Training -------------------------------------------------------------------

def train_model(series: list[Series], today: date, *, seed: int = SEED) -> TrainedModel:
    """Trains a new network on the series and tests it. NotEnoughHistory
    when there are too few examples."""
    samples = make_samples(series)
    if len(samples.train) < MIN_TRAINING_SAMPLES:
        raise NotEnoughHistory(
            f"Not enough sales history yet to train the forecast: it needs at least {WINDOW_DAYS + HORIZON_DAYS} "
            f"days of sales at a station.")
    X, Y, _ = samples.train.arrays()
    X_val, Y_val, _ = samples.validation.arrays()
    network = NeuralNetwork(N_INPUTS, HIDDEN_NEURONS, HORIZON_DAYS, seed=seed)
    if len(samples.validation):
        result = network.train(X, Y, X_val, Y_val, epochs=EPOCHS, learning_rate=LEARNING_RATE,
                               patience=PATIENCE, seed=seed)
    else:
        result = network.train(X, Y, epochs=FALLBACK_EPOCHS, learning_rate=LEARNING_RATE, seed=seed)

    test_error = None
    if len(samples.test):
        X_test, _, scales = samples.test.arrays()
        predicted = np.maximum(network.predict(X_test), 0.0) * scales[:, None]
        errors = {"network": wape(list(predicted), samples.test_actual),
                  "lastWeek": wape(samples.test_last_week, samples.test_actual),
                  "average": wape(samples.test_average, samples.test_actual)}
        if all(e is not None for e in errors.values()):
            test_error = {k: round(v, 4) for k, v in errors.items()}
    return TrainedModel(network=network, trained_for=today, series_count=len(series),
                        train_samples=len(samples.train), validation_samples=len(samples.validation),
                        test_samples=len(samples.test), epochs=result.best_epoch, test_error=test_error)


# ---- Forecasting one station ------------------------------------------------------

@dataclass(frozen=True)
class GradeForecast:
    product: str
    litres: list[float] | None     # one per day from today, None when not ready
    reason: str | None = None      # why there is no forecast

    @property
    def total(self) -> float | None:
        return None if self.litres is None else round(sum(self.litres), 2)


def forecast_grades(network: NeuralNetwork, series: dict[str, Series], products: list[str],
                    today: date) -> list[GradeForecast]:
    """Each of [products]' next 7 days, today first, from the station's own
    series (ending yesterday)."""
    out = []
    for product in products:
        s = series.get(product)
        if s is None:
            out.append(GradeForecast(product, None, "No sales yet."))
            continue
        if len(s.values) < WINDOW_DAYS:
            out.append(GradeForecast(product, None,
                                     f"Needs {WINDOW_DAYS} days of sales history; has {len(s.values)}."))
            continue
        made = inputs_for(s.values[-WINDOW_DAYS:], today)
        if made is None:
            out.append(GradeForecast(product, None, f"No sales in the last {WINDOW_DAYS} days."))
            continue
        x, scale = made
        litres = np.maximum(network.predict(x[None, :])[0], 0.0) * scale
        out.append(GradeForecast(product, [round(float(v), 2) for v in litres]))
    return out


def tank_outlook(tanks: list[dict[str, Any]], grades: list[GradeForecast], sold_today: dict[str, float],
                 today: date) -> list[dict[str, Any]]:
    """For each tank: the day it would fall below its threshold if no fuel
    were delivered, within the 7 days (None: not within them). Today counts
    only the litres still expected after today's sales so far, which the
    tank's current volume already shows. Tanks of one grade share its
    forecast equally."""
    by_grade = {g.product: g for g in grades}
    count = {t["fuelName"]: sum(1 for u in tanks if u["fuelName"] == t["fuelName"]) for t in tanks}
    out = []
    for tank in tanks:
        grade = by_grade.get(tank["fuelName"])
        volume, threshold = float(tank["currentVolume"]), float(tank["threshold"])
        already = volume < threshold
        below_on: date | None = today if already else None
        if grade is not None and grade.litres is not None and not already:
            share = 1.0 / count[tank["fuelName"]]
            for k, litres in enumerate(grade.litres):
                expected = litres * share
                if k == 0:
                    expected = max(expected - sold_today.get(tank["fuelName"], 0.0) * share, 0.0)
                volume -= expected
                if volume < threshold:
                    below_on = today + timedelta(days=k)
                    break
        out.append({"tankId": tank["id"], "fuelName": tank["fuelName"], "currentVolume": tank["currentVolume"],
                    "threshold": tank["threshold"], "alreadyBelow": already,
                    "belowThresholdOn": below_on.isoformat() if below_on else None,
                    "known": already or (grade is not None and grade.litres is not None)})
    return out


# ---- The API's side: one network a day ----------------------------------------------

@dataclass(frozen=True)
class SavedModel:
    model_id: int | None          # None: not saved (the forecast_models table is missing)
    trained_at: datetime
    model: TrainedModel


def model_json(saved: SavedModel) -> dict[str, Any]:
    m = saved.model
    return {
        "id": None if saved.model_id is None else str(saved.model_id),
        "trainedFor": m.trained_for.isoformat(),
        "trainedAt": saved.trained_at.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
        "window": WINDOW_DAYS, "horizon": HORIZON_DAYS, "hiddenNeurons": m.network.shape[1],
        "parameters": m.network.parameter_count, "series": m.series_count,
        "trainSamples": m.train_samples, "validationSamples": m.validation_samples,
        "testSamples": m.test_samples, "epochs": m.epochs, "testError": m.test_error,
    }


def model_row(model: TrainedModel) -> dict[str, Any]:
    """The forecast_models columns for a trained network."""
    error = model.test_error or {}
    return {"trained_for": model.trained_for, "window_days": WINDOW_DAYS, "horizon_days": HORIZON_DAYS,
            "hidden_neurons": model.network.shape[1], "series_count": model.series_count,
            "train_samples": model.train_samples, "validation_samples": model.validation_samples,
            "test_samples": model.test_samples, "epochs": model.epochs,
            "test_error_network": error.get("network"), "test_error_last_week": error.get("lastWeek"),
            "test_error_average": error.get("average"), "weights": json.dumps(model.network.to_dict())}


def saved_from_row(row: dict[str, Any]) -> SavedModel:
    weights = row["weights"]
    network = NeuralNetwork.from_dict(json.loads(weights) if isinstance(weights, str) else weights)
    error = None
    if row["test_error_network"] is not None:
        error = {"network": float(row["test_error_network"]), "lastWeek": float(row["test_error_last_week"]),
                 "average": float(row["test_error_average"])}
    model = TrainedModel(network=network, trained_for=row["trained_for"], series_count=row["series_count"],
                         train_samples=row["train_samples"], validation_samples=row["validation_samples"],
                         test_samples=row["test_samples"], epochs=row["epochs"], test_error=error)
    return SavedModel(model_id=row["model_id"], trained_at=row["trained_at"], model=model)


class ForecastService:
    """Keeps today's network: the newest saved one if it was trained today,
    else a new one, trained on every station's sales and saved. Training
    runs in a worker thread, so the server keeps answering meanwhile, and
    only once at a time.

    The database decides which network is today's: the one kept in memory
    is used only while it is still the newest saved one, so a network
    trained by python -m app.forecast replaces it at once, and when the
    demo data is reloaded (which deletes the saved networks, python -m
    app.migrate) a new one is trained from the new sales."""

    def __init__(self) -> None:
        self._saved: SavedModel | None = None
        self._lock = asyncio.Lock()

    async def todays_model(self, store, today: date) -> SavedModel:
        async with self._lock:
            kept = self._saved
            if kept and kept.model.trained_for == today and kept.model_id == await store.newest_forecast_model_id():
                return kept
            row = await store.latest_forecast_model()
            if row is not None and row["trained_for"] == today:
                self._saved = saved_from_row(row)
                return self._saved
            rows = await store.daily_sales(since=today - timedelta(days=HISTORY_DAYS), before=today)
            series = build_series(rows, today)
            model = await asyncio.to_thread(train_model, series, today)
            model_id, trained_at = await store.save_forecast_model(model_row(model))
            if model_id is None:
                log.warning("The forecast_models table is missing, so today's network wasn't saved. "
                            "Run python -m app.migrate.")
            self._saved = SavedModel(model_id, trained_at or datetime.now(timezone.utc), model)
            log.info("Trained the sales forecast's network for %s: %s", today, model.test_error)
            return self._saved

    async def station_forecast(self, store, station_id: int) -> dict[str, Any]:
        now = await store.local_now()
        today = now.date()
        try:
            saved = await self.todays_model(store, today)
        except NotEnoughHistory as reason:
            return {"available": False, "stationId": str(station_id), "reason": str(reason)}
        rows = await store.daily_sales(since=today - timedelta(days=HISTORY_DAYS), before=today + timedelta(days=1),
                                       station_id=station_id)
        series = {s.product: s for s in build_series(rows, today) if s.station_id == station_id}
        sold_today = {product: float(litres) for sid, product, day, litres in rows
                      if sid == station_id and day == today}
        tanks = await store.tanks(station_id)
        products = [g for g in calc.GRADES if any(t["fuelName"] == g for t in tanks)]
        grades = forecast_grades(saved.model.network, series, products, today)
        return {
            "available": True,
            "stationId": str(station_id),
            "days": [(today + timedelta(days=k)).isoformat() for k in range(HORIZON_DAYS)],
            "model": model_json(saved),
            "products": [{"fuelName": g.product, "ready": g.litres is not None, "litres": g.litres,
                          "total": g.total, "reason": g.reason} for g in grades],
            "tanks": tank_outlook(tanks, grades, sold_today, today),
        }


# ---- python -m app.forecast -----------------------------------------------------------

def _percent(value: float | None) -> str:
    return "-" if value is None else f"{value * 100:.1f}%"


async def _main(args: list[str]) -> int:
    from .config import ConfigError, load_settings
    from .db import create_pool
    from .store import Store

    save = "--no-save" not in args
    stations = [a for a in args if a != "--no-save"]
    if any(not a.isdecimal() for a in stations):
        print(__doc__)
        return 64
    try:
        settings = load_settings()
    except ConfigError as error:
        print(error, file=sys.stderr)
        return 64
    pool = await create_pool(settings)
    try:
        store = Store(pool)
        today = (await store.local_now()).date()
        rows = await store.daily_sales(since=today - timedelta(days=HISTORY_DAYS), before=today)
        series = build_series(rows, today)
        print(f"Sales history: {len(series)} series (station x grade), up to {today - timedelta(days=1)}.")
        for s in series:
            quiet = 0
            for v in s.values[::-1]:
                if v > 0:
                    break
                quiet += 1
            note = f"  (no sales in its last {quiet} days)" if quiet >= 7 else ""
            print(f"  station {s.station_id} {s.product:<9} {len(s.values):>4} days, "
                  f"average {s.values.mean():>10,.1f} L a day{note}")
        try:
            model = await asyncio.to_thread(train_model, series, today)
        except NotEnoughHistory as reason:
            print(reason)
            return 1
        net = model.network
        print(f"\nNeural network: {net.shape[0]} inputs -> {net.shape[1]} hidden neurons (ReLU) -> "
              f"{net.shape[2]} outputs, {net.parameter_count} weights and biases.")
        print(f"Examples: {model.train_samples} to train on, {model.validation_samples} to decide when to stop, "
              f"{model.test_samples} to test. Kept the weights from epoch {model.epochs}.")
        if model.test_error:
            e = model.test_error
            print("\nError on the test days (share of the litres the forecast got wrong; lower is better):")
            print(f"  neural network      {_percent(e['network'])}")
            print(f"  same day last week  {_percent(e['lastWeek'])}")
            print(f"  28-day average      {_percent(e['average'])}")
        else:
            print("\nNo series is long enough yet for a test period (it needs 91 days).")
        if save:
            model_id, _ = await store.save_forecast_model(model_row(model))
            print(f"\nSaved as forecast model {model_id}." if model_id is not None else
                  "\nNOT saved: the forecast_models table is missing. Run python -m app.migrate.")
        else:
            print("\nNot saved (--no-save).")
        for raw in stations:
            sid = int(raw)
            mine = {s.product: s for s in series if s.station_id == sid}
            tanks = await store.tanks(sid)
            products = [g for g in calc.GRADES if any(t["fuelName"] == g for t in tanks)] or list(calc.GRADES)
            print(f"\nStation {sid}, the next {HORIZON_DAYS} days from {today}:")
            for g in forecast_grades(net, mine, products, today):
                if g.litres is None:
                    print(f"  {g.product:<9} no forecast: {g.reason}")
                else:
                    days = "  ".join(f"{v:,.0f}" for v in g.litres)
                    print(f"  {g.product:<9} {days}   (total {g.total:,.0f} L)")
        return 0
    finally:
        await pool.close()


if __name__ == "__main__":
    sys.exit(asyncio.run(_main(sys.argv[1:])))
