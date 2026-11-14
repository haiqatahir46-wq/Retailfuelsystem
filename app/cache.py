"""The Redis connection (Redis Cloud).

Redis only holds fast, short-lived data:
- session:<token>          the signed-in owner's id, for 7 days (logout deletes it)
- login-fail:<email>       failed sign-ins; 5 lock the email out for 15 minutes
- sales:v2:<station>:<p>   a cached sales report, for 60 seconds
- nozzle-live:<id>         a pump's latest reading, for 5 minutes
- device-session:<token>   the station id a station's device signed in to, for 30 days
- device-sessions:<id>     the tokens of a station's signed-in devices, so a
                           password change can sign them all out at once
- device-login-fail:<id>   failed device sign-ins; 5 lock that station's
                           device sign-in for 15 minutes

Losing Redis signs people out and empties caches, but never loses
business data, which lives in PostgreSQL.

Redis Cloud closes connections that sit idle. The client checks a pooled
connection before using it after 30 s of quiet (health_check_interval) and
retries a command once more on a fresh connection if one still fails, so
the first request after a quiet spell doesn't fail.
"""
from __future__ import annotations

from redis.asyncio import BlockingConnectionPool, Redis
from redis.asyncio.retry import Retry
from redis.backoff import ExponentialBackoff
from redis.exceptions import ConnectionError as RedisConnectionError
from redis.exceptions import TimeoutError as RedisTimeoutError

SESSION_TTL_SECONDS = 7 * 24 * 60 * 60
LOGIN_LOCKOUT_SECONDS = 15 * 60
MAX_LOGIN_FAILURES = 5
SALES_CACHE_SECONDS = 60
LIVE_NOZZLE_SECONDS = 5 * 60
# A pump's device runs unattended, so its session lasts longer than an
# owner's; it signs in again when told its session has expired.
DEVICE_SESSION_SECONDS = 30 * 24 * 60 * 60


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


def session_key(token: str) -> str:
    return f"session:{token}"


def login_failures_key(email: str) -> str:
    return f"login-fail:{email.lower()}"


def sales_cache_key(station_id: int, period: str) -> str:
    # v2: these reports also carry revenue. The original Dart server caches
    # litres-only reports under sales:<station>:<period> in the same Redis,
    # so a different key keeps the two from reading each other's.
    return f"sales:v2:{station_id}:{period}"


def live_nozzle_key(nozzle_id: int | str) -> str:
    return f"nozzle-live:{nozzle_id}"


def device_session_key(token: str) -> str:
    return f"device-session:{token}"


def device_sessions_key(station_id: int) -> str:
    return f"device-sessions:{station_id}"


def device_login_failures_key(station_id: int) -> str:
    return f"device-login-fail:{station_id}"


async def revoke_device_sessions(redis: Redis, station_id: int) -> int:
    """Signs every device of a station out (after its password changes).
    Returns how many sessions were ended."""
    key = device_sessions_key(station_id)
    tokens = await redis.smembers(key)
    if tokens:
        await redis.delete(*[device_session_key(t) for t in tokens])
    await redis.delete(key)
    return len(tokens)
