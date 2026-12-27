"""The HTTP layer (app/main.py): sign-in, sessions, the lockout, caching,
ownership, status codes and error messages.

The database and Redis are replaced by small in-memory fakes, so these run
anywhere and never touch real data. The SQL itself is checked against the
real database by audit/audit.py.
"""
from __future__ import annotations

import contextlib
import json
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app import cache as keys
from app import calculations as calc
from app.main import app
from app.validation import ApiError

TOKEN = "a" * 64
AUTH = {"Authorization": f"Bearer {TOKEN}"}


class FakeRedis:
    """The few Redis commands the API uses, with TTLs remembered (not run down)."""

    def __init__(self):
        self.data: dict[str, object] = {}
        self.ttl: dict[str, int] = {}

    async def get(self, key):
        value = self.data.get(key)
        return value if isinstance(value, str) else None

    async def set(self, key, value, ex=None):
        self.data[key] = str(value)
        if ex:
            self.ttl[key] = ex
        else:
            self.ttl.pop(key, None)

    async def delete(self, *keys):
        removed = 0
        for key in keys:
            if self.data.pop(key, None) is not None:
                removed += 1
            self.ttl.pop(key, None)
        return removed

    async def incr(self, key):
        value = int(self.data.get(key, 0)) + 1
        self.data[key] = str(value)
        return value

    async def expire(self, key, seconds):
        if key not in self.data:
            return False
        self.ttl[key] = seconds
        return True

    async def hset(self, key, mapping):
        self.data.setdefault(key, {}).update({k: str(v) for k, v in mapping.items()})
        return len(mapping)

    async def hgetall(self, key):
        value = self.data.get(key)
        return dict(value) if isinstance(value, dict) else {}

    async def hdel(self, key, *fields):
        value = self.data.get(key)
        if not isinstance(value, dict):
            return 0
        removed = sum(value.pop(f, None) is not None for f in fields)
        if not value:  # an empty hash disappears, as in Redis
            del self.data[key]
        return removed

    async def hexists(self, key, field):
        value = self.data.get(key)
        return isinstance(value, dict) and field in value

    async def hkeys(self, key):
        value = self.data.get(key)
        return list(value) if isinstance(value, dict) else []

    async def scan_iter(self, match):
        for key in list(self.data):
            if key.startswith(match.rstrip("*")):
                yield key

    async def sadd(self, key, *members):
        self.data.setdefault(key, set()).update(members)
        return len(members)

    async def smembers(self, key):
        value = self.data.get(key)
        return set(value) if isinstance(value, set) else set()

    async def srem(self, key, *members):
        value = self.data.get(key)
        if isinstance(value, set):
            value.difference_update(members)
        return len(members)

    async def ping(self):
        return True

    async def xadd(self, name, fields, maxlen=None, approximate=True):
        stream = self.data.setdefault(name, [])
        entry_id = f"1700000000000-{len(stream)}"
        stream.append((entry_id, {k: str(v) for k, v in fields.items()}, maxlen, approximate))
        return entry_id

    # The stream's one consumer group: entries handed out (">"), and those
    # pending (handed out, not acknowledged) with when they were handed out.
    # now_ms is a clock the tests move forward.
    now_ms = 0

    def _group(self, name):
        return self.data.setdefault(f"{name}|group", {"delivered": 0, "pending": {}})

    async def xgroup_create(self, name, groupname, id="$", mkstream=False):
        from redis.exceptions import ResponseError
        if f"{name}|group" in self.data:
            raise ResponseError("BUSYGROUP Consumer Group name already exists")
        self.data.setdefault(name, [])
        self._group(name)

    async def xreadgroup(self, groupname, consumername, streams, count=None, block=None):
        [(name, start)] = streams.items()
        assert start == ">"
        group = self._group(name)
        entries = self.data.get(name, [])[group["delivered"]:group["delivered"] + (count or 1)]
        group["delivered"] += len(entries)
        for entry_id, *_ in entries:
            group["pending"][entry_id] = self.now_ms
        return [[name, [(entry_id, dict(fields)) for entry_id, fields, *_ in entries]]] if entries else []

    async def xautoclaim(self, name, groupname, consumername, min_idle_time, start_id="0-0", count=None):
        group = self._group(name)
        fields = {entry_id: f for entry_id, f, *_ in self.data.get(name, [])}
        idle = [i for i, since in group["pending"].items() if self.now_ms - since >= min_idle_time][:count or 1]
        for entry_id in idle:
            group["pending"][entry_id] = self.now_ms
        return ["0-0", [(i, dict(fields.get(i, {}))) for i in idle], []]

    async def xack(self, name, groupname, *ids):
        pending = self._group(name)["pending"]
        return sum(1 for i in ids if pending.pop(i, None) is not None)

    async def xrange(self, name, min="-", max="+", count=None):
        return [(i, dict(f)) for i, f, *_ in self.data.get(name, []) if min <= i <= max]

    def pipeline(self, transaction=True):
        return FakePipeline(self)


class FakePipeline:
    def __init__(self, redis: FakeRedis):
        self._redis = redis
        self._keys: list[str] = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    def hgetall(self, key):
        self._keys.append(key)
        return self

    async def execute(self):
        return [await self._redis.hgetall(k) for k in self._keys]


class FakeStore:
    """Owner 1 (owner@example.com / secret1) has station 10 with tank 100
    (25,000 L, 7,000 L in it, 2,000 L on order) and nozzle 1000, and station
    12 with tank 101 and nozzle 1200. Owner 2 has station 20, tank 200 and
    nozzle 2000."""

    def __init__(self):
        self.calls: Counter[str] = Counter()
        self.ping_error: Exception | None = None
        self.stations_error: Exception | None = None
        self.tank = {"id": "100", "stationId": "10", "fuelName": "Petrol", "capacity": 25000.0,
                     "threshold": 18000.0, "currentVolume": 7000.0, "pendingLitres": 2000.0}
        self.second_tank = {"id": "101", "stationId": "12", "fuelName": "Diesel", "capacity": 20000.0,
                            "threshold": 5000.0, "currentVolume": 9000.0, "pendingLitres": 0.0}
        self.nozzle = {"id": "1000", "pumpNumber": 1, "nozzleNumber": 1, "fuelName": "Petrol", "litres": 12.0,
                       "flowRate": 0.0, "lastUpdated": "2026-01-01T00:00:00.000000Z", "status": "idle"}
        self.device_passwords = {10: "station-pass-10", 20: "station-pass-20"}
        self.statuses = {10: "active", 12: "active", 20: "active"}
        self.last: dict[str, object] = {}
        self.decided: dict[str, dict] = {}  # the AI agent's decisions, by queue entry id
        self.fill_sales: list[dict] = []
        self.logs: list[tuple[int, dict]] = []  # (station id, vehicle log entry)
        # Owner 1's two-step login: its secret, a pending one being set up, and the key used.
        self.two_step = {"enabled": False, "secret": None, "pending": None, "key": None}

    async def ping(self):
        if self.ping_error:
            raise self.ping_error

    async def sign_up(self, *, name, email, password, station_name, station_count):
        if email.lower() == "taken@example.com":
            return None
        self.last["sign_up"] = dict(name=name, email=email, station_name=station_name, station_count=station_count)
        return {"id": "3", "name": name, "email": email}

    async def verify_login(self, login, password):
        if password != "secret1":
            return None
        if login.lower() == "owner@example.com":
            return {"id": "1", "name": "Owner", "email": "owner@example.com", "role": "owner",
                    "twoStep": self.two_step["enabled"]}
        if login.lower() == "manager@example.com":
            return {"id": "4", "name": "Manager", "email": "manager@example.com", "role": "manager", "twoStep": False}
        return None

    async def two_step_enabled(self, owner_id):
        return owner_id == 1 and self.two_step["enabled"]

    async def set_two_step_pending(self, owner_id, secret, key):
        self.two_step.update(pending=secret, key=key)

    async def two_step_pending(self, owner_id, key):
        return self.two_step["pending"] if key == self.two_step["key"] else None

    async def two_step_secret(self, owner_id, key):
        return self.two_step["secret"] if self.two_step["enabled"] and key == self.two_step["key"] else None

    async def enable_two_step(self, owner_id):
        if self.two_step["pending"] is None:
            return False
        self.two_step.update(enabled=True, secret=self.two_step["pending"], pending=None)
        return True

    async def disable_two_step(self, owner_id):
        self.two_step.update(enabled=False, secret=None, pending=None)

    async def owner(self, owner_id):
        if owner_id != 1:
            return None
        return {"id": str(owner_id), "name": "Owner", "email": "owner@example.com", "since": "2026-10-27"}

    async def owns_station(self, owner_id, station_id):
        return (owner_id, station_id) in {(1, 10), (1, 12), (2, 20)}

    async def stations(self, owner_id):
        if self.stations_error:
            raise self.stations_error
        if owner_id != 1:
            return []
        return [{"id": "10", "name": "Main", "location": "", "status": self.statuses[10],
                 "tanks": [dict(self.tank)], "nozzles": [dict(self.nozzle)]},
                {"id": "12", "name": "Second", "location": "", "status": self.statuses[12],
                 "tanks": [dict(self.second_tank)], "nozzles": [{**self.nozzle, "id": "1200"}]}]

    async def create_station(self, *, owner_id, name, location, nozzle_counts, capacities):
        self.last["create_station"] = dict(name=name, location=location, nozzle_counts=nozzle_counts,
                                           capacities=capacities)
        return {"id": "11", "name": name, "location": location, "status": "active", "tanks": [], "nozzles": []}

    async def update_station(self, *, owner_id, station_id, name, location):
        if (owner_id, station_id) != (1, 10):
            return None
        return {"id": "10", "name": name or "Main", "location": location or "", "status": self.statuses[10],
                "tanks": [], "nozzles": []}

    async def set_station_status(self, *, owner_id, station_id, status):
        # The same rules the real store checks under its row locks.
        mine = {1: (10, 12), 2: (20,)}.get(owner_id, ())
        if station_id not in mine:
            return None
        current = self.statuses[station_id]
        if current != status:
            if current == "pending":
                raise ApiError(422, "This station isn't set up yet, so it can't be suspended or made active.")
            if status == "suspended" and sum(self.statuses[s] != "suspended" for s in mine) <= 1:
                raise ApiError(422, "You can't suspend all your stations. Keep at least one active.")
            self.statuses[station_id] = status
        return {"id": str(station_id), "name": "Main", "location": "", "status": status, "tanks": [], "nozzles": []}

    async def station_suspended(self, station_id):
        return self.statuses.get(station_id) == "suspended"

    async def nozzle_station_suspended(self, nozzle_id):
        station = {1000: 10, 1200: 12, 2000: 20}.get(nozzle_id)
        return station is not None and self.statuses[station] == "suspended"

    async def sales(self, station_id, period):
        self.calls["sales"] += 1
        return [{"label": "Today", "petrolL": 10.0, "dieselL": 0.0, "octaneL": 0.0, "petrolRevenue": 500.0,
                 "dieselRevenue": 0.0, "octaneRevenue": 0.0, "totalRevenue": 500.0}]

    async def summary(self, station_id, period):
        return {"period": period, "grades": [], "totals": {}}

    async def tanks(self, station_id):
        return [dict(self.tank)] if station_id == 10 else []

    async def owned_tank(self, owner_id, tank_id):
        if (owner_id, tank_id) == (1, 101):
            return dict(self.second_tank)
        return dict(self.tank) if (owner_id, tank_id) == (1, 100) else None

    async def set_threshold(self, *, owner_id, tank_id, litres, previous):
        self.last["threshold"] = litres
        self.tank["threshold"] = float(litres)

    async def nozzles(self, station_id):
        return [dict(self.nozzle)] if station_id == 10 else []

    async def owns_nozzle(self, owner_id, nozzle_id):
        return (owner_id, nozzle_id) in {(1, 1000), (1, 1200)}

    async def station_has_nozzle(self, station_id, nozzle_id):
        return (station_id, nozzle_id) in {(10, 1000), (12, 1200), (20, 2000)}

    async def set_device_password(self, *, owner_id, station_id, password):
        if (owner_id, station_id) not in {(1, 10), (2, 20)}:
            return False
        self.device_passwords[station_id] = password
        return True

    async def verify_device_login(self, station_id, password):
        if self.device_passwords.get(station_id) != password:
            return None
        return {"id": str(station_id), "name": "Main" if station_id == 10 else "Other"}

    async def verify_station_sign_in(self, station_id, password):
        station = await self.verify_device_login(station_id, password)
        if station is None:
            return None
        owner_id = 1 if station_id == 10 else 2
        return {"station": station, "owner_id": owner_id, "owner_name": "Owner" if owner_id == 1 else "Other owner",
                "owner_since": "2026-10-27"}

    async def set_nozzle_status(self, nozzle_id, status):
        self.nozzle["status"] = status

    # ---- The AI agent's records: nozzle 1000 draws Petrol at Rs 50 from tank 100.

    async def fill_decided(self, stream_id):
        return stream_id in self.decided

    async def fill_context(self, nozzle_id, ended_at):
        if nozzle_id != 1000:
            return None
        from datetime import datetime as _dt
        return {"station_id": 10, "station_name": "Main", "pump_number": 1, "nozzle_number": 1,
                "nozzle_status": "idle", "tank_id": 100, "capacity_liters": Decimal("25000.00"),
                "current_volume": Decimal(str(self.tank["currentVolume"])), "product": "Petrol",
                "price": Decimal("50.00"), "ended_local": _dt(2026, 11, 22, 13, 15)}

    async def nozzle_recent_sales(self, nozzle_id, limit=10):
        from datetime import datetime as _dt
        return [{"litres": Decimal("20.00"), "at": _dt(2026, 11, 22, 12, 0)},
                {"litres": Decimal("30.00"), "at": _dt(2026, 11, 22, 11, 0)}]

    @contextlib.asynccontextmanager
    async def station_lock(self, station_id):
        self.calls["station_lock"] += 1
        yield self

    async def decided_fills(self, stream_ids):
        return {i for i in stream_ids if i in self.decided}

    async def save_waiting_sales(self, sales):
        # A station's 10 accepted sales, saved together (app/waiting_sales.py).
        results = []
        for s in sales:
            result = {"fillId": s.stream_id, "decision": "already", "saleId": None, "litres": s.litres, "total": None}
            results.append(result)
            if s.stream_id in self.decided:
                continue
            self.tank["currentVolume"] = float(Decimal(str(self.tank["currentVolume"])) - s.litres)
            sale = {"saleId": 900 + len(self.fill_sales), "litres": s.litres, "unitPrice": s.unit_price,
                    "total": s.total}
            self.fill_sales.append(sale)
            self.decided[s.stream_id] = {"decision": "saved", "reason": s.reason, "model": s.model,
                                         "litres": s.litres}
            result.update(decision="saved", saleId=sale["saleId"], total=s.total)
        return results

    async def flag_fill(self, *, stream_id, nozzle_id, litres, ended_at, reason, model):
        if stream_id in self.decided or nozzle_id != 1000:
            return False
        self.decided[stream_id] = {"decision": "flagged", "reason": reason, "model": model, "litres": litres}
        return True

    async def station_fills(self, station_id, limit=50):
        if station_id != 10:
            return []
        return [{"id": "1", "nozzleId": "1000", "pumpNumber": 1, "nozzleNumber": 1, "product": "Petrol",
                 "litres": 25.4, "endedAt": "2026-01-01T00:00:00.000000Z", "decision": "saved",
                 "reason": "Petrol: an ordinary car fill.", "saleId": "9", "amount": 1270.0,
                 "decidedBy": "claude-opus-5-5", "decidedAt": "2026-01-01T00:00:05.000000Z"}]

    async def purchase_orders(self, station_id):
        return []

    async def place_order(self, *, owner_id, station_id, tank_id, litres, vehicle):
        # The same rule the real store applies under its row lock.
        if tank_id != 100:
            raise ApiError(404, "Tank not found.")
        t = self.tank
        problem = calc.reorder_problem(Decimal(str(t["capacity"])), Decimal(str(t["currentVolume"])),
                                       Decimal(str(t["pendingLitres"])), litres)
        if problem:
            raise ApiError(422, problem)
        self.last["order"] = dict(litres=litres, vehicle=vehicle)
        return {"poNumber": "PO-2026-0001", "date": "2026-01-01T00:00:00.000000Z", "fuelName": "Petrol",
                "tankId": "100", "litres": float(litres), "vehicle": vehicle, "status": "pending"}

    async def vehicle_logs(self, station_id):
        return [log for sid, log in self.logs if sid == station_id]

    async def add_vehicle_log(self, *, owner_id, station_id, nozzle_id, fuel_type, vehicle, status, litres,
                              plate_number):
        # Nozzle 1000 (station 10) pumps Petrol at Rs 50; nozzle 1200 (station 12) Diesel at Rs 48.
        nozzles = {(10, 1000): ("Petrol", Decimal("50.00")), (12, 1200): ("Diesel", Decimal("48.00"))}
        if (station_id, nozzle_id) not in nozzles:
            raise ApiError(404, "Nozzle not found.")
        fuel, price = nozzles[(station_id, nozzle_id)]
        if fuel != fuel_type:
            raise ApiError(422, f"That nozzle pumps {fuel}, not {fuel_type}.")
        amount = None if litres is None else calc.sale_total(litres, price)
        self.last["log"] = dict(owner_id=owner_id, litres=litres, amount=amount, plate_number=plate_number)
        entry = {"id": str(500 + len(self.logs)), "vehicle": vehicle, "fuelType": fuel_type,
                 "litres": None if litres is None else float(litres),
                 "amount": None if amount is None else float(amount), "status": status,
                 "loggedAt": "2026-11-29T05:00:00.000000Z", "nozzleId": str(nozzle_id), "plateNumber": plate_number}
        self.logs.append((station_id, entry))
        return entry

    # The sales forecast (app/forecast.py). "Today" is Sunday 27 Dec 2026. Station 10's
    # Petrol sold 100 L a day for the last 120 days (150 L on Saturdays) and 40 L so far today.
    FORECAST_TODAY = date(2026, 12, 27)
    forecast_history = True
    forecast_models: list[dict] = []

    async def local_now(self):
        return datetime(2026, 12, 27, 15, 0)

    async def daily_sales(self, *, since, before, station_id=None):
        self.calls["daily_sales"] += 1
        if not self.forecast_history:
            return []
        days = [(self.FORECAST_TODAY - timedelta(days=k), Decimal("150" if k % 7 == 1 else "100")) for k in range(1, 121)]
        days.append((self.FORECAST_TODAY, Decimal("40")))
        return [(10, "Petrol", day, litres) for day, litres in days
                if since <= day < before and station_id in (None, 10)]

    async def latest_forecast_model(self):
        return self.forecast_models[-1] if self.forecast_models else None

    async def newest_forecast_model_id(self):
        return self.forecast_models[-1]["model_id"] if self.forecast_models else None

    async def save_forecast_model(self, columns):
        row = {**columns, "model_id": len(self.forecast_models) + 1,
               "trained_at": datetime(2026, 12, 27, 9, 0, tzinfo=timezone.utc)}
        self.forecast_models = [*self.forecast_models, row]
        return row["model_id"], row["trained_at"]



@pytest.fixture
def api():
    from dataclasses import replace
    store, redis = FakeStore(), FakeRedis()
    app.state.store = store
    app.state.redis = redis
    # The keys from this PC's .env never reach the tests: each test that needs one sets its own.
    settings = app.state.settings
    app.state.settings = replace(settings, agent_api_key="", two_step_key="")
    redis.data[keys.session_key(TOKEN)] = "1"  # owner 1 is signed in
    yield SimpleNamespace(client=TestClient(app), store=store, redis=redis)
    app.state.settings = settings


def _error(response) -> tuple[int, str]:
    return response.status_code, response.json()["error"]


# ---- Health -------------------------------------------------------------------------

def test_health(api):
    r = api.client.get("/health")
    assert (r.status_code, r.json()) == (200, {"postgres": "ok", "redis": "ok"})
    api.store.ping_error = OSError("down")
    r = api.client.get("/health")
    assert (r.status_code, r.json()) == (503, {"postgres": "unreachable", "redis": "ok"})


# ---- Sessions ------------------------------------------------------------------------

def test_every_signed_in_route_needs_a_session(api):
    for method, path in [("get", "/me"), ("get", "/stations"), ("post", "/stations"), 
                         ("get", "/stations/10/sales"), ("put", "/tanks/100/threshold"),
                         ("post", "/auth/logout"), ("put", "/nozzles/1000/live")]:
        assert _error(getattr(api.client, method)(path)) == (401, "Please sign in."), path
    assert _error(api.client.get("/me", headers={"Authorization": "Basic abc"})) == (401, "Please sign in.")
    assert _error(api.client.get("/me", headers={"Authorization": "Bearer nope"})) == (
        401, "Your session has expired. Please sign in again.",
    )


def test_login_starts_a_seven_day_session(api):
    r = api.client.post("/auth/login", json={"email": "Owner@Example.com", "password": "secret1"})
    assert r.status_code == 200
    body = r.json()
    assert body["owner"] == {"id": "1", "name": "Owner", "email": "owner@example.com"}  # no role, no hash
    token = body["token"]
    assert len(token) == 64 and all(c in "0123456789abcdef" for c in token)
    assert api.redis.data[keys.session_key(token)] == "1"
    assert api.redis.ttl[keys.session_key(token)] == 7 * 24 * 60 * 60
    assert api.client.get("/me", headers={"Authorization": f"Bearer {token}"}).status_code == 200


def test_five_wrong_passwords_lock_the_email_for_15_minutes(api):
    for _ in range(5):
        r = api.client.post("/auth/login", json={"email": "owner@example.com", "password": "wrong"})
        assert _error(r) == (401, "Wrong email or password.")
    assert api.redis.ttl["login-fail:owner@example.com:testclient"] == 15 * 60
    # Even the right password is refused while it lasts, whatever the case.
    r = api.client.post("/auth/login", json={"email": "OWNER@example.com", "password": "secret1"})
    assert _error(r) == (429, "Too many wrong passwords. Try again in 15 minutes.")


def test_a_successful_login_clears_the_failures(api):
    api.client.post("/auth/login", json={"email": "owner@example.com", "password": "wrong"})
    assert "login-fail:owner@example.com:testclient" in api.redis.data
    api.client.post("/auth/login", json={"email": "owner@example.com", "password": "secret1"})
    assert "login-fail:owner@example.com:testclient" not in api.redis.data


def _from(address: str) -> TestClient:
    """A client whose requests come from [address]."""
    return TestClient(app, client=(address, 50000))


def test_the_lock_is_per_address_so_a_stranger_cant_lock_the_owner_out(api):
    stranger, owner = _from("203.0.113.9"), _from("198.51.100.7")
    for _ in range(5):
        stranger.post("/auth/login", json={"email": "owner@example.com", "password": "wrong"})
    r = stranger.post("/auth/login", json={"email": "owner@example.com", "password": "secret1"})
    assert _error(r) == (429, "Too many wrong passwords. Try again in 15 minutes.")
    # The owner, elsewhere, still signs in.
    assert owner.post("/auth/login", json={"email": "owner@example.com", "password": "secret1"}).status_code == 200


def test_20_failed_sign_ins_lock_the_address_whatever_the_email_or_station(api):
    attacker = _from("203.0.113.9")
    for i in range(15):
        attacker.post("/auth/login", json={"email": f"guess{i}@example.com", "password": "wrong"})
    for i in range(5):  # a 6th would be refused by the station's own lock, uncounted
        attacker.post("/auth/station-login", json={"stationId": "10", "password": f"wrong{i}"})
    assert api.redis.ttl["ip-fail:203.0.113.9"] == 15 * 60
    r = attacker.post("/auth/login", json={"email": "owner@example.com", "password": "secret1"})
    assert _error(r) == (429, "Too many failed sign-ins from this network. Try again in 15 minutes.")
    assert _error(attacker.post("/device/login", json={"stationId": "10", "password": "x"}))[0] == 429
    assert _from("198.51.100.7").post("/auth/login", json={"email": "owner@example.com",
                                                           "password": "secret1"}).status_code == 200


def test_the_tunnel_header_counts_only_from_this_pc(api):
    # Through the tunnel (from this PC) the visitor's own address is used...
    tunnel = _from("127.0.0.1")
    tunnel.post("/auth/login", json={"email": "owner@example.com", "password": "wrong"},
                headers={"CF-Connecting-IP": "203.0.113.9"})
    assert "login-fail:owner@example.com:203.0.113.9" in api.redis.data
    # ...but from anywhere else the header is ignored, so it can't dodge the limits.
    _from("198.51.100.7").post("/auth/login", json={"email": "owner@example.com", "password": "wrong"},
                               headers={"CF-Connecting-IP": "192.0.2.1"})
    assert "login-fail:owner@example.com:198.51.100.7" in api.redis.data
    assert "login-fail:owner@example.com:192.0.2.1" not in api.redis.data


def test_login_checks(api):
    assert _error(api.client.post("/auth/login", json={"email": "owner@example.com"})) == (
        422, '"password" is required.',
    )
    r = api.client.post("/auth/login", json={"email": "manager@example.com", "password": "secret1"})
    assert _error(r) == (403, "This app is for station owners.")


def test_logout_ends_the_session(api):
    assert api.client.post("/auth/logout", headers=AUTH).status_code == 204
    assert keys.session_key(TOKEN) not in api.redis.data
    assert _error(api.client.get("/me", headers=AUTH))[0] == 401


# ---- Sign up --------------------------------------------------------------------------

SIGNUP = {"email": "new@example.com", "password": "test1234", "stationName": "Main", "stationCount": 2}


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"email": "not-an-email"}, "Enter a valid email address."),
        ({"password": "123"}, "Password must be at least 8 characters."),
        ({"password": "1234567"}, "Password must be at least 8 characters."),
        ({"stationName": "  "}, '"stationName" is required.'),
        ({"stationCount": 0}, '"stationCount" must be from 1 to 20.'),
        ({"stationCount": 21}, '"stationCount" must be from 1 to 20.'),
        ({"stationCount": 1.5}, '"stationCount" must be a whole number.'),
    ],
)
def test_signup_checks(api, change, message):
    assert _error(api.client.post("/auth/signup", json={**SIGNUP, **change})) == (422, message)


def test_signup(api):
    r = api.client.post("/auth/signup", json=SIGNUP)
    assert r.status_code == 201
    assert api.redis.data[keys.session_key(r.json()['token'])] == "3"
    # No name typed: the part of the email before the @.
    assert api.store.last["sign_up"]["name"] == "new"
    assert _error(api.client.post("/auth/signup", json={**SIGNUP, "email": "taken@example.com"})) == (
        409, "An account with this email already exists.",
    )


def test_at_most_5_new_accounts_an_hour_from_one_address(api):
    one = _from("203.0.113.9")
    for i in range(5):
        assert one.post("/auth/signup", json={**SIGNUP, "email": f"new{i}@example.com"}).status_code == 201
    assert api.redis.ttl["signups:203.0.113.9"] == 60 * 60
    r = one.post("/auth/signup", json={**SIGNUP, "email": "new5@example.com"})
    assert _error(r) == (429, "Too many new accounts from this network. Try again in an hour.")
    assert _from("198.51.100.7").post("/auth/signup", json={**SIGNUP, "email": "new6@example.com"}).status_code == 201


# ---- Ownership --------------------------------------------------------------------------

@pytest.mark.parametrize("path", ["sales", "summary", "tanks", "nozzles", "purchase-orders", "vehicle-logs"])
def test_another_owners_station_is_not_found(api, path):
    assert _error(api.client.get(f"/stations/20/{path}", headers=AUTH)) == (404, "Station not found.")
    assert _error(api.client.get(f"/stations/99999999999/{path}", headers=AUTH)) == (404, "Not found.")
    assert api.client.get(f"/stations/10/{path}", headers=AUTH).status_code == 200


def test_another_owners_tank_nozzle_and_station_edits(api):
    assert _error(api.client.put("/tanks/200/threshold", json={"litres": 5}, headers=AUTH)) == (
        404, "Tank not found.",
    )
    live = {"status": "idle", "litres": 1, "flowRate": 1}
    assert _error(api.client.put("/nozzles/2000/live", json=live, headers=AUTH)) == (404, "Nozzle not found.")
    assert _error(api.client.patch("/stations/20", json={"name": "Mine"}, headers=AUTH)) == (
        404, "Station not found.",
    )
    order = {"tankId": "200", "litres": 100}
    assert _error(api.client.post("/stations/10/purchase-orders", json=order, headers=AUTH)) == (
        404, "Tank not found.",
    )


# ---- Sales --------------------------------------------------------------------------------

def test_sales_periods(api):
    r = api.client.get("/stations/10/sales?period=daily", headers=AUTH)
    assert _error(r) == (422, 'Unknown period "daily". Use one of: today, weekly, monthly, yearly.')
    assert api.client.get("/stations/10/sales", headers=AUTH).status_code == 200  # today by default


def test_sales_are_cached_for_a_minute(api):
    first = api.client.get("/stations/10/sales?period=weekly", headers=AUTH)
    second = api.client.get("/stations/10/sales?period=weekly", headers=AUTH)
    assert first.json() == second.json()
    assert api.store.calls["sales"] == 1  # the second came from Redis
    assert api.redis.ttl["sales:v2:10:weekly"] == 60


# ---- Tanks and orders -----------------------------------------------------------------------

def test_threshold(api):
    put = lambda litres: api.client.put("/tanks/100/threshold", json={"litres": litres}, headers=AUTH)  # noqa: E731
    assert _error(put(0)) == (422, '"litres" must be at least 1.')
    assert _error(put("5")) == (422, '"litres" must be a number.')
    assert _error(put(25000.01)) == (422, "Can't be more than the tank holds (25,000 L).")
    r = put(1234.565)  # rounded to what the column stores before it's saved
    assert r.status_code == 200
    assert api.store.last["threshold"] == Decimal("1234.57")
    assert r.json()["threshold"] == 1234.57
    assert put(25000).status_code == 200  # a full tank's worth is allowed


def test_reorder_room(api):
    post = lambda body: api.client.post("/stations/10/purchase-orders", json=body, headers=AUTH)  # noqa: E731
    # 25,000 capacity - 7,000 in the tank - 2,000 on order = 16,000 L of room.
    assert _error(post({"tankId": "100", "litres": 16000.01})) == (
        422, "Only 16,000 L of space left (2,000 L already on order).",
    )
    r = post({"tankId": "100", "litres": 16000})
    assert r.status_code == 201
    assert r.json()["vehicle"] == "carriage"  # the default
    assert _error(post({"tankId": "100", "litres": 0})) == (422, '"litres" must be at least 1.')
    assert _error(post({"litres": 100})) == (404, "Not found.")
    assert _error(post({"tankId": "100", "litres": 100, "vehicle": "bike"})) == (
        422, '"vehicle" must be self or carriage.',
    )


def test_live_reading_is_laid_over_the_stored_nozzle(api):
    live = {"status": "dispensing", "litres": 42.5, "flowRate": 38}
    assert api.client.put("/nozzles/1000/live", json=live, headers=AUTH).status_code == 204
    assert api.redis.ttl["nozzle-live:1000"] == 5 * 60
    assert api.store.nozzle["status"] == "dispensing"  # the status change is stored
    nozzle = api.client.get("/stations/10/nozzles", headers=AUTH).json()[0]
    assert (nozzle["status"], nozzle["litres"], nozzle["flowRate"]) == ("dispensing", 42.5, 38.0)
    assert nozzle["lastUpdated"].endswith("Z")
    station = api.client.get("/stations", headers=AUTH).json()[0]
    assert station["nozzles"][0]["litres"] == 42.5
    bad = {"status": "flying", "litres": 1, "flowRate": 1}
    assert _error(api.client.put("/nozzles/1000/live", json=bad, headers=AUTH)) == (
        422, '"status" must be dispensing, idle or fault.',
    )


# ---- Station devices (each station's own id and password) ---------------------------------------

def _device_login(api, station="10", password="station-pass-10"):
    return api.client.post("/device/login", json={"stationId": station, "password": password})


def _device(api, station="10", password="station-pass-10"):
    return {"Authorization": f"Bearer {_device_login(api, station, password).json()['token']}"}


def test_the_owner_sets_a_station_password(api):
    put = lambda sid, pw, h=AUTH: api.client.put(f"/stations/{sid}/device-password", json={"password": pw}, headers=h)  # noqa: E731
    assert _error(put(10, "short")) == (422, "A station password must be at least 8 characters.")
    assert _error(put(20, "long enough 1")) == (404, "Station not found.")  # another owner's
    assert _error(put(10, "long enough 1", {})) == (401, "Please sign in.")
    assert put(10, "new-station-pass").status_code == 204
    assert api.store.device_passwords[10] == "new-station-pass"


def test_a_device_signs_in_with_the_station_id_and_password(api):
    r = _device_login(api, station=10)  # the id as a number works too
    assert r.status_code == 200
    token = r.json()["token"]
    assert r.json()["station"] == {"id": "10", "name": "Main"}
    assert len(token) == 64
    assert api.redis.data[keys.device_session_key(token)] == "10"
    assert api.redis.ttl[keys.device_session_key(token)] == 30 * 24 * 60 * 60
    assert keys.token_id(token) in api.redis.data["device-sessions:10"]
    assert _error(_device_login(api, password="wrong")) == (401, "Wrong station ID or password.")
    assert _error(_device_login(api, station="abc")) == (401, "Wrong station ID or password.")
    assert _error(api.client.post("/device/login", json={"password": "x"})) == (422, '"stationId" is required.')


def test_five_wrong_station_passwords_lock_that_stations_device_sign_in(api):
    for _ in range(5):
        assert _error(_device_login(api, password="wrong"))[0] == 401
    assert _error(_device_login(api)) == (429, "Too many wrong passwords. Try again in 15 minutes.")
    assert api.redis.ttl["device-login-fail:10:testclient"] == 15 * 60
    assert _device_login(api, station="20", password="station-pass-20").status_code == 200  # other stations unaffected


def test_a_device_reports_only_its_own_stations_nozzles(api):
    device = _device(api)
    live = {"status": "dispensing", "litres": 12.5, "flowRate": 30}
    assert api.client.put("/nozzles/1000/live", json=live, headers=device).status_code == 204
    assert api.redis.data["nozzle-live:1000"]["litres"] == "12.5"
    assert _error(api.client.put("/nozzles/2000/live", json=live, headers=device)) == (404, "Nozzle not found.")
    assert [n["id"] for n in api.client.get("/device/nozzles", headers=device).json()] == ["1000"]
    # Its token opens no owner route, and an owner's token is not a device's.
    for path in ("/stations", "/me", "/stations/10/tanks"):
        assert _error(api.client.get(path, headers=device))[0] == 401, path
    assert _error(api.client.get("/device/nozzles", headers=AUTH))[0] == 401


def test_changing_the_station_password_signs_its_devices_out(api):
    device = _device(api)
    assert api.client.put("/stations/10/device-password", json={"password": "brand-new-pass"},
                          headers=AUTH).status_code == 204
    assert _error(api.client.get("/device/nozzles", headers=device)) == (
        401, "Your session has expired. Please sign in again.",
    )
    assert "device-sessions:10" not in api.redis.data
    assert _device_login(api, password="station-pass-10").status_code == 401
    assert _device_login(api, password="brand-new-pass").status_code == 200


def test_device_logout(api):
    device = _device(api)
    token = device["Authorization"].split()[1]
    assert api.client.post("/device/logout", headers=device).status_code == 204
    assert keys.device_session_key(token) not in api.redis.data
    assert keys.token_id(token) not in api.redis.data["device-sessions:10"]
    assert _error(api.client.get("/device/nozzles", headers=device))[0] == 401


# ---- Finished fills, for the AI sales agent ----------------------------------------------------

def _fills(api):
    return [(entry_id, fields) for entry_id, fields, _maxlen, _approx in api.redis.data.get("pump-fills", [])]


def test_a_device_queues_a_finished_fill_for_the_agent(api):
    device = _device(api)
    r = api.client.post("/nozzles/1000/fills", json={"litres": 25.4}, headers=device)
    assert r.status_code == 202
    assert r.json() == {"fillId": "1700000000000-0", "status": "waiting for the AI sales agent"}
    [(entry_id, fields)] = _fills(api)
    assert entry_id == "1700000000000-0"
    assert fields["nozzleId"] == "1000" and fields["litres"] == "25.40"
    assert fields["endedAt"].endswith("Z")
    _id, _fields, maxlen, approximate = api.redis.data["pump-fills"][0]
    assert (maxlen, approximate) == (10_000, True)  # the queue keeps the newest 10,000
    # The owner (or the pump simulator with the owner's token) may send one too.
    assert api.client.post("/nozzles/1200/fills", json={"litres": 3.456}, headers=AUTH).status_code == 202
    assert _fills(api)[1][1]["litres"] == "3.46"  # stored to 2 decimals, like a sale


def test_a_fill_is_held_to_the_callers_own_nozzles(api):
    device = _device(api)
    fill = {"litres": 10}
    assert _error(api.client.post("/nozzles/2000/fills", json=fill, headers=device)) == (404, "Nozzle not found.")
    assert _error(api.client.post("/nozzles/1200/fills", json=fill, headers=device)) == (404, "Nozzle not found.")
    station = _station(api)
    assert _error(api.client.post("/nozzles/1200/fills", json=fill, headers=station)) == (404, "Nozzle not found.")
    assert _error(api.client.post("/nozzles/2000/fills", json=fill, headers=AUTH)) == (404, "Nozzle not found.")
    assert _error(api.client.post("/nozzles/1000/fills", json=fill)) == (401, "Please sign in.")
    assert _fills(api) == []


@pytest.mark.parametrize(
    ("litres", "message"),
    [(0, '"litres" must be more than 0.'), (0.004, '"litres" must be more than 0.'),
     (-1, '"litres" must be at least 0.'), ("12", '"litres" must be a number.'),
     (None, '"litres" must be a number.'), (100_001, '"litres" must be at most 100,000.')],
)
def test_fill_checks(api, litres, message):
    assert _error(api.client.post("/nozzles/1000/fills", json={"litres": litres}, headers=AUTH)) == (422, message)
    assert _fills(api) == []


def test_the_owner_sees_the_agents_decisions(api):
    r = api.client.get("/stations/10/fills", headers=AUTH)
    assert r.status_code == 200
    assert r.json()["agentRunning"] is False
    assert [f["decision"] for f in r.json()["fills"]] == ["saved"]
    assert (r.json()["waitingSales"], r.json()["batchSize"]) == ([], 10)
    # A sale the agent accepted, waiting in Redis for the station's 10th.
    from datetime import datetime, timezone
    from app.waiting_sales import WaitingSales
    asyncio_run(WaitingSales(api.store, api.redis).save_fill_as_sale(
        stream_id="5-0", nozzle_id=1000, litres=Decimal("25.40"), ended_at=datetime(2026, 11, 22, 8, 15, tzinfo=timezone.utc),
        reason="Petrol: an ordinary car fill.", model="claude-opus-5-5"))
    [sale] = api.client.get("/stations/10/fills", headers=AUTH).json()["waitingSales"]
    assert sale["fillId"] == "5-0" and sale["amount"] == 1270.0 and sale["endedAt"] == "2026-11-22T08:15:00.000000Z"
    assert sale["pricePerLitre"] == 50.0 and sale["decidedBy"] == "claude-opus-5-5"
    assert api.client.get("/stations/12/fills", headers=AUTH).json()["waitingSales"] == []
    api.redis.data["sales-agent:alive"] = "2026-01-01T00:00:00+00:00"
    assert api.client.get("/stations/10/fills", headers=AUTH).json()["agentRunning"] is True
    assert _error(api.client.get("/stations/20/fills", headers=AUTH)) == (404, "Station not found.")
    assert _error(api.client.get("/stations/12/fills", headers=_station(api))) == (404, "Station not found.")
    assert _error(api.client.get("/stations/10/fills", headers=_device(api)))[0] == 401


# ---- The AI agent built in n8n (app/agent_api.py) -----------------------------------------------

AGENT_KEY = "k" * 64
AGENT = {"X-Agent-Key": AGENT_KEY}


@pytest.fixture
def agent(api):
    from dataclasses import replace
    before = app.state.settings
    app.state.settings = replace(before, agent_api_key=AGENT_KEY)
    yield api
    app.state.settings = before


def _queue_fill(api, litres=25.4, nozzle="1000"):
    """A finished fill from station 10's device, as the pump sends it."""
    device = _device(api)
    return api.client.post(f"/nozzles/{nozzle}/fills", json={"litres": litres}, headers=device).json()["fillId"]


def _claim(api):
    return api.client.post("/agent/fills/claim", headers=AGENT)


def test_the_agent_routes_need_the_agent_key(api):
    paths = ["/agent/fills/claim", "/agent/fills/1-0/save", "/agent/fills/1-0/flag", "/agent/fills/1-0/finish"]
    for path in paths:  # AGENT_API_KEY not set: the routes are off
        assert _error(api.client.post(path, headers=AGENT)) == (503, "The agent API is off. Set AGENT_API_KEY in .env.")
    from dataclasses import replace
    before = app.state.settings
    app.state.settings = replace(before, agent_api_key=AGENT_KEY)
    try:
        for path in paths:
            for headers in ({}, {"X-Agent-Key": "wrong"}, AUTH):  # an owner's token is no agent key
                assert _error(api.client.post(path, headers=headers)) == (401, "Wrong or missing agent key."), path
    finally:
        app.state.settings = before


def test_claim_gives_the_next_fill_with_what_claude_needs(agent):
    assert _claim(agent).status_code == 204  # nothing waiting
    fill_id = _queue_fill(agent)
    r = _claim(agent)
    assert r.status_code == 200
    body = r.json()
    assert body["fill"] == {"fillId": fill_id, "nozzleId": "1000", "litres": 25.4, "endedAt": "2026-11-22 13:15",
                            "attempt": 1}
    assert body["nozzle"]["product"] == "Petrol" and body["nozzle"]["pricePerLitre"] == 50.0
    assert body["nozzle"]["tankLitresNow"] == 7000.0 and body["nozzle"]["station"] == "Main"
    assert body["recentSales"]["count"] == 2 and body["recentSales"]["averageLitres"] == 25.0
    # Handed out and not decided yet: not handed out again at once...
    assert _claim(agent).status_code == 204
    # ...but 2 minutes later (a failed run), it is, as attempt 2.
    agent.redis.now_ms += 2 * 60 * 1000
    again = _claim(agent).json()
    assert again["fill"]["fillId"] == fill_id and again["fill"]["attempt"] == 2


def test_claim_clears_entries_that_need_no_decision(agent):
    redis = agent.redis
    bad = asyncio_run(redis.xadd("pump-fills", {"nozzleId": "1000", "litres": "0.00", "endedAt": "2026-11-22T08:00:00Z"}))
    gone = asyncio_run(redis.xadd("pump-fills", {"nozzleId": "1999", "litres": "5", "endedAt": "2026-11-22T08:00:00Z"}))
    decided = _queue_fill(agent)
    agent.store.decided[decided] = {"decision": "saved"}
    good = _queue_fill(agent)
    assert _claim(agent).json()["fill"]["fillId"] == good
    assert set(redis._group("pump-fills")["pending"]) == {good}  # the other three are acknowledged
    assert {bad, gone, decided}.isdisjoint(agent.store.decided.keys() - {decided})


def test_a_fill_that_keeps_failing_is_flagged_after_five_tries(agent):
    fill_id = _queue_fill(agent)
    for attempt in range(1, 6):
        assert _claim(agent).json()["fill"]["attempt"] == attempt
        agent.redis.now_ms += 2 * 60 * 1000  # each run fails without deciding
    assert _claim(agent).status_code == 204  # the 6th time it is flagged instead
    assert agent.store.decided[fill_id]["decision"] == "flagged"
    assert "failed 5 times" in agent.store.decided[fill_id]["reason"]
    assert agent.redis._group("pump-fills")["pending"] == {}


def _save(api, fill_id, reason="Petrol: ordinary."):
    return api.client.post(f"/agent/fills/{fill_id}/save", headers=AGENT, json={"reason": reason})


def test_save_uses_the_queued_litres_not_the_request(agent):
    fill_id = _queue_fill(agent, litres=25.4)
    _claim(agent)
    agent.redis.data["sales:v2:10:today"] = "[]"
    r = agent.client.post(f"/agent/fills/{fill_id}/save", headers=AGENT,
                          json={"reason": "Petrol: an ordinary car fill.", "model": "n8n claude-opus-5-5",
                                "litres": 9999, "nozzleId": "2000", "total": 1})
    assert r.status_code == 200
    assert r.json() == {"accepted": True, "product": "Petrol", "litres": 25.4, "pricePerLitre": 50.0,
                        "total": 1270.0, "salesWaiting": 1, "batchSize": 10, "salesSavedNow": 0}
    # It waits in Redis with the station's other sales, until there are 10.
    sale = json.loads(agent.redis.data["sales-waiting:10"][fill_id])
    assert (sale["nozzleId"], sale["tankId"], sale["litres"], sale["unitPrice"], sale["total"]) == \
           (1000, 100, "25.40", "50.00", "1270.00")
    assert (sale["reason"], sale["model"]) == ("Petrol: an ordinary car fill.", "n8n claude-opus-5-5")
    assert agent.redis.data["sales-waiting-fills"] == {fill_id: "10"}
    assert agent.store.decided == {} and agent.store.fill_sales == []  # not in PostgreSQL yet
    assert agent.redis.data["sales:v2:10:today"] == "[]"  # the reports haven't changed: cache kept
    assert agent.redis._group("pump-fills")["pending"] == {}  # acknowledged
    assert _error(_save(agent, fill_id, "again")) == (409, "This fill was already decided.")
    flag = agent.client.post(f"/agent/fills/{fill_id}/flag", headers=AGENT, json={"reason": "odd after all"})
    assert _error(flag) == (409, "This fill was already decided.")
    assert list(agent.redis.data["sales-waiting:10"]) == [fill_id] and agent.store.decided == {}


def test_the_tenth_sale_saves_the_stations_ten_to_postgresql(agent):
    agent.redis.data["sales:v2:10:today"] = "[]"
    for n in range(1, 11):
        fill_id = _queue_fill(agent, litres=20)
        _claim(agent)
        body = _save(agent, fill_id).json()
        if n < 10:
            assert (body["salesWaiting"], body["salesSavedNow"]) == (n, 0)
            assert agent.store.fill_sales == []
    assert (body["salesWaiting"], body["batchSize"], body["salesSavedNow"]) == (0, 10, 10)
    assert [s["saleId"] for s in agent.store.fill_sales] == list(range(900, 910))
    assert [s["total"] for s in agent.store.fill_sales] == [Decimal("1000.00")] * 10
    assert agent.store.tank["currentVolume"] == 6800.0
    assert agent.store.calls["station_lock"] == 10  # one station at a time
    assert "sales-waiting:10" not in agent.redis.data and "sales-waiting-fills" not in agent.redis.data
    assert "sales:v2:10:today" not in agent.redis.data  # the Dashboard shows them at once


def test_the_sales_waiting_hold_their_fuel_back(agent):
    agent.store.tank["currentVolume"] = 30.0
    first, second = _queue_fill(agent, litres=25.4), _queue_fill(agent, litres=25.4)
    assert _save(agent, first).status_code == 200
    assert _error(_save(agent, second)) == (
        409, "Not saved: the tank has only 4.60 L left for it (25.40 L are held for sales waiting to be saved), "
             "less than this 25.40 L fill. Flag the fill instead.")
    assert list(agent.redis.data["sales-waiting:10"]) == [first]


def test_suspending_a_station_saves_its_waiting_sales(agent):
    fills = [_queue_fill(agent, litres=10) for _ in range(3)]
    for n, fill_id in enumerate(fills, 1):
        assert _save(agent, fill_id).json()["salesWaiting"] == n
    assert agent.store.fill_sales == []
    assert _set_status(agent, 10, "suspended").status_code == 200  # no 10th sale will come
    assert [agent.store.decided[f]["decision"] for f in fills] == ["saved"] * 3
    assert len(agent.store.fill_sales) == 3 and "sales-waiting:10" not in agent.redis.data


def test_a_fill_bigger_than_the_tank_is_refused_and_can_be_flagged(agent):
    agent.store.tank["currentVolume"] = 10.0
    fill_id = _queue_fill(agent, litres=25.4)
    _claim(agent)
    r = agent.client.post(f"/agent/fills/{fill_id}/save", headers=AGENT, json={"reason": "Petrol: ordinary."})
    assert _error(r) == (409, "Not saved: the tank holds only 10.0 L, less than this 25.40 L fill. "
                              "Flag the fill instead.")
    assert fill_id in agent.redis._group("pump-fills")["pending"]  # still waiting for a decision
    r = agent.client.post(f"/agent/fills/{fill_id}/flag", headers=AGENT,
                          json={"reason": "Petrol: more than the tank holds."})
    assert r.status_code == 200 and r.json() == {"flagged": True}
    assert agent.store.decided[fill_id]["decision"] == "flagged" and agent.store.fill_sales == []
    assert agent.redis._group("pump-fills")["pending"] == {}


def test_finish_flags_a_fill_claude_left_undecided(agent):
    undecided, decided = _queue_fill(agent), _queue_fill(agent)
    _claim(agent)
    _claim(agent)
    agent.client.post(f"/agent/fills/{decided}/save", headers=AGENT, json={"reason": "Petrol: ordinary."})
    r = agent.client.post(f"/agent/fills/{undecided}/finish", headers=AGENT, json={"model": "n8n test"})
    assert r.json() == {"finished": True, "flaggedNow": True}
    assert agent.store.decided[undecided]["reason"] == "The AI agent ended without deciding; please check this fill."
    r = agent.client.post(f"/agent/fills/{decided}/finish", headers=AGENT)
    assert r.json() == {"finished": True, "flaggedNow": False}
    assert decided in agent.redis.data["sales-waiting:10"]  # left as it was: a sale waiting for the 10th
    assert decided not in agent.store.decided
    assert agent.redis._group("pump-fills")["pending"] == {}


def test_agent_route_checks(agent):
    fill_id = _queue_fill(agent)
    for path in ("/agent/fills/abc/save", "/agent/fills/9-9/save", "/agent/fills/9-9/flag", "/agent/fills/9-9/finish"):
        assert _error(agent.client.post(path, headers=AGENT, json={"reason": "x"})) == (404, "Fill not found."), path
    for path in (f"/agent/fills/{fill_id}/save", f"/agent/fills/{fill_id}/flag"):
        assert _error(agent.client.post(path, headers=AGENT, json={"reason": "   "})) == (422, '"reason" is required.')
    r = agent.client.post(f"/agent/fills/{fill_id}/flag", headers=AGENT, json={"reason": "x" * 900})
    assert r.status_code == 200 and len(agent.store.decided[fill_id]["reason"]) == 500
    assert agent.store.decided[fill_id]["model"] == "n8n"  # when the workflow doesn't name the model


def asyncio_run(coro):
    import asyncio
    return asyncio.run(coro)


# ---- Two-step login (an authenticator app's code after the password) ---------------------------

TWO_STEP_KEY = "test-two-step-key"
WRONG_CODE = (401, "Wrong code. Type the 6-digit code your authenticator app shows now.")


@pytest.fixture
def two_step(api):
    from dataclasses import replace
    before = app.state.settings
    app.state.settings = replace(before, two_step_key=TWO_STEP_KEY)
    yield api
    app.state.settings = before


def _now_code(secret, steps_ahead=0):
    import time
    from app import totp
    return totp.code_at(secret, totp.step_of(time.time()) + steps_ahead)


def _turn_on(api, secret="JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP"):
    api.store.two_step.update(enabled=True, secret=secret, pending=None, key=TWO_STEP_KEY)
    return secret


def _login(api, password="secret1"):
    return api.client.post("/auth/login", json={"email": "owner@example.com", "password": password})


def test_turning_two_step_login_on(two_step):
    assert api_me(two_step)["twoStep"] is False
    r = two_step.client.post("/auth/two-step/setup", headers=AUTH)
    assert r.status_code == 200
    secret = r.json()["secret"]
    assert len(secret) == 32
    assert r.json()["otpauthUri"].startswith("otpauth://totp/PARCO%20Fuel%20System%3Aowner%40example.com?secret=")
    assert two_step.store.two_step["enabled"] is False  # nothing changes until a code proves the phone has it
    wrong = two_step.client.post("/auth/two-step/enable", json={"code": "000000"}, headers=AUTH)
    assert _error(wrong) == (422, "That code doesn't match. Check your phone's time is right, then type the newest code.")
    r = two_step.client.post("/auth/two-step/enable", json={"code": _now_code(secret)}, headers=AUTH)
    assert (r.status_code, r.json()) == (200, {"twoStep": True})
    assert api_me(two_step)["twoStep"] is True
    assert _error(two_step.client.post("/auth/two-step/setup", headers=AUTH)) == (409, "Two-step login is already on.")


def api_me(api):
    return api.client.get("/me", headers=AUTH).json()


def test_enable_needs_setup_first_and_a_server_key(api):
    assert _error(api.client.post("/auth/two-step/setup", headers=AUTH)) == (
        503, "Two-step login isn't ready on the server yet. Restart it with start_server.bat.")
    from dataclasses import replace
    before = app.state.settings
    app.state.settings = replace(before, two_step_key=TWO_STEP_KEY)
    try:
        r = api.client.post("/auth/two-step/enable", json={"code": "123456"}, headers=AUTH)
        assert _error(r) == (409, "Start two-step setup first.")
    finally:
        app.state.settings = before


def test_signing_in_with_two_step_login(two_step):
    secret = _turn_on(two_step)
    r = _login(two_step)
    assert r.status_code == 200 and r.json()["twoStepRequired"] is True and "token" not in r.json()
    ticket = r.json()["ticket"]
    assert two_step.redis.ttl[keys.two_step_ticket_key(ticket)] == 5 * 60
    assert ticket not in str(two_step.redis.data)  # kept hashed, like every token
    assert _error(two_step.client.post("/auth/login/two-step", json={"ticket": ticket, "code": "000000"})) == WRONG_CODE
    assert two_step.redis.data["login-fail:owner@example.com:testclient"] == "1"  # a wrong code counts like a wrong password
    r = two_step.client.post("/auth/login/two-step", json={"ticket": ticket, "code": _now_code(secret)})
    assert r.status_code == 200
    token = r.json()["token"]
    assert r.json()["owner"] == {"id": "1", "name": "Owner", "email": "owner@example.com", "since": "2026-10-27"}
    assert two_step.redis.data[keys.session_key(token)] == "1"
    assert keys.two_step_ticket_key(ticket) not in two_step.redis.data  # a ticket works once
    assert "login-fail:owner@example.com:testclient" not in two_step.redis.data
    # The same code can't sign in a second time, even with a new password step.
    again = _login(two_step).json()["ticket"]
    assert _error(two_step.client.post("/auth/login/two-step", json={"ticket": again, "code": _now_code(secret)})) == WRONG_CODE


def test_five_wrong_codes_lock_the_email(two_step):
    _turn_on(two_step)
    ticket = _login(two_step).json()["ticket"]
    for _ in range(5):
        assert _error(two_step.client.post("/auth/login/two-step", json={"ticket": ticket, "code": "000000"})) == WRONG_CODE
    locked = two_step.client.post("/auth/login/two-step", json={"ticket": ticket, "code": "000000"})
    assert _error(locked) == (429, "Too many wrong passwords. Try again in 15 minutes.")
    assert keys.two_step_ticket_key(ticket) not in two_step.redis.data
    assert _error(_login(two_step)) == (429, "Too many wrong passwords. Try again in 15 minutes.")


def test_an_old_or_made_up_ticket_is_refused(two_step):
    _turn_on(two_step)
    for ticket in ("made-up", "f" * 64):
        r = two_step.client.post("/auth/login/two-step", json={"ticket": ticket, "code": "123456"})
        assert _error(r) == (401, "This sign-in has expired. Enter your email and password again.")
    assert _error(two_step.client.post("/auth/login/two-step", json={"code": "123456"})) == (422, '"ticket" is required.')


def test_an_owner_without_two_step_signs_in_as_before(two_step):
    r = _login(two_step)
    assert r.status_code == 200 and "token" in r.json() and "twoStepRequired" not in r.json()


def test_turning_two_step_login_off(two_step):
    secret = _turn_on(two_step)
    off = lambda body: two_step.client.post("/auth/two-step/disable", json=body, headers=AUTH)  # noqa: E731
    assert _error(off({"password": "wrong", "code": _now_code(secret)})) == (401, "Wrong password.")
    assert _error(off({"password": "secret1", "code": "000000"})) == (422, WRONG_CODE[1])
    r = off({"password": "secret1", "code": _now_code(secret)})
    assert (r.status_code, r.json()) == (200, {"twoStep": False})
    assert two_step.store.two_step["enabled"] is False
    assert _error(off({"password": "secret1", "code": "123456"})) == (409, "Two-step login is already off.")


def test_a_station_sign_in_cant_change_two_step_login(two_step):
    station = _station(two_step)
    for path in ("/auth/two-step/setup", "/auth/two-step/enable", "/auth/two-step/disable"):
        assert _error(two_step.client.post(path, json={}, headers=station)) == OWNER_ONLY, path


def test_redis_never_holds_a_sign_in_token(two_step):
    tokens = [_login(two_step).json()["token"], _station_login(two_step).json()["token"],
              _device_login(two_step).json()["token"]]
    stored = str(two_step.redis.data)
    for token in tokens:
        assert token not in stored
        assert keys.token_id(token) in stored


def test_the_agent_routes_cant_be_reached_through_the_tunnel(agent):
    tunnel = {**AGENT, "CF-Connecting-IP": "203.0.113.7"}  # added by Cloudflare to every request it passes on
    for path in ("/agent/fills/claim", "/agent/fills/1-0/save", "/agent/fills/1-0/flag", "/agent/fills/1-0/finish"):
        assert _error(agent.client.post(path, headers=tunnel, json={"reason": "x"})) == (404, "Not found."), path
    assert agent.client.post("/agent/fills/claim", headers=AGENT).status_code == 204  # from this PC: works


# ---- Station sign-in (the app, with a station's own id and password) -------------------------

OWNER_ONLY = (403, "Only the owner can do this. Sign in with the owner's email and password.")


def _station_login(api, station="10", password="station-pass-10"):
    return api.client.post("/auth/station-login", json={"stationId": station, "password": password})


def _station(api, station="10", password="station-pass-10"):
    return {"Authorization": f"Bearer {_station_login(api, station, password).json()['token']}"}


LOG = {"vehicle": "self", "fuelType": "Petrol", "nozzleId": "1000", "litres": 25.4, "status": "completed"}


def test_save_log_adds_an_entry_and_works_out_its_amount(api):
    r = api.client.post("/stations/10/vehicle-logs", json=LOG, headers=AUTH)
    assert r.status_code == 201
    entry = r.json()
    assert (entry["vehicle"], entry["fuelType"], entry["litres"], entry["amount"], entry["status"]) == (
        "self", "Petrol", 25.4, 1270.0, "completed",
    )
    assert api.store.last["log"]["litres"] == Decimal("25.40")
    assert api.store.last["log"]["amount"] == Decimal("1270.00")  # 25.40 L x Rs 50, from the server's price
    # The Logs tab lists it.
    assert api.client.get("/stations/10/vehicle-logs", headers=AUTH).json() == [entry]
    # An amount sent by the app is ignored; status defaults to completed.
    r = api.client.post("/stations/10/vehicle-logs",
                        json={**LOG, "amount": 1, "status": None, "plateNumber": " LEA-1234 "}, headers=AUTH)
    assert (r.status_code, r.json()["amount"], r.json()["status"]) == (201, 1270.0, "completed")
    assert api.store.last["log"]["plate_number"] == "LEA-1234"


def test_a_pending_log_may_leave_out_its_litres(api):
    r = api.client.post("/stations/10/vehicle-logs",
                        json={"vehicle": "carriage", "fuelType": "Petrol", "nozzleId": 1000, "status": "pending"},
                        headers=AUTH)
    assert r.status_code == 201
    assert (r.json()["litres"], r.json()["amount"], r.json()["status"]) == (None, None, "pending")


@pytest.mark.parametrize("change, expected", [
    ({"vehicle": "truck"}, (422, '"vehicle" must be self or carriage.')),
    ({"vehicle": None}, (422, '"vehicle" is required.')),
    ({"fuelType": "Kerosene"}, (422, '"fuelType" must be one of: Petrol, Diesel, Hi-Octane.')),
    ({"status": "done"}, (422, '"status" must be completed or pending.')),
    ({"litres": None}, (422, '"litres" must be a number.')),
    ({"litres": 0}, (422, '"litres" must be more than 0.')),
    ({"litres": 0.004}, (422, '"litres" must be more than 0.')),  # rounds to 0.00
    ({"litres": -5}, (422, '"litres" must be at least 0.')),
    ({"litres": 50000.01}, (422, '"litres" must be at most 50,000.')),
    ({"litres": "25"}, (422, '"litres" must be a number.')),
    ({"nozzleId": None}, (422, '"nozzleId" is required.')),
    ({"nozzleId": "abc"}, (404, "Nozzle not found.")),
    ({"nozzleId": "1200"}, (404, "Nozzle not found.")),  # the owner's, but another station's
    ({"nozzleId": "2000"}, (404, "Nozzle not found.")),  # another owner's
    ({"fuelType": "Diesel"}, (422, "That nozzle pumps Petrol, not Diesel.")),
])
def test_save_log_refuses_what_doesnt_add_up(api, change, expected):
    assert _error(api.client.post("/stations/10/vehicle-logs", json={**LOG, **change}, headers=AUTH)) == expected
    assert api.store.logs == []


def test_save_log_is_for_the_callers_own_stations(api):
    assert _error(api.client.post("/stations/20/vehicle-logs", json=LOG, headers=AUTH)) == (404, "Station not found.")
    assert _error(api.client.post("/stations/10/vehicle-logs", json=LOG)) == (401, "Please sign in.")
    station = _station(api)
    assert api.client.post("/stations/10/vehicle-logs", json=LOG, headers=station).status_code == 201
    diesel = {**LOG, "fuelType": "Diesel", "nozzleId": "1200"}
    assert _error(api.client.post("/stations/12/vehicle-logs", json=diesel, headers=station)) == (
        404, "Station not found.",
    )
    assert api.client.post("/stations/12/vehicle-logs", json=diesel, headers=AUTH).json()["amount"] == 1219.2


def test_signing_in_to_the_app_with_a_station_id_and_password(api):
    r = _station_login(api, station=10)  # the id as a number works too
    assert r.status_code == 200
    body = r.json()
    assert body["station"] == {"id": "10", "name": "Main"}
    # The owner's email isn't given away; when the account started is.
    assert body["owner"] == {"id": "1", "name": "Owner", "email": "", "since": "2026-10-27"}
    token = body["token"]
    assert len(token) == 64 and all(c in "0123456789abcdef" for c in token)
    assert api.redis.data[keys.session_key(token)] == "1:10"
    assert api.redis.ttl[keys.session_key(token)] == 7 * 24 * 60 * 60
    assert keys.token_id(token) in api.redis.data["station-sessions:10"]
    me = api.client.get("/me", headers={"Authorization": f"Bearer {token}"}).json()
    assert me == {"id": "1", "name": "Owner", "email": "", "since": "2026-10-27", "stationId": "10"}
    # A wrong password and an unknown station get the same answer.
    assert _error(_station_login(api, password="wrong")) == (401, "Wrong station ID or password.")
    assert _error(_station_login(api, station="99")) == (401, "Wrong station ID or password.")
    assert _error(_station_login(api, station="abc")) == (401, "Wrong station ID or password.")
    assert _error(api.client.post("/auth/station-login", json={"password": "x"})) == (422, '"stationId" is required.')


def test_a_station_sign_in_sees_only_its_own_station(api):
    station = _station(api)
    assert [s["id"] for s in api.client.get("/stations", headers=station).json()] == ["10"]
    assert [s["id"] for s in api.client.get("/stations", headers=AUTH).json()] == ["10", "12"]  # the owner: both
    for path in ("/stations/10/tanks", "/stations/10/nozzles", "/stations/10/sales", "/stations/10/summary",
                 "/stations/10/purchase-orders", "/stations/10/vehicle-logs"):
        assert api.client.get(path, headers=station).status_code == 200, path
    # The owner's other station, and another owner's, are as good as missing.
    for sid in ("12", "20"):
        for path in (f"/stations/{sid}/tanks", f"/stations/{sid}/nozzles", f"/stations/{sid}/sales",
                     f"/stations/{sid}/summary", f"/stations/{sid}/purchase-orders", f"/stations/{sid}/vehicle-logs"):
            assert _error(api.client.get(path, headers=station)) == (404, "Station not found."), path
    order = {"tankId": "101", "litres": 100}
    assert _error(api.client.post("/stations/12/purchase-orders", json=order, headers=station)) == (
        404, "Station not found.",
    )
    assert _error(api.client.put("/tanks/101/threshold", json={"litres": 5000}, headers=station)) == (
        404, "Tank not found.",
    )
    live = {"status": "dispensing", "litres": 3, "flowRate": 30}
    assert _error(api.client.put("/nozzles/1200/live", json=live, headers=station)) == (404, "Nozzle not found.")
    assert "nozzle-live:1200" not in api.redis.data
    # Its own station's stock it manages like the owner.
    assert api.client.put("/tanks/100/threshold", json={"litres": 15000}, headers=station).status_code == 200
    assert api.client.post("/stations/10/purchase-orders", json={"tankId": "100", "litres": 100},
                           headers=station).status_code == 201
    assert api.client.put("/nozzles/1000/live", json=live, headers=station).status_code == 204
    # The owner still reaches the other station's tank.
    assert api.client.put("/tanks/101/threshold", json={"litres": 6000}, headers=AUTH).status_code == 200


def test_a_station_sign_in_cant_change_the_account(api):
    station = _station(api)
    new_station = {"name": "S", "nozzleCounts": {"Petrol": 1}, "capacities": {"Petrol": 1000}}
    assert _error(api.client.post("/stations", json=new_station, headers=station)) == OWNER_ONLY
    assert _error(api.client.patch("/stations/10", json={"location": "Lahore"}, headers=station)) == OWNER_ONLY
    assert _error(api.client.put("/stations/10/device-password", json={"password": "hijacked-pass"},
                                 headers=station)) == OWNER_ONLY
    assert api.store.device_passwords[10] == "station-pass-10"
    assert "create_station" not in api.store.last


def test_the_app_and_the_device_share_the_station_password_lockout(api):
    for attempt in range(5):
        login = _station_login if attempt % 2 else _device_login
        assert login(api, password="wrong").status_code == 401
    locked = (429, "Too many wrong passwords. Try again in 15 minutes.")
    assert _error(_station_login(api)) == locked
    assert _error(_device_login(api)) == locked
    assert _station_login(api, station="20", password="station-pass-20").status_code == 200  # other stations unaffected


def test_changing_the_station_password_signs_out_its_station_sign_ins(api):
    station = _station(api)
    assert api.client.put("/stations/10/device-password", json={"password": "brand-new-pass"},
                          headers=AUTH).status_code == 204
    assert _error(api.client.get("/stations", headers=station)) == (
        401, "Your session has expired. Please sign in again.",
    )
    assert "station-sessions:10" not in api.redis.data
    assert api.client.get("/stations", headers=AUTH).status_code == 200  # the owner stays signed in
    assert _station_login(api, password="station-pass-10").status_code == 401
    assert _station_login(api, password="brand-new-pass").status_code == 200


def test_station_sign_in_logout(api):
    station = _station(api)
    token = station["Authorization"].split()[1]
    assert api.client.post("/auth/logout", headers=station).status_code == 204
    assert keys.session_key(token) not in api.redis.data
    assert keys.token_id(token) not in api.redis.data["station-sessions:10"]
    assert _error(api.client.get("/stations", headers=station))[0] == 401


# ---- Stations -----------------------------------------------------------------------------

@pytest.mark.parametrize(
    ("body", "message"),
    [
        ({"name": "S", "nozzleCounts": {}, "capacities": {}}, "Add at least one nozzle."),
        ({"name": "S", "nozzleCounts": {"Diesel": 2}, "capacities": {"Petrol": 10000}},
         "Give Diesel a tank capacity, since it has nozzles."),
        ({"name": "S", "nozzleCounts": [2]}, '"nozzleCounts" must be an object keyed by fuel grade.'),
        ({"name": "S", "nozzleCounts": {"Petrol": 41}}, '"Petrol" must be from 0 to 40.'),
        ({"name": "S", "nozzleCounts": {"Petrol": 2}, "capacities": {"Petrol": 1000001}},
         '"Petrol" must be at most 1,000,000.'),
        ({"nozzleCounts": {"Petrol": 2}, "capacities": {"Petrol": 1000}}, '"name" is required.'),
    ],
)
def test_add_station_checks(api, body, message):
    assert _error(api.client.post("/stations", json=body, headers=AUTH)) == (422, message)


def test_add_station(api):
    body = {"name": "New", "location": "Lahore", "nozzleCounts": {"Petrol": 2},
            "capacities": {"Petrol": 10000.005}}
    assert api.client.post("/stations", json=body, headers=AUTH).status_code == 201
    created = api.store.last["create_station"]
    assert created["nozzle_counts"] == {"Petrol": 2, "Diesel": 0, "Hi-Octane": 0}
    assert created["capacities"]["Petrol"] == Decimal("10000.01")


def test_edit_station(api):
    assert _error(api.client.patch("/stations/10", json={}, headers=AUTH)) == (
        422, 'Send a new "name", "location" or "status".',
    )
    assert _error(api.client.patch("/stations/10", json={"name": " "}, headers=AUTH)) == (
        422, '"name" can\'t be empty.',
    )
    assert api.client.patch("/stations/10", json={"location": "GT Road"}, headers=AUTH).json()["location"] == "GT Road"


# ---- Suspending a station (one its owner has sold) ---------------------------------------------

def _set_status(api, station, status, headers=AUTH):
    return api.client.patch(f"/stations/{station}", json={"status": status}, headers=headers)


def test_the_owner_suspends_a_station_and_makes_it_active_again(api):
    r = _set_status(api, 10, "suspended")
    assert (r.status_code, r.json()["status"]) == (200, "suspended")
    assert [s["status"] for s in api.client.get("/stations", headers=AUTH).json()] == ["suspended", "active"]
    assert _set_status(api, 10, "suspended").status_code == 200  # already suspended: no change, no error
    r = _set_status(api, 10, "active")
    assert (r.status_code, r.json()["status"]) == (200, "active")
    assert api.store.statuses[10] == "active"


@pytest.mark.parametrize(("station", "status", "expected"), [
    (10, "sold", (422, '"status" must be active or suspended.')),
    (10, "pending", (422, '"status" must be active or suspended.')),
    (20, "suspended", (404, "Station not found.")),  # another owner's
    ("abc", "suspended", (404, "Not found.")),
])
def test_suspending_refuses_what_doesnt_fit(api, station, status, expected):
    assert _error(_set_status(api, station, status)) == expected
    assert api.store.statuses == {10: "active", 12: "active", 20: "active"}


def test_the_last_station_that_isnt_suspended_stays_active(api):
    assert _set_status(api, 10, "suspended").status_code == 200
    assert _error(_set_status(api, 12, "suspended")) == (
        422, "You can't suspend all your stations. Keep at least one active.",
    )
    assert api.store.statuses[12] == "active"


def test_a_station_still_being_set_up_cant_be_suspended(api):
    api.store.statuses[12] = "pending"
    assert _error(_set_status(api, 12, "suspended")) == (
        422, "This station isn't set up yet, so it can't be suspended or made active.",
    )
    assert _error(_set_status(api, 12, "active"))[0] == 422
    assert api.store.statuses[12] == "pending"


def test_only_the_owner_suspends_a_station(api):
    assert _error(_set_status(api, 10, "suspended", headers=_station(api))) == OWNER_ONLY
    assert _error(_set_status(api, 10, "suspended", headers={})) == (401, "Please sign in.")
    assert api.store.statuses[10] == "active"


def test_suspending_signs_out_its_device_and_station_sign_ins_and_keeps_them_out(api):
    device, station = _device(api), _station(api)
    assert _set_status(api, 10, "suspended").status_code == 200
    expired = (401, "Your session has expired. Please sign in again.")
    assert _error(api.client.get("/device/nozzles", headers=device)) == expired
    assert _error(api.client.get("/stations", headers=station)) == expired
    # The right password is told why; a wrong one still learns nothing.
    suspended = (403, "This station is suspended. Its owner can make it active again.")
    assert _error(_device_login(api)) == suspended
    assert _error(_station_login(api)) == suspended
    assert _error(_device_login(api, password="wrong")) == (401, "Wrong station ID or password.")
    assert api.client.get("/stations", headers=AUTH).status_code == 200  # the owner stays signed in
    # Active again: both can sign in.
    assert _set_status(api, 10, "active").status_code == 200
    assert _device_login(api).status_code == 200
    assert _station_login(api).status_code == 200


def test_nothing_new_is_recorded_for_a_suspended_station_but_its_history_stays(api):
    assert _set_status(api, 10, "suspended").status_code == 200
    refused = (409, "This station is suspended. Make it active again to record anything for it.")
    live = {"status": "dispensing", "litres": 3, "flowRate": 30}
    assert _error(api.client.put("/tanks/100/threshold", json={"litres": 15000}, headers=AUTH)) == refused
    assert _error(api.client.post("/stations/10/purchase-orders", json={"tankId": "100", "litres": 100},
                                  headers=AUTH)) == refused
    assert _error(api.client.post("/stations/10/vehicle-logs", json=LOG, headers=AUTH)) == refused
    assert _error(api.client.put("/nozzles/1000/live", json=live, headers=AUTH)) == refused
    assert _error(api.client.post("/nozzles/1000/fills", json={"litres": 25.4}, headers=AUTH)) == refused
    assert api.store.logs == [] and "order" not in api.store.last and "nozzle-live:1000" not in api.redis.data
    for path in ("/stations/10/tanks", "/stations/10/nozzles", "/stations/10/sales", "/stations/10/summary",
                 "/stations/10/purchase-orders", "/stations/10/vehicle-logs"):
        assert api.client.get(path, headers=AUTH).status_code == 200, path
    # The owner's other station carries on as usual.
    assert api.client.put("/tanks/101/threshold", json={"litres": 6000}, headers=AUTH).status_code == 200


# ---- Errors -----------------------------------------------------------------------------------

def test_bad_bodies(api):
    r = api.client.post("/auth/login", content=b"{bad", headers={"content-type": "application/json"})
    assert _error(r) == (400, "The request body is not valid JSON.")
    assert _error(api.client.post("/auth/login", json=[1])) == (400, "The request body must be a JSON object.")


def test_unknown_routes_answer_in_json(api):
    assert _error(api.client.get("/nope")) == (404, "Not found.")
    assert _error(api.client.delete("/health")) == (405, "Method not allowed.")


def test_an_unexpected_error_never_reaches_the_client(api):
    api.store.stations_error = RuntimeError('relation "stations" does not exist')
    client = TestClient(app, raise_server_exceptions=False)
    r = client.get("/stations", headers=AUTH)
    assert _error(r) == (500, "Something went wrong on the server.")
    assert "relation" not in r.text


def test_cors_preflight(api):
    r = api.client.options("/stations", headers={
        "Origin": "http://localhost:5001",
        "Access-Control-Request-Method": "POST",
        "Access-Control-Request-Headers": "authorization, content-type",
    })
    assert r.status_code == 200
    assert r.headers["access-control-allow-origin"] in ("*", "http://localhost:5001")


# ---- Sales forecast (app/forecast.py) ---------------------------------------------------------

@pytest.fixture
def fresh_forecasts():
    """Each test starts with no network in memory."""
    from app.forecast import ForecastService
    before = app.state.forecasts
    app.state.forecasts = ForecastService()
    yield
    app.state.forecasts = before


def test_the_forecast_gives_seven_days_and_the_tank_outlook(api, fresh_forecasts):
    r = api.client.get("/stations/10/forecast", headers=AUTH)
    assert r.status_code == 200
    body = r.json()
    assert body["available"] is True and body["stationId"] == "10"
    assert body["days"] == [f"2026-12-{d}" for d in range(27, 32)] + ["2027-01-01", "2027-01-02"]
    (petrol,) = body["products"]
    assert petrol["fuelName"] == "Petrol" and petrol["ready"] is True and petrol["reason"] is None
    assert len(petrol["litres"]) == 7 and all(v >= 0 for v in petrol["litres"])
    assert petrol["total"] == pytest.approx(sum(petrol["litres"]), abs=0.01)
    # Tank 100 holds 7,000 L with an 18,000 L threshold: below it already.
    assert body["tanks"] == [{"tankId": "100", "fuelName": "Petrol", "currentVolume": 7000.0, "threshold": 18000.0,
                              "alreadyBelow": True, "belowThresholdOn": "2026-12-27", "known": True}]
    model = body["model"]
    assert (model["id"], model["window"], model["horizon"], model["hiddenNeurons"], model["parameters"]) == (
        "1", 28, 7, 16, 695)
    assert set(model["testError"]) == {"network", "lastWeek", "average"}
    assert len(api.store.forecast_models) == 1
    # The second request uses the day's network: no new training, no new row.
    reads = api.store.calls["daily_sales"]
    assert api.client.get("/stations/10/forecast", headers=AUTH).json()["products"] == body["products"]
    assert len(api.store.forecast_models) == 1 and api.store.calls["daily_sales"] == reads + 1


def test_the_forecast_is_only_for_the_callers_own_stations(api, fresh_forecasts):
    assert _error(api.client.get("/stations/20/forecast", headers=AUTH)) == (404, "Station not found.")
    assert _error(api.client.get("/stations/10/forecast")) == (401, "Please sign in.")
    api.redis.data[keys.session_key("s" * 64)] = keys.session_value(1, 12)   # station 12's own sign-in
    station = {"Authorization": f"Bearer {'s' * 64}"}
    assert _error(api.client.get("/stations/10/forecast", headers=station)) == (404, "Station not found.")
    assert api.client.get("/stations/12/forecast", headers=station).status_code == 200


def test_without_enough_history_the_forecast_says_why(api, fresh_forecasts):
    api.store.forecast_history = False
    body = api.client.get("/stations/10/forecast", headers=AUTH).json()
    assert body["available"] is False and body["stationId"] == "10"
    assert body["reason"].startswith("Not enough sales history yet to train the forecast")
    assert api.store.forecast_models == []
