"""Sets a gas station's own password: `python -m app.station_password <station id>`.

The station's device (its microcontroller) signs in with the station's id
and this password. The owner can also set it through the API
(PUT /stations/<id>/device-password). The password is typed twice, never
shown, and stored only as a bcrypt hash; every device signed in with the
old password is signed out.
"""
from __future__ import annotations

import asyncio
import getpass
import sys

from . import cache as keys
from .config import ConfigError, load_settings
from .db import create_pool
from .store import Store
from .validation import ApiError, parse_id


async def _main(args: list[str]) -> int:
    if len(args) != 1:
        print("Usage: python -m app.station_password <station id>", file=sys.stderr)
        return 64
    try:
        station_id = parse_id(args[0])
    except ApiError:
        print(f"{args[0]!r} is not a station id (a whole number, as GET /stations lists them).", file=sys.stderr)
        return 64
    try:
        settings = load_settings()
    except ConfigError as error:
        print(error, file=sys.stderr)
        return 64

    pool = await create_pool(settings)
    redis = keys.create_redis(settings.redis_url)
    try:
        store = Store(pool)
        station = await store.station_owner(station_id)
        if station is None:
            print(f"There is no station {station_id}.", file=sys.stderr)
            return 1
        print(f"Station {station_id}: {station['name']} (owner {station['email']})")
        password = getpass.getpass("New station password (at least 8 characters): ")
        if len(password) < 8:
            print("Too short: a station password must be at least 8 characters. Nothing changed.", file=sys.stderr)
            return 1
        if getpass.getpass("Type it again: ") != password:
            print("The two passwords don't match. Nothing changed.", file=sys.stderr)
            return 1
        await store.set_device_password(owner_id=None, station_id=station_id, password=password)
        ended = await keys.revoke_device_sessions(redis, station_id)
        print(f"Done. The station's device now signs in with station ID {station_id} and this password"
              + (f"; {ended} device session(s) on the old password were ended." if ended else "."))
        return 0
    finally:
        await redis.aclose()
        await pool.close()


if __name__ == "__main__":
    sys.exit(asyncio.run(_main(sys.argv[1:])))
