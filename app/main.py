"""The PARCO Fuel System HTTP API (FastAPI).

PostgreSQL (through Store) holds every business record; Redis holds what is
fast and short-lived (see cache.py). The routes, JSON shapes and error
messages match the original Dart backend, so the Flutter app and the
Postman tests work with either. Two additions: sales rows also carry
revenue, and GET /stations/<id>/summary gives the gross-profit report.

Every route except /health, /auth/signup, /auth/login and /device/login
needs `Authorization: Bearer <token>`. A station, tank or nozzle that isn't
the signed-in owner's answers 404, exactly as if it didn't exist. Errors
are {"error": "<message safe to show the user>"}.

Each gas station has its own id and password for its device (the pump's
microcontroller): the device signs in with them at /device/login and may
then report readings for that station's nozzles only. Its token opens no
owner route.
"""
from __future__ import annotations

import json
import logging
import secrets
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

from fastapi import Depends, FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response
from starlette.exceptions import HTTPException as StarletteHTTPException

from . import cache as keys
from . import calculations as calc
from .config import load_settings
from .db import create_pool
from .store import Store
from .validation import (
    ApiError,
    is_valid_email,
    optional_string,
    parse_id,
    parse_json,
    require_int,
    require_number,
    require_string,
)

log = logging.getLogger("parco")


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = app.state.settings
    try:
        pool = await create_pool(settings)
    except Exception as error:  # noqa: BLE001 - say why, then stop
        log.error(
            "Could not connect to PostgreSQL at %s:%s/%s as %s: %s. Check DB_* in .env.",
            settings.db_host, settings.db_port, settings.db_name, settings.db_user, error,
        )
        raise
    app.state.store = Store(pool)
    app.state.redis = keys.create_redis(settings.redis_url)
    try:
        yield
    finally:
        await app.state.redis.aclose()
        await pool.close()


settings = load_settings()
app = FastAPI(
    title="PARCO Fuel System API",
    version="1.0.0",
    description="Backend for the PARCO Fuel System app: PostgreSQL for records, Redis for sessions and caches.",
    lifespan=lifespan,
)
app.state.settings = settings
app.add_middleware(
    CORSMiddleware,
    # Bearer tokens, not cookies, so allowing an origin doesn't let another
    # site act as a signed-in user.
    allow_origins=[settings.cors_origin],
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["authorization", "content-type"],
    max_age=600,
)


# ---- Errors -------------------------------------------------------------------

@app.exception_handler(ApiError)
async def _api_error(_: Request, error: ApiError) -> JSONResponse:
    return JSONResponse({"error": error.message}, status_code=error.status)


@app.exception_handler(StarletteHTTPException)
async def _http_error(_: Request, error: StarletteHTTPException) -> JSONResponse:
    message = {404: "Not found.", 405: "Method not allowed."}.get(error.status_code, str(error.detail))
    return JSONResponse({"error": message}, status_code=error.status_code)


@app.exception_handler(Exception)
async def _unexpected(request: Request, error: Exception) -> JSONResponse:
    # The real error is logged here, never sent: database errors can name
    # tables, columns and values.
    log.exception("%s %s failed", request.method, request.url.path, exc_info=error)
    return JSONResponse({"error": "Something went wrong on the server."}, status_code=500)


# ---- Helpers --------------------------------------------------------------------

def _store(request: Request) -> Store:
    return request.app.state.store


def _redis(request: Request):
    return request.app.state.redis


async def _body(request: Request) -> dict[str, Any]:
    return parse_json(await request.body())


@dataclass(frozen=True)
class Session:
    owner_id: int
    token: str


def _bearer(request: Request) -> str:
    header = request.headers.get("authorization", "")
    token = header[len("Bearer "):].strip() if header.startswith("Bearer ") else ""
    if not token:
        raise ApiError(401, "Please sign in.")
    return token


async def signed_in(request: Request) -> Session:
    """The signed-in owner, from the bearer token's Redis session. A
    station device's token is not an owner's, so it gets 401 here."""
    token = _bearer(request)
    owner = await _redis(request).get(keys.session_key(token))
    if not owner or not owner.isdecimal():
        raise ApiError(401, "Your session has expired. Please sign in again.")
    return Session(int(owner), token)


@dataclass(frozen=True)
class DeviceSession:
    station_id: int
    token: str


async def signed_in_device(request: Request) -> DeviceSession:
    """The station whose device holds this token (from POST /device/login)."""
    token = _bearer(request)
    station = await _redis(request).get(keys.device_session_key(token))
    if not station or not station.isdecimal():
        raise ApiError(401, "Your session has expired. Please sign in again.")
    return DeviceSession(int(station), token)


@dataclass(frozen=True)
class Caller:
    """An owner (owner_id) or a station's device (station_id)."""
    owner_id: int | None = None
    station_id: int | None = None


async def owner_or_device(request: Request) -> Caller:
    token = _bearer(request)
    redis = _redis(request)
    owner = await redis.get(keys.session_key(token))
    if owner and owner.isdecimal():
        return Caller(owner_id=int(owner))
    station = await redis.get(keys.device_session_key(token))
    if station and station.isdecimal():
        return Caller(station_id=int(station))
    raise ApiError(401, "Your session has expired. Please sign in again.")


async def _start_session(request: Request, owner: dict[str, Any]) -> dict[str, Any]:
    """64 hex characters from a secure random source: unguessable, and it
    carries nothing about the owner."""
    token = secrets.token_hex(32)
    await _redis(request).set(keys.session_key(token), owner["id"], ex=keys.SESSION_TTL_SECONDS)
    return {"token": token, "owner": owner}


async def _owned_station(request: Request, session: Session, raw_id: str) -> int:
    """404, not 403, for a station that isn't the owner's: whether some other
    owner's station exists with that id is none of their business."""
    station_id = parse_id(raw_id)
    if not await _store(request).owns_station(session.owner_id, station_id):
        raise ApiError(404, "Station not found.")
    return station_id


def _grade_map(body: dict[str, Any], key: str) -> dict[str, Any]:
    """{"Petrol": .., "Diesel": .., "Hi-Octane": ..} under [key]; a grade left
    out counts as 0."""
    value = body.get(key)
    if value is None:
        value = {}
    if not isinstance(value, dict):
        raise ApiError(422, f'"{key}" must be an object keyed by fuel grade.')
    return {grade: value.get(grade, 0) for grade in calc.GRADES}


# ---- Open routes ------------------------------------------------------------------

@app.get("/health", tags=["Health"])
async def health(request: Request) -> JSONResponse:
    """Whether both stores answer; 503 when either doesn't."""
    async def check(probe) -> str:
        try:
            await probe()
            return "ok"
        except Exception:  # noqa: BLE001
            return "unreachable"

    postgres = await check(_store(request).ping)
    redis = await check(_redis(request).ping)
    healthy = postgres == "ok" and redis == "ok"
    return JSONResponse({"postgres": postgres, "redis": redis}, status_code=200 if healthy else 503)


@app.post("/auth/signup", tags=["Account"], status_code=201)
async def sign_up(request: Request) -> JSONResponse:
    body = await _body(request)
    email = require_string(body, "email", max_length=254)
    if not is_valid_email(email):
        raise ApiError(422, "Enter a valid email address.")
    password = require_string(body, "password", max_length=200, trim=False)
    if len(password) < 6:
        raise ApiError(422, "Password must be at least 6 characters.")
    typed_name = optional_string(body, "name", max_length=100) or ""
    owner = await _store(request).sign_up(
        name=typed_name or email.split("@")[0][:100],
        email=email,
        password=password,
        station_name=require_string(body, "stationName", max_length=100),
        station_count=require_int(body, "stationCount", minimum=1, maximum=calc.MAX_SIGNUP_STATIONS),
    )
    if owner is None:
        raise ApiError(409, "An account with this email already exists.")
    return JSONResponse(await _start_session(request, owner), status_code=201)


@app.post("/auth/login", tags=["Account"])
async def login(request: Request) -> JSONResponse:
    body = await _body(request)
    email = require_string(body, "email", max_length=254)
    password = require_string(body, "password", max_length=200, trim=False)
    redis = _redis(request)
    failures_key = keys.login_failures_key(email)
    failures = int(await redis.get(failures_key) or 0)
    if failures >= keys.MAX_LOGIN_FAILURES:
        raise ApiError(429, f"Too many wrong passwords. Try again in {keys.LOGIN_LOCKOUT_SECONDS // 60} minutes.")
    account = await _store(request).verify_login(email, password)
    if account is None:
        # The lockout clock starts at the first failure, not the latest.
        if await redis.incr(failures_key) == 1:
            await redis.expire(failures_key, keys.LOGIN_LOCKOUT_SECONDS)
        raise ApiError(401, "Wrong email or password.")
    await redis.delete(failures_key)
    # Staff accounts share the users table but own no stations; the app is
    # for owners until roles are built.
    if account.pop("role") != "owner":
        raise ApiError(403, "This app is for station owners. Staff sign-in is coming later.")
    return JSONResponse(await _start_session(request, account))


# ---- Signed-in routes ---------------------------------------------------------------

@app.post("/auth/logout", tags=["Account"], status_code=204)
async def logout(request: Request, session: Session = Depends(signed_in)) -> Response:
    await _redis(request).delete(keys.session_key(session.token))
    return Response(status_code=204)


@app.get("/me", tags=["Account"])
async def me(request: Request, session: Session = Depends(signed_in)) -> JSONResponse:
    owner = await _store(request).owner(session.owner_id)
    if owner is None:
        raise ApiError(401, "Please sign in.")
    return JSONResponse(owner)


@app.get("/stations", tags=["Stations"])
async def list_stations(request: Request, session: Session = Depends(signed_in)) -> JSONResponse:
    stations = await _store(request).stations(session.owner_id)
    for station in stations:
        station["nozzles"] = await _with_live_readings(request, station["nozzles"])
    return JSONResponse(stations)


@app.post("/stations", tags=["Stations"], status_code=201)
async def create_station(request: Request, session: Session = Depends(signed_in)) -> JSONResponse:
    body = await _body(request)
    nozzle_map = _grade_map(body, "nozzleCounts")
    capacity_map = _grade_map(body, "capacities")
    counts = {g: require_int(nozzle_map, g, minimum=0, maximum=calc.MAX_NOZZLES_PER_GRADE) for g in calc.GRADES}
    if all(count == 0 for count in counts.values()):
        raise ApiError(422, "Add at least one nozzle.")
    capacities = {
        g: calc.stored_litres(require_number(capacity_map, g, minimum=calc.ZERO, maximum=calc.MAX_CAPACITY_LITRES))
        for g in calc.GRADES
    }
    # Every nozzle draws from a tank (nozzles.tank_id is required).
    for grade in calc.GRADES:
        if counts[grade] > 0 and capacities[grade] <= 0:
            raise ApiError(422, f"Give {grade} a tank capacity, since it has nozzles.")
    station = await _store(request).create_station(
        owner_id=session.owner_id,
        name=require_string(body, "name", max_length=100),
        location=optional_string(body, "location", max_length=255) or "",
        nozzle_counts=counts,
        capacities=capacities,
    )
    return JSONResponse(station, status_code=201)


@app.patch("/stations/{station_id}", tags=["Stations"])
async def update_station(request: Request, station_id: str, session: Session = Depends(signed_in)) -> JSONResponse:
    body = await _body(request)
    name = optional_string(body, "name", max_length=100)
    if name is not None and not name:
        raise ApiError(422, '"name" can\'t be empty.')
    location = optional_string(body, "location", max_length=255)
    if name is None and location is None:
        raise ApiError(422, 'Send a new "name" or "location".')
    station = await _store(request).update_station(
        owner_id=session.owner_id, station_id=parse_id(station_id), name=name, location=location
    )
    if station is None:
        raise ApiError(404, "Station not found.")
    return JSONResponse(station)


@app.get("/stations/{station_id}/sales", tags=["Sales"])
async def sales(request: Request, station_id: str, period: str = "today",
                session: Session = Depends(signed_in)) -> Response:
    """Litres and revenue per grade in each row of the period, oldest first.
    Cached in Redis for 60 seconds, because the sums scan a year of rows and
    every tab of the app reads them."""
    sid = await _owned_station(request, session, station_id)
    if period not in calc.SALES_PERIODS:
        raise ApiError(422, f'Unknown period "{period}". Use one of: {", ".join(calc.SALES_PERIODS)}.')
    redis = _redis(request)
    key = keys.sales_cache_key(sid, period)
    cached = await redis.get(key)
    if cached is not None:
        return Response(cached, media_type="application/json")
    body = json.dumps(await _store(request).sales(sid, period))
    await redis.set(key, body, ex=keys.SALES_CACHE_SECONDS)
    return Response(body, media_type="application/json")


@app.get("/stations/{station_id}/summary", tags=["Sales"])
async def summary(request: Request, station_id: str, period: str = "today",
                  session: Session = Depends(signed_in)) -> JSONResponse:
    """Gross profit per grade over the whole period: revenue, weighted
    average cost of the fuel, cost of goods sold, gross profit and margin."""
    sid = await _owned_station(request, session, station_id)
    if period not in calc.SALES_PERIODS:
        raise ApiError(422, f'Unknown period "{period}". Use one of: {", ".join(calc.SALES_PERIODS)}.')
    return JSONResponse(await _store(request).summary(sid, period))


@app.get("/stations/{station_id}/tanks", tags=["Tanks"])
async def tanks(request: Request, station_id: str, session: Session = Depends(signed_in)) -> JSONResponse:
    sid = await _owned_station(request, session, station_id)
    return JSONResponse(await _store(request).tanks(sid))


@app.put("/tanks/{tank_id}/threshold", tags=["Tanks"])
async def set_threshold(request: Request, tank_id: str, session: Session = Depends(signed_in)) -> JSONResponse:
    store = _store(request)
    tid = parse_id(tank_id)
    tank = await store.owned_tank(session.owner_id, tid)
    if tank is None:
        raise ApiError(404, "Tank not found.")
    body = await _body(request)
    litres = calc.stored_litres(require_number(body, "litres", minimum=calc.ONE, maximum=calc.MAX_CAPACITY_LITRES))
    if litres > Decimal(str(tank["capacity"])):
        raise ApiError(422, f"Can't be more than the tank holds ({calc.format_thousands(tank['capacity'])} L).")
    await store.set_threshold(owner_id=session.owner_id, tank_id=tid, litres=litres, previous=tank["threshold"])
    return JSONResponse(await store.owned_tank(session.owner_id, tid))


@app.get("/stations/{station_id}/nozzles", tags=["Nozzles"])
async def nozzles(request: Request, station_id: str, session: Session = Depends(signed_in)) -> JSONResponse:
    sid = await _owned_station(request, session, station_id)
    return JSONResponse(await _with_live_readings(request, await _store(request).nozzles(sid)))


@app.put("/nozzles/{nozzle_id}/live", tags=["Nozzles"], status_code=204)
async def nozzle_live(request: Request, nozzle_id: str, caller: Caller = Depends(owner_or_device)) -> Response:
    """A station's device (or the owner, or the pump simulator) reporting
    one nozzle's reading. A device may only report its own station's
    nozzles. The reading goes to Redis only; PostgreSQL records just a
    status change."""
    nid = parse_id(nozzle_id)
    store = _store(request)
    if caller.station_id is not None:
        allowed = await store.station_has_nozzle(caller.station_id, nid)
    else:
        allowed = await store.owns_nozzle(caller.owner_id, nid)
    if not allowed:
        raise ApiError(404, "Nozzle not found.")
    body = await _body(request)
    status = require_string(body, "status", max_length=20)
    if status not in ("dispensing", "idle", "fault"):
        raise ApiError(422, '"status" must be dispensing, idle or fault.')
    litres = require_number(body, "litres", minimum=calc.ZERO, maximum=Decimal(100_000))
    flow_rate = require_number(body, "flowRate", minimum=calc.ZERO, maximum=Decimal(1000))
    redis = _redis(request)
    key = keys.live_nozzle_key(nid)
    await redis.hset(key, mapping={
        "status": status,
        "litres": str(litres),
        "flowRate": str(flow_rate),
        "updatedAt": datetime.now(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z"),
    })
    await redis.expire(key, keys.LIVE_NOZZLE_SECONDS)
    await store.set_nozzle_status(nid, status)
    return Response(status_code=204)


@app.put("/stations/{station_id}/device-password", tags=["Station devices"], status_code=204)
async def set_device_password(request: Request, station_id: str, session: Session = Depends(signed_in)) -> Response:
    """The owner sets (or changes) the password the station's device signs
    in with. Every device signed in with the old one is signed out."""
    sid = parse_id(station_id)
    body = await _body(request)
    password = require_string(body, "password", max_length=200, trim=False)
    if len(password) < 8:
        raise ApiError(422, "A station password must be at least 8 characters.")
    if not await _store(request).set_device_password(owner_id=session.owner_id, station_id=sid, password=password):
        raise ApiError(404, "Station not found.")
    await keys.revoke_device_sessions(_redis(request), sid)
    return Response(status_code=204)


@app.post("/device/login", tags=["Station devices"])
async def device_login(request: Request) -> JSONResponse:
    """A station's device (its microcontroller) signs in with the station's
    id and password. Its token works only for that station's nozzles."""
    body = await _body(request)
    if body.get("stationId") is None:
        raise ApiError(422, '"stationId" is required.')
    password = require_string(body, "password", max_length=200, trim=False)
    try:
        station_id = parse_id(body.get("stationId"))
    except ApiError:
        raise ApiError(401, "Wrong station ID or password.") from None
    redis = _redis(request)
    failures_key = keys.device_login_failures_key(station_id)
    if int(await redis.get(failures_key) or 0) >= keys.MAX_LOGIN_FAILURES:
        raise ApiError(429, f"Too many wrong passwords. Try again in {keys.LOGIN_LOCKOUT_SECONDS // 60} minutes.")
    station = await _store(request).verify_device_login(station_id, password)
    if station is None:
        if await redis.incr(failures_key) == 1:
            await redis.expire(failures_key, keys.LOGIN_LOCKOUT_SECONDS)
        raise ApiError(401, "Wrong station ID or password.")
    await redis.delete(failures_key)
    token = secrets.token_hex(32)
    await redis.set(keys.device_session_key(token), station_id, ex=keys.DEVICE_SESSION_SECONDS)
    await redis.sadd(keys.device_sessions_key(station_id), token)
    await redis.expire(keys.device_sessions_key(station_id), keys.DEVICE_SESSION_SECONDS)
    return JSONResponse({"token": token, "station": station})


@app.get("/device/nozzles", tags=["Station devices"])
async def device_nozzles(request: Request, device: DeviceSession = Depends(signed_in_device)) -> JSONResponse:
    """The signed-in station's nozzles, so the device can match its pump
    channels to nozzle ids."""
    return JSONResponse(await _with_live_readings(request, await _store(request).nozzles(device.station_id)))


@app.post("/device/logout", tags=["Station devices"], status_code=204)
async def device_logout(request: Request, device: DeviceSession = Depends(signed_in_device)) -> Response:
    redis = _redis(request)
    await redis.delete(keys.device_session_key(device.token))
    await redis.srem(keys.device_sessions_key(device.station_id), device.token)
    return Response(status_code=204)


async def _with_live_readings(request: Request, nozzles: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Lays each nozzle's fresh Redis reading, if there is one, over its
    stored row."""
    if not nozzles:
        return nozzles
    redis = _redis(request)
    async with redis.pipeline(transaction=False) as pipe:
        for nozzle in nozzles:
            pipe.hgetall(keys.live_nozzle_key(nozzle["id"]))
        readings = await pipe.execute()
    result = []
    for nozzle, live in zip(nozzles, readings):
        if live:
            nozzle = {
                **nozzle,
                "status": live.get("status", nozzle["status"]),
                "litres": float(live["litres"]) if "litres" in live else nozzle["litres"],
                "flowRate": float(live.get("flowRate", 0)),
                "lastUpdated": live.get("updatedAt", nozzle["lastUpdated"]),
            }
        result.append(nozzle)
    return result


@app.get("/stations/{station_id}/purchase-orders", tags=["Purchase orders"])
async def purchase_orders(request: Request, station_id: str, session: Session = Depends(signed_in)) -> JSONResponse:
    sid = await _owned_station(request, session, station_id)
    return JSONResponse(await _store(request).purchase_orders(sid))


@app.post("/stations/{station_id}/purchase-orders", tags=["Purchase orders"], status_code=201)
async def place_order(request: Request, station_id: str, session: Session = Depends(signed_in)) -> JSONResponse:
    """Rejected (422, with the reason) when it doesn't fit the tank's room:
    its space left minus the litres already on order."""
    sid = await _owned_station(request, session, station_id)
    body = await _body(request)
    vehicle = optional_string(body, "vehicle", max_length=20) or "carriage"
    if vehicle not in ("self", "carriage"):
        raise ApiError(422, '"vehicle" must be self or carriage.')
    order = await _store(request).place_order(
        owner_id=session.owner_id,
        station_id=sid,
        tank_id=parse_id(body.get("tankId")),
        litres=calc.stored_litres(require_number(body, "litres", minimum=calc.ONE, maximum=calc.MAX_CAPACITY_LITRES)),
        vehicle=vehicle,
    )
    return JSONResponse(order, status_code=201)


@app.get("/stations/{station_id}/vehicle-logs", tags=["Vehicle log"])
async def vehicle_logs(request: Request, station_id: str, session: Session = Depends(signed_in)) -> JSONResponse:
    sid = await _owned_station(request, session, station_id)
    return JSONResponse(await _store(request).vehicle_logs(sid))


@app.get("/staff", tags=["Staff"])
async def staff(request: Request, session: Session = Depends(signed_in)) -> JSONResponse:
    return JSONResponse(await _store(request).staff(session.owner_id))


@app.post("/staff", tags=["Staff"], status_code=201)
async def add_staff(request: Request, session: Session = Depends(signed_in)) -> JSONResponse:
    body = await _body(request)
    email = optional_string(body, "email", max_length=254)
    if email and not is_valid_email(email):
        raise ApiError(422, "Enter a valid email address.")
    role = optional_string(body, "role", max_length=50) or ""
    cnic = optional_string(body, "cnic", max_length=20) or ""
    member = await _store(request).add_staff(
        owner_id=session.owner_id,
        name=require_string(body, "name", max_length=100),
        role=role or "Attendant",
        phone=require_string(body, "phone", max_length=20),
        cnic=cnic or None,
        email=email or None,
    )
    if member is None:
        raise ApiError(409, "A staff member with this CNIC is already registered.")
    return JSONResponse(member, status_code=201)
