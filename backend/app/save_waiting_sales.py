"""Saves the sales waiting in Redis to PostgreSQL now: python -m app.save_waiting_sales

Accepted sales normally wait in Redis until their station has 10
(app/waiting_sales.py). This saves them at once, however many, for example
before closing the day's books or before reloading the demo data. A waiting
sale whose station was removed meanwhile is dropped, and said so.

  (nothing)        save every station's waiting sales
  <station id>...  save only these stations' waiting sales
  --list           only show what is waiting; save nothing
"""
from __future__ import annotations

import asyncio
import sys

from . import cache as keys
from .config import ConfigError, load_settings
from .db import create_pool
from .store import Store
from .waiting_sales import WaitingSales


async def _main(args: list[str]) -> int:
    only_list = "--list" in args
    ids = [a for a in args if a != "--list"]
    if any(not a.isdecimal() for a in ids):
        print(__doc__)
        return 64
    try:
        settings = load_settings()
    except ConfigError as error:
        print(error, file=sys.stderr)
        return 64
    pool = await create_pool(settings)
    redis = keys.create_redis(settings.redis_url, max_connections=2)
    try:
        waiting = WaitingSales(Store(pool), redis)
        stations = [int(a) for a in ids] or await waiting.stations()
        if not stations:
            print("No sales are waiting in Redis.")
            return 0
        for sid in stations:
            sales = await waiting.waiting_for(sid)
            litres = sum(s.litres for s in sales)
            amount = sum(s.total for s in sales)
            print(f"Station {sid}: {len(sales)} sale(s) waiting, {litres} L, Rs {amount:,.2f}")
            if only_list or not sales:
                continue
            results = await waiting.save_now(sid)
            counts = {d: sum(r["decision"] == d for r in results) for d in ("saved", "flagged", "already", "gone")}
            print(f"  saved to PostgreSQL: {counts['saved']} as sales"
                  + (f", {counts['flagged']} flagged (the tank no longer held them)" if counts["flagged"] else "")
                  + (f", {counts['already']} already saved before" if counts["already"] else "")
                  + (f", {counts['gone']} dropped (their nozzle was removed)" if counts["gone"] else ""))
        return 0
    finally:
        await redis.aclose()
        await pool.close()


if __name__ == "__main__":
    sys.exit(asyncio.run(_main(sys.argv[1:])))
