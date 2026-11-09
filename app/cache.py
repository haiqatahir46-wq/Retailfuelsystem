"""The Redis connection (Redis Cloud).

Redis only holds fast, short-lived data:
- session:<token>          the signed-in owner's id, for 7 days (logout deletes it)
- login-fail:<email>       failed sign-ins; 5 lock the email out for 15 minutes
- sales:v2:<station>:<p>   a cached sales report, for 60 seconds
- nozzle-live:<id>         a pump's latest reading, for 5 minutes

Losing Redis signs people out and empties caches, but never loses
business data, which lives in PostgreSQL.

Redis Cloud closes connections that sit idle. The client checks a pooled
connection before using it after 30 s of quiet (health_check_interval) and
retries a command once more on a fresh connection if one still fails, so
the first request after a quiet spell doesn't fail.
"""
from __future__ import annotations

from redis.asyncio import Redis
from redis.asyncio.retry import Retry
from redis.backoff import ExponentialBackoff
from redis.exceptions import ConnectionError as RedisConnectionError
from redis.exceptions import TimeoutError as RedisTimeoutError

SESSION_TTL_SECONDS = 7 * 24 * 60 * 60
LOGIN_LOCKOUT_SECONDS = 15 * 60
MAX_LOGIN_FAILURES = 5
SALES_CACHE_SECONDS = 60
LIVE_NOZZLE_SECONDS = 5 * 60


def create_redis(url: str) -> Redis:
    return Redis.from_url(
        url,
        decode_responses=True,
        socket_timeout=10,
        socket_connect_timeout=10,
        health_check_interval=30,
        retry=Retry(ExponentialBackoff(cap=1, base=0.1), retries=2),
        retry_on_error=[RedisConnectionError, RedisTimeoutError],
    )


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
