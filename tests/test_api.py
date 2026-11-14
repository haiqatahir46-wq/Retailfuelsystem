"""The HTTP layer (app/main.py): sign-in, sessions, the lockout, caching,
ownership, status codes and error messages.

The database and Redis are replaced by small in-memory fakes, so these run
anywhere and never touch real data. The SQL itself is checked against the
real database by audit/audit.py.
"""
from __future__ import annotations

from collections import Counter
from decimal import Decimal
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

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
    (25,000 L, 7,000 L in it, 2,000 L on order) and nozzle 1000. Owner 2
    has station 20, tank 200 and nozzle 2000."""

    def __init__(self):
        self.calls: Counter[str] = Counter()
        self.ping_error: Exception | None = None
        self.staff_error: Exception | None = None
        self.tank = {"id": "100", "stationId": "10", "fuelName": "Petrol", "capacity": 25000.0,
                     "threshold": 18000.0, "currentVolume": 7000.0, "pendingLitres": 2000.0}
        self.nozzle = {"id": "1000", "pumpNumber": 1, "nozzleNumber": 1, "fuelName": "Petrol", "litres": 12.0,
                       "flowRate": 0.0, "lastUpdated": "2026-01-01T00:00:00.000000Z", "status": "idle"}
        self.cnics = {"35202-1111111-1"}
        self.device_passwords = {10: "station-pass-10", 20: "station-pass-20"}
        self.last: dict[str, object] = {}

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
            return {"id": "1", "name": "Owner", "email": "owner@example.com", "role": "owner"}
        if login.lower() == "manager@example.com":
            return {"id": "4", "name": "Manager", "email": "manager@example.com", "role": "manager"}
        return None

    async def owner(self, owner_id):
        return {"id": str(owner_id), "name": "Owner", "email": "owner@example.com"} if owner_id == 1 else None

    async def owns_station(self, owner_id, station_id):
        return (owner_id, station_id) in {(1, 10), (2, 20)}

    async def stations(self, owner_id):
        if owner_id != 1:
            return []
        return [{"id": "10", "name": "Main", "location": "", "status": "active",
                 "tanks": [dict(self.tank)], "nozzles": [dict(self.nozzle)]}]

    async def create_station(self, *, owner_id, name, location, nozzle_counts, capacities):
        self.last["create_station"] = dict(name=name, location=location, nozzle_counts=nozzle_counts,
                                           capacities=capacities)
        return {"id": "11", "name": name, "location": location, "status": "active", "tanks": [], "nozzles": []}

    async def update_station(self, *, owner_id, station_id, name, location):
        if (owner_id, station_id) != (1, 10):
            return None
        return {"id": "10", "name": name or "Main", "location": location or "", "status": "active",
                "tanks": [], "nozzles": []}

    async def sales(self, station_id, period):
        self.calls["sales"] += 1
        return [{"label": "Today", "petrolL": 10.0, "dieselL": 0.0, "octaneL": 0.0, "petrolRevenue": 500.0,
                 "dieselRevenue": 0.0, "octaneRevenue": 0.0, "totalRevenue": 500.0}]

    async def summary(self, station_id, period):
        return {"period": period, "grades": [], "totals": {}}

    async def tanks(self, station_id):
        return [dict(self.tank)] if station_id == 10 else []

    async def owned_tank(self, owner_id, tank_id):
        return dict(self.tank) if (owner_id, tank_id) == (1, 100) else None

    async def set_threshold(self, *, owner_id, tank_id, litres, previous):
        self.last["threshold"] = litres
        self.tank["threshold"] = float(litres)

    async def nozzles(self, station_id):
        return [dict(self.nozzle)] if station_id == 10 else []

    async def owns_nozzle(self, owner_id, nozzle_id):
        return (owner_id, nozzle_id) == (1, 1000)

    async def station_has_nozzle(self, station_id, nozzle_id):
        return (station_id, nozzle_id) in {(10, 1000), (20, 2000)}

    async def set_device_password(self, *, owner_id, station_id, password):
        if (owner_id, station_id) not in {(1, 10), (2, 20)}:
            return False
        self.device_passwords[station_id] = password
        return True

    async def verify_device_login(self, station_id, password):
        if self.device_passwords.get(station_id) != password:
            return None
        return {"id": str(station_id), "name": "Main" if station_id == 10 else "Other"}

    async def set_nozzle_status(self, nozzle_id, status):
        self.nozzle["status"] = status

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
        return []

    async def staff(self, owner_id):
        if self.staff_error:
            raise self.staff_error
        return []

    async def add_staff(self, *, owner_id, name, role, phone, cnic, email):
        if cnic in self.cnics:
            return None
        self.last["staff"] = dict(name=name, role=role, phone=phone, cnic=cnic, email=email)
        return {"id": "7", "name": name, "role": role, "phone": phone, "status": "active"}


@pytest.fixture
def api():
    store, redis = FakeStore(), FakeRedis()
    app.state.store = store
    app.state.redis = redis
    redis.data[f"session:{TOKEN}"] = "1"  # owner 1 is signed in
    return SimpleNamespace(client=TestClient(app), store=store, redis=redis)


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
    for method, path in [("get", "/me"), ("get", "/stations"), ("post", "/stations"), ("get", "/staff"),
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
    assert api.redis.data[f"session:{token}"] == "1"
    assert api.redis.ttl[f"session:{token}"] == 7 * 24 * 60 * 60
    assert api.client.get("/me", headers={"Authorization": f"Bearer {token}"}).status_code == 200


def test_five_wrong_passwords_lock_the_email_for_15_minutes(api):
    for _ in range(5):
        r = api.client.post("/auth/login", json={"email": "owner@example.com", "password": "wrong"})
        assert _error(r) == (401, "Wrong email or password.")
    assert api.redis.ttl["login-fail:owner@example.com"] == 15 * 60
    # Even the right password is refused while it lasts, whatever the case.
    r = api.client.post("/auth/login", json={"email": "OWNER@example.com", "password": "secret1"})
    assert _error(r) == (429, "Too many wrong passwords. Try again in 15 minutes.")


def test_a_successful_login_clears_the_failures(api):
    api.client.post("/auth/login", json={"email": "owner@example.com", "password": "wrong"})
    assert "login-fail:owner@example.com" in api.redis.data
    api.client.post("/auth/login", json={"email": "owner@example.com", "password": "secret1"})
    assert "login-fail:owner@example.com" not in api.redis.data


def test_login_checks(api):
    assert _error(api.client.post("/auth/login", json={"email": "owner@example.com"})) == (
        422, '"password" is required.',
    )
    r = api.client.post("/auth/login", json={"email": "manager@example.com", "password": "secret1"})
    assert _error(r) == (403, "This app is for station owners. Staff sign-in is coming later.")


def test_logout_ends_the_session(api):
    assert api.client.post("/auth/logout", headers=AUTH).status_code == 204
    assert f"session:{TOKEN}" not in api.redis.data
    assert _error(api.client.get("/me", headers=AUTH))[0] == 401


# ---- Sign up --------------------------------------------------------------------------

SIGNUP = {"email": "new@example.com", "password": "test1234", "stationName": "Main", "stationCount": 2}


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"email": "not-an-email"}, "Enter a valid email address."),
        ({"password": "123"}, "Password must be at least 6 characters."),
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
    assert api.redis.data[f"session:{r.json()['token']}"] == "3"
    # No name typed: the part of the email before the @.
    assert api.store.last["sign_up"]["name"] == "new"
    assert _error(api.client.post("/auth/signup", json={**SIGNUP, "email": "taken@example.com"})) == (
        409, "An account with this email already exists.",
    )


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
    assert api.redis.data[f"device-session:{token}"] == "10"
    assert api.redis.ttl[f"device-session:{token}"] == 30 * 24 * 60 * 60
    assert token in api.redis.data["device-sessions:10"]
    assert _error(_device_login(api, password="wrong")) == (401, "Wrong station ID or password.")
    assert _error(_device_login(api, station="abc")) == (401, "Wrong station ID or password.")
    assert _error(api.client.post("/device/login", json={"password": "x"})) == (422, '"stationId" is required.')


def test_five_wrong_station_passwords_lock_that_stations_device_sign_in(api):
    for _ in range(5):
        assert _error(_device_login(api, password="wrong"))[0] == 401
    assert _error(_device_login(api)) == (429, "Too many wrong passwords. Try again in 15 minutes.")
    assert api.redis.ttl["device-login-fail:10"] == 15 * 60
    assert _device_login(api, station="20", password="station-pass-20").status_code == 200  # other stations unaffected


def test_a_device_reports_only_its_own_stations_nozzles(api):
    device = _device(api)
    live = {"status": "dispensing", "litres": 12.5, "flowRate": 30}
    assert api.client.put("/nozzles/1000/live", json=live, headers=device).status_code == 204
    assert api.redis.data["nozzle-live:1000"]["litres"] == "12.5"
    assert _error(api.client.put("/nozzles/2000/live", json=live, headers=device)) == (404, "Nozzle not found.")
    assert [n["id"] for n in api.client.get("/device/nozzles", headers=device).json()] == ["1000"]
    # Its token opens no owner route, and an owner's token is not a device's.
    for path in ("/stations", "/me", "/staff", "/stations/10/tanks"):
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
    assert f"device-session:{token}" not in api.redis.data
    assert token not in api.redis.data["device-sessions:10"]
    assert _error(api.client.get("/device/nozzles", headers=device))[0] == 401


# ---- Stations and staff -----------------------------------------------------------------------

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
        422, 'Send a new "name" or "location".',
    )
    assert _error(api.client.patch("/stations/10", json={"name": " "}, headers=AUTH)) == (
        422, '"name" can\'t be empty.',
    )
    assert api.client.patch("/stations/10", json={"location": "GT Road"}, headers=AUTH).json()["location"] == "GT Road"


def test_staff(api):
    post = lambda body: api.client.post("/staff", json=body, headers=AUTH)  # noqa: E731
    assert _error(post({"name": "A", "phone": "1", "email": "bad"})) == (422, "Enter a valid email address.")
    assert _error(post({"name": "A"})) == (422, '"phone" is required.')
    assert _error(post({"name": "A", "phone": "1", "cnic": "35202-1111111-1"})) == (
        409, "A staff member with this CNIC is already registered.",
    )
    assert post({"name": "A", "phone": "1", "role": "", "email": ""}).status_code == 201
    assert api.store.last["staff"] == {"name": "A", "role": "Attendant", "phone": "1", "cnic": None, "email": None}


# ---- Errors -----------------------------------------------------------------------------------

def test_bad_bodies(api):
    r = api.client.post("/auth/login", content=b"{bad", headers={"content-type": "application/json"})
    assert _error(r) == (400, "The request body is not valid JSON.")
    assert _error(api.client.post("/auth/login", json=[1])) == (400, "The request body must be a JSON object.")


def test_unknown_routes_answer_in_json(api):
    assert _error(api.client.get("/nope")) == (404, "Not found.")
    assert _error(api.client.delete("/health")) == (405, "Method not allowed.")


def test_an_unexpected_error_never_reaches_the_client(api):
    api.store.staff_error = RuntimeError('relation "employees" does not exist')
    client = TestClient(app, raise_server_exceptions=False)
    r = client.get("/staff", headers=AUTH)
    assert _error(r) == (500, "Something went wrong on the server.")
    assert "employees" not in r.text


def test_cors_preflight(api):
    r = api.client.options("/stations", headers={
        "Origin": "http://localhost:5001",
        "Access-Control-Request-Method": "POST",
        "Access-Control-Request-Headers": "authorization, content-type",
    })
    assert r.status_code == 200
    assert r.headers["access-control-allow-origin"] in ("*", "http://localhost:5001")
