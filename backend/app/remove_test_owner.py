"""Removes a TEST owner and everything they own: py -m app.remove_test_owner <email>

For accounts that tests create, such as the Flutter app's full live test
(test/live_full_test.dart there). To keep real owners safe, it refuses any
email that doesn't end in @example.com, a domain that can never be a real
mailbox. Prints what it removed; changes nothing when the email has no
account.
"""
from __future__ import annotations

import asyncio
import sys

from . import cache as keys
from .config import load_settings
from .db import connect

TEST_DOMAIN = "@example.com"


async def _main(email: str) -> int:
    if not email.lower().endswith(TEST_DOMAIN):
        print(f"Refused: only test accounts ending in {TEST_DOMAIN} can be removed this way.")
        return 2
    settings = load_settings()
    con = await connect(settings)
    try:
        owner_id = await con.fetchval(
            "SELECT user_id FROM users WHERE lower(email) = lower($1) AND role = 'owner'", email)
        if owner_id is None:
            print(f"No owner account for {email}; nothing removed.")
            return 0
        station_ids = [r["id"] for r in await con.fetch("SELECT id FROM stations WHERE owner_id = $1", owner_id)]
        nozzle_ids = [r["nozzle_id"] for r in await con.fetch(
            """SELECT n.nozzle_id FROM nozzles n JOIN pumps p ON p.pump_id = n.pump_id
               WHERE p.station_id = ANY($1::int[])""", station_ids)]
        async with con.transaction():
            stations = "SELECT id FROM stations WHERE owner_id = $1"
            for table in ("vehicle_transactions", "purchase_orders"):
                await con.execute(f"DELETE FROM {table} WHERE station_id IN ({stations})", owner_id)
            await con.execute(f"""DELETE FROM nozzles WHERE pump_id IN
                                  (SELECT pump_id FROM pumps WHERE station_id IN ({stations}))""", owner_id)
            await con.execute(f"DELETE FROM pumps WHERE station_id IN ({stations})", owner_id)
            await con.execute(f"DELETE FROM tanks WHERE station_id IN ({stations})", owner_id)
            await con.execute("DELETE FROM stations WHERE owner_id = $1", owner_id)
            await con.execute("DELETE FROM audit_log WHERE user_id = $1", owner_id)
            await con.execute("DELETE FROM users WHERE user_id = $1", owner_id)
    finally:
        await con.close()

    # Its cached reports, live readings, lockout counter and any sales still
    # waiting in Redis go too (its sessions end on their own within 7 days,
    # and nothing can use them now).
    r = keys.create_redis(settings.redis_url)
    try:
        doomed = [f"nozzle-live:{n}" for n in nozzle_ids]
        doomed += [k async for k in r.scan_iter(match=f"login-fail:{email.lower()}:*")]
        doomed += [f"sales:v2:{s}:{p}" for s in station_ids for p in ("today", "weekly", "monthly", "yearly")]
        for s in station_ids:
            waiting = list(await r.hkeys(keys.waiting_sales_key(s)))
            if waiting:
                await r.hdel(keys.WAITING_SALES_INDEX, *waiting)
            doomed.append(keys.waiting_sales_key(s))
        removed_keys = await r.delete(*doomed)
    finally:
        await r.aclose()
    print(f"Removed {email} (owner {owner_id}), {len(station_ids)} stations with their tanks, pumps, "
          f"{len(nozzle_ids)} nozzles, orders and log entries, and {removed_keys} Redis keys.")
    return 0


def main() -> None:
    if len(sys.argv) != 2:
        print("Usage: py -m app.remove_test_owner <email ending in @example.com>")
        raise SystemExit(2)
    raise SystemExit(asyncio.run(_main(sys.argv[1])))


if __name__ == "__main__":
    main()
