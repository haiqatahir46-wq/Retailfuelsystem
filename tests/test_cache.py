"""The Redis client's connection limit (no network: nothing is connected)."""
import asyncio

from redis.asyncio import BlockingConnectionPool

from app import cache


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
