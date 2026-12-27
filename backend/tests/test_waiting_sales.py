"""Accepted sales wait in Redis until their station has 10 (app/waiting_sales.py).

PostgreSQL and Redis are small in-memory fakes, so these run anywhere and
never touch real data. The batch's SQL (store.save_waiting_sales) is
checked against the real database separately.
"""
from __future__ import annotations

import asyncio
import contextlib
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from app import cache as keys
from app.store import NotEnoughFuel
from app.waiting_sales import WaitingSale, WaitingSales

ENDED = datetime(2026, 12, 21, 8, 0, tzinfo=timezone.utc)

# nozzle -> (station, tank, product, price, pump, nozzle number)
NOZZLES = {
    70: (7, 700, "Petrol", "50.00", 1, 1),
    71: (7, 701, "Diesel", "48.00", 2, 1),
    80: (8, 800, "Petrol", "50.00", 1, 1),
}


class FakeStore:
    """Station 7: nozzle 70 draws Petrol at Rs 50 from tank 700 (1,000 L),
    nozzle 71 Diesel at Rs 48 from tank 701 (500 L). Station 8: nozzle 80,
    Petrol at Rs 50, from tank 800 (1,000 L)."""

    def __init__(self):
        self.tanks = {700: Decimal("1000.00"), 701: Decimal("500.00"), 800: Decimal("1000.00")}
        self.decided: dict[str, dict] = {}  # pump_fills, by stream id
        self.sales: list[dict] = []
        self.batches: list[list[str]] = []  # each save_waiting_sales call's fills, in order
        self.locks: list[int] = []  # every station lock taken
        self.held: set[int] = set()
        self.suspended: set[int] = set()
        self.removed: set[int] = set()  # nozzles removed since
        self.fail_batch = 0

    @contextlib.asynccontextmanager
    async def station_lock(self, station_id):
        assert station_id not in self.held, "the station's lock is never taken twice at once"
        self.held.add(station_id)
        self.locks.append(station_id)
        try:
            yield self
        finally:
            self.held.discard(station_id)

    async def fill_context(self, nozzle_id, ended_at):
        if nozzle_id not in NOZZLES or nozzle_id in self.removed:
            return None
        station, tank, product, price, pump, nozzle = NOZZLES[nozzle_id]
        return {"station_id": station, "station_name": f"Station {station}", "pump_number": pump,
                "nozzle_number": nozzle, "nozzle_status": "idle", "tank_id": tank,
                "capacity_liters": Decimal("25000.00"), "current_volume": self.tanks[tank], "product": product,
                "price": Decimal(price), "ended_local": ended_at.replace(tzinfo=None)}

    async def fill_decided(self, stream_id):
        return stream_id in self.decided

    async def decided_fills(self, stream_ids):
        return {i for i in stream_ids if i in self.decided}

    async def station_suspended(self, station_id):
        return station_id in self.suspended

    async def nozzle_recent_sales(self, nozzle_id, limit=10):
        return []

    async def flag_fill(self, *, stream_id, nozzle_id, litres, ended_at, reason, model):
        if stream_id in self.decided or nozzle_id not in NOZZLES:
            return False
        self.decided[stream_id] = {"decision": "flagged", "reason": reason}
        return True

    async def save_waiting_sales(self, sales):
        # One transaction in the real store: a failure changes nothing.
        if self.fail_batch:
            self.fail_batch -= 1
            raise ConnectionError("database went away")
        self.batches.append([s.stream_id for s in sales])
        results = []
        for s in sales:
            result = {"fillId": s.stream_id, "decision": "already", "saleId": None, "litres": s.litres, "total": None}
            results.append(result)
            if s.stream_id in self.decided:
                continue
            if s.nozzle_id in self.removed:
                result["decision"] = "gone"
                continue
            tank = NOZZLES[s.nozzle_id][1]
            if s.litres > self.tanks[tank]:
                self.decided[s.stream_id] = {"decision": "flagged", "reason": "the tank no longer held it"}
                result["decision"] = "flagged"
                continue
            self.tanks[tank] -= s.litres
            sale_id = 900 + len(self.sales)
            self.sales.append({"saleId": sale_id, "fillId": s.stream_id, "litres": s.litres, "total": s.total,
                               "price": s.unit_price, "endedAt": s.ended_at})
            self.decided[s.stream_id] = {"decision": "saved", "saleId": sale_id, "reason": s.reason, "model": s.model}
            result.update(decision="saved", saleId=sale_id, total=s.total)
        return results


class FakeRedis:
    """Hashes (an empty one disappears, as in Redis), DELETE and SCAN."""

    def __init__(self):
        self.hashes: dict[str, dict[str, str]] = {}
        self.deleted: list[str] = []

    async def hset(self, key, mapping):
        self.hashes.setdefault(key, {}).update(mapping)
        return len(mapping)

    async def hgetall(self, key):
        return dict(self.hashes.get(key, {}))

    async def hdel(self, key, *fields):
        found = self.hashes.get(key, {})
        removed = sum(found.pop(f, None) is not None for f in fields)
        if key in self.hashes and not found:
            del self.hashes[key]
        return removed

    async def hexists(self, key, field):
        return field in self.hashes.get(key, {})

    async def hkeys(self, key):
        return list(self.hashes.get(key, {}))

    async def delete(self, *keys_):
        self.deleted += keys_
        for key in keys_:
            self.hashes.pop(key, None)

    async def scan_iter(self, match):
        prefix = match.rstrip("*")
        for key in list(self.hashes):
            if key.startswith(prefix):
                yield key


def run(coro):
    return asyncio.run(coro)


def make():
    store, redis = FakeStore(), FakeRedis()
    return WaitingSales(store, redis), store, redis


def accept(sales, fill_id, *, nozzle=70, litres="20.00", minute=0):
    return run(sales.save_fill_as_sale(stream_id=fill_id, nozzle_id=nozzle, litres=Decimal(litres),
                                       ended_at=ENDED + timedelta(minutes=minute),
                                       reason="Petrol: an ordinary car fill.", model="test-model"))


def waiting_ids(redis, station):
    return set(redis.hashes.get(keys.waiting_sales_key(station), {}))


# ---- Waiting ---------------------------------------------------------------------------------

def test_an_accepted_sale_waits_in_redis_with_its_price_and_amount():
    sales, store, redis = make()
    result = accept(sales, "1-0", litres="25.40")
    assert result == {"stationId": 7, "product": "Petrol", "litres": Decimal("25.40"), "unitPrice": Decimal("50.00"),
                      "total": Decimal("1270.00"), "waiting": 1, "batchSize": 10, "saved": []}
    # Nothing in PostgreSQL yet, and the tank's stock there is unchanged.
    assert store.sales == [] and store.decided == {} and store.tanks[700] == Decimal("1000.00")
    assert waiting_ids(redis, 7) == {"1-0"}
    assert redis.hashes[keys.WAITING_SALES_INDEX] == {"1-0": "7"}
    [sale] = run(sales.waiting_for(7))
    assert (sale.litres, sale.unit_price, sale.total, sale.tank_id, sale.ended_at) == \
           (Decimal("25.40"), Decimal("50.00"), Decimal("1270.00"), 700, ENDED)
    assert (sale.reason, sale.model) == ("Petrol: an ordinary car fill.", "test-model")
    assert run(sales.fill_decided("1-0")) is True  # decided: it won't be handed to the agent again
    assert run(sales.fill_decided("2-0")) is False


def test_the_tenth_sale_saves_all_ten_together_oldest_first():
    sales, store, redis = make()
    redis.hashes["sales:v2:7:today"] = {"cached": "report"}
    ids = [f"{i}-0" for i in range(10)]
    for i, fill_id in enumerate(ids[:9]):
        result = accept(sales, fill_id, minute=20 - i)  # sent out of order: later fills first
        assert result["waiting"] == i + 1 and result["saved"] == []
    assert store.sales == []
    result = accept(sales, ids[9], minute=0)
    assert result["waiting"] == 0
    assert [r["decision"] for r in result["saved"]] == ["saved"] * 10
    # One batch, in the order the fills ended.
    assert store.batches == [[ids[9]] + ids[8::-1]]
    assert len(store.sales) == 10 and store.tanks[700] == Decimal("800.00")
    assert [s["total"] for s in store.sales] == [Decimal("1000.00")] * 10
    # Out of Redis, and the cached reports are cleared so the Dashboard shows them.
    assert waiting_ids(redis, 7) == set() and keys.WAITING_SALES_INDEX not in redis.hashes
    assert {"sales:v2:7:today", "sales:v2:7:weekly", "sales:v2:7:monthly", "sales:v2:7:yearly"} <= set(redis.deleted)
    assert run(sales.fill_decided(ids[0])) is True  # now through pump_fills


def test_each_station_counts_its_own_ten():
    sales, store, redis = make()
    for i in range(9):
        accept(sales, f"7{i}-0", nozzle=70 if i % 2 else 71, litres="10.00")
    for i in range(5):
        accept(sales, f"8{i}-0", nozzle=80)
    assert store.batches == []
    result = accept(sales, "79-0", nozzle=70)
    assert len(result["saved"]) == 10 and all(r["fillId"].startswith("7") for r in result["saved"])
    assert len(waiting_ids(redis, 8)) == 5 and waiting_ids(redis, 7) == set()


def test_waiting_litres_are_held_back_from_the_tank():
    sales, store, _ = make()
    accept(sales, "1-0", nozzle=71, litres="300.00")  # Diesel tank 701 holds 500 L
    with pytest.raises(NotEnoughFuel) as short:
        accept(sales, "2-0", nozzle=71, litres="250.00")
    assert (short.value.in_tank, short.value.waiting) == (Decimal("200.00"), Decimal("300.00"))
    assert short.value.refusal(Decimal("250.00")) == (
        "Not saved: the tank has only 200.00 L left for it (300.00 L are held for sales waiting to be saved), "
        "less than this 250.00 L fill. Flag the fill instead.")
    assert accept(sales, "3-0", nozzle=71, litres="200.00")["waiting"] == 2  # exactly what is left
    assert accept(sales, "4-0", nozzle=70, litres="900.00")["waiting"] == 3  # another tank: its own stock
    with pytest.raises(NotEnoughFuel) as empty:
        accept(sales, "5-0", nozzle=71, litres="0.01")
    assert str(empty.value.in_tank) == "0.00"  # shown like a tank level, never "0" or below empty


def test_with_nothing_waiting_the_refusal_reads_as_before():
    sales, store, _ = make()
    store.tanks[701] = Decimal("10.00")
    with pytest.raises(NotEnoughFuel) as short:
        accept(sales, "1-0", nozzle=71, litres="25.40")
    assert short.value.refusal(Decimal("25.40")) == (
        "Not saved: the tank holds only 10.00 L, less than this 25.40 L fill. Flag the fill instead.")


# ---- Each fill decided once ---------------------------------------------------------------------

def test_a_fill_is_decided_once():
    sales, store, redis = make()
    accept(sales, "1-0")
    assert accept(sales, "1-0") is None  # waiting already
    assert run(sales.flag_fill(stream_id="1-0", nozzle_id=70, litres=Decimal("20.00"), ended_at=ENDED,
                               reason="changed my mind", model="m")) is False
    assert store.decided == {} and waiting_ids(redis, 7) == {"1-0"}
    store.decided["2-0"] = {"decision": "flagged"}  # decided before, in PostgreSQL
    assert accept(sales, "2-0") is None
    assert waiting_ids(redis, 7) == {"1-0"}


def test_a_flag_goes_to_postgresql_at_once():
    sales, store, redis = make()
    assert run(sales.flag_fill(stream_id="1-0", nozzle_id=70, litres=Decimal("900.00"), ended_at=ENDED,
                               reason="Petrol: far more than a vehicle takes.", model="m")) is True
    assert store.decided["1-0"]["decision"] == "flagged" and redis.hashes == {}
    assert accept(sales, "1-0") is None


def test_every_change_holds_the_stations_lock():
    sales, store, _ = make()
    accept(sales, "1-0")
    accept(sales, "2-0", nozzle=80)
    run(sales.flag_fill(stream_id="3-0", nozzle_id=70, litres=Decimal("1"), ended_at=ENDED, reason="r", model="m"))
    run(sales.save_now(7))
    assert store.locks == [7, 8, 7, 7]


# ---- Nothing lost, nothing saved twice -------------------------------------------------------------

def test_a_batch_saved_just_before_redis_failed_isnt_saved_twice():
    sales, store, redis = make()
    for fill_id in ("1-0", "2-0", "3-0"):
        accept(sales, fill_id)
    # The batch reached PostgreSQL, but Redis failed before they were taken out.
    store.decided["1-0"] = store.decided["2-0"] = {"decision": "saved"}
    result = accept(sales, "4-0")
    assert result["waiting"] == 2  # 3-0 and 4-0: the other two are dropped from Redis
    assert waiting_ids(redis, 7) == {"3-0", "4-0"}
    assert set(redis.hashes[keys.WAITING_SALES_INDEX]) == {"3-0", "4-0"}
    run(sales.save_now(7))
    assert store.batches == [["3-0", "4-0"]]


def test_a_failed_batch_write_keeps_every_sale_waiting():
    sales, store, redis = make()
    store.fail_batch = 1
    for i in range(10):
        result = accept(sales, f"{i}-0")
    assert result["saved"] == [] and result["waiting"] == 10  # accepted all the same
    assert store.sales == [] and len(waiting_ids(redis, 7)) == 10
    result = accept(sales, "10-0")  # the station's next sale writes them all
    assert len(result["saved"]) == 11 and len(store.sales) == 11 and waiting_ids(redis, 7) == set()


def test_a_tank_that_no_longer_holds_the_fill_is_flagged_when_saved():
    sales, store, _ = make()
    accept(sales, "1-0", nozzle=71, litres="300.00")
    store.tanks[701] = Decimal("100.00")  # less fuel now than when it was accepted
    [result] = run(sales.save_now(7))
    assert result["decision"] == "flagged" and store.decided["1-0"]["decision"] == "flagged"
    assert store.sales == []


def test_a_removed_nozzle():
    sales, store, redis = make()
    with pytest.raises(LookupError):
        accept(sales, "1-0", nozzle=99)
    assert run(sales.flag_fill(stream_id="1-0", nozzle_id=99, litres=Decimal("1"), ended_at=ENDED,
                               reason="r", model="m")) is False
    accept(sales, "2-0", nozzle=71)
    store.removed.add(71)  # its station was removed meanwhile
    [result] = run(sales.save_now(7))
    assert result["decision"] == "gone" and waiting_ids(redis, 7) == set()


def test_an_unreadable_entry_is_left_alone_and_not_counted():
    sales, store, redis = make()
    redis.hashes[keys.waiting_sales_key(7)] = {"9-9": "not json"}
    assert accept(sales, "1-0")["waiting"] == 1
    assert redis.hashes[keys.waiting_sales_key(7)]["9-9"] == "not json"


# ---- Saving before the 10th --------------------------------------------------------------------------

def test_save_now_saves_however_many_are_waiting():
    sales, store, redis = make()
    for fill_id in ("1-0", "2-0", "3-0"):
        accept(sales, fill_id)
    accept(sales, "4-0", nozzle=80)
    assert run(sales.stations()) == [7, 8]
    results = run(sales.save_now(7))
    assert [r["decision"] for r in results] == ["saved"] * 3
    assert run(sales.stations()) == [8] and run(sales.save_now(9)) == []


def test_a_suspended_stations_sale_is_saved_at_once():
    sales, store, redis = make()
    store.suspended.add(7)  # a fill sent before it was suspended, accepted after
    result = accept(sales, "1-0")
    assert len(result["saved"]) == 1 and result["waiting"] == 0 and len(store.sales) == 1


def test_a_waiting_sale_keeps_exact_amounts():
    sale = WaitingSale(stream_id="5-1", station_id=7, nozzle_id=70, tank_id=700, pump_number=1, nozzle_number=2,
                       product="Petrol", litres=Decimal("0.01"), unit_price=Decimal("49.99"), total=Decimal("0.50"),
                       ended_at=ENDED, decided_at=ENDED + timedelta(seconds=5), reason="r", model="m")
    assert WaitingSale.from_json("5-1", sale.to_json()) == sale
    assert sale.as_api() == {
        "fillId": "5-1", "nozzleId": "70", "pumpNumber": 1, "nozzleNumber": 2, "product": "Petrol", "litres": 0.01,
        "pricePerLitre": 49.99, "amount": 0.5, "endedAt": "2026-12-21T08:00:00.000000Z", "reason": "r",
        "decidedBy": "m", "decidedAt": "2026-12-21T08:00:05.000000Z"}
