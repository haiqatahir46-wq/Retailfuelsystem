"""The PARCO Fuel System HTTP API (FastAPI).

PostgreSQL (through Store) holds every business record; Redis holds what is
fast and short-lived (see cache.py). The routes, JSON shapes and error
messages match the original Dart backend, so the Flutter app and the
Postman tests work with either. Two additions: sales rows also carry
revenue, and GET /stations/<id>/summary gives the gross-profit report.

Every route except /health, /auth/signup, /auth/login, /auth/login/two-step,
/auth/station-login and /device/login needs `Authorization: Bearer <token>`.
An owner who turned on two-step login signs in in two steps: the password,
then the 6-digit code from their authenticator app (app/totp.py). Redis
keeps only each token's SHA-256, never the token itself (cache.py). A station, tank or
nozzle that isn't the signed-in owner's answers 404, exactly as if it didn't
exist. Errors are {"error": "<message safe to show the user>"}.

Each gas station has its own id and password. Its device (the pump's
microcontroller) signs in with them at /device/login and may then report
readings for that station's nozzles only; its token opens no owner route.
People sign in to the app with them at /auth/station-login: that session
works like the owner's, but for that one station only (every other station
answers 404), and the owner-only routes (adding or editing stations, the
station password) answer 403.

When a fill ends, the device posts it to /nozzles/<id>/fills. It waits in
Redis until the AI sales agent finds its product and decides whether it is
a sale. An accepted sale waits in Redis too, until its station has 10; then
the 10 are saved to PostgreSQL together (app/waiting_sales.py). GET
/stations/<id>/fills shows the decisions and the sales waiting. The agent
is an n8n workflow, which uses the /agent routes (app/agent_api.py,
protected by AGENT_API_KEY), or the Python process in agent/.

GET /stations/<id>/forecast gives the next 7 days' sales per grade from a
small neural network written with NumPy (app/forecast.py, app/neural_net.py).
"""
from __future__ import annotations

import asyncio
import ipaddress
import json
import logging
import secrets
import time
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

from fastapi import Depends, FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response
from redis.asyncio import Redis
from starlette.exceptions import HTTPException as StarletteHTTPException

from . import cache as keys
from . import calculations as calc
from . import totp
from .agent_api import router as agent_router
from .config import load_settings
from .db import create_pool
from .forecast import ForecastService, NotEnoughHistory
from .store import Store
from .waiting_sales import WaitingSales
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
    fresh = asyncio.create_task(_keep_forecast_fresh(app))
    try:
        yield
    finally:
        fresh.cancel()
        await app.state.redis.aclose()
        await pool.close()


async def _keep_forecast_fresh(app: FastAPI) -> None:
    """Trains the day's forecast network in the background, soon after
    start-up and then within an hour of each midnight, so an owner rarely
    waits for it (training takes a few seconds). A forecast asked for
    before that trains it there and then."""
    while True:
        try:
            today = (await app.state.store.local_now()).date()
            await app.state.forecasts.todays_model(app.state.store, today)
        except asyncio.CancelledError:
            raise
        except NotEnoughHistory:
            pass
        except Exception:  # noqa: BLE001 - logged; tried again in an hour
            log.exception("Training the sales forecast's network failed; it is tried again in an hour.")
        await asyncio.sleep(3600)


settings = load_settings()
app = FastAPI(
    title="PARCO Fuel System API",
    version="1.0.0",
    description="Backend for the PARCO Fuel System app: PostgreSQL for records, Redis for sessions and caches.",
    lifespan=lifespan,
)
app.state.settings = settings
# The sales forecast's neural network (app/forecast.py): one a day, kept here.
app.state.forecasts = ForecastService()
app.add_middleware(
    CORSMiddleware,
    # Bearer tokens, not cookies, so allowing an origin doesn't let another
    # site act as a signed-in user.
    allow_origins=[settings.cors_origin],
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["authorization", "content-type"],
    max_age=600,
)
# The AI sales agent built in n8n (app/agent_api.py): /agent/..., with its own key.
app.include_router(agent_router)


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
    # Set when signed in with a station's id and password: only this
    # station of the owner's is open to the session.
    station_id: int | None = None


def _bearer(request: Request) -> str:
    header = request.headers.get("authorization", "")
    token = header[len("Bearer "):].strip() if header.startswith("Bearer ") else ""
    if not token:
        raise ApiError(401, "Please sign in.")
    return token


async def signed_in(request: Request) -> Session:
    """The signed-in owner, from the bearer token's Redis session (or a
    station sign-in, limited to its station). A station device's token is
    not an owner's, so it gets 401 here."""
    token = _bearer(request)
    parsed = keys.parse_session_value(await _redis(request).get(keys.session_key(token)))
    if parsed is None:
        raise ApiError(401, "Your session has expired. Please sign in again.")
    owner_id, station_id = parsed
    return Session(owner_id, token, station_id)


OWNER_ONLY = "Only the owner can do this. Sign in with the owner's email and password."


async def signed_in_owner(request: Request) -> Session:
    """The owner themselves: a station sign-in gets 403, for the routes that
    change the account rather than one station's stock."""
    session = await signed_in(request)
    if session.station_id is not None:
        raise ApiError(403, OWNER_ONLY)
    return session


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
    """A station sign-in counts as that station (station_id set), so it is
    held to the station's own nozzles, as its device is."""
    token = _bearer(request)
    redis = _redis(request)
    parsed = keys.parse_session_value(await redis.get(keys.session_key(token)))
    if parsed is not None:
        owner_id, station_id = parsed
        return Caller(owner_id=owner_id, station_id=station_id)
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
    """404, not 403, for a station that isn't the owner's (or, for a station
    sign-in, isn't its station): whether some other station exists with
    that id is none of their business."""
    station_id = parse_id(raw_id)
    if session.station_id is not None and station_id != session.station_id:
        raise ApiError(404, "Station not found.")
    if not await _store(request).owns_station(session.owner_id, station_id):
        raise ApiError(404, "Station not found.")
    return station_id


STATION_SUSPENDED = "This station is suspended. Make it active again to record anything for it."


async def _refuse_if_suspended(request: Request, station_id: int) -> None:
    """409 for a change to a suspended station (one its owner has sold): it
    keeps its history, but nothing new is recorded for it until the owner
    makes it active again."""
    if await _store(request).station_suspended(station_id):
        raise ApiError(409, STATION_SUSPENDED)


def _grade_map(body: dict[str, Any], key: str) -> dict[str, Any]:
    """{"Petrol": .., "Diesel": .., "Hi-Octane": ..} under [key]; a grade left
    out counts as 0."""
    value = body.get(key)
    if value is None:
        value = {}
    if not isinstance(value, dict):
        raise ApiError(422, f'"{key}" must be an object keyed by fuel grade.')
    return {grade: value.get(grade, 0) for grade in calc.GRADES}


LOCKED_OUT = f"Too many wrong passwords. Try again in {keys.LOGIN_LOCKOUT_SECONDS // 60} minutes."


def _client_ip(request: Request) -> str:
    """The network address a request came from. Through the secure tunnel
    every request reaches the server from this PC (cloudflared runs here),
    so the visitor's own address is Cloudflare's CF-Connecting-IP header.
    That header is believed only on a request from this PC: anyone else
    could send it to dodge the limits below."""
    host = request.client.host if request.client else "unknown"
    forwarded = request.headers.get("cf-connecting-ip", "").strip()
    if forwarded and host in ("127.0.0.1", "::1"):
        try:
            return str(ipaddress.ip_address(forwarded))
        except ValueError:
            pass
    return host


async def _refuse_if_locked(redis: Redis, ip: str, failures_key: str) -> None:
    """429 while this address has failed 20 sign-ins of any kind, or this
    email (or station) has failed 5 times from this address, in the last
    15 minutes. Locking per address means a stranger who knows an owner's
    email can't lock the owner out from everywhere else."""
    if int(await redis.get(keys.ip_failures_key(ip)) or 0) >= keys.MAX_IP_FAILURES:
        raise ApiError(429, "Too many failed sign-ins from this network. "
                            f"Try again in {keys.LOGIN_LOCKOUT_SECONDS // 60} minutes.")
    if int(await redis.get(failures_key) or 0) >= keys.MAX_LOGIN_FAILURES:
        raise ApiError(429, LOCKED_OUT)


async def _count_failure(redis: Redis, ip: str, failures_key: str) -> None:
    """One more failure for the email (or station) from this address and for
    the address itself. Each lockout clock starts at the first failure."""
    for key in (failures_key, keys.ip_failures_key(ip)):
        if await redis.incr(key) == 1:
            await redis.expire(key, keys.LOGIN_LOCKOUT_SECONDS)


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
    if len(password) < calc.MIN_PASSWORD_LENGTH:
        raise ApiError(422, f"Password must be at least {calc.MIN_PASSWORD_LENGTH} characters.")
    typed_name = optional_string(body, "name", max_length=100) or ""
    station_name = require_string(body, "stationName", max_length=100)
    station_count = require_int(body, "stationCount", minimum=1, maximum=calc.MAX_SIGNUP_STATIONS)
    # At most 5 new accounts an hour from one network address, so nobody can
    # fill the database with made-up owners.
    redis, ip = _redis(request), _client_ip(request)
    if int(await redis.get(keys.signups_key(ip)) or 0) >= keys.MAX_SIGNUPS_PER_HOUR:
        raise ApiError(429, "Too many new accounts from this network. Try again in an hour.")
    owner = await _store(request).sign_up(
        name=typed_name or email.split("@")[0][:100],
        email=email,
        password=password,
        station_name=station_name,
        station_count=station_count,
    )
    if owner is None:
        raise ApiError(409, "An account with this email already exists.")
    if await redis.incr(keys.signups_key(ip)) == 1:
        await redis.expire(keys.signups_key(ip), keys.SIGNUP_WINDOW_SECONDS)
    return JSONResponse(await _start_session(request, owner), status_code=201)


@app.post("/auth/login", tags=["Account"])
async def login(request: Request) -> JSONResponse:
    body = await _body(request)
    email = require_string(body, "email", max_length=254)
    password = require_string(body, "password", max_length=200, trim=False)
    redis, ip = _redis(request), _client_ip(request)
    failures_key = keys.login_failures_key(email, ip)
    await _refuse_if_locked(redis, ip, failures_key)
    account = await _store(request).verify_login(email, password)
    if account is None:
        await _count_failure(redis, ip, failures_key)
        raise ApiError(401, "Wrong email or password.")
    # Only owners use the app (other roles in the users table own no stations).
    if account.pop("role") != "owner":
        raise ApiError(403, "This app is for station owners.")
    if account.pop("twoStep"):
        # The right password alone isn't enough: a ticket waits 5 minutes for
        # the code from the owner's phone (POST /auth/login/two-step). The
        # failures stay counted until the code is right too.
        ticket = secrets.token_hex(32)
        await redis.set(keys.two_step_ticket_key(ticket), account["id"], ex=keys.TWO_STEP_TICKET_SECONDS)
        return JSONResponse({"twoStepRequired": True, "ticket": ticket})
    await redis.delete(failures_key)
    return JSONResponse(await _start_session(request, account))


WRONG_CODE = "Wrong code. Type the 6-digit code your authenticator app shows now."


async def _code_matches(request: Request, owner_id: int, secret: str | None, code: str) -> bool:
    """Whether [code] is the owner's current code and hasn't been used
    already; a match is remembered, so the same code can't sign in twice."""
    step = totp.matching_step(secret, code, time.time()) if secret else None
    if step is None:
        return False
    redis = _redis(request)
    used_key = keys.two_step_used_key(owner_id)
    if step <= int(await redis.get(used_key) or -1):
        return False
    await redis.set(used_key, step, ex=(totp.DRIFT_STEPS * 2 + 2) * totp.STEP_SECONDS)
    return True


@app.post("/auth/login/two-step", tags=["Account"])
async def login_two_step(request: Request) -> JSONResponse:
    """The second step of signing in with two-step login on: the ticket
    from /auth/login and the 6-digit code from the owner's authenticator
    app. Wrong codes count toward the same 5-tries lock as wrong passwords."""
    body = await _body(request)
    ticket = require_string(body, "ticket", max_length=100)
    code = require_string(body, "code", max_length=20)
    redis, store = _redis(request), _store(request)
    ticket_key = keys.two_step_ticket_key(ticket)
    owner_raw = await redis.get(ticket_key)
    owner = await store.owner(int(owner_raw)) if owner_raw and owner_raw.isdecimal() else None
    if owner is None:
        raise ApiError(401, "This sign-in has expired. Enter your email and password again.")
    ip = _client_ip(request)
    failures_key = keys.login_failures_key(owner["email"], ip)
    try:
        await _refuse_if_locked(redis, ip, failures_key)
    except ApiError:
        await redis.delete(ticket_key)
        raise
    owner_id = int(owner["id"])
    secret = await store.two_step_secret(owner_id, request.app.state.settings.two_step_key)
    if not await _code_matches(request, owner_id, secret, code):
        await _count_failure(redis, ip, failures_key)
        raise ApiError(401, WRONG_CODE)
    await redis.delete(ticket_key, failures_key)
    return JSONResponse(await _start_session(request, owner))


async def _check_station_password(request: Request, verify) -> tuple[int, dict[str, Any]]:
    """The station id and what [verify](station_id, password) found, for a
    body of {"stationId", "password"}. The station's device and the app's
    station sign-in share one count of wrong passwords: 5 lock that
    station's sign-in for 15 minutes. An unknown station and a wrong
    password get the same answer, so neither reveals which ids exist."""
    body = await _body(request)
    if body.get("stationId") is None:
        raise ApiError(422, '"stationId" is required.')
    password = require_string(body, "password", max_length=200, trim=False)
    try:
        station_id = parse_id(body.get("stationId"))
    except ApiError:
        raise ApiError(401, "Wrong station ID or password.") from None
    redis, ip = _redis(request), _client_ip(request)
    failures_key = keys.device_login_failures_key(station_id, ip)
    await _refuse_if_locked(redis, ip, failures_key)
    found = await verify(station_id, password)
    if found is None:
        await _count_failure(redis, ip, failures_key)
        raise ApiError(401, "Wrong station ID or password.")
    await redis.delete(failures_key)
    # Checked only after the password, so a stranger can't learn it's
    # suspended; whoever has the password is told why they can't get in.
    if await _store(request).station_suspended(station_id):
        raise ApiError(403, "This station is suspended. Its owner can make it active again.")
    return station_id, found


@app.post("/auth/station-login", tags=["Account"])
async def station_login(request: Request) -> JSONResponse:
    """Signs in to the app with a station's own id and password (the one
    its owner set, which its device uses too). The session sees that
    station only. The owner's email isn't sent: whoever has the station's
    password needn't learn it."""
    station_id, found = await _check_station_password(request, _store(request).verify_station_sign_in)
    token = secrets.token_hex(32)
    redis = _redis(request)
    await redis.set(keys.session_key(token), keys.session_value(found["owner_id"], station_id),
                    ex=keys.SESSION_TTL_SECONDS)
    await redis.sadd(keys.station_sessions_key(station_id), keys.token_id(token))
    await redis.expire(keys.station_sessions_key(station_id), keys.SESSION_TTL_SECONDS)
    return JSONResponse({
        "token": token,
        "owner": {"id": str(found["owner_id"]), "name": found["owner_name"], "email": "",
                  "since": found["owner_since"]},
        "station": found["station"],
    })


# ---- Signed-in routes ---------------------------------------------------------------

@app.post("/auth/logout", tags=["Account"], status_code=204)
async def logout(request: Request, session: Session = Depends(signed_in)) -> Response:
    redis = _redis(request)
    await redis.delete(keys.session_key(session.token))
    if session.station_id is not None:
        await redis.srem(keys.station_sessions_key(session.station_id), keys.token_id(session.token))
    return Response(status_code=204)


@app.get("/me", tags=["Account"])
async def me(request: Request, session: Session = Depends(signed_in)) -> JSONResponse:
    owner = await _store(request).owner(session.owner_id)
    if owner is None:
        raise ApiError(401, "Please sign in.")
    if session.station_id is not None:
        owner = {**owner, "email": "", "stationId": str(session.station_id)}
    else:
        owner = {**owner, "twoStep": await _store(request).two_step_enabled(session.owner_id)}
    return JSONResponse(owner)


def _two_step_key(request: Request) -> str:
    key = request.app.state.settings.two_step_key
    if not key:
        raise ApiError(503, "Two-step login isn't ready on the server yet. Restart it with start_server.bat.")
    return key


@app.post("/auth/two-step/setup", tags=["Account"])
async def two_step_setup(request: Request, session: Session = Depends(signed_in_owner)) -> JSONResponse:
    """Starts turning two-step login on: a new secret, and the otpauth://
    link the app shows as a QR code for the owner's authenticator app.
    Nothing changes until /auth/two-step/enable gets a code made with it."""
    key = _two_step_key(request)
    store = _store(request)
    if await store.two_step_enabled(session.owner_id):
        raise ApiError(409, "Two-step login is already on.")
    owner = await store.owner(session.owner_id)
    secret = totp.new_secret()
    await store.set_two_step_pending(session.owner_id, secret, key)
    return JSONResponse({"secret": secret, "otpauthUri": totp.provisioning_uri(secret, owner["email"])})


@app.post("/auth/two-step/enable", tags=["Account"])
async def two_step_enable(request: Request, session: Session = Depends(signed_in_owner)) -> JSONResponse:
    """Turns two-step login on, once a code from the phone proves it was set up."""
    key = _two_step_key(request)
    body = await _body(request)
    code = require_string(body, "code", max_length=20)
    store = _store(request)
    pending = await store.two_step_pending(session.owner_id, key)
    if pending is None:
        raise ApiError(409, "Start two-step setup first.")
    if not await _code_matches(request, session.owner_id, pending, code):
        raise ApiError(422, "That code doesn't match. Check your phone's time is right, then type the newest code.")
    await store.enable_two_step(session.owner_id)
    return JSONResponse({"twoStep": True})


@app.post("/auth/two-step/disable", tags=["Account"])
async def two_step_disable(request: Request, session: Session = Depends(signed_in_owner)) -> JSONResponse:
    """Turns two-step login off: needs the password and a current code, so a
    stolen phone or a stolen session alone can't do it."""
    key = _two_step_key(request)
    body = await _body(request)
    password = require_string(body, "password", max_length=200, trim=False)
    code = require_string(body, "code", max_length=20)
    store, redis, ip = _store(request), _redis(request), _client_ip(request)
    owner = await store.owner(session.owner_id)
    # Wrong passwords here count like at sign-in, so a stolen session can't
    # be used to guess the password.
    failures_key = keys.login_failures_key(owner["email"], ip)
    await _refuse_if_locked(redis, ip, failures_key)
    if await store.verify_login(owner["email"], password) is None:
        await _count_failure(redis, ip, failures_key)
        raise ApiError(401, "Wrong password.")
    secret = await store.two_step_secret(session.owner_id, key)
    if secret is None:
        raise ApiError(409, "Two-step login is already off.")
    if not await _code_matches(request, session.owner_id, secret, code):
        raise ApiError(422, WRONG_CODE)
    await store.disable_two_step(session.owner_id)
    return JSONResponse({"twoStep": False})


@app.get("/stations", tags=["Stations"])
async def list_stations(request: Request, session: Session = Depends(signed_in)) -> JSONResponse:
    stations = await _store(request).stations(session.owner_id)
    if session.station_id is not None:
        stations = [s for s in stations if s["id"] == str(session.station_id)]
    for station in stations:
        station["nozzles"] = await _with_live_readings(request, station["nozzles"])
    return JSONResponse(stations)


@app.post("/stations", tags=["Stations"], status_code=201)
async def create_station(request: Request, session: Session = Depends(signed_in_owner)) -> JSONResponse:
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
async def update_station(request: Request, station_id: str, session: Session = Depends(signed_in_owner)) -> JSONResponse:
    """Renames a station, changes its location, and/or suspends it
    ("status": "suspended", e.g. once it's sold) or makes it active again
    ("active"). Suspending signs out its device and its Station ID
    sign-ins; neither can sign in again until it's active."""
    body = await _body(request)
    name = optional_string(body, "name", max_length=100)
    if name is not None and not name:
        raise ApiError(422, '"name" can\'t be empty.')
    location = optional_string(body, "location", max_length=255)
    status = optional_string(body, "status", max_length=20)
    if status is not None and status not in ("active", "suspended"):
        raise ApiError(422, '"status" must be active or suspended.')
    if name is None and location is None and status is None:
        raise ApiError(422, 'Send a new "name", "location" or "status".')
    sid = parse_id(station_id)
    store = _store(request)
    station = None
    # The status first: it's the change that can be refused, so a refusal
    # leaves the name and location as they were too.
    if status is not None:
        station = await store.set_station_status(owner_id=session.owner_id, station_id=sid, status=status)
        if station is None:
            raise ApiError(404, "Station not found.")
        if status == "suspended":
            await keys.revoke_device_sessions(_redis(request), sid)
            await keys.revoke_station_sign_ins(_redis(request), sid)
            # It will get no 10th sale now, so the sales it has waiting in
            # Redis are saved at once. If that fails they stay waiting, and
            # `python -m app.save_waiting_sales` saves them later.
            try:
                await WaitingSales(store, _redis(request)).save_now(sid)
            except Exception:  # noqa: BLE001 - the suspension itself is done; this is logged
                log.exception("Saving suspended station %s's waiting sales failed", sid)
    if name is not None or location is not None:
        station = await store.update_station(owner_id=session.owner_id, station_id=sid, name=name, location=location)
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


@app.get("/stations/{station_id}/forecast", tags=["Sales"])
async def forecast(request: Request, station_id: str, session: Session = Depends(signed_in)) -> JSONResponse:
    """Each grade's sales for the next 7 days, today first, from the neural
    network (app/forecast.py), and the day each tank would fall below its
    threshold if no fuel were delivered. The network is trained once a day
    on every station's sales, soon after start-up and within an hour of
    each midnight; a request that comes before that waits for it (a few
    seconds).
    {"available": false, "reason": ...} while there is
    too little sales history to train it."""
    sid = await _owned_station(request, session, station_id)
    return JSONResponse(await request.app.state.forecasts.station_forecast(_store(request), sid))


@app.get("/stations/{station_id}/tanks", tags=["Tanks"])
async def tanks(request: Request, station_id: str, session: Session = Depends(signed_in)) -> JSONResponse:
    sid = await _owned_station(request, session, station_id)
    return JSONResponse(await _store(request).tanks(sid))


@app.put("/tanks/{tank_id}/threshold", tags=["Tanks"])
async def set_threshold(request: Request, tank_id: str, session: Session = Depends(signed_in)) -> JSONResponse:
    store = _store(request)
    tid = parse_id(tank_id)
    tank = await store.owned_tank(session.owner_id, tid)
    if tank is None or (session.station_id is not None and tank["stationId"] != str(session.station_id)):
        raise ApiError(404, "Tank not found.")
    await _refuse_if_suspended(request, int(tank["stationId"]))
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


async def _caller_has_nozzle(request: Request, caller: Caller, nid: int) -> bool:
    """A device (or a station sign-in) may only report its own station's
    nozzles; an owner, any of theirs."""
    store = _store(request)
    if caller.station_id is not None:
        allowed = await store.station_has_nozzle(caller.station_id, nid)
    else:
        allowed = await store.owns_nozzle(caller.owner_id, nid)
    return allowed


@app.put("/nozzles/{nozzle_id}/live", tags=["Nozzles"], status_code=204)
async def nozzle_live(request: Request, nozzle_id: str, caller: Caller = Depends(owner_or_device)) -> Response:
    """A station's device (or the owner, or the pump simulator) reporting
    one nozzle's reading. A device (or a station sign-in) may only report
    its own station's nozzles. The reading goes to Redis only; PostgreSQL
    records just a status change."""
    nid = parse_id(nozzle_id)
    store = _store(request)
    if not await _caller_has_nozzle(request, caller, nid):
        raise ApiError(404, "Nozzle not found.")
    if await store.nozzle_station_suspended(nid):
        raise ApiError(409, STATION_SUSPENDED)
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


@app.post("/nozzles/{nozzle_id}/fills", tags=["Nozzles"], status_code=202)
async def nozzle_fill(request: Request, nozzle_id: str, caller: Caller = Depends(owner_or_device)) -> JSONResponse:
    """A finished fill, from a station's device (or the owner, or the pump
    simulator), held to the same nozzles as a live reading. It joins the
    pump-fills queue in Redis, where the AI sales agent (agent/) picks it
    up, finds the product and decides whether it is a sale. 202: accepted,
    not decided yet; GET /stations/<id>/fills shows the decision."""
    nid = parse_id(nozzle_id)
    if not await _caller_has_nozzle(request, caller, nid):
        raise ApiError(404, "Nozzle not found.")
    if await _store(request).nozzle_station_suspended(nid):
        raise ApiError(409, STATION_SUSPENDED)
    body = await _body(request)
    litres = calc.stored_litres(require_number(body, "litres", minimum=calc.ZERO, maximum=Decimal(100_000)))
    if litres <= 0:
        raise ApiError(422, '"litres" must be more than 0.')
    ended_at = datetime.now(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")
    fill_id = await _redis(request).xadd(
        keys.FILLS_STREAM,
        {"nozzleId": str(nid), "litres": str(litres), "endedAt": ended_at},
        maxlen=keys.FILLS_STREAM_MAXLEN,
        approximate=True,
    )
    return JSONResponse({"fillId": fill_id, "status": "waiting for the AI sales agent"}, status_code=202)


@app.get("/stations/{station_id}/fills", tags=["Nozzles"])
async def station_fills(request: Request, station_id: str, session: Session = Depends(signed_in)) -> JSONResponse:
    """What the AI sales agent decided about the station's latest fills
    (saved as a sale, or flagged with its reason), newest first; the sales
    it accepted that wait in Redis until the station has 10 (waitingSales,
    oldest first); and whether the agent is running."""
    sid = await _owned_station(request, session, station_id)
    redis = _redis(request)
    running = await redis.get(keys.AGENT_ALIVE_KEY) is not None
    waiting = WaitingSales(_store(request), redis)
    return JSONResponse({"agentRunning": running, "fills": await _store(request).station_fills(sid),
                         "waitingSales": [s.as_api() for s in await waiting.waiting_for(sid)],
                         "batchSize": waiting.batch_size})


@app.put("/stations/{station_id}/device-password", tags=["Station devices"], status_code=204)
async def set_device_password(request: Request, station_id: str,
                              session: Session = Depends(signed_in_owner)) -> Response:
    """The owner sets (or changes) the station's password, which its device
    and the app's station sign-in use. Everyone signed in with the old one
    (devices and people) is signed out."""
    sid = parse_id(station_id)
    body = await _body(request)
    password = require_string(body, "password", max_length=200, trim=False)
    if len(password) < 8:
        raise ApiError(422, "A station password must be at least 8 characters.")
    if not await _store(request).set_device_password(owner_id=session.owner_id, station_id=sid, password=password):
        raise ApiError(404, "Station not found.")
    await keys.revoke_device_sessions(_redis(request), sid)
    await keys.revoke_station_sign_ins(_redis(request), sid)
    return Response(status_code=204)


@app.post("/device/login", tags=["Station devices"])
async def device_login(request: Request) -> JSONResponse:
    """A station's device (its microcontroller) signs in with the station's
    id and password. Its token works only for that station's nozzles."""
    station_id, station = await _check_station_password(request, _store(request).verify_device_login)
    redis = _redis(request)
    token = secrets.token_hex(32)
    await redis.set(keys.device_session_key(token), station_id, ex=keys.DEVICE_SESSION_SECONDS)
    await redis.sadd(keys.device_sessions_key(station_id), keys.token_id(token))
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
    await redis.srem(keys.device_sessions_key(device.station_id), keys.token_id(device.token))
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
    await _refuse_if_suspended(request, sid)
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


@app.post("/stations/{station_id}/vehicle-logs", tags=["Vehicle log"], status_code=201)
async def add_vehicle_log(request: Request, station_id: str, session: Session = Depends(signed_in)) -> JSONResponse:
    """The Logs tab's Save Log: {vehicle, fuelType, nozzleId, litres, status?,
    plateNumber?}. The nozzle must be the station's and pump that fuel; the
    amount is worked out here. A completed entry needs its litres (above 0,
    up to 50,000); a pending one may leave them out. A station sign-in may
    log for its own station, as it places reorders."""
    sid = await _owned_station(request, session, station_id)
    await _refuse_if_suspended(request, sid)
    body = await _body(request)
    vehicle = require_string(body, "vehicle", max_length=20)
    if vehicle not in calc.LOG_VEHICLES:
        raise ApiError(422, '"vehicle" must be self or carriage.')
    fuel = require_string(body, "fuelType", max_length=20)
    if fuel not in calc.GRADES:
        raise ApiError(422, f'"fuelType" must be one of: {", ".join(calc.GRADES)}.')
    status = optional_string(body, "status", max_length=20) or "completed"
    if status not in calc.LOG_STATUSES:
        raise ApiError(422, '"status" must be completed or pending.')
    litres = None
    if status == "completed" or body.get("litres") is not None:
        # Rounded first, as a fill is, so the litres checked are the litres saved.
        litres = calc.stored_litres(require_number(body, "litres", minimum=calc.ZERO, maximum=calc.MAX_LOG_LITRES))
        if litres <= 0:
            raise ApiError(422, '"litres" must be more than 0.')
    if body.get("nozzleId") is None:
        raise ApiError(422, '"nozzleId" is required.')
    try:
        nozzle_id = parse_id(body.get("nozzleId"))
    except ApiError:
        raise ApiError(404, "Nozzle not found.") from None
    entry = await _store(request).add_vehicle_log(
        owner_id=session.owner_id,
        station_id=sid,
        nozzle_id=nozzle_id,
        fuel_type=fuel,
        vehicle=vehicle,
        status=status,
        litres=litres,
        plate_number=optional_string(body, "plateNumber", max_length=20) or None,
    )
    return JSONResponse(entry, status_code=201)
