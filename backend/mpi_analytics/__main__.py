"""Parallel sales and stock analysis with MPI (Message Passing Interface).

Run it with several processes from the backend folder:

    mpiexec -n 4 .venv\\Scripts\\python.exe -m mpi_analytics            the real data
    mpiexec -n 4 .venv\\Scripts\\python.exe -m mpi_analytics --scale 50 50 times the work (benchmarks)
    mpiexec -n 2 .venv\\Scripts\\python.exe -m mpi_analytics --selftest made-up data, no database

What each process does:

1. Process 0 reads the completed sales and every tank's stock movements
   from PostgreSQL. The other processes never touch the database.
2. Sales analysis, data parallel: process 0 splits the sales into equal
   shares and sends one to every process (scatter). Each process adds up
   litres, revenue and the number of sales per station and fuel for
   today, 7 days, 28 days and all time, and re-checks that each sale's
   total = litres x price. The partial totals come back (gather) and the
   counts are added up (reduce); process 0 merges them.
3. Stock check, master-worker: process 0 hands out one tank at a time,
   biggest first, to whichever worker is free (point-to-point send/recv),
   and each worker replays that tank's movements to check it never went
   below 0 or above its capacity. With one process, process 0 does it all.
4. Process 0 proves the answer: the parallel result must equal the same
   analysis done by one process alone and PostgreSQL's own GROUP BY, to
   the paisa, and every tank must match the serial replay.

--scale K repeats each process's share K times, standing in for K times
as much data, so the computing (not the reading) dominates and speedup
can be measured; every total is then exactly K times the real one.
--json FILE writes the timings and results for the benchmark
(python -m mpi_analytics.bench).
"""
from __future__ import annotations

import argparse
import asyncio
import json
import random
import sys
import traceback
from datetime import date

from mpi4py import MPI

from .work import PERIODS, aggregate, merge, replay_tank, split, tank_ok

TAG_TASK, TAG_RESULT, TAG_STOP = 1, 2, 3
GRADES = ("Petrol", "Diesel", "Hi-Octane")


def cents(value) -> int:
    """A numeric(…, 2) amount as a whole number of hundredths, exactly."""
    return int(value * 100)


async def _load_from_database() -> dict:
    """Process 0 only: the rows to analyse, and PostgreSQL's own answer to
    compare with. Read-only."""
    sys.path.insert(0, ".")
    from app.config import load_settings
    from app.db import connect

    con = await connect(load_settings())
    try:
        today: date = await con.fetchval("SELECT localtimestamp::date")
        sales = await con.fetch(
            """SELECT s.station_id, fp.name AS grade, s.sale_time::date AS day,
                      s.liters, s.unit_price, s.total_amount
               FROM sales s
               JOIN nozzles n ON n.nozzle_id = s.nozzle_id
               JOIN tanks t ON t.tank_id = n.tank_id
               JOIN fuel_products fp ON fp.product_id = t.product_id
               WHERE s.status = 'completed'
               ORDER BY s.sale_id""")
        filters = []
        for name, back in PERIODS.items():
            when = "d <= $1::date" if back is None else f"d BETWEEN $1::date - {back} AND $1::date"
            filters.append(
                f"""COALESCE(sum(liters) FILTER (WHERE {when}), 0) AS "{name}:l",
                    COALESCE(sum(total_amount) FILTER (WHERE {when}), 0) AS "{name}:r",
                    count(*) FILTER (WHERE {when}) AS "{name}:n" """)
        reference = await con.fetch(
            f"""SELECT station_id, grade, {", ".join(filters)}
                FROM (SELECT s.station_id, fp.name AS grade, s.sale_time::date AS d, s.liters, s.total_amount
                      FROM sales s
                      JOIN nozzles n ON n.nozzle_id = s.nozzle_id
                      JOIN tanks t ON t.tank_id = n.tank_id
                      JOIN fuel_products fp ON fp.product_id = t.product_id
                      WHERE s.status = 'completed') x
                GROUP BY station_id, grade""", today)
        tanks = await con.fetch("SELECT tank_id, capacity_liters, current_volume FROM tanks ORDER BY tank_id")
        moves = await con.fetch(
            "SELECT tank_id, change_liters FROM stock_ledger ORDER BY tank_id, recorded_at, ledger_id")
    finally:
        await con.close()

    by_tank: dict[int, list[int]] = {t["tank_id"]: [] for t in tanks}
    for m in moves:
        by_tank[m["tank_id"]].append(cents(m["change_liters"]))
    return {
        "today": today.toordinal(),
        "rows": [(r["station_id"], r["grade"], r["day"].toordinal(), cents(r["liters"]),
                  cents(r["unit_price"]), cents(r["total_amount"])) for r in sales],
        "sql": {(r["station_id"], r["grade"]): {p: [cents(r[f"{p}:l"]), cents(r[f"{p}:r"]), r[f"{p}:n"]]
                                                 for p in PERIODS} for r in reference},
        "tanks": [(t["tank_id"], cents(t["capacity_liters"]), cents(t["current_volume"]), by_tank[t["tank_id"]])
                  for t in tanks],
    }


def _made_up_data() -> dict:
    """--selftest: a reproducible year of made-up sales for 5 stations and
    their tanks' movements, with no database."""
    rnd = random.Random(2026)
    today = date(2026, 12, 9).toordinal()
    rows = []
    for _ in range(20_000):
        litres_c, price_c = rnd.randint(500, 300_000), rnd.choice((5000, 4800, 6000))
        rows.append((rnd.randint(1, 5), rnd.choice(GRADES), today - rnd.randint(0, 364),
                     litres_c, price_c, (litres_c * price_c + 50) // 100))
    tanks = []
    for tank_id in range(1, 13):
        changes = [rnd.choice((-1, 1)) * rnd.randint(100, 50_000) for _ in range(rnd.randint(10, 3000))]
        tanks.append((tank_id, 10_000_000, 5_000_000 + sum(changes), changes))
    return {"today": today, "rows": rows, "sql": None, "tanks": tanks}


def _scaled(totals: dict, k: int) -> dict:
    return {key: {p: [v * k for v in vals] for p, vals in periods.items()} for key, periods in totals.items()}


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="python -m mpi_analytics")
    parser.add_argument("--scale", type=int, default=1, help="repeat each share K times (benchmarks)")
    parser.add_argument("--selftest", action="store_true", help="made-up data, no database")
    parser.add_argument("--json", help="write the timings and results here")
    args = parser.parse_args(argv)
    if args.scale < 1:
        parser.error("--scale must be at least 1")

    comm = MPI.COMM_WORLD
    rank, size = comm.Get_rank(), comm.Get_size()

    # 1. Process 0 reads the data.
    t = MPI.Wtime()
    data = (_made_up_data() if args.selftest else asyncio.run(_load_from_database())) if rank == 0 else None
    t_read = MPI.Wtime() - t
    today = comm.bcast(data["today"] if rank == 0 else None, root=0)

    # 2. Sales analysis: scatter the rows, add up each share, gather and merge.
    comm.Barrier()
    t = MPI.Wtime()
    share = comm.scatter(split(data["rows"], size) if rank == 0 else None, root=0)
    t_scatter = MPI.Wtime() - t

    t = MPI.Wtime()
    partial, seen, bad = aggregate(share, today, repeat=args.scale)
    t_compute = MPI.Wtime() - t

    t = MPI.Wtime()
    partials = comm.gather(partial, root=0)
    shares = comm.gather(len(share), root=0)
    seen_all = comm.reduce(seen, op=MPI.SUM, root=0)
    bad_all = comm.reduce(bad, op=MPI.SUM, root=0)
    compute_times = comm.gather(t_compute, root=0)
    merged = merge(partials) if rank == 0 else None
    t_gather = MPI.Wtime() - t

    # 3. Stock check: master-worker over the tanks, biggest first.
    comm.Barrier()
    t = MPI.Wtime()
    if rank == 0:
        tasks = sorted(data["tanks"], key=lambda tk: len(tk[3]), reverse=True)
        tank_results, done_by = {}, {}
        if size == 1:
            for tank_id, capacity, level, changes in tasks:
                tank_results[tank_id] = replay_tank(tank_id, capacity, level, changes, repeat=args.scale)
                done_by[0] = done_by.get(0, 0) + 1
        else:
            queue = list(tasks)
            for worker in range(1, size):  # one task each to start, or stop at once
                if queue:
                    comm.send(queue.pop(0), dest=worker, tag=TAG_TASK)
                else:
                    comm.send(None, dest=worker, tag=TAG_STOP)
            status = MPI.Status()
            while len(tank_results) < len(tasks):
                result = comm.recv(source=MPI.ANY_SOURCE, tag=TAG_RESULT, status=status)
                worker = status.Get_source()
                tank_results[result[0]] = result
                done_by[worker] = done_by.get(worker, 0) + 1
                if queue:
                    comm.send(queue.pop(0), dest=worker, tag=TAG_TASK)
                else:
                    comm.send(None, dest=worker, tag=TAG_STOP)
    else:
        status = MPI.Status()
        while True:
            task = comm.recv(source=0, tag=MPI.ANY_TAG, status=status)
            if status.Get_tag() == TAG_STOP:
                break
            tank_id, capacity, level, changes = task
            comm.send(replay_tank(tank_id, capacity, level, changes, repeat=args.scale), dest=0, tag=TAG_RESULT)
    t_tanks = MPI.Wtime() - t
    comm.Barrier()

    if rank != 0:
        return 0

    # 4. Proof (not timed): the same work by one process, and PostgreSQL's answer.
    serial, serial_seen, serial_bad = aggregate(data["rows"], today, repeat=args.scale)
    same_as_serial = merged == serial and (seen_all, bad_all) == (serial_seen, serial_bad)
    same_as_sql = None if data["sql"] is None else merged == _scaled(data["sql"], args.scale)
    serial_tanks = {tk[0]: replay_tank(*tk, repeat=args.scale) for tk in data["tanks"]}
    tanks_same = tank_results == serial_tanks
    capacity = {tk[0]: tk[1] for tk in data["tanks"]}
    tanks_bad = [tid for tid, res in tank_results.items() if not tank_ok(capacity[tid], res)]
    verified = same_as_serial and tanks_same and same_as_sql is not False

    parallel_total = t_scatter + max(compute_times) + t_gather + t_tanks
    report = {
        "processes": size, "scale": args.scale, "source": "made-up" if args.selftest else "database",
        "sales_rows": len(data["rows"]), "rows_processed": seen_all, "bad_totals": bad_all,
        "rows_per_process": shares, "tanks": len(data["tanks"]), "tanks_out_of_bounds": tanks_bad,
        "tanks_per_worker": {str(k): v for k, v in sorted(done_by.items())},
        "seconds": {"read": round(t_read, 4), "scatter": round(t_scatter, 4),
                    "compute_slowest": round(max(compute_times), 4),
                    "compute_per_process": [round(x, 4) for x in compute_times],
                    "gather_merge": round(t_gather, 4), "tanks": round(t_tanks, 4),
                    "parallel_total": round(parallel_total, 4)},
        "same_as_one_process": same_as_serial, "same_as_postgresql": same_as_sql,
        "tanks_same_as_one_process": tanks_same, "verified": verified,
    }
    if args.json:
        with open(args.json, "w", encoding="utf-8") as f:
            json.dump(report, f, indent=2)

    print(f"PARCO parallel analytics with MPI: {size} process(es), {report['source']} data, scale {args.scale}")
    print(f"  Sales: {len(data['rows']):,} rows, {seen_all:,} processed; shares {shares}; "
          f"{bad_all} with a total that isn't litres x price")
    station_totals: dict[int, int] = {}
    for (station, _grade), periods in merged.items():
        station_totals[station] = station_totals.get(station, 0) + periods["all time"][1]
    for station, revenue_c in sorted(station_totals.items()):
        cell = {g: merged.get((station, g), {}).get("today", [0, 0, 0]) for g in GRADES}
        today_rs = sum(v[1] for v in cell.values()) / 100 / args.scale
        print(f"    station {station}: all time Rs {revenue_c / 100 / args.scale:,.2f}, today Rs {today_rs:,.2f}"
              + (" (per copy)" if args.scale > 1 else ""))
    print(f"  Tanks: {len(data['tanks'])} replayed; per worker {report['tanks_per_worker']}; "
          f"out of bounds: {tanks_bad or 'none'}")
    s = report["seconds"]
    print(f"  Time (s): read {s['read']}, scatter {s['scatter']}, compute {s['compute_slowest']} "
          f"(per process {s['compute_per_process']}), gather+merge {s['gather_merge']}, tanks {s['tanks']}; "
          f"parallel total {s['parallel_total']}")
    print(f"  Same as one process: {same_as_serial}; same as PostgreSQL: "
          f"{'not checked (made-up data)' if same_as_sql is None else same_as_sql}; tanks match: {tanks_same}")
    print("  VERIFIED" if verified else "  NOT VERIFIED: the parallel answer differs")
    return 0 if verified else 1


if __name__ == "__main__":
    try:
        code = main(sys.argv[1:])
    except SystemExit:
        raise
    except BaseException:  # noqa: BLE001 - one failed process would leave the others waiting forever
        traceback.print_exc()
        sys.stdout.flush()
        sys.stderr.flush()
        MPI.COMM_WORLD.Abort(1)  # ends every process of the job, so nothing hangs
    sys.stdout.flush()
    sys.exit(code)
