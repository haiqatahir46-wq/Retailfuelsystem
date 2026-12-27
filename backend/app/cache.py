"""The Redis connection (Redis Cloud).

Redis only holds fast, short-lived data. A sign-in token is never stored as
it is: its keys hold the token's SHA-256 (token_id), so someone who can read
Redis can't sign in with what they see.
- session:<token id>       the signed-in owner's id, for 7 days (logout deletes it);
                           "<owner id>:<station id>" for someone who signed in to
                           the app with a station's id and password, who sees
                           that one station only
- station-sessions:<id>    the token ids of app sign-ins with a station's password,
                           so a password change can sign them all out at once
- login-fail:<email>:<ip>  failed sign-ins (wrong password or code) for that email
                           from that network address; 5 lock that email out from
                           that address for 15 minutes, so a stranger can't lock
                           the owner out everywhere
- ip-fail:<ip>             every failed sign-in of any kind from one address; 20
                           lock that address out of all sign-ins for 15 minutes,
                           so one attacker can't try many emails or stations
- signups:<ip>             accounts created from one address; 5 an hour at most
- two-step-ticket:<ticket id>  a sign-in waiting for its two-step code: the
                           owner's id, for 5 minutes
- two-step-used:<owner>    the last 30-second step whose code signed the owner
                           in, so a code can't be used twice
- sales:v2:<station>:<p>   a cached sales report, for 60 seconds
- nozzle-live:<id>         a pump's latest reading, for 5 minutes
- device-session:<token id>  the station id a station's device signed in to, for 30 days
- device-sessions:<id>     the token ids of a station's signed-in devices, so a
                           password change can sign them all out at once
- device-login-fail:<id>:<ip>  failed sign-ins with a station's password, from
                           its device or the app, from that address; 5 lock that
                           station's sign-in from that address for 15 minutes
- pump-fills               a stream (queue) of finished fills from the stations'
                           devices, each waiting for the AI sales agent; the
                           agent's consumer group is "sales-agent", and an
                           entry is acknowledged only once its decision is
                           kept: a flag in PostgreSQL, a sale in
                           sales-waiting:<station> (the newest 10,000 are kept)
- sales-waiting:<station>  the sales the AI agent accepted for the station, one
                           field per fill (its stream id) holding the sale as
                           JSON, until the station has 10; then all 10 go to
                           PostgreSQL in one transaction (app/waiting_sales.py)
- sales-waiting-fills      the station each waiting sale belongs to, by fill,
                           so a fill waiting there is never decided again
- sales-agent:alive        set by the AI sales agent while it runs, for 60 seconds
- agent-attempts:<fill>    how many times the n8n agent has been handed a fill
                           (app/agent_api.py); after 5 the fill is flagged,
                           for a day

Losing Redis signs people out and empties caches. It can also lose fills
the agent hasn't looked at yet, and each station's sales waiting to be
saved (at most 9 each). Every flagged fill and every saved sale lives in
PostgreSQL. Keep the Redis Cloud database's data persistence on, so a
restart of Redis doesn't empty it.

Redis Cloud closes connections that sit idle. The client checks a pooled
connection before using it after 30 s of quiet (health_check_interval) and
retries a command once more on a fresh connection if one still fails, so
the first request after a quiet spell doesn't fail.
"""
from __future__ import annotations

import hashlib

from redis.asyncio import BlockingConnectionPool, Redis
from redis.asyncio.retry import Retry
from redis.backoff import ExponentialBackoff
from redis.exceptions import ConnectionError as RedisConnectionError
from redis.exceptions import TimeoutError as RedisTimeoutError

SESSION_TTL_SECONDS = 7 * 24 * 60 * 60
LOGIN_LOCKOUT_SECONDS = 15 * 60
MAX_LOGIN_FAILURES = 5
MAX_IP_FAILURES = 20
MAX_SIGNUPS_PER_HOUR = 5
SIGNUP_WINDOW_SECONDS = 60 * 60
SALES_CACHE_SECONDS = 60
LIVE_NOZZLE_SECONDS = 5 * 60
# A pump's device runs unattended, so its session lasts longer than an
# owner's; it signs in again when told its session has expired.
DEVICE_SESSION_SECONDS = 30 * 24 * 60 * 60

# Finished fills, waiting for the AI sales agent (agent/).
FILLS_STREAM = "pump-fills"
FILLS_GROUP = "sales-agent"
FILLS_STREAM_MAXLEN = 10_000
AGENT_ALIVE_KEY = "sales-agent:alive"
AGENT_ALIVE_SECONDS = 60
# The n8n agent (app/agent_api.py): how often a fill has been handed to it.
AGENT_TRIES_SECONDS = 24 * 60 * 60
# Two-step login: how long a correct password waits for its code.
TWO_STEP_TICKET_SECONDS = 5 * 60


def agent_tries_key(fill_id: str) -> str:
    return f"agent-attempts:{fill_id}"


# Accepted sales wait in Redis until their station has this many, then go to
# PostgreSQL together (app/waiting_sales.py).
SALES_BATCH_SIZE = 10
WAITING_SALES_INDEX = "sales-waiting-fills"
WAITING_SALES_PATTERN = "sales-waiting:*"


def waiting_sales_key(station_id: int | str) -> str:
    return f"sales-waiting:{station_id}"


# Redis Cloud's plan caps open connections (30 on the free plan), shared by
# every server and tool using the database. Without a cap of its own, a
# burst of requests (many pumps reporting at once) made the server open one
# connection per request until Redis refused new ones, and every request
# then failed. So each server keeps at most this many; a request that finds
# them all busy waits for one (they are free again in milliseconds).
MAX_CONNECTIONS = 10
WAIT_FOR_CONNECTION_SECONDS = 10


def create_redis(url: str, *, max_connections: int = MAX_CONNECTIONS) -> Redis:
    pool = BlockingConnectionPool.from_url(
        url,
        max_connections=max_connections,
        timeout=WAIT_FOR_CONNECTION_SECONDS,
        decode_responses=True,
        socket_timeout=10,
        socket_connect_timeout=10,
        health_check_interval=30,
        retry=Retry(ExponentialBackoff(cap=1, base=0.1), retries=2),
        retry_on_error=[RedisConnectionError, RedisTimeoutError],
    )
    # from_pool: closing the client closes its pool too.
    return Redis.from_pool(pool)


def token_id(token: str) -> str:
    """What Redis keeps instead of a sign-in token: its SHA-256. Anyone who
    can read Redis sees only these, which can't be turned back into a token
    to sign in with."""
    return hashlib.sha256(token.encode()).hexdigest()


def session_key(token: str) -> str:
    return f"session:{token_id(token)}"


def two_step_ticket_key(ticket: str) -> str:
    return f"two-step-ticket:{token_id(ticket)}"


def two_step_used_key(owner_id: int) -> str:
    return f"two-step-used:{owner_id}"


def session_value(owner_id: int | str, station_id: int | None = None) -> str:
    """What session:<token> holds: the owner's id, plus the station's for a
    station sign-in."""
    return str(owner_id) if station_id is None else f"{owner_id}:{station_id}"


def parse_session_value(value: str | None) -> tuple[int, int | None] | None:
    """(owner id, station id or None) from session:<token>, or None when it
    isn't a session (missing, expired, or malformed)."""
    if not value:
        return None
    owner, _, station = value.partition(":")
    if not owner.isdecimal():
        return None
    if not station:
        return (int(owner), None) if ":" not in value else None
    return (int(owner), int(station)) if station.isdecimal() else None


def station_sessions_key(station_id: int) -> str:
    return f"station-sessions:{station_id}"


def login_failures_key(email: str, ip: str) -> str:
    return f"login-fail:{email.lower()}:{ip}"


def ip_failures_key(ip: str) -> str:
    return f"ip-fail:{ip}"


def signups_key(ip: str) -> str:
    return f"signups:{ip}"


def sales_cache_key(station_id: int, period: str) -> str:
    # v2: these reports also carry revenue. The original Dart server caches
    # litres-only reports under sales:<station>:<period> in the same Redis,
    # so a different key keeps the two from reading each other's.
    return f"sales:v2:{station_id}:{period}"


def live_nozzle_key(nozzle_id: int | str) -> str:
    return f"nozzle-live:{nozzle_id}"


def device_session_key(token: str) -> str:
    return f"device-session:{token_id(token)}"


def device_sessions_key(station_id: int) -> str:
    return f"device-sessions:{station_id}"


def device_login_failures_key(station_id: int, ip: str) -> str:
    return f"device-login-fail:{station_id}:{ip}"


async def revoke_device_sessions(redis: Redis, station_id: int) -> int:
    """Signs every device of a station out (after its password changes).
    Returns how many sessions were ended."""
    key = device_sessions_key(station_id)
    ids = await redis.smembers(key)  # token ids (token_id), never the tokens
    if ids:
        await redis.delete(*[f"device-session:{i}" for i in ids])
    await redis.delete(key)
    return len(ids)


async def revoke_station_sign_ins(redis: Redis, station_id: int) -> int:
    """Signs out everyone who signed in to the app with a station's password
    (after it changes). The owner's own sessions stay. Returns how many
    sessions were ended."""
    key = station_sessions_key(station_id)
    ids = await redis.smembers(key)  # token ids (token_id), never the tokens
    if ids:
        await redis.delete(*[f"session:{i}" for i in ids])
    await redis.delete(key)
    return len(ids)
