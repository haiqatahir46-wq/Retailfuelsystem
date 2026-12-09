"""Times five typical lookups along foreign keys: `py -m audit.db_timing`.

Read-only (EXPLAIN ANALYZE of SELECTs). Prints how each lookup reads its
table (a full "Seq Scan" or an index) with the rows it read, and the median
time of 25 runs. The database audit of 7 Dec 2026 ran it before and after
migration 005 added the foreign-key indexes."""
import asyncio
import json
import statistics

from app.config import load_settings
from app.db import connect

QUERIES = {
    "payments of one sale": ("SELECT * FROM payments WHERE sale_id = $1",
                             "SELECT sale_id FROM sales ORDER BY sale_id OFFSET 3650 LIMIT 1"),
    "stock ledger of one tank": ("SELECT sum(change_liters) FROM stock_ledger WHERE tank_id = $1",
                                 "SELECT tank_id FROM tanks ORDER BY tank_id LIMIT 1"),
    "deliveries of one tank": ("SELECT * FROM deliveries WHERE tank_id = $1 ORDER BY delivery_date DESC LIMIT 20",
                               "SELECT tank_id FROM tanks ORDER BY tank_id LIMIT 1"),
    "meter readings of one nozzle": ("SELECT * FROM nozzle_readings WHERE nozzle_id = $1",
                                     "SELECT nozzle_id FROM nozzle_readings ORDER BY nozzle_id LIMIT 1"),
    "sales of one shift": ("SELECT count(*), sum(total_amount) FROM sales WHERE shift_id = $1",
                           "SELECT shift_id FROM sales WHERE shift_id IS NOT NULL ORDER BY shift_id LIMIT 1"),
}


def scan_of(plan):
    """The leaf scans in a plan, e.g. ['Seq Scan on payments (7304 rows read)']."""
    out = []
    node_type = plan.get("Node Type", "")
    if "Scan" in node_type:
        read = plan.get("Actual Rows", 0) + plan.get("Rows Removed by Filter", 0)
        on = plan.get("Relation Name") or plan.get("Index Name")  # a Bitmap Index Scan names only its index
        out.append(f"{node_type} on {on} ({int(read)} rows read)")
    for child in plan.get("Plans", []):
        out.extend(scan_of(child))
    return out


async def main() -> None:
    con = await connect(load_settings())
    try:
        for name, (query, pick) in QUERIES.items():
            value = await con.fetchval(pick)
            times = []
            plan = None
            for _ in range(25):
                raw = await con.fetchval(f"EXPLAIN (ANALYZE, FORMAT JSON) {query}", value)
                result = json.loads(raw)[0]
                times.append(result["Execution Time"])
                plan = result["Plan"]
            print(f"{name:<30} median {statistics.median(times):6.3f} ms  {'; '.join(scan_of(plan))}")
    finally:
        await con.close()


asyncio.run(main())
