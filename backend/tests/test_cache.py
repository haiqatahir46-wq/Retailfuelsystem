"""The Redis client's connection limit and what a session key holds (no
network: nothing is connected)."""
import asyncio

import pytest
from redis.asyncio import BlockingConnectionPool

from app import cache


def test_a_session_holds_the_owner_and_for_a_station_sign_in_the_station():
    assert cache.session_value(20) == "20"
    assert cache.session_value("20", 34) == "20:34"
    assert cache.parse_session_value("20") == (20, None)
    assert cache.parse_session_value("20:34") == (20, 34)


@pytest.mark.parametrize("value", [None, "", "abc", "20:", ":34", "20:x", "20:34:1", "-1", "2 0"])
def test_anything_else_in_a_session_key_is_no_session(value):
    assert cache.parse_session_value(value) is None


def test_redis_keys_hold_a_tokens_sha256_never_the_token():
    token = "a" * 64
    digest = "ffe054fe7ae0cb6dc65c3af9b61d5209f439851db43d0ba5997337df154668eb"  # sha256 of 64 x "a"
    assert cache.token_id(token) == digest
    assert cache.session_key(token) == f"session:{digest}"
    assert cache.device_session_key(token) == f"device-session:{digest}"
    assert cache.two_step_ticket_key(token) == f"two-step-ticket:{digest}"
    assert token not in cache.session_key(token)


def test_the_client_never_opens_more_than_10_connections():
    async def build():
        client = cache.create_redis("rediss://default:secret@example.invalid:12345")
        try:
            pool = client.connection_pool
            # A blocking pool makes a request wait for a free connection
            # instead of opening an eleventh one.
            assert isinstance(pool, BlockingConnectionPool)
            assert pool.max_connections == cache.MAX_CONNECTIONS == 10
            assert pool.timeout == cache.WAIT_FOR_CONNECTION_SECONDS
            assert pool.connection_kwargs["decode_responses"] is True
        finally:
            await client.aclose()

    asyncio.run(build())
