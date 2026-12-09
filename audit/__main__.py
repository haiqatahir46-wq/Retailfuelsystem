"""Independent audit of the PARCO Fuel System backend: `python -m audit`.

It is written separately from the code it checks: it imports nothing from
app/ except the .env reader, and recomputes every figure with its own code
straight from the raw rows. A mistake in app/calculations.py or the SQL in
app/store.py can't hide behind the same mistake here.

A. Data integrity: reads every table and checks the records agree with each
   other (sale totals, prices, payments, the stock ledger, tank levels,
   meter readings, shift cash, purchase orders, deliveries, ...).
B. The API's figures: signs in as the demo owner and recomputes everything
   the API returns (sales per day/week/month, revenue, tank levels, pending
   orders, nozzles, the vehicle log, gross profit, staff).
C. Changes, security and Redis: signs up a temporary owner, makes every
   change the API offers (stations, reorders, thresholds, staff, live
   readings) and tests the security rules (sessions, the lockout, owner
   isolation), checks PostgreSQL and Redis after each, then deletes the
   temporary owner and everything it created.

Writes AUDIT_RESULTS.md (every check and what it compared) and exits with
1 if any check failed. The server must be running.

    python -m audit [--base-url http://localhost:8080]
                    [--email owner@parco.example] [--password demo1234]
"""
from __future__ import annotations

import argparse
import asyncio
import base64
import hashlib
import hmac
import json
import re
import secrets
import sys
import time
from bisect import bisect_left
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Any

import asyncpg
import httpx
from redis.asyncio import Redis

from app.config import PROJECT_DIR, ConfigError, load_settings

D = Decimal
ZERO = D(0)
CENT = D("0.01")
GRADES = ("Petrol", "Diesel", "Hi-Octane")
PERIODS = ("today", "weekly", "monthly", "yearly")
# The fixed prices the Flutter app multiplies litres by (lib/models/sales.dart).
APP_PRICES = {"Petrol": D(50), "Diesel": D(48), "Hi-Octane": D(60)}
# Half a paisa: two figures this close are the same 2-decimal amount.
TOLERANCE = D("0.005")

PASS, FAIL, WARN, INFO = "PASS", "FAIL", "WARN", "INFO"


# ---- Small helpers ------------------------------------------------------------------

def r2(value: Decimal) -> Decimal:
    """2 decimals, halves away from zero (PostgreSQL's round(x, 2))."""
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def dec(value: Any) -> Decimal | None:
    return None if value is None else D(str(value))


def same(a: Any, b: Any, tolerance: Decimal = TOLERANCE) -> bool:
    if a is None or b is None:
        return a is None and b is None
    return abs(dec(a) - dec(b)) <= tolerance


def n(value: Any) -> str:
    """1234567.5 -> '1,234,567.50' for the report."""
    return "-" if value is None else f"{dec(value):,.2f}"


def examples(items: list[Any], count: int = 3) -> str:
    shown = "; ".join(str(i) for i in items[:count])
    more = f" (and {len(items) - count} more)" if len(items) > count else ""
    return f" e.g. {shown}{more}" if items else ""


def error_of(response: httpx.Response) -> str | None:
    try:
        return response.json().get("error")
    except (ValueError, AttributeError):
        return None


def parse_utc(text: str | None) -> datetime | None:
    return None if text is None else datetime.fromisoformat(text.replace("Z", "+00:00"))


def sha256_hex(text: str) -> str:
    """What Redis must hold instead of a sign-in token."""
    return hashlib.sha256(text.encode()).hexdigest()


def authenticator_code(secret: str, step: int) -> str:
    """The 6-digit code an authenticator app shows for a 30-second step
    (RFC 6238 / RFC 4226), written here apart from app/totp.py."""
    key = base64.b32decode(secret + "=" * (-len(secret) % 8))
    mac = hmac.new(key, step.to_bytes(8, "big"), hashlib.sha1).digest()
    offset = mac[-1] & 15
    return f"{(int.from_bytes(mac[offset:offset + 4], 'big') & 0x7FFFFFFF) % 1_000_000:06d}"


# ---- Report period rows, built independently ---------------------------------------
# Built backwards from the end (app/calculations.py builds them forwards).

def buckets(period: str, now: datetime) -> list[tuple[str, datetime, datetime]]:
    midnight = datetime(now.year, now.month, now.day)
    day = timedelta(days=1)
    if period == "today":
        return [("Today", midnight, midnight + day)]
    if period == "weekly":
        return [(f"Day {7 - back}", midnight - back * day, midnight - back * day + day) for back in range(6, -1, -1)]
    if period == "monthly":
        end = midnight + day
        return [(f"Week {4 - back}", end - (back + 1) * 7 * day, end - back * 7 * day) for back in range(3, -1, -1)]
    if period == "yearly":
        months = []
        year, month = now.year, now.month
        for _ in range(12):
            months.append((year, month))
            year, month = (year, month - 1) if month > 1 else (year - 1, 12)
        months.reverse()
        rows = []
        for i, (y, m) in enumerate(months, start=1):
            ny, nm = (y, m + 1) if m < 12 else (y + 1, 1)
            rows.append((f"Month {i}", datetime(y, m, 1), datetime(ny, nm, 1)))
        return rows
    raise ValueError(period)


# ---- The report ----------------------------------------------------------------------

@dataclass
class Result:
    id: str
    title: str
    status: str
    detail: str


class Report:
    SECTIONS = {
        "A": "A. Data integrity: every table, checked against the others",
        "B": "B. The API's figures, recomputed independently from the raw rows",
        "C": "C. Changes, security and Redis (on a temporary owner, removed afterwards)",
    }

    def __init__(self) -> None:
        self.results: list[Result] = []
        self.facts: list[str] = []

    def add(self, id: str, title: str, status: str, detail: str) -> None:
        self.results.append(Result(id, title, status, detail))
        print(f"  {status:4}  {id:4} {title}")

    def check(self, id: str, title: str, ok: bool, detail: str, *, otherwise: str = FAIL) -> None:
        self.add(id, title, PASS if ok else otherwise, detail)

    def counts(self) -> dict[str, int]:
        return {s: sum(1 for r in self.results if r.status == s) for s in (PASS, FAIL, WARN, INFO)}

    def markdown(self) -> str:
        c = self.counts()
        lines = [
            "# Audit results",
            "",
            "Written by `python -m audit`; see AUDIT_REPORT.md for what these mean.",
            "",
            *[f"- {fact}" for fact in self.facts],
            f"- **{c[PASS]} passed, {c[FAIL]} failed, {c[WARN]} warnings, {c[INFO]} for information.**",
            "",
            "PASS: correct. FAIL: wrong (a bug or bad data). WARN: not a calculation error, but worth fixing "
            "or knowing. INFO: a figure for reference.",
        ]
        for key, heading in self.SECTIONS.items():
            rows = [r for r in self.results if r.id.startswith(key)]
            if not rows:
                continue
            lines += ["", f"## {heading}", "", "| # | Check | Result | Details |", "|---|---|---|---|"]
            for r in rows:
                detail = r.detail.replace("|", "\\|").replace("\n", "<br>")
                lines.append(f"| {r.id} | {r.title} | **{r.status}** | {detail} |")
        return "\n".join(lines) + "\n"


# ---- A. Data integrity -----------------------------------------------------------------

async def section_a(rep: Report, con: asyncpg.Connection, now: datetime) -> None:
    print("\nA. Data integrity")
    products = {r["product_id"]: r for r in await con.fetch("SELECT product_id, name, current_price FROM fuel_products")}
    tanks = {r["tank_id"]: r for r in await con.fetch(
        "SELECT tank_id, station_id, product_id, capacity_liters, low_stock_threshold, current_volume FROM tanks")}
    nozzles = {r["nozzle_id"]: r for r in await con.fetch(
        """SELECT n.nozzle_id, n.tank_id, p.station_id FROM nozzles n JOIN pumps p ON p.pump_id = n.pump_id""")}
    stations = await con.fetch("SELECT id, owner_id, no_of_nozzles FROM stations")
    sales = await con.fetch(
        "SELECT sale_id, station_id, nozzle_id, shift_id, liters, unit_price, total_amount, sale_time, status FROM sales")
    completed = [s for s in sales if s["status"] == "completed"]
    payments = await con.fetch("SELECT sale_id, payment_method, amount FROM payments")
    deliveries = await con.fetch(
        "SELECT delivery_id, tank_id, liters_delivered, cost_per_liter, delivery_date, purchase_order_id FROM deliveries")
    adjustments = await con.fetch("SELECT adjustment_id, tank_id, adjustment_liters FROM stock_adjustments")
    ledger = await con.fetch(
        "SELECT ledger_id, tank_id, change_liters, reference_type, reference_id, recorded_at FROM stock_ledger")
    orders = await con.fetch(
        "SELECT purchase_order_id, station_id, tank_id, po_number, liters_ordered, status, ordered_at FROM purchase_orders")
    shifts = {r["shift_id"]: r for r in await con.fetch(
        "SELECT shift_id, station_id, start_time, end_time, status, opening_cash, closing_cash FROM shifts")}
    readings = await con.fetch("SELECT shift_id, nozzle_id, opening_reading, closing_reading FROM nozzle_readings")
    dips = await con.fetch("SELECT tank_id, reading_liters, reading_time FROM tank_readings")
    prices = await con.fetch("SELECT product_id, price, effective_from, effective_to FROM price_history")
    vehicles = await con.fetch(
        "SELECT id, station_id, nozzle_id, fuel_type, liters, amount, status, created_at FROM vehicle_transactions")
    users = await con.fetch("SELECT user_id, password_hash FROM users")
    employees = await con.fetch("SELECT employee_id, owner_id, station_id FROM employees")
    rep.facts.append(
        f"Data audited: {len(sales):,} sales, {len(payments):,} payments, {len(deliveries):,} deliveries, "
        f"{len(ledger):,} stock-ledger rows, {len(tanks)} tanks, {len(nozzles)} nozzles, {len(shifts)} shifts, "
        f"{len(orders)} purchase orders, {len(stations)} stations."
    )

    def product_of_sale(s) -> int:
        return tanks[nozzles[s["nozzle_id"]]["tank_id"]]["product_id"]

    # A1 -- sale totals
    bad = [f"sale {s['sale_id']}: {s['liters']} L x {s['unit_price']} = {r2(s['liters'] * s['unit_price'])}, "
           f"stored {s['total_amount']}" for s in sales if r2(s["liters"] * s["unit_price"]) != s["total_amount"]]
    rep.check("A1", "Every sale's total = litres x price per litre, to the paisa", not bad,
              f"{len(sales):,} sales recomputed in Python; {len(bad)} differ.{examples(bad)}")

    # A2 -- each sale's price against the price list in effect at the time
    price_rows = defaultdict(list)
    for p in prices:
        price_rows[p["product_id"]].append(p)
    no_price, wrong_price, overlap = [], [], []
    for s in sales:
        live = [p for p in price_rows[product_of_sale(s)]
                if p["effective_from"] <= s["sale_time"] and (p["effective_to"] is None or s["sale_time"] < p["effective_to"])]
        if not live:
            no_price.append(s)
        elif len(live) > 1:
            overlap.append(s["sale_id"])
        elif live[0]["price"] != s["unit_price"]:
            wrong_price.append(f"sale {s['sale_id']} at {s['unit_price']}, list price {live[0]['price']}")
    first_listed = min((p["effective_from"] for p in prices), default=None)
    detail = (f"{len(sales) - len(no_price):,} sales have a price in effect; {len(wrong_price)} of them were charged "
              f"a different price.{examples(wrong_price)}")
    if overlap:
        detail += f" {len(overlap)} sales fall where two prices overlap."
    if no_price:
        oldest = min(s["sale_time"] for s in no_price)
        newest = max(s["sale_time"] for s in no_price)
        listed = f"the price list's first entry ({first_listed:%d %b %Y %H:%M})" if first_listed else "any price list entry"
        detail += (f" {len(no_price):,} sales ({oldest:%d %b %Y} to {newest:%d %b %Y}) fall outside {listed}, "
                   f"so their price can't be checked against it.")
    status = FAIL if wrong_price or overlap else WARN if no_price else PASS
    rep.add("A2", "Every sale was charged the price on the price list at the time", status, detail)

    # A3 -- payments
    paid: dict[int, Decimal] = defaultdict(lambda: ZERO)
    for p in payments:
        paid[p["sale_id"]] += p["amount"]
    unpaid = [s["sale_id"] for s in completed if s["sale_id"] not in paid]
    wrong = [f"sale {s['sale_id']}: total {s['total_amount']}, paid {paid[s['sale_id']]}"
             for s in completed if s["sale_id"] in paid and paid[s["sale_id"]] != s["total_amount"]]
    voided_paid = [s["sale_id"] for s in sales if s["status"] == "voided" and s["sale_id"] in paid]
    rep.check("A3", "Every completed sale is paid exactly its total (no more, no less)",
              not unpaid and not wrong and not voided_paid,
              f"{len(completed):,} completed sales: {len(unpaid)} unpaid, {len(wrong)} paid a different amount, "
              f"{len(voided_paid)} voided sales with a payment.{examples(wrong or unpaid)}")

    # A4 -- the stock ledger records every movement exactly once
    expected: dict[tuple[str, int], tuple[int, Decimal]] = {}
    for d in deliveries:
        expected[("delivery", d["delivery_id"])] = (d["tank_id"], d["liters_delivered"])
    for s in completed:
        expected[("sale", s["sale_id"])] = (nozzles[s["nozzle_id"]]["tank_id"], -s["liters"])
    for a in adjustments:
        expected[("adjustment", a["adjustment_id"])] = (a["tank_id"], a["adjustment_liters"])
    actual: dict[tuple[str, int], list] = defaultdict(list)
    for row in ledger:
        actual[(row["reference_type"], row["reference_id"])].append(row)
    missing = [k for k in expected if k not in actual]
    duplicated = [k for k, rows in actual.items() if len(rows) > 1]
    orphans = [k for k in actual if k not in expected]
    mismatched = [f"{k[0]} {k[1]}: ledger {rows[0]['change_liters']} L on tank {rows[0]['tank_id']}, "
                  f"expected {expected[k][1]} L on tank {expected[k][0]}"
                  for k, rows in actual.items()
                  if k in expected and (rows[0]["tank_id"], rows[0]["change_liters"]) != expected[k]]
    rep.check("A4", "The stock ledger has each delivery (+), sale (-) and adjustment once, with the right litres",
              not (missing or duplicated or orphans or mismatched),
              f"{len(expected):,} movements expected, {len(ledger):,} ledger rows: {len(missing)} missing, "
              f"{len(duplicated)} recorded twice, {len(orphans)} with nothing behind them, {len(mismatched)} "
              f"with the wrong litres or tank.{examples(mismatched or missing or orphans)}")

    # A5/A6 -- tank levels against the ledger
    by_tank: dict[int, list] = defaultdict(list)
    for row in ledger:
        by_tank[row["tank_id"]].append(row)
    not_full_start, impossible, out_of_bounds, untraced = [], [], [], []
    for tank_id, t in tanks.items():
        rows = by_tank.get(tank_id, [])
        if not rows:
            untraced.append(tank_id)
            continue
        net = sum((r["change_liters"] for r in rows), ZERO)
        opening = t["current_volume"] - net  # what the tank must have held before the first movement
        if not ZERO <= opening <= t["capacity_liters"]:
            impossible.append(f"tank {tank_id}: holds {t['current_volume']}, ledger net {net} -> started at {opening}")
            continue
        if opening != t["capacity_liters"]:
            not_full_start.append(f"tank {tank_id} started at {opening} of {t['capacity_liters']}")
        # Walk the ledger in time order (deliveries first at the same moment).
        level = opening
        lowest = highest = level
        for r in sorted(rows, key=lambda r: (r["recorded_at"], -r["change_liters"], r["ledger_id"])):
            level += r["change_liters"]
            lowest, highest = min(lowest, level), max(highest, level)
        if lowest < 0 or highest > t["capacity_liters"]:
            out_of_bounds.append(f"tank {tank_id}: ranged {lowest} to {highest} L (capacity {t['capacity_liters']})")
    traced = len(tanks) - len(untraced)
    detail = (f"{traced} tanks with movements: current level - ledger total gives the opening stock; "
              f"{len(impossible)} give an impossible opening (below 0 or above capacity).{examples(impossible)}")
    if not_full_start:
        detail += f" {len(not_full_start)} didn't start full.{examples(not_full_start)}"
    if untraced:
        detail += (f" {len(untraced)} tanks have no movements yet (tanks added through the app start empty "
                   f"until a delivery is recorded).")
    rep.check("A5", "Each tank's level = its opening stock + every ledger movement", not impossible, detail)
    rep.check("A6", "Replaying the ledger, no tank ever went below 0 or above its capacity", not out_of_bounds,
              f"{traced} tanks replayed movement by movement.{examples(out_of_bounds)}")

    # A7 -- tank bounds
    bad = [f"tank {i}: {t['current_volume']} L, threshold {t['low_stock_threshold']}, capacity {t['capacity_liters']}"
           for i, t in tanks.items()
           if not (ZERO <= t["current_volume"] <= t["capacity_liters"]
                   and ZERO <= t["low_stock_threshold"] <= t["capacity_liters"] and t["capacity_liters"] > 0)]
    rep.check("A7", "Every tank: 0 <= level <= capacity and 0 <= threshold <= capacity", not bad,
              f"{len(tanks)} tanks.{examples(bad)}")

    # A8 -- records point at the same station
    problems = []
    for s in sales:
        if s["station_id"] != nozzles[s["nozzle_id"]]["station_id"]:
            problems.append(f"sale {s['sale_id']} is filed under another station than its nozzle")
        if s["shift_id"] is not None and shifts[s["shift_id"]]["station_id"] != s["station_id"]:
            problems.append(f"sale {s['sale_id']} is in another station's shift")
    for nid, nz in nozzles.items():
        if tanks[nz["tank_id"]]["station_id"] != nz["station_id"]:
            problems.append(f"nozzle {nid} draws from another station's tank")
    for o in orders:
        if tanks[o["tank_id"]]["station_id"] != o["station_id"]:
            problems.append(f"order {o['po_number']} is for another station's tank")
    station_owner = {s["id"]: s["owner_id"] for s in stations}
    for e in employees:
        if e["station_id"] is not None and station_owner.get(e["station_id"]) != e["owner_id"]:
            problems.append(f"employee {e['employee_id']} works at a station their owner doesn't own")
    for v in vehicles:
        if v["nozzle_id"] is not None:
            nz = nozzles[v["nozzle_id"]]
            grade = products[tanks[nz["tank_id"]]["product_id"]]["name"]
            if nz["station_id"] != v["station_id"] or grade != v["fuel_type"]:
                problems.append(f"vehicle entry {v['id']} doesn't match its nozzle's station or fuel")
    rep.check("A8", "Sales, nozzles, orders, staff and vehicle entries all belong to one consistent station",
              not problems, f"{len(sales) + len(nozzles) + len(orders) + len(employees) + len(vehicles):,} records "
              f"checked.{examples(problems)}")

    # A9/A10 -- nozzle meters
    sold_by_nozzle: dict[int, list] = defaultdict(list)
    for s in completed:
        sold_by_nozzle[s["nozzle_id"]].append((s["sale_time"], s["liters"]))
    index = {}
    for nid, items in sold_by_nozzle.items():
        items.sort(key=lambda x: x[0])
        prefix = [ZERO]
        for _, litres in items:
            prefix.append(prefix[-1] + litres)
        index[nid] = ([t for t, _ in items], prefix)

    def sold(nozzle_id: int, start: datetime, end: datetime | None) -> Decimal:
        times, prefix = index.get(nozzle_id, ([], [ZERO]))
        hi = len(times) if end is None else bisect_left(times, end)
        return prefix[hi] - prefix[bisect_left(times, start)]

    meter_bad, closed = [], 0
    for r in readings:
        sh = shifts[r["shift_id"]]
        if r["closing_reading"] is None:
            if sh["status"] == "closed":
                meter_bad.append(f"shift {sh['shift_id']} is closed but nozzle {r['nozzle_id']} has no closing reading")
            continue
        closed += 1
        dispensed = r["closing_reading"] - r["opening_reading"]
        expected_litres = sold(r["nozzle_id"], sh["start_time"], sh["end_time"])
        if dispensed != expected_litres:
            meter_bad.append(f"shift {sh['shift_id']} nozzle {r['nozzle_id']}: meter {dispensed} L, sales {expected_litres} L")
    rep.check("A9", "Each shift's meter movement (closing - opening) = the litres its sales record", not meter_bad,
              f"{closed:,} closed shift-nozzle readings compared with the sales in each shift.{examples(meter_bad)}")

    jumps, pairs = [], 0
    by_nozzle: dict[int, list] = defaultdict(list)
    for r in readings:
        by_nozzle[r["nozzle_id"]].append((shifts[r["shift_id"]], r))
    for nid, items in by_nozzle.items():
        items.sort(key=lambda x: x[0]["start_time"])
        for (prev_shift, prev), (next_shift, nxt) in zip(items, items[1:]):
            if prev["closing_reading"] is None:
                continue
            pairs += 1
            between = sold(nid, prev_shift["end_time"], next_shift["start_time"])
            if nxt["opening_reading"] != prev["closing_reading"] + between:
                jumps.append(f"nozzle {nid}: closed at {prev['closing_reading']}, next opened at {nxt['opening_reading']}")
    rep.check("A10", "Meters never jump: each shift opens where the last one closed (plus any sales between)",
              not jumps, f"{pairs:,} consecutive shift pairs.{examples(jumps)}")

    # A11 -- shift cash
    method_paid: dict[int, Decimal] = defaultdict(lambda: ZERO)
    for p in payments:
        if p["payment_method"] == "Cash":
            method_paid[p["sale_id"]] += p["amount"]
    cash_by_shift: dict[int, Decimal] = defaultdict(lambda: ZERO)
    for s in completed:
        if s["shift_id"] is not None:
            cash_by_shift[s["shift_id"]] += method_paid[s["sale_id"]]
    cash_bad = []
    for sid, sh in shifts.items():
        if sh["status"] == "closed":
            want = sh["opening_cash"] + cash_by_shift[sid]
            if sh["closing_cash"] != want:
                cash_bad.append(f"shift {sid}: closing {sh['closing_cash']}, opening + cash sales = {want}")
        elif sh["closing_cash"] is not None:
            cash_bad.append(f"open shift {sid} already has closing cash")
    rep.check("A11", "Each closed shift's closing cash = opening float + its cash sales", not cash_bad,
              f"{len(shifts)} shifts.{examples(cash_bad)}")

    # A12 -- sales filed under the right shift
    station_shifts: dict[int, list] = defaultdict(list)
    for sh in shifts.values():
        station_shifts[sh["station_id"]].append(sh)
    misfiled, unfiled = [], []
    for s in completed:
        if s["shift_id"] is not None:
            sh = shifts[s["shift_id"]]
            if not (sh["start_time"] <= s["sale_time"] and (sh["end_time"] is None or s["sale_time"] < sh["end_time"])):
                misfiled.append(f"sale {s['sale_id']} at {s['sale_time']:%d %b %H:%M} is outside shift {sh['shift_id']}")
        elif any(sh["start_time"] <= s["sale_time"] and (sh["end_time"] is None or s["sale_time"] < sh["end_time"])
                 for sh in station_shifts[s["station_id"]]):
            unfiled.append(s["sale_id"])
    rep.check("A12", "Every sale made during a shift is filed under that shift", not misfiled and not unfiled,
              f"{len(completed):,} sales: {len(misfiled)} outside their shift, {len(unfiled)} made during a shift "
              f"but not filed under it.{examples(misfiled)}")

    # A13 -- pending orders fit their tank
    pending: dict[int, Decimal] = defaultdict(lambda: ZERO)
    for o in orders:
        if o["status"] == "pending":
            pending[o["tank_id"]] += o["liters_ordered"]
    too_much = [f"tank {i}: {pending[i]} L on order, {t['capacity_liters'] - t['current_volume']} L of space"
                for i, t in tanks.items() if pending[i] > t["capacity_liters"] - t["current_volume"]]
    rep.check("A13", "Litres on order never exceed a tank's space left", not too_much,
              f"{sum(1 for o in orders if o['status'] == 'pending')} pending orders on "
              f"{sum(1 for i in tanks if pending[i] > 0)} tanks.{examples(too_much)}")

    # A14 -- PO numbers
    numbers = [o["po_number"] for o in orders]
    malformed = [x for x in numbers if not re.fullmatch(r"PO-\d{4}-\d{4,}", x or "")]
    repeated = sorted({x for x in numbers if numbers.count(x) > 1})
    rep.check("A14", "PO numbers are unique and look like PO-<year>-<number>", not malformed and not repeated,
              f"{len(numbers)} orders: {len(malformed)} malformed, {len(repeated)} used twice."
              f"{examples(malformed + repeated)}")

    # A15 -- delivered orders and their deliveries
    by_order: dict[int, list] = defaultdict(list)
    for d in deliveries:
        if d["purchase_order_id"] is not None:
            by_order[d["purchase_order_id"]].append(d)
    link_bad = []
    for o in orders:
        linked = by_order.get(o["purchase_order_id"], [])
        if o["status"] == "delivered":
            if len(linked) != 1:
                link_bad.append(f"{o['po_number']} is delivered but has {len(linked)} deliveries")
            elif (linked[0]["tank_id"], linked[0]["liters_delivered"]) != (o["tank_id"], o["liters_ordered"]):
                link_bad.append(f"{o['po_number']}: ordered {o['liters_ordered']} L, delivered "
                                f"{linked[0]['liters_delivered']} L")
        elif linked:
            link_bad.append(f"{o['po_number']} is {o['status']} but has a delivery")
    rep.check("A15", "Each delivered order has one delivery of exactly what was ordered, into the same tank",
              not link_bad, f"{sum(1 for o in orders if o['status'] == 'delivered')} delivered orders."
              f"{examples(link_bad)}")

    # A16 -- buying below the selling price
    at_loss = [f"delivery {d['delivery_id']} at {d['cost_per_liter']}/L"
               for d in deliveries if d["cost_per_liter"] >= products[tanks[d["tank_id"]]["product_id"]]["current_price"]]
    costs = [d["cost_per_liter"] / products[tanks[d["tank_id"]]["product_id"]]["current_price"] for d in deliveries]
    span = f" Cost is {min(costs) * 100:.1f}% to {max(costs) * 100:.1f}% of the selling price." if costs else ""
    rep.check("A16", "Fuel is bought for less than it sells for", not at_loss,
              f"{len(deliveries):,} deliveries; {len(at_loss)} cost as much as the selling price or more.{span}"
              f"{examples(at_loss)}", otherwise=WARN)

    # A17 -- vehicle log amounts
    price_of = {p["name"]: p["current_price"] for p in products.values()}
    v_bad = []
    for v in vehicles:
        if v["status"] == "completed":
            want = r2(v["liters"] * price_of[v["fuel_type"]]) if v["fuel_type"] in price_of and v["liters"] else None
            if want is None or v["amount"] != want:
                v_bad.append(f"entry {v['id']}: {v['liters']} L {v['fuel_type']}, amount {v['amount']}, expected {want}")
    rep.check("A17", "Each completed vehicle-log entry's amount = litres x the grade's price", not v_bad,
              f"{sum(1 for v in vehicles if v['status'] == 'completed')} completed entries.{examples(v_bad)}")

    # A18 -- nothing in the future
    slack = now + timedelta(minutes=1)
    future = []
    for table, column in [("sales", "sale_time"), ("payments", "paid_at"), ("deliveries", "delivery_date"),
                          ("stock_ledger", "recorded_at"), ("purchase_orders", "ordered_at"),
                          ("shifts", "start_time"), ("tank_readings", "reading_time"),
                          ("vehicle_transactions", "created_at"), ("audit_log", "action_time"),
                          ("stock_adjustments", "adjusted_at")]:
        count = await con.fetchval(f"SELECT count(*) FROM {table} WHERE {column} > $1", slack)
        if count:
            future.append(f"{table}.{column}: {count}")
    rep.check("A18", "No record is dated in the future", not future,
              f"10 timestamp columns compared with the database's current time ({now:%d %b %Y %H:%M}).{examples(future)}")

    # A19 -- passwords
    weak = [u["user_id"] for u in users if not (u["password_hash"] or "").startswith("$2")
            or len(u["password_hash"]) != 60]
    rep.check("A19", "Every password is stored as a bcrypt hash, never as typed", not weak,
              f"{len(users)} accounts; {len(weak)} without a bcrypt hash.{examples(weak)}")

    # A20 -- stored nozzle counts
    count_at: dict[int, int] = defaultdict(int)
    for nz in nozzles.values():
        count_at[nz["station_id"]] += 1
    stale = [f"station {s['id']}: stores {s['no_of_nozzles']}, has {count_at[s['id']]}"
             for s in stations if (s["no_of_nozzles"] or 0) != count_at[s["id"]]]
    rep.check("A20", "stations.no_of_nozzles matches the nozzles the station has", not stale,
              f"{len(stations)} stations.{examples(stale)}", otherwise=WARN)

    # A21 -- current prices
    open_rows: dict[int, list] = defaultdict(list)
    for p in prices:
        if p["effective_to"] is None:
            open_rows[p["product_id"]].append(p["price"])
    price_bad = [f"{p['name']}: current {p['current_price']}, price list {open_rows[pid]}"
                 for pid, p in products.items() if open_rows[pid] != [p["current_price"]]]
    rep.check("A21", "Each grade's current price = its one open price-list entry", not price_bad,
              ", ".join(f"{p['name']} {p['current_price']}/L" for p in products.values()) + "." + examples(price_bad))

    # A22 -- tank dips against the book stock
    suffix: dict[int, tuple[list, list]] = {}
    for tank_id, rows in by_tank.items():
        rows = sorted(rows, key=lambda r: r["recorded_at"])
        totals = [ZERO]
        for r in reversed(rows):
            totals.append(totals[-1] + r["change_liters"])
        suffix[tank_id] = ([r["recorded_at"] for r in rows], list(reversed(totals)))
    variances, big = [], []
    for dip in dips:
        times, after = suffix.get(dip["tank_id"], ([], [ZERO]))
        later = after[bisect_left(times, dip["reading_time"] + timedelta(microseconds=1))]
        book = tanks[dip["tank_id"]]["current_volume"] - later  # what the records say it held then
        variance = dip["reading_liters"] - book
        variances.append(abs(variance))
        if abs(variance) > tanks[dip["tank_id"]]["capacity_liters"] / 100:
            big.append(f"tank {dip['tank_id']} on {dip['reading_time']:%d %b}: dipped {dip['reading_liters']}, "
                       f"book {book}")
    detail = (f"{len(dips)} dips; the largest gap between a dip and the book stock is {n(max(variances))} L, "
              f"the average {n(sum(variances) / len(variances))} L." if variances else "No dips recorded.")
    rep.check("A22", "Measured tank dips agree with the book stock (within 1% of capacity)", not big,
              detail + examples(big), otherwise=WARN)

    # A23 -- every foreign key has an index that starts with its column(s), so
    # finding (or checking for) a parent's rows doesn't read the whole table
    keys = await con.fetch(
        """SELECT c.conrelid::regclass::text AS tbl, pg_get_constraintdef(c.oid) AS def,
                  EXISTS (SELECT 1 FROM pg_index i
                          WHERE i.indrelid = c.conrelid
                            AND (i.indkey::int2[])[0:array_length(c.conkey, 1) - 1] = c.conkey) AS indexed
           FROM pg_constraint c
           WHERE c.contype = 'f' AND c.connamespace = 'public'::regnamespace
           ORDER BY 1, 2""")
    unindexed = [f"{k['tbl']} {k['def'].split(' REFERENCES')[0]}" for k in keys if not k["indexed"]]
    rep.check("A23", "Every foreign key has an index (lookups and deletes don't read the whole table)",
              not unindexed, f"{len(keys)} foreign keys; {len(unindexed)} without an index.{examples(unindexed)}",
              otherwise=WARN)

    await check_database_rules(rep, con)


async def check_database_rules(rep: Report, con: asyncpg.Connection) -> None:
    """A24: the database itself refuses broken rows (migration 006). Each bad
    row is tried inside a transaction that is always rolled back, so nothing
    is kept, and each must be refused by its own rule, named in the error."""
    a = await con.fetchrow(
        """SELECT n.nozzle_id, n.pump_id, n.tank_id, p.station_id FROM nozzles n
           JOIN pumps p ON p.pump_id = n.pump_id ORDER BY n.nozzle_id LIMIT 1""")
    b = await con.fetchrow(
        """SELECT t.tank_id, t.station_id FROM tanks t WHERE t.station_id <> $1 ORDER BY t.tank_id LIMIT 1""",
        a["station_id"]) if a else None
    ledger = await con.fetchrow("SELECT reference_type, reference_id FROM stock_ledger LIMIT 1")
    open_price = await con.fetchrow("SELECT product_id FROM price_history WHERE effective_to IS NULL LIMIT 1")
    staff = await con.fetchval("SELECT employee_id FROM employees LIMIT 1")
    person = await con.fetchrow("SELECT owner_id, cnic FROM employees WHERE cnic IS NOT NULL LIMIT 1")

    # (what, SQL, args, the rule that must refuse it: a constraint name or words of the trigger's message)
    tries: list[tuple[str, str, tuple, str]] = []
    if a:
        tries += [
            ("a log entry for the fuel \"Petrool\"",
             "INSERT INTO vehicle_transactions (station_id, fuel_type, status) VALUES ($1, 'Petrool', 'pending')",
             (a["station_id"],), "vehicle_transactions_fuel_type_fkey"),
            ("a log entry for a \"truck\"",
             "INSERT INTO vehicle_transactions (station_id, fuel_type, status, vehicle_type) "
             "VALUES ($1, 'Petrol', 'pending', 'truck')", (a["station_id"],), "vehicle_transactions_vehicle_type_check"),
            ("a delivery that takes fuel out",
             "INSERT INTO stock_ledger (tank_id, change_liters, reference_type, reference_id) "
             "VALUES ($1, -5, 'delivery', -1)", (a["tank_id"],), "stock_ledger_direction_check"),
        ]
        if staff:
            tries.append(("a stock correction of 0 litres",
                          "INSERT INTO stock_adjustments (tank_id, adjusted_by, adjustment_liters, reason) "
                          "VALUES ($1, $2, 0, 'audit')", (a["tank_id"], staff), "stock_adjustments_not_zero"))
    if ledger:
        tries.append(("the same sale or delivery in the ledger twice",
                      "INSERT INTO stock_ledger (tank_id, change_liters, reference_type, reference_id) "
                      "SELECT tank_id, change_liters, reference_type, reference_id FROM stock_ledger "
                      "WHERE reference_type = $1 AND reference_id = $2", (ledger["reference_type"], ledger["reference_id"]),
                      "stock_ledger_one_row_per_source"))
    if person:
        tries.append(("the same person (CNIC) twice for one owner",
                      "INSERT INTO employees (owner_id, full_name, position, cnic) VALUES ($1, 'Audit', 'Attendant', $2)",
                      (person["owner_id"], person["cnic"]), "employees_owner_cnic_key"))
    if open_price:
        tries.append(("a second current price for one grade",
                      "INSERT INTO price_history (product_id, price, effective_from) VALUES ($1, 1, localtimestamp)",
                      (open_price["product_id"],), "price_history_one_open_per_product"))
    if a and b:
        tries += [
            ("a sale filed under another station than its nozzle's",
             "INSERT INTO sales (station_id, nozzle_id, liters, unit_price, total_amount) VALUES ($1, $2, 1, 1, 1)",
             (b["station_id"], a["nozzle_id"]), "at another station"),
            ("an order for another station's tank",
             "INSERT INTO purchase_orders (station_id, tank_id, po_number, liters_ordered) "
             "VALUES ($1, $2, 'PO-2099-99999', 1)", (a["station_id"], b["tank_id"]), "at another station"),
            ("a nozzle drawing from another station's tank",
             "INSERT INTO nozzles (pump_id, tank_id, nozzle_number) VALUES ($1, $2, 99)",
             (a["pump_id"], b["tank_id"]), "at another station"),
        ]

    let_in, wrong_rule = [], []
    outer = con.transaction()
    await outer.start()
    try:
        for what, sql, args, rule in tries:
            try:
                async with con.transaction():  # a savepoint: a refusal undoes only this try
                    await con.execute(sql, *args)
                let_in.append(what)
            except asyncpg.IntegrityConstraintViolationError as error:
                if rule not in (error.constraint_name or "") and rule not in str(error):
                    wrong_rule.append(f"{what}: refused by {error.constraint_name or error}, not {rule}")
    finally:
        await outer.rollback()  # nothing tried here is ever kept
    rep.check("A24", "The database itself refuses broken rows (wrong fuel, double-counted stock, another station's "
                     "nozzle or tank...)", not let_in and not wrong_rule,
              f"{len(tries)} kinds of broken row tried (and rolled back); {len(tries) - len(let_in) - len(wrong_rule)} "
              f"refused by their own rule.{examples(let_in + wrong_rule, 9)}")


# ---- B. The API's figures -----------------------------------------------------------------

SALES_SQL = """
    SELECT s.nozzle_id, s.sale_time, s.liters, s.total_amount, fp.name AS grade
    FROM sales s
    JOIN nozzles n ON n.nozzle_id = s.nozzle_id
    JOIN tanks t ON t.tank_id = n.tank_id
    JOIN fuel_products fp ON fp.product_id = t.product_id
    WHERE s.station_id = $1 AND s.status = 'completed'"""


class Problems:
    """Problems found for one check across every station."""

    def __init__(self) -> None:
        self.items: list[str] = []
        self.compared = 0

    def add(self, text: str) -> None:
        self.items.append(text)


async def section_b(rep: Report, con, redis: Redis, http: httpx.AsyncClient, args, utc_offset: timedelta) -> None:
    print("\nB. The API's figures")

    def utc(local: datetime | None) -> datetime | None:
        return None if local is None else (local - utc_offset).replace(tzinfo=timezone.utc)

    r = await http.post("/auth/login", json={"email": args.email, "password": args.password})
    if r.status_code != 200:
        rep.add("B0", f"Sign in as {args.email}", FAIL, f"{r.status_code}: {error_of(r)}. Part B was skipped.")
        return
    token = r.json()["token"]
    auth = {"Authorization": f"Bearer {token}"}
    try:
        owner = r.json()["owner"]
        owner_id = int(owner["id"])
        me = (await http.get("/me", headers=auth)).json()
        row = await con.fetchrow("SELECT full_name, email, two_step_enabled, created_at::date AS since FROM users "
                                 "WHERE user_id = $1", owner_id)
        rep.check("B1", "/me is the signed-in owner's own record",
                  me == {"id": str(owner_id), "name": row["full_name"], "email": row["email"],
                         "since": row["since"].isoformat(), "twoStep": row["two_step_enabled"]},
                  f"API {me}; database {dict(row)}.")

        api_stations = (await http.get("/stations", headers=auth)).json()
        db_stations = await con.fetch(
            "SELECT id, name, address, status FROM stations WHERE owner_id = $1 ORDER BY id", owner_id)
        want = [{"id": str(s["id"]), "name": s["name"], "location": s["address"] or "", "status": s["status"]}
                for s in db_stations]
        got = [{k: s[k] for k in ("id", "name", "location", "status")} for s in api_stations]
        rep.check("B2", "/stations lists exactly the owner's stations", got == want,
                  f"{len(want)} stations: " + ", ".join(f"{s['id']} {s['name']}" for s in want) + ".")

        products = {r["name"]: r["current_price"] for r in await con.fetch("SELECT name, current_price FROM fuel_products")}
        checks = {k: Problems() for k in ("B3", "B4", "B5", "B6", "B7", "B8", "B9", "B10", "B12")}
        app_prices_total = {"api": ZERO, "app": ZERO}
        margins: list[str] = []
        tank_notes: list[str] = []
        sales_notes: list[str] = []

        for station in api_stations:
            sid = int(station["id"])
            now = await con.fetchval("SELECT localtimestamp")
            rows = await con.fetch(SALES_SQL, sid)

            # B3 -- every period's rows, figure by figure
            api_sales: dict[str, list] = {}
            for period in PERIODS:
                await redis.delete(f"sales:v2:{sid}:{period}")  # make the API compute it afresh
                resp = await http.get(f"/stations/{sid}/sales", params={"period": period}, headers=auth)
                api_rows = resp.json()
                api_sales[period] = api_rows
                cached = (await http.get(f"/stations/{sid}/sales", params={"period": period}, headers=auth)).json()
                if cached != api_rows:
                    checks["B12"].add(f"station {sid} {period}: the cached reply differs from the fresh one")
                ttl = await redis.ttl(f"sales:v2:{sid}:{period}")
                checks["B12"].compared += 1
                if not 0 < ttl <= 60:
                    checks["B12"].add(f"station {sid} {period}: cache TTL {ttl}")
                expected_rows = []
                for label, start, end in buckets(period, now):
                    sums = {g: [ZERO, ZERO] for g in GRADES}
                    for s in rows:
                        if start <= s["sale_time"] < end:
                            sums[s["grade"]][0] += s["liters"]
                            sums[s["grade"]][1] += s["total_amount"]
                    expected_rows.append((label, sums))
                if [a.get("label") for a in api_rows] != [label for label, _ in expected_rows]:
                    checks["B3"].add(f"station {sid} {period}: rows {[a.get('label') for a in api_rows]}")
                    continue
                for a, (label, sums) in zip(api_rows, expected_rows):
                    checks["B3"].compared += 1
                    pairs = [("petrolL", sums["Petrol"][0]), ("dieselL", sums["Diesel"][0]),
                             ("octaneL", sums["Hi-Octane"][0]), ("petrolRevenue", sums["Petrol"][1]),
                             ("dieselRevenue", sums["Diesel"][1]), ("octaneRevenue", sums["Hi-Octane"][1]),
                             ("totalRevenue", sum((v[1] for v in sums.values()), ZERO))]
                    for key, value in pairs:
                        if not same(a.get(key), value):
                            checks["B3"].add(f"station {sid} {period} {label} {key}: API {a.get(key)}, recomputed {value}")
            year_revenue = sum((dec(a["totalRevenue"]) for a in api_sales["yearly"]), ZERO)
            year_litres = sum((dec(a["petrolL"]) + dec(a["dieselL"]) + dec(a["octaneL"]) for a in api_sales["yearly"]),
                              ZERO)
            sales_notes.append(f"station {sid}: {n(year_litres)} L, PKR {n(year_revenue)} over 12 months, "
                               f"PKR {n(api_sales['today'][0]['totalRevenue'])} today")

            # B4 -- the periods nest
            keys = ("petrolL", "dieselL", "octaneL", "petrolRevenue", "dieselRevenue", "octaneRevenue", "totalRevenue")
            today, weekly, monthly = api_sales["today"][0], api_sales["weekly"], api_sales["monthly"]
            checks["B4"].compared += 1
            for key in keys:
                if not same(today[key], weekly[-1][key]):
                    checks["B4"].add(f"station {sid}: today {key} {today[key]} but weekly's last row {weekly[-1][key]}")
                week_sum = sum((dec(row[key]) for row in weekly), ZERO)
                if not same(monthly[-1][key], week_sum):
                    checks["B4"].add(f"station {sid}: monthly's last row {key} {monthly[-1][key]}, the 7 days sum to {week_sum}")

            # B5 -- the app's fixed prices against what the till took
            for row in api_sales["yearly"]:
                app_prices_total["api"] += dec(row["totalRevenue"])
                app_prices_total["app"] += (dec(row["petrolL"]) * APP_PRICES["Petrol"]
                                            + dec(row["dieselL"]) * APP_PRICES["Diesel"]
                                            + dec(row["octaneL"]) * APP_PRICES["Hi-Octane"])

            # B6 -- tanks
            db_tanks = await con.fetch(
                """SELECT t.tank_id, fp.name, t.capacity_liters, t.low_stock_threshold, t.current_volume
                   FROM tanks t JOIN fuel_products fp ON fp.product_id = t.product_id WHERE t.station_id = $1""", sid)
            pending: dict[int, Decimal] = defaultdict(lambda: ZERO)
            for o in await con.fetch(
                    "SELECT tank_id, liters_ordered FROM purchase_orders WHERE station_id = $1 AND status = 'pending'", sid):
                pending[o["tank_id"]] += o["liters_ordered"]
            ordered = sorted(db_tanks, key=lambda t: (GRADES.index(t["name"]) if t["name"] in GRADES else 9, t["tank_id"]))
            want_tanks = [{"id": str(t["tank_id"]), "stationId": str(sid), "fuelName": t["name"],
                           "capacity": t["capacity_liters"], "threshold": t["low_stock_threshold"],
                           "currentVolume": t["current_volume"], "pendingLitres": pending[t["tank_id"]]}
                          for t in ordered]
            api_tanks = (await http.get(f"/stations/{sid}/tanks", headers=auth)).json()
            checks["B6"].compared += len(want_tanks)
            if [t["id"] for t in api_tanks] != [t["id"] for t in want_tanks]:
                checks["B6"].add(f"station {sid}: tanks {[t['id'] for t in api_tanks]}, expected {[t['id'] for t in want_tanks]}")
            else:
                for a, w in zip(api_tanks, want_tanks):
                    for key, value in w.items():
                        if not (a[key] == value if isinstance(value, str) else same(a[key], value)):
                            checks["B6"].add(f"tank {w['id']} {key}: API {a[key]}, database {value}")
                    capacity, volume, threshold = w["capacity"], w["currentVolume"], w["threshold"]
                    health = ("critical" if capacity <= 0 else "healthy" if volume >= threshold
                              else "low" if volume * 2 >= threshold else "critical")
                    room = max(max(capacity - volume, ZERO) - w["pendingLitres"], ZERO)
                    tank_notes.append(f"{w['fuelName']} {n(volume)}/{n(capacity)} L ({health}, "
                                      f"{n(w['pendingLitres'])} L on order, room {n(room)} L)")
            if [t for t in station["tanks"]] != api_tanks:
                checks["B6"].add(f"station {sid}: /stations and /tanks disagree")

            # B7 -- nozzles
            last_sale: dict[int, tuple[datetime, Decimal]] = {}
            for s in rows:
                if s["nozzle_id"] not in last_sale or s["sale_time"] > last_sale[s["nozzle_id"]][0]:
                    last_sale[s["nozzle_id"]] = (s["sale_time"], s["liters"])
            db_nozzles = await con.fetch(
                """SELECT n.nozzle_id, p.pump_number, n.nozzle_number, fp.name, n.status, n.status_updated_at
                   FROM nozzles n JOIN pumps p ON p.pump_id = n.pump_id
                   JOIN tanks t ON t.tank_id = n.tank_id JOIN fuel_products fp ON fp.product_id = t.product_id
                   WHERE p.station_id = $1""", sid)
            db_nozzles = sorted(db_nozzles, key=lambda r: (r["pump_number"], r["nozzle_number"]))
            api_nozzles = (await http.get(f"/stations/{sid}/nozzles", headers=auth)).json()
            checks["B7"].compared += len(db_nozzles)
            if [x["id"] for x in api_nozzles] != [str(x["nozzle_id"]) for x in db_nozzles]:
                checks["B7"].add(f"station {sid}: nozzle list or order differs")
            else:
                for a, z in zip(api_nozzles, db_nozzles):
                    sold_at, litres = last_sale.get(z["nozzle_id"], (None, ZERO))
                    updated = sold_at if sold_at and sold_at > z["status_updated_at"] else z["status_updated_at"]
                    want = {"pumpNumber": z["pump_number"], "nozzleNumber": z["nozzle_number"], "fuelName": z["name"],
                            "status": z["status"], "litres": litres, "flowRate": ZERO, "lastUpdated": utc(updated)}
                    live = await redis.hgetall(f"nozzle-live:{z['nozzle_id']}")
                    if live:
                        want.update(status=live["status"], litres=dec(live["litres"]), flowRate=dec(live["flowRate"]),
                                    lastUpdated=parse_utc(live["updatedAt"]))
                    for key, value in want.items():
                        got = parse_utc(a[key]) if key == "lastUpdated" else a[key]
                        ok = same(got, value) if isinstance(value, Decimal) else got == value
                        if not ok:
                            checks["B7"].add(f"nozzle {z['nozzle_id']} {key}: API {a[key]}, expected {value}")
            if station["nozzles"] != api_nozzles:
                checks["B7"].add(f"station {sid}: /stations and /nozzles disagree")

            # B8 -- purchase orders
            db_orders = await con.fetch(
                """SELECT po.purchase_order_id, po.po_number, po.ordered_at, fp.name, po.tank_id, po.liters_ordered,
                          po.vehicle, po.status
                   FROM purchase_orders po JOIN tanks t ON t.tank_id = po.tank_id
                   JOIN fuel_products fp ON fp.product_id = t.product_id WHERE po.station_id = $1""", sid)
            db_orders = sorted((o for o in db_orders if o["status"] != "cancelled"),
                               key=lambda o: (o["ordered_at"], o["purchase_order_id"]), reverse=True)
            api_orders = (await http.get(f"/stations/{sid}/purchase-orders", headers=auth)).json()
            checks["B8"].compared += len(db_orders)
            if len(api_orders) != len(db_orders):
                checks["B8"].add(f"station {sid}: {len(api_orders)} orders listed, {len(db_orders)} in the database")
            for a, o in zip(api_orders, db_orders):
                want = (o["po_number"], utc(o["ordered_at"]), o["name"], str(o["tank_id"]), o["vehicle"], o["status"])
                got = (a["poNumber"], parse_utc(a["date"]), a["fuelName"], a["tankId"], a["vehicle"], a["status"])
                if got != want or not same(a["litres"], o["liters_ordered"]):
                    checks["B8"].add(f"{o['po_number']}: API {a}, database {dict(o)}")

            # B9 -- today's vehicle log
            midnight = datetime(now.year, now.month, now.day)
            db_log = await con.fetch(
                """SELECT id, vehicle_type, fuel_type, liters, status, created_at, nozzle_id, plate_number
                   FROM vehicle_transactions WHERE station_id = $1""", sid)
            db_log = sorted((v for v in db_log if v["created_at"] >= midnight),
                            key=lambda v: (v["created_at"], v["id"]), reverse=True)
            api_log = (await http.get(f"/stations/{sid}/vehicle-logs", headers=auth)).json()
            checks["B9"].compared += len(db_log)
            want_log = [(str(v["id"]), v["vehicle_type"], v["fuel_type"], v["status"], utc(v["created_at"]),
                         None if v["nozzle_id"] is None else str(v["nozzle_id"]), v["plate_number"]) for v in db_log]
            got_log = [(a["id"], a["vehicle"], a["fuelType"], a["status"], parse_utc(a["loggedAt"]), a["nozzleId"],
                        a["plateNumber"]) for a in api_log]
            if got_log != want_log or not all(same(a["litres"], v["liters"]) for a, v in zip(api_log, db_log)):
                checks["B9"].add(f"station {sid}: today's log differs ({len(api_log)} listed, {len(db_log)} in the database)")

            # B10 -- gross profit
            deliveries = await con.fetch(
                """SELECT fp.name, d.liters_delivered, d.cost_per_liter, d.delivery_date
                   FROM deliveries d JOIN tanks t ON t.tank_id = d.tank_id
                   JOIN fuel_products fp ON fp.product_id = t.product_id WHERE t.station_id = $1""", sid)
            grade_margins: list[str] = []
            for period in PERIODS:
                rows_of_period = buckets(period, now)
                start, end = rows_of_period[0][1], rows_of_period[-1][2]
                summary = (await http.get(f"/stations/{sid}/summary", params={"period": period}, headers=auth)).json()
                checks["B10"].compared += 1
                if (summary.get("from"), summary.get("to")) != (start.isoformat(), end.isoformat()):
                    checks["B10"].add(f"station {sid} {period}: window {summary.get('from')}..{summary.get('to')}, "
                                      f"expected {start.isoformat()}..{end.isoformat()}")
                totals = {"litres": ZERO, "revenue": ZERO, "cogs": ZERO, "cogs_known": True}
                for g, api_grade in zip(GRADES, summary["grades"]):
                    litres = sum((s["liters"] for s in rows if s["grade"] == g and start <= s["sale_time"] < end), ZERO)
                    revenue = sum((s["total_amount"] for s in rows if s["grade"] == g and start <= s["sale_time"] < end),
                                  ZERO)
                    bought = [(d["liters_delivered"], d["cost_per_liter"]) for d in deliveries
                              if d["name"] == g and d["delivery_date"] < end]
                    bought_litres = sum((l for l, _ in bought), ZERO)
                    wac = sum((l * c for l, c in bought), ZERO) / bought_litres if bought_litres > 0 else None
                    cogs = r2(litres * wac) if wac is not None else None
                    profit = revenue - cogs if cogs is not None else None
                    want = {"fuelName": g, "litres": litres, "revenue": revenue,
                            "averagePrice": r2(revenue / litres) if litres > 0 else None,
                            "costPerLitre": wac.quantize(D("0.0001"), rounding=ROUND_HALF_UP) if wac is not None else None,
                            "cogs": cogs, "grossProfit": profit,
                            "marginPercent": r2(profit * 100 / revenue) if profit is not None and revenue > 0 else None}
                    for key, value in want.items():
                        ok = api_grade.get(key) == value if key == "fuelName" else same(
                            api_grade.get(key), value, D("0.00005") if key == "costPerLitre" else TOLERANCE)
                        if not ok:
                            checks["B10"].add(f"station {sid} {period} {g} {key}: API {api_grade.get(key)}, recomputed {value}")
                    totals["litres"] += litres
                    totals["revenue"] += revenue
                    if litres > 0 and cogs is None:
                        totals["cogs_known"] = False
                    totals["cogs"] += cogs or ZERO
                    if period == "monthly" and want["marginPercent"] is not None:
                        grade_margins.append(f"{g} {want['marginPercent']}%")
                t_cogs = totals["cogs"] if totals["cogs_known"] else None
                t_profit = totals["revenue"] - t_cogs if t_cogs is not None else None
                want_totals = {"litres": totals["litres"], "revenue": totals["revenue"], "cogs": t_cogs,
                               "grossProfit": t_profit,
                               "averagePrice": r2(totals["revenue"] / totals["litres"]) if totals["litres"] > 0 else None,
                               "marginPercent": r2(t_profit * 100 / totals["revenue"])
                               if t_profit is not None and totals["revenue"] > 0 else None}
                for key, value in want_totals.items():
                    if not same(summary["totals"].get(key), value):
                        checks["B10"].add(f"station {sid} {period} total {key}: API {summary['totals'].get(key)}, "
                                          f"recomputed {value}")
                if period == "monthly" and totals["revenue"] > 0:
                    margins.append(f"station {sid}: profit PKR {n(t_profit)} on sales of PKR {n(totals['revenue'])} "
                                   f"({', '.join(grade_margins)})")

        rep.check("B3", "Sales per day/week/month: litres and revenue per grade, row by row",
                  not checks["B3"].items,
                  f"{checks['B3'].compared} rows x 7 figures recomputed from {sum(1 for _ in api_stations)} stations' raw "
                  f"sales with independently built periods. " + "; ".join(sales_notes) + "."
                  + examples(checks["B3"].items))
        rep.check("B4", "The periods nest: today = weekly's last row; monthly's last row = the 7 days",
                  not checks["B4"].items, f"{checks['B4'].compared} stations x 7 figures.{examples(checks['B4'].items)}")
        gap = app_prices_total["app"] - app_prices_total["api"]
        constants_match = all(products.get(g) == APP_PRICES[g] for g in GRADES)
        rep.check("B5", "The app's fixed prices give the same revenue as the sales actually took",
                  gap == 0 and constants_match,
                  f"Over 12 months the till took PKR {n(app_prices_total['api'])}; litres x the app's fixed prices "
                  f"(Petrol 50, Diesel 48, Hi-Octane 60) give PKR {n(app_prices_total['app'])}, a gap of PKR {n(gap)}. "
                  f"Database prices: " + ", ".join(f"{g} {products.get(g)}" for g in GRADES) + ".",
                  otherwise=WARN)
        rep.check("B6", "Tanks: level, capacity, threshold and litres on order", not checks["B6"].items,
                  f"{checks['B6'].compared} tanks. " + "; ".join(tank_notes) + "." + examples(checks["B6"].items))
        rep.check("B7", "Nozzles: pump, number, grade, status, last sale and when it changed", not checks["B7"].items,
                  f"{checks['B7'].compared} nozzles.{examples(checks['B7'].items)}")
        rep.check("B8", "Purchase orders: every order, newest first, with its details", not checks["B8"].items,
                  f"{checks['B8'].compared} orders.{examples(checks['B8'].items)}")
        rep.check("B9", "Vehicle log: today's entries, newest first", not checks["B9"].items,
                  f"{checks['B9'].compared} entries today.{examples(checks['B9'].items)}")
        rep.check("B10", "Gross profit: revenue, weighted average cost, cost of goods sold, profit and margin",
                  not checks["B10"].items,
                  f"{checks['B10'].compared} reports (4 periods per station) recomputed. Last 28 days: "
                  + "; ".join(margins) + "." + examples(checks["B10"].items))

        api_staff = (await http.get("/staff", headers=auth)).json()
        db_staff = await con.fetch(
            """SELECT employee_id, full_name, position, phone, status FROM employees
               WHERE owner_id = $1 AND status <> 'terminated' ORDER BY employee_id""", owner_id)
        want = [{"id": str(e["employee_id"]), "name": e["full_name"], "role": e["position"], "phone": e["phone"] or "",
                 "status": e["status"]} for e in db_staff]
        rep.check("B11", "Staff: the owner's current staff (former staff hidden)", api_staff == want,
                  f"{len(want)} staff: " + ", ".join(f"{s['name']} ({s['role']}, {s['status']})" for s in want) + ".")
        rep.check("B12", "Sales reports are cached in Redis for 60 seconds, and the cached copy is identical",
                  not checks["B12"].items, f"{checks['B12'].compared} reports read twice.{examples(checks['B12'].items)}")
    finally:
        await http.post("/auth/logout", headers=auth)


# ---- C. Changes, security and Redis ------------------------------------------------------------

async def section_c(rep: Report, con, redis: Redis, http: httpx.AsyncClient) -> None:
    print("\nC. Changes, security and Redis")
    stamp = f"{int(time.time())}-{secrets.token_hex(3)}"
    email = f"audit-{stamp}@example.com"
    password = f"Audit-{secrets.token_hex(8)}"
    lock_email = f"audit-lockout-{stamp}@example.com"
    owner_id: int | None = None
    station_ids: list[int] = []
    # The audit signs up an owner and makes deliberate failed sign-ins from this PC on every run (the
    # planted-bug test runs it 30+ times), so it starts this PC's per-address counters afresh.
    await redis.delete(*[f"{kind}:{ip}" for kind in ("signups", "ip-fail") for ip in ("127.0.0.1", "::1")])
    try:
        r1 = await http.get("/stations")
        r2_ = await http.get("/stations", headers={"Authorization": "Bearer " + "0" * 64})
        rep.check("C1", "Without a valid session every signed-in route answers 401",
                  (r1.status_code, error_of(r1), r2_.status_code, error_of(r2_))
                  == (401, "Please sign in.", 401, "Your session has expired. Please sign in again."),
                  f"No token: {r1.status_code} \"{error_of(r1)}\"; unknown token: {r2_.status_code} \"{error_of(r2_)}\".")

        r = await http.post("/auth/signup", json={"email": email, "password": password, "stationName": "Audit Station",
                                                  "stationCount": 2})
        body = r.json()
        if r.status_code != 201:
            rep.add("C2", "Sign up a temporary owner", FAIL, f"{r.status_code}: {error_of(r)}. The rest of C was skipped.")
            return
        token = body["token"]
        owner_id = int(body["owner"]["id"])
        auth = {"Authorization": f"Bearer {token}"}
        user = await con.fetchrow(
            "SELECT role, password_hash, crypt($2, password_hash) = password_hash AS matches, created_at::date AS since "
            "FROM users WHERE user_id = $1",
            owner_id, password)
        stations = (await http.get("/stations", headers=auth)).json()
        station_ids = [int(s["id"]) for s in stations]
        ok = (set(body) == {"token", "owner"} and set(body["owner"]) == {"id", "name", "email", "since"}
              and body["owner"]["since"] == user["since"].isoformat()
              and user["role"] == "owner" and user["password_hash"] != password and user["matches"]
              and [(s["name"], s["status"]) for s in stations] == [("Audit Station", "active"), ("Station 2", "pending")])
        rep.check("C2", "Sign-up: owner created, password stored only as bcrypt, signup stations made", ok,
                  f"Reply holds only {sorted(body)} and owner {sorted(body['owner'])}; role {user['role']}; "
                  f"hash matches the password: {user['matches']}; stations: "
                  + ", ".join(f"{s['name']} ({s['status']})" for s in stations) + ".")

        ttl = await redis.ttl(f"session:{sha256_hex(token)}")
        stored = await redis.get(f"session:{sha256_hex(token)}")
        plain = await redis.exists(f"session:{token}")
        rep.check("C3", "The session is in Redis for 7 days, under the token's SHA-256, never the token itself",
                  stored == str(owner_id) and 7 * 86400 - 120 <= ttl <= 7 * 86400 and plain == 0,
                  f"session:<SHA-256> holds {stored} (owner {owner_id}), TTL {ttl} s (7 days = 604,800 s); "
                  f"a key with the token itself: {'none' if plain == 0 else 'FOUND'}; the token is "
                  f"{len(token)} hex characters.")

        # C4 -- a new station
        r = await http.post("/stations", headers=auth, json={
            "name": "Audit Pumps", "location": "Audit Road",
            "nozzleCounts": {"Petrol": 3, "Diesel": 2}, "capacities": {"Petrol": 10000, "Diesel": 8000.555}})
        new_station = r.json()
        sid = int(new_station["id"])
        station_ids.append(sid)
        db_tanks = await con.fetch(
            """SELECT t.tank_id, fp.name, t.capacity_liters, t.low_stock_threshold, t.current_volume
               FROM tanks t JOIN fuel_products fp ON fp.product_id = t.product_id
               WHERE t.station_id = $1 ORDER BY t.tank_id""", sid)
        db_layout = await con.fetch(
            """SELECT fp.name, p.pump_number, n.nozzle_number FROM nozzles n JOIN pumps p ON p.pump_id = n.pump_id
               JOIN tanks t ON t.tank_id = n.tank_id JOIN fuel_products fp ON fp.product_id = t.product_id
               WHERE p.station_id = $1 ORDER BY p.pump_number, n.nozzle_number""", sid)
        stored_count = await con.fetchval("SELECT no_of_nozzles FROM stations WHERE id = $1", sid)
        want_tanks = [("Petrol", D("10000.00"), D("2500.00"), D("0.00")), ("Diesel", D("8000.56"), D("2000.14"), D("0.00"))]
        want_layout = [("Petrol", 1, 1), ("Petrol", 1, 2), ("Petrol", 2, 1), ("Diesel", 3, 1), ("Diesel", 3, 2)]
        got_tanks = [(t["name"], t["capacity_liters"], t["low_stock_threshold"], t["current_volume"]) for t in db_tanks]
        got_layout = [tuple(x) for x in db_layout]
        rep.check("C4", "Add Station: tanks at a quarter-full threshold, two nozzles per pump, one grade per pump",
                  r.status_code == 201 and got_tanks == want_tanks and got_layout == want_layout and stored_count == 5,
                  f"Sent Petrol 3 nozzles/10,000 L and Diesel 2 nozzles/8,000.555 L. Tanks: "
                  + "; ".join(f"{g} {n(c)} L, threshold {n(th)}, holding {n(v)}" for g, c, th, v in got_tanks)
                  + f". Pumps/nozzles: {got_layout}. Stored nozzle count {stored_count}.")

        api_tanks = (await http.get(f"/stations/{sid}/tanks", headers=auth)).json()
        petrol = next(t["id"] for t in api_tanks if t["fuelName"] == "Petrol")
        diesel = next(t["id"] for t in api_tanks if t["fuelName"] == "Diesel")

        async def order(tank: str, litres: float, **extra) -> httpx.Response:
            return await http.post(f"/stations/{sid}/purchase-orders", headers=auth,
                                   json={"tankId": tank, "litres": litres, **extra})

        # C5 -- reorder room
        o1 = await order(petrol, 4000)
        pending_after = next(t["pendingLitres"] for t in (await http.get(f"/stations/{sid}/tanks", headers=auth)).json()
                             if t["id"] == petrol)
        o2 = await order(petrol, 6000.01)
        o3 = await order(petrol, 6000, vehicle="self")
        o4 = await order(petrol, 1)
        steps = [
            (o1.status_code == 201 and o1.json()["status"] == "pending" and o1.json()["vehicle"] == "carriage"
             and re.fullmatch(r"PO-\d{4}-\d{4,}", o1.json()["poNumber"]) is not None,
             f"4,000 L -> {o1.status_code} {o1.json().get('poNumber')}"),
            (pending_after == 4000, f"tank then shows {pending_after} L on order"),
            ((o2.status_code, error_of(o2)) == (422, "Only 6,000 L of space left (4,000 L already on order)."),
             f"6,000.01 L -> {o2.status_code} \"{error_of(o2)}\""),
            (o3.status_code == 201 and o3.json()["vehicle"] == "self", f"6,000 L -> {o3.status_code}"),
            ((o4.status_code, error_of(o4)) == (422, "Already fully on order."), f"1 L -> {o4.status_code} \"{error_of(o4)}\""),
        ]
        rep.check("C5", "Reorders fit the room left: capacity - level - litres already on order",
                  all(ok for ok, _ in steps),
                  "Empty 10,000 L Petrol tank: " + "; ".join(text for _, text in steps) + ".")

        # C6 -- orders at the same moment. Whether two requests really overlap
        # is down to timing, so the lock is proved directly: the audit locks
        # the tank row itself, sends an order, and the order must wait until
        # the audit lets go. Then a burst of 20 x 500 L into 8,000.56 L of
        # room must accept exactly 16.
        # FOR NO KEY UPDATE blocks the API's FOR UPDATE but not the foreign
        # key check that saving an order makes on the tank (FOR KEY SHARE),
        # so the order waits only if the API really locks the row.
        async with con.transaction():
            await con.execute("SELECT 1 FROM tanks WHERE tank_id = $1 FOR NO KEY UPDATE", int(diesel))
            pending_order = asyncio.create_task(order(diesel, 500))
            await asyncio.sleep(1.5)
            waited = not pending_order.done()
        first = await asyncio.wait_for(pending_order, 30)
        burst = await asyncio.gather(*(order(diesel, 500) for _ in range(19)))
        accepted = sum(1 for x in [first, *burst] if x.status_code == 201)
        refusals = sorted({f"{x.status_code} {error_of(x)}" for x in burst if x.status_code != 201})
        on_order = await con.fetchval(
            "SELECT COALESCE(sum(liters_ordered), 0) FROM purchase_orders WHERE tank_id = $1 AND status = 'pending'",
            int(diesel))
        rep.check("C6", "Orders sent at the same moment are taken one at a time, so they can never overfill a tank",
                  waited and first.status_code == 201 and accepted == 16 and on_order == 8000
                  and refusals == ["422 Already fully on order."],
                  f"With the audit holding the tank's row lock, an order waited for it: {waited} (then "
                  f"{first.status_code}). 20 orders of 500 L at once into an empty 8,000.56 L tank: {accepted} "
                  f"accepted, the rest refused with {refusals}; {n(on_order)} L on order in the database.")

        # C7 -- threshold
        t1 = await http.put(f"/tanks/{petrol}/threshold", headers=auth, json={"litres": 8000.565})
        stored_threshold = await con.fetchval("SELECT low_stock_threshold FROM tanks WHERE tank_id = $1", int(petrol))
        log = await con.fetchrow(
            """SELECT old_value, new_value FROM audit_log WHERE user_id = $1 AND table_name = 'tanks' AND record_id = $2
               ORDER BY audit_id DESC LIMIT 1""", owner_id, int(petrol))
        t2 = await http.put(f"/tanks/{petrol}/threshold", headers=auth, json={"litres": 10000.01})
        t3 = await http.put(f"/tanks/{petrol}/threshold", headers=auth, json={"litres": 0.5})
        old = json.loads(log["old_value"]) if log else None
        new = json.loads(log["new_value"]) if log else None
        rep.check("C7", "Threshold: saved to the paisa, logged with old and new values, never above capacity",
                  t1.status_code == 200 and t1.json()["threshold"] == 8000.57 and stored_threshold == D("8000.57")
                  and old == {"low_stock_threshold": 2500.0} and new == {"low_stock_threshold": 8000.57}
                  and (t2.status_code, error_of(t2)) == (422, "Can't be more than the tank holds (10,000 L).")
                  and (t3.status_code, error_of(t3)) == (422, '"litres" must be at least 1.'),
                  f"8,000.565 -> {t1.status_code}, saved {stored_threshold}; audit log {old} -> {new}; "
                  f"10,000.01 -> {t2.status_code} \"{error_of(t2)}\"; 0.5 -> {t3.status_code} \"{error_of(t3)}\".")

        # C8 -- editing the location leaves the name alone
        e = await http.patch(f"/stations/{sid}", headers=auth, json={"location": "New Audit Road"})
        row = await con.fetchrow("SELECT name, address FROM stations WHERE id = $1", sid)
        rep.check("C8", "Editing a station's location never changes its name",
                  e.status_code == 200 and (row["name"], row["address"]) == ("Audit Pumps", "New Audit Road"),
                  f"{e.status_code}; database now: name \"{row['name']}\", address \"{row['address']}\".")

        # C9 -- staff
        cnic = f"99999-{secrets.randbelow(10 ** 7):07d}-{secrets.randbelow(10)}"
        s1 = await http.post("/staff", headers=auth, json={"name": "Audit Person", "phone": "0300-0000000", "cnic": cnic})
        s2 = await http.post("/staff", headers=auth, json={"name": "Someone Else", "phone": "0300-0000001", "cnic": cnic})
        listed = (await http.get("/staff", headers=auth)).json()
        rep.check("C9", "Staff: added as Attendant by default, listed, one person per CNIC",
                  s1.status_code == 201 and s1.json()["role"] == "Attendant"
                  and [m["name"] for m in listed] == ["Audit Person"]
                  and (s2.status_code, error_of(s2)) == (409, "You already have a staff member with this CNIC."),
                  f"Add -> {s1.status_code} ({s1.json().get('role')}); same CNIC again -> {s2.status_code} "
                  f"\"{error_of(s2)}\"; list: {[m['name'] for m in listed]}.")

        # C10 -- another owner's records are out of reach
        other = await con.fetchrow(
            """SELECT st.id AS station_id, t.tank_id, n.nozzle_id, t.low_stock_threshold, st.name
               FROM stations st JOIN tanks t ON t.station_id = st.id
               JOIN nozzles n ON n.tank_id = t.tank_id
               WHERE st.owner_id <> $1 ORDER BY st.id, t.tank_id, n.nozzle_id LIMIT 1""", owner_id)
        if other is None:
            rep.add("C10", "Another owner's records are out of reach", INFO, "No other owner has a station to try.")
        else:
            attempts = []
            for path in ("sales", "summary", "tanks", "nozzles", "purchase-orders", "vehicle-logs"):
                x = await http.get(f"/stations/{other['station_id']}/{path}", headers=auth)
                attempts.append((f"GET {path}", x, "Station not found."))
            attempts += [
                ("set its threshold", await http.put(f"/tanks/{other['tank_id']}/threshold", headers=auth,
                                                     json={"litres": 5}), "Tank not found."),
                ("report its nozzle", await http.put(f"/nozzles/{other['nozzle_id']}/live", headers=auth,
                                                     json={"status": "fault", "litres": 0, "flowRate": 0}),
                 "Nozzle not found."),
                ("rename it", await http.patch(f"/stations/{other['station_id']}", headers=auth, json={"name": "Taken"}),
                 "Station not found."),
                ("order into its tank", await order(str(other["tank_id"]), 1), "Tank not found."),
            ]
            after = await con.fetchrow(
                """SELECT st.name, t.low_stock_threshold FROM stations st JOIN tanks t ON t.station_id = st.id
                   WHERE t.tank_id = $1""", other["tank_id"])
            wrong = [f"{what}: {x.status_code} {error_of(x)}" for what, x, msg in attempts
                     if (x.status_code, error_of(x)) != (404, msg)]
            unchanged = (after["name"], after["low_stock_threshold"]) == (other["name"], other["low_stock_threshold"])
            rep.check("C10", "Another owner's station, tank and nozzle are out of reach (404, as if they didn't exist)",
                      not wrong and unchanged,
                      f"{len(attempts)} attempts on station {other['station_id']} (tank {other['tank_id']}, nozzle "
                      f"{other['nozzle_id']}): {len(attempts) - len(wrong)} refused with 404; their data unchanged: "
                      f"{unchanged}.{examples(wrong)}")

        # C11 -- a live pump reading
        nozzle_id = (await http.get(f"/stations/{sid}/nozzles", headers=auth)).json()[0]["id"]
        lv = await http.put(f"/nozzles/{nozzle_id}/live", headers=auth,
                            json={"status": "dispensing", "litres": 12.34, "flowRate": 40})
        live = await redis.hgetall(f"nozzle-live:{nozzle_id}")
        live_ttl = await redis.ttl(f"nozzle-live:{nozzle_id}")
        db_nozzle = await con.fetchrow(
            "SELECT status, localtimestamp - status_updated_at AS age FROM nozzles WHERE nozzle_id = $1", int(nozzle_id))
        shown = next(x for x in (await http.get(f"/stations/{sid}/nozzles", headers=auth)).json() if x["id"] == nozzle_id)
        rep.check("C11", "Live pump readings go to Redis for 5 minutes; only the status change goes to PostgreSQL",
                  lv.status_code == 204 and live.get("status") == "dispensing" and dec(live.get("litres")) == D("12.34")
                  and 0 < live_ttl <= 300 and db_nozzle["status"] == "dispensing"
                  and db_nozzle["age"] < timedelta(minutes=1)
                  and (shown["status"], shown["litres"], shown["flowRate"]) == ("dispensing", 12.34, 40.0),
                  f"{lv.status_code}; Redis {live} (TTL {live_ttl} s); PostgreSQL status {db_nozzle['status']}; "
                  f"the nozzle list shows {shown['litres']} L at {shown['flowRate']} L/min.")

        # C12 -- the sales cache
        weekly = (await http.get(f"/stations/{sid}/sales", params={"period": "weekly"}, headers=auth)).json()
        cached = await redis.get(f"sales:v2:{sid}:weekly")
        cache_ttl = await redis.ttl(f"sales:v2:{sid}:weekly")
        rep.check("C12", "A new station's sales report: 7 empty days, cached for 60 seconds",
                  len(weekly) == 7 and all(row["totalRevenue"] == 0 for row in weekly)
                  and cached is not None and json.loads(cached) == weekly and 0 < cache_ttl <= 60,
                  f"{len(weekly)} rows, revenue {sum(row['totalRevenue'] for row in weekly)}; cache TTL {cache_ttl} s.")

        # C13 -- profit with no sales and no deliveries
        summary = (await http.get(f"/stations/{sid}/summary", params={"period": "today"}, headers=auth)).json()
        grades_ok = all(g["litres"] == 0 and g["revenue"] == 0 and g["averagePrice"] is None
                        and g["costPerLitre"] is None and g["cogs"] is None and g["marginPercent"] is None
                        for g in summary["grades"])
        rep.check("C13", "Gross profit with nothing sold or delivered shows unknowns as empty, never a made-up 0%",
                  grades_ok and summary["totals"]["revenue"] == 0 and summary["totals"]["marginPercent"] is None,
                  f"Grades: {[(g['fuelName'], g['cogs'], g['marginPercent']) for g in summary['grades']]}; "
                  f"totals {summary['totals']}.")

        # C14 -- the lockout
        codes = []
        for _ in range(6):
            x = await http.post("/auth/login", json={"email": lock_email, "password": "wrong"})
            codes.append(x.status_code)
        lock_keys = [k async for k in redis.scan_iter(match=f"login-fail:{lock_email.lower()}:*")]
        lock_ttl = await redis.ttl(lock_keys[0]) if lock_keys else -2
        failures = await redis.get(lock_keys[0]) if lock_keys else None
        rep.check("C14", "5 wrong passwords lock that email for 15 minutes from that address (Redis login-fail)",
                  codes == [401] * 5 + [429] and len(lock_keys) == 1 and 0 < lock_ttl <= 900 and failures == "5"
                  and error_of(x) == "Too many wrong passwords. Try again in 15 minutes.",
                  f"Replies {codes}; the 6th said \"{error_of(x)}\"; Redis counted {failures} failures under "
                  f"{lock_keys[0] if lock_keys else 'no key'}, TTL {lock_ttl} s.")

        # C30 -- a stranger can't lock the owner out, and one address can't keep trying. Through the
        # tunnel the server takes the visitor's address from CF-Connecting-IP (believed only from
        # this PC, where the audit runs), so two made-up addresses stand for two people.
        stranger, owner_side = {"CF-Connecting-IP": "203.0.113.77"}, {"CF-Connecting-IP": "198.51.100.77"}
        for _ in range(5):
            await http.post("/auth/login", json={"email": email, "password": "wrong"}, headers=stranger)
        locked = await http.post("/auth/login", json={"email": email, "password": password}, headers=stranger)
        elsewhere = await http.post("/auth/login", json={"email": email, "password": password}, headers=owner_side)
        if elsewhere.status_code == 200:
            await http.post("/auth/logout", headers={"Authorization": f"Bearer {elsewhere.json()['token']}"})
        for i in range(15):  # 20 failures in all from the stranger's address
            await http.post("/auth/login", json={"email": f"nobody{i}-{stamp}@example.com", "password": "wrong"},
                            headers=stranger)
        capped = await http.post("/auth/login", json={"email": f"fresh-{stamp}@example.com", "password": "x"},
                                 headers=stranger)
        rep.check("C30", "A stranger's wrong passwords don't lock the owner out elsewhere; 20 failures lock "
                         "that address", locked.status_code == 429 and elsewhere.status_code == 200
                  and (capped.status_code, error_of(capped))
                  == (429, "Too many failed sign-ins from this network. Try again in 15 minutes."),
                  f"Owner's right password from the stranger's address -> {locked.status_code}, from another "
                  f"address -> {elsewhere.status_code}; after 20 failures, the stranger's address -> "
                  f"{capped.status_code} \"{error_of(capped)}\".")

        # C15 -- bad requests
        bad = [
            ("broken JSON", await http.post("/auth/login", content=b"{bad", headers={"content-type": "application/json"}),
             400, "The request body is not valid JSON."),
            ("an id too big for the database", await http.get("/stations/99999999999/tanks", headers=auth), 404, "Not found."),
            ("an unknown period", await http.get(f"/stations/{sid}/sales", params={"period": "daily"}, headers=auth),
             422, 'Unknown period "daily". Use one of: today, weekly, monthly, yearly.'),
            ("an unknown route", await http.get("/no-such-route"), 404, "Not found."),
        ]
        wrong = [f"{what}: {x.status_code} {error_of(x)}" for what, x, code, msg in bad if (x.status_code, error_of(x)) != (code, msg)]
        rep.check("C15", "Bad requests get a clear JSON error, never a crash", not wrong,
                  "; ".join(f"{what} -> {x.status_code}" for what, x, _, _ in bad) + "." + examples(wrong))

        # C16 -- CORS
        pre = await http.options("/stations", headers={"Origin": "http://localhost:5001",
                                                       "Access-Control-Request-Method": "GET",
                                                       "Access-Control-Request-Headers": "authorization"})
        allow = pre.headers.get("access-control-allow-origin")
        rep.add("C16", "The Flutter web app (another port) may call the API (CORS)",
                PASS if pre.status_code in (200, 204) and allow else FAIL,
                f"Preflight -> {pre.status_code}, allow-origin \"{allow}\" (CORS_ORIGIN in .env; * allows any site).")

        # C17-C20 -- each gas station's own id and password, for its device.
        # A second station of the same owner is the "foreign" one, so a
        # broken rule can only ever touch the audit's own records.
        station_pw = f"Station-{secrets.token_hex(6)}"
        set_short = await http.put(f"/stations/{sid}/device-password", headers=auth, json={"password": "short12"})
        if other is not None:
            other_hash = await con.fetchval("SELECT device_password_hash FROM stations WHERE id = $1",
                                            other["station_id"])
            set_other = await http.put(f"/stations/{other['station_id']}/device-password", headers=auth,
                                       json={"password": station_pw})
            other_same = await con.fetchval("SELECT device_password_hash FROM stations WHERE id = $1",
                                            other["station_id"]) == other_hash
        else:
            set_other, other_same = None, True
        set_ok = await http.put(f"/stations/{sid}/device-password", headers=auth, json={"password": station_pw})
        stored_pw = await con.fetchrow(
            """SELECT device_password_hash AS h, crypt($2, device_password_hash) = device_password_hash AS matches
               FROM stations WHERE id = $1""", sid, station_pw)
        logged = await con.fetchval(
            """SELECT new_value FROM audit_log WHERE user_id = $1 AND table_name = 'stations' AND record_id = $2
               ORDER BY audit_id DESC LIMIT 1""", owner_id, sid)
        logged_value = json.loads(logged) if logged else None
        hash_text = stored_pw["h"] or ""
        rep.check("C17", "Each gas station has its own password: set only by its owner, stored only as bcrypt",
                  (set_short.status_code, error_of(set_short)) == (422, "A station password must be at least 8 characters.")
                  and (set_other is None or (set_other.status_code, error_of(set_other)) == (404, "Station not found."))
                  and other_same and set_ok.status_code == 204 and hash_text.startswith("$2")
                  and hash_text != station_pw and stored_pw["matches"]
                  and logged_value == {"device_password": "changed"},
                  f"7 characters -> {set_short.status_code}; another owner's station -> "
                  f"{set_other.status_code if set_other is not None else 'n/a'} (left unchanged: {other_same}); "
                  f"own station -> {set_ok.status_code}; stored as a bcrypt hash: {hash_text.startswith('$2')}, "
                  f"matches the password: {stored_pw['matches']}; audit log says {logged_value}, not the password.")

        bad_login = await http.post("/device/login", json={"stationId": str(sid), "password": "wrong-password"})
        good_login = await http.post("/device/login", json={"stationId": str(sid), "password": station_pw})
        device_token = good_login.json().get("token", "") if good_login.status_code == 200 else ""
        device = {"Authorization": f"Bearer {device_token}"}
        device_ttl = await redis.ttl(f"device-session:{sha256_hex(device_token)}")
        listed = bool(await redis.sismember(f"device-sessions:{sid}", sha256_hex(device_token)))
        lock_station = station_ids[0]  # the signup station, which has no password
        lock_codes = [(await http.post("/device/login", json={"stationId": str(lock_station), "password": "wrong"})
                       ).status_code for _ in range(6)]
        device_lock_keys = [k async for k in redis.scan_iter(match=f"device-login-fail:{lock_station}:*")]
        device_lock_ttl = await redis.ttl(device_lock_keys[0]) if device_lock_keys else -2
        rep.check("C18", "A station's device signs in with the station's ID and password; 5 wrong ones lock it out",
                  (bad_login.status_code, error_of(bad_login)) == (401, "Wrong station ID or password.")
                  and good_login.status_code == 200 and good_login.json()["station"]["id"] == str(sid)
                  and len(device_token) == 64 and 30 * 86400 - 120 <= device_ttl <= 30 * 86400 and listed
                  and lock_codes == [401] * 5 + [429] and 0 < device_lock_ttl <= 900,
                  f"Wrong password -> {bad_login.status_code} \"{error_of(bad_login)}\"; right one -> "
                  f"{good_login.status_code}, a {len(device_token)}-character token kept in Redis for "
                  f"{device_ttl} s (30 days); 6 wrong tries on another station -> {lock_codes}, locked for "
                  f"{device_lock_ttl} s.")

        second = await http.post("/stations", headers=auth, json={
            "name": "Audit Second", "nozzleCounts": {"Diesel": 1}, "capacities": {"Diesel": 5000}})
        sid2 = int(second.json()["id"])
        station_ids.append(sid2)
        foreign_nozzle = (await http.get(f"/stations/{sid2}/nozzles", headers=auth)).json()[0]["id"]
        foreign_before = await con.fetchval("SELECT status FROM nozzles WHERE nozzle_id = $1", int(foreign_nozzle))
        own_ids = [x["id"] for x in (await http.get("/device/nozzles", headers=device)).json()]
        station_nozzle_ids = [x["id"] for x in (await http.get(f"/stations/{sid}/nozzles", headers=auth)).json()]
        reported = await http.put(f"/nozzles/{own_ids[0]}/live", headers=device,
                                  json={"status": "idle", "litres": 7.5, "flowRate": 0})
        kept = await redis.hgetall(f"nozzle-live:{own_ids[0]}")
        foreign = await http.put(f"/nozzles/{foreign_nozzle}/live", headers=device,
                                 json={"status": "fault", "litres": 0, "flowRate": 0})
        foreign_after = await con.fetchval("SELECT status FROM nozzles WHERE nozzle_id = $1", int(foreign_nozzle))
        owner_routes = [(await http.get(p, headers=device)).status_code
                        for p in ("/stations", "/me", "/staff", f"/stations/{sid}/tanks")]
        owner_as_device = await http.get("/device/nozzles", headers=auth)
        rep.check("C19", "A device can report only its own station's nozzles, and opens none of the owner's pages",
                  own_ids == station_nozzle_ids and reported.status_code == 204 and kept.get("litres") == "7.5"
                  and (foreign.status_code, error_of(foreign)) == (404, "Nozzle not found.")
                  and foreign_after == foreign_before and owner_routes == [401] * 4
                  and owner_as_device.status_code == 401,
                  f"Its nozzle list = the station's {len(own_ids)} nozzles: {own_ids == station_nozzle_ids}; own nozzle "
                  f"-> {reported.status_code}; the same owner's other station's nozzle -> {foreign.status_code} "
                  f"(status unchanged: {foreign_after == foreign_before}); owner pages with its token -> "
                  f"{owner_routes}; an owner's token on the device route -> {owner_as_device.status_code}.")

        changed = await http.put(f"/stations/{sid}/device-password", headers=auth, json={"password": station_pw + "-2"})
        after_change = await http.get("/device/nozzles", headers=device)
        old_password = await http.post("/device/login", json={"stationId": str(sid), "password": station_pw})
        new_login = await http.post("/device/login", json={"stationId": str(sid), "password": station_pw + "-2"})
        device2 = {"Authorization": f"Bearer {new_login.json().get('token', '')}"}
        device_out = await http.post("/device/logout", headers=device2)
        after_out = await http.get("/device/nozzles", headers=device2)
        rep.check("C20", "Changing a station's password signs its device out at once; device logout works",
                  changed.status_code == 204 and after_change.status_code == 401 and old_password.status_code == 401
                  and new_login.status_code == 200 and device_out.status_code == 204 and after_out.status_code == 401,
                  f"Password changed -> {changed.status_code}; the device's old token -> {after_change.status_code}; "
                  f"old password -> {old_password.status_code}; new one -> {new_login.status_code}; logout -> "
                  f"{device_out.status_code}, then -> {after_out.status_code}.")

        # C24 -- people sign in to the app with the station's id and
        # password too: the session sees that station only, and the
        # owner-only routes refuse it. (Numbered after C23, which was taken.)
        current_pw = station_pw + "-2"
        st_bad = await http.post("/auth/station-login", json={"stationId": str(sid), "password": "wrong-password"})
        st_login = await http.post("/auth/station-login", json={"stationId": str(sid), "password": current_pw})
        st_token = st_login.json().get("token", "") if st_login.status_code == 200 else ""
        st = {"Authorization": f"Bearer {st_token}"}
        st_value = await redis.get(f"session:{sha256_hex(st_token)}") if st_token else None
        st_email = st_login.json().get("owner", {}).get("email") if st_login.status_code == 200 else None
        st_listed = [x["id"] for x in (await http.get("/stations", headers=st)).json()] if st_token else []
        reads = ("tanks", "nozzles", "sales", "summary", "purchase-orders", "vehicle-logs")
        own_reads = [(await http.get(f"/stations/{sid}/{p}", headers=st)).status_code for p in reads]
        other_reads = [(await http.get(f"/stations/{sid2}/{p}", headers=st)).status_code for p in reads]
        other_tank = (await http.get(f"/stations/{sid2}/tanks", headers=auth)).json()[0]
        other_set = await http.put(f"/tanks/{other_tank['id']}/threshold", headers=st, json={"litres": 1000})
        other_kept = same(await con.fetchval("SELECT low_stock_threshold FROM tanks WHERE tank_id = $1",
                                             int(other_tank["id"])), other_tank["threshold"])
        stations_before = await con.fetchval("SELECT count(*) FROM stations WHERE owner_id = $1", owner_id)
        owner_only = [(await http.request(method, path, headers=st, json=body)).status_code for method, path, body in (
            ("POST", "/stations", {"name": "Audit X", "nozzleCounts": {"Petrol": 1}, "capacities": {"Petrol": 1000}}),
            ("PATCH", f"/stations/{sid}", {"location": "Hijacked"}),
            ("PUT", f"/stations/{sid}/device-password", {"password": "hijacked-pass"}),
            ("GET", "/staff", None))]
        stations_after = await con.fetchval("SELECT count(*) FROM stations WHERE owner_id = $1", owner_id)
        still_current = await http.post("/auth/station-login", json={"stationId": str(sid), "password": current_pw})
        if still_current.status_code == 200:
            await http.post("/auth/logout", headers={"Authorization": f"Bearer {still_current.json()['token']}"})
        changed_again = await http.put(f"/stations/{sid}/device-password", headers=auth,
                                       json={"password": station_pw + "-3"})
        st_after = await http.get("/stations", headers=st)
        owner_after = await http.get("/stations", headers=auth)
        rep.check("C24", "Signing in to the app with a station's ID and password opens that station only",
                  (st_bad.status_code, error_of(st_bad)) == (401, "Wrong station ID or password.")
                  and st_login.status_code == 200 and st_email == "" and st_value == f"{owner_id}:{sid}"
                  and st_listed == [str(sid)] and own_reads == [200] * len(reads)
                  and other_reads == [404] * len(reads) and other_set.status_code == 404 and other_kept
                  and owner_only == [403] * 4 and stations_after == stations_before
                  and still_current.status_code == 200
                  and changed_again.status_code == 204 and st_after.status_code == 401
                  and owner_after.status_code == 200,
                  f"Wrong password -> {st_bad.status_code}; right one -> {st_login.status_code} (owner's email sent: "
                  f"\"{st_email}\"; Redis holds owner:station \"{st_value}\"); it lists stations {st_listed}; its "
                  f"own station's 6 reads -> {own_reads}; the same owner's other station -> {other_reads}, that "
                  f"station's tank threshold -> {other_set.status_code} (unchanged: {other_kept}); add station, edit "
                  f"station, station password, staff -> {owner_only}; the owner changing the station password signs "
                  f"it out -> {st_after.status_code}, the owner stays signed in -> {owner_after.status_code}.")

        # C25 -- a finished fill joins the AI sales agent's queue (the Redis
        # stream pump-fills), for the station's own nozzles only. The agent
        # itself isn't run here: A1-A6 check every sale it has saved.
        fill_login = await http.post("/device/login", json={"stationId": str(sid), "password": station_pw + "-3"})
        filler = {"Authorization": f"Bearer {fill_login.json().get('token', '')}"}
        sent_at = datetime.now(timezone.utc)
        queued = await http.post(f"/nozzles/{own_ids[0]}/fills", headers=filler, json={"litres": 12.345})
        fill_id = queued.json().get("fillId", "") if queued.status_code == 202 else ""
        entry = await redis.xrange("pump-fills", min=fill_id, max=fill_id) if fill_id else []
        fields = entry[0][1] if entry else {}
        try:
            ended = datetime.fromisoformat(fields.get("endedAt", "").replace("Z", "+00:00"))
            ended_ok = fields["endedAt"].endswith("Z") and abs((ended - sent_at).total_seconds()) < 60
        except ValueError:
            ended_ok = False
        length_before = await redis.xlen("pump-fills")
        foreign_fill = await http.post(f"/nozzles/{foreign_nozzle}/fills", headers=filler, json={"litres": 5})
        bad_fills = [(await http.post(f"/nozzles/{own_ids[0]}/fills", headers=filler, json={"litres": v})).status_code
                     for v in (0, 0.004, -1, "12")]
        length_after = await redis.xlen("pump-fills")
        decisions = await http.get(f"/stations/{sid}/fills", headers=auth)
        decisions_body = decisions.json() if decisions.status_code == 200 else {}
        device_reads = await http.get(f"/stations/{sid}/fills", headers=filler)
        others_fills = (await http.get(f"/stations/{other['station_id']}/fills", headers=auth)).status_code \
            if other is not None else 404
        # Take the audit's fill off the queue again, so a running agent doesn't spend a Claude call on it.
        if fill_id:
            await redis.xdel("pump-fills", fill_id)
        await http.post("/device/logout", headers=filler)
        rep.check("C25", "A finished fill joins the AI sales agent's queue, for the station's own nozzles only",
                  fill_login.status_code == 200 and queued.status_code == 202
                  and fields.get("nozzleId") == own_ids[0] and fields.get("litres") == str(r2(D("12.345")))
                  and ended_ok and (foreign_fill.status_code, error_of(foreign_fill)) == (404, "Nozzle not found.")
                  and bad_fills == [422] * 4 and length_after == length_before
                  and isinstance(decisions_body.get("agentRunning"), bool)
                  # [] unless a running agent was quick enough to decide the audit's fill already
                  and isinstance(decisions_body.get("fills"), list)
                  and all(f.get("nozzleId") == own_ids[0] for f in decisions_body["fills"])
                  and device_reads.status_code == 401 and others_fills == 404,
                  f"12.345 L from the station's device -> {queued.status_code}; queued in Redis as nozzle "
                  f"{fields.get('nozzleId')}, {fields.get('litres')} L, ended at {fields.get('endedAt')} (now: "
                  f"{ended_ok}); the same owner's other station's nozzle -> {foreign_fill.status_code}; 0, 0.004, "
                  f"-1 and \"12\" litres -> {bad_fills}; queue length unchanged by those: "
                  f"{length_after == length_before}; the owner's list of decisions -> {decisions.status_code} "
                  f"(agent running: {decisions_body.get('agentRunning')}); the device's token on it -> "
                  f"{device_reads.status_code}; another owner's station -> {others_fills}.")

        # C26 -- the routes the AI agent built in n8n uses (/agent/...). They
        # need AGENT_API_KEY, take the fill from the queue (never from the
        # request), refuse a fill bigger than the tank, and record a flag.
        # The audit's station's tanks are empty, so no sale can be made here;
        # A1-A6 check every sale the agent has made.
        agent_key = load_settings().agent_api_key
        off = await http.post("/agent/fills/claim")
        if not agent_key:
            rep.add("C26", "The n8n agent's routes need its key, and take each fill from the queue",
                    PASS if (off.status_code, error_of(off)) == (503, "The agent API is off. Set AGENT_API_KEY in .env.")
                    else FAIL,
                    f"AGENT_API_KEY isn't set, so the routes are off: claim -> {off.status_code}. Set the key "
                    f"(start_n8n.bat does) and restart the server to check them fully.")
        else:
            agent = {"X-Agent-Key": agent_key}
            keyless = [(await http.post("/agent/fills/claim", headers=h)).status_code
                       for h in ({}, {"X-Agent-Key": "wrong-key"}, auth)]
            agent_login = await http.post("/device/login", json={"stationId": str(sid), "password": station_pw + "-3"})
            pump = {"Authorization": f"Bearer {agent_login.json().get('token', '')}"}
            queued2 = await http.post(f"/nozzles/{own_ids[0]}/fills", headers=pump, json={"litres": 12.5})
            fid = queued2.json().get("fillId", "") if queued2.status_code == 202 else "0-0"
            refused = await http.post(f"/agent/fills/{fid}/save", headers=agent,
                                      json={"reason": "Audit: an ordinary fill.", "litres": 1, "total": 1})
            sales_made = await con.fetchval("SELECT count(*) FROM sales WHERE station_id = $1", sid)
            missing = await http.post("/agent/fills/1-0/flag", headers=agent, json={"reason": "Audit."})
            flagged = await http.post(f"/agent/fills/{fid}/flag", headers=agent,
                                      json={"reason": "Audit: more than the tank holds.", "model": "audit"})
            row = await con.fetchrow(
                "SELECT decision, reason, liters, product, model, sale_id FROM pump_fills WHERE stream_id = $1", fid)
            product = (await http.get(f"/stations/{sid}/nozzles", headers=auth)).json()[0]["fuelName"]
            twice = await http.post(f"/agent/fills/{fid}/flag", headers=agent, json={"reason": "Audit again."})
            finished = await http.post(f"/agent/fills/{fid}/finish", headers=agent)
            pending = await redis.xpending_range("pump-fills", "sales-agent", min=fid, max=fid, count=1)
            await redis.xdel("pump-fills", fid)
            await http.post("/device/logout", headers=pump)
            refused_text = error_of(refused)
            rep.check("C26", "The n8n agent's routes need its key, and take each fill from the queue",
                      keyless == [401] * 3 and queued2.status_code == 202
                      and refused.status_code == 409
                      and refused_text.startswith("Not saved: the tank holds only ")
                      and "12.50 L fill" in refused_text and sales_made == 0
                      and (missing.status_code, error_of(missing)) == (404, "Fill not found.")
                      and flagged.status_code == 200 and row is not None and row["decision"] == "flagged"
                      and row["liters"] == D("12.50") and row["product"] == product and row["sale_id"] is None
                      and row["model"] == "audit" and twice.status_code == 409
                      and finished.status_code == 200 and finished.json().get("flaggedNow") is False
                      and not pending,
                      f"No key, a wrong key, an owner's token -> {keyless}; a 12.5 L fill on the audit's empty tank: "
                      f"save (sent with litres 1 and total 1) -> {refused.status_code} \"{refused_text}\", sales "
                      f"made: {sales_made}; an unknown fill -> {missing.status_code}; flag -> {flagged.status_code}, "
                      f"saved as {dict(row) if row else None} (product of that nozzle: {product}); flag again -> "
                      f"{twice.status_code}; finish -> {finished.json() if finished.status_code == 200 else finished.status_code}; "
                      f"left pending in Redis: {len(pending)}.")

        # C27 -- two-step login, on the audit's temporary owner: turned on with
        # a code, then needed after the password; each code works once. The
        # codes are made by this audit's own authenticator_code().
        two_step_title = "Two-step login: turned on with a code, then needed after the password; a code works once"
        setup = await http.post("/auth/two-step/setup", headers=auth)
        if setup.status_code != 200:
            rep.add("C27", two_step_title, FAIL,
                    f"Setup -> {setup.status_code} \"{error_of(setup)}\" (TWO_STEP_KEY must be in .env, and the server "
                    f"restarted after).")
        else:
            secret = setup.json().get("secret", "")
            uri = setup.json().get("otpauthUri", "")
            stored_2s = await con.fetchrow(
                """SELECT two_step_enabled, position($2::bytea IN two_step_pending) AS plain_at
                   FROM users WHERE user_id = $1""", owner_id, secret.encode())
            wrong_enable = await http.post("/auth/two-step/enable", headers=auth, json={"code": "000000"})
            enable_step = int(time.time() // 30)
            enable_code = authenticator_code(secret, enable_step)
            enabled = await http.post("/auth/two-step/enable", headers=auth, json={"code": enable_code})
            after_2s = await con.fetchrow(
                """SELECT two_step_enabled, two_step_secret IS NOT NULL AS has_secret,
                          two_step_pending IS NULL AS no_pending FROM users WHERE user_id = $1""", owner_id)
            first = await http.post("/auth/login", json={"email": email, "password": password})
            ticket = first.json().get("ticket", "") if first.status_code == 200 else ""
            ticket_ttl = await redis.ttl(f"two-step-ticket:{sha256_hex(ticket)}") if ticket else -2
            wrong_code = await http.post("/auth/login/two-step", json={"ticket": ticket, "code": "000000"})
            reused = await http.post("/auth/login/two-step", json={"ticket": ticket, "code": enable_code})
            second = await http.post("/auth/login/two-step",
                                     json={"ticket": ticket, "code": authenticator_code(secret, enable_step + 1)})
            new_token = second.json().get("token", "") if second.status_code == 200 else ""
            me = await http.get("/me", headers={"Authorization": f"Bearer {new_token or 'none'}"})
            spent = await http.post("/auth/login/two-step",
                                    json={"ticket": ticket, "code": authenticator_code(secret, enable_step + 1)})
            rep.check("C27", two_step_title,
                      len(secret) == 32 and uri.startswith("otpauth://totp/") and f"secret={secret}" in uri
                      and stored_2s["two_step_enabled"] is False and stored_2s["plain_at"] == 0
                      and wrong_enable.status_code == 422 and enabled.status_code == 200
                      and after_2s["two_step_enabled"] and after_2s["has_secret"] and after_2s["no_pending"]
                      and first.status_code == 200 and first.json().get("twoStepRequired") is True
                      and "token" not in first.json() and 0 < ticket_ttl <= 300
                      and wrong_code.status_code == 401 and reused.status_code == 401
                      and second.status_code == 200 and len(new_token) == 64
                      and me.status_code == 200 and me.json().get("twoStep") is True
                      and (spent.status_code, error_of(spent))
                      == (401, "This sign-in has expired. Enter your email and password again."),
                      f"Setup gave a {len(secret)}-character secret and an otpauth:// link; stored encrypted (the "
                      f"secret's text found in the column: {stored_2s['plain_at'] != 0}), not on yet: "
                      f"{not stored_2s['two_step_enabled']}; a wrong code -> {wrong_enable.status_code}; the right "
                      f"code -> {enabled.status_code}, on: {after_2s['two_step_enabled']}. Signing in: the password "
                      f"alone -> {first.status_code} with a ticket and no token, kept {ticket_ttl} s; a wrong code -> "
                      f"{wrong_code.status_code}; the code already used to turn it on -> {reused.status_code}; the "
                      f"next 30 seconds' code -> {second.status_code} and a working token (/me -> {me.status_code}, "
                      f"twoStep {me.json().get('twoStep') if me.status_code == 200 else '-'}); the same ticket again "
                      f"-> {spent.status_code}.")

        # C28 -- going online through the Cloudflare tunnel: no sign-in token
        # sits in Redis as it is, and the n8n agent's routes don't answer a
        # request that came through the tunnel (Cloudflare adds CF-Connecting-IP).
        plain_tokens = [t for t in (token, st_token, device_token) if t]
        plain_keys = [k for t in plain_tokens for k in (f"session:{t}", f"device-session:{t}")
                      if await redis.exists(k)]
        plain_members = [s for s in (f"station-sessions:{sid}", f"device-sessions:{sid}") for t in plain_tokens
                         if await redis.sismember(s, t)]
        tunnel = {"CF-Connecting-IP": "203.0.113.9"}
        if agent_key:
            tunnel["X-Agent-Key"] = agent_key
        via_tunnel = [(await http.post(p, headers=tunnel, json={"reason": "audit"})).status_code
                      for p in ("/agent/fills/claim", "/agent/fills/0-0/save", "/agent/fills/0-0/finish")]
        local = await http.post("/agent/fills/0-0/finish", headers={"X-Agent-Key": agent_key} if agent_key else {})
        rep.check("C28", "Redis holds no sign-in token as it is, and the n8n routes can't be reached through the tunnel",
                  not plain_keys and not plain_members and via_tunnel == [404] * 3
                  and local.status_code == (404 if agent_key else 503),
                  f"{len(plain_tokens)} tokens of this audit looked for as Redis keys and set members: "
                  f"{len(plain_keys) + len(plain_members)} found{examples(plain_keys + plain_members)}. The n8n "
                  f"routes through the tunnel (claim, save, finish) -> {via_tunnel}; the same finish from this PC -> "
                  f"{local.status_code} \"{error_of(local)}\".")

        # C29 -- the app's Logs tab: Save Log stores the entry for the
        # station's own nozzle only, with the amount = litres x the price in
        # effect now (worked out here from price_history on its own).
        log_nozzle = (await http.get(f"/stations/{sid}/nozzles", headers=auth)).json()[0]
        log_fuel = log_nozzle["fuelName"]
        log_price = D(str(await con.fetchval(
            """SELECT COALESCE(
                   (SELECT ph.price FROM price_history ph JOIN fuel_products fp ON fp.product_id = ph.product_id
                    WHERE fp.name = $1 AND ph.effective_from <= localtimestamp
                      AND (ph.effective_to IS NULL OR localtimestamp < ph.effective_to)
                    ORDER BY ph.effective_from DESC LIMIT 1),
                   (SELECT current_price FROM fuel_products WHERE name = $1))""", log_fuel)))
        log_body = {"vehicle": "self", "fuelType": log_fuel, "nozzleId": log_nozzle["id"], "litres": 33.335,
                    "status": "completed"}
        logs_before = await con.fetchval("SELECT count(*) FROM vehicle_transactions WHERE station_id = $1", sid)
        logged = await http.post(f"/stations/{sid}/vehicle-logs", headers=auth, json=log_body)
        log_id = int(logged.json()["id"]) if logged.status_code == 201 else 0
        log_row = await con.fetchrow(
            """SELECT station_id, nozzle_id, fuel_type, liters, amount, vehicle_type, status
               FROM vehicle_transactions WHERE id = $1""", log_id)
        want_litres = r2(D("33.335"))
        want_amount = r2(want_litres * log_price)
        log_audited = await con.fetchval(
            "SELECT count(*) FROM audit_log WHERE table_name = 'vehicle_transactions' AND record_id = $1", log_id)
        listed_first = (await http.get(f"/stations/{sid}/vehicle-logs", headers=auth)).json()[:1]
        pending_log = await http.post(f"/stations/{sid}/vehicle-logs", headers=auth,
                                      json={**log_body, "status": "pending", "litres": None})
        other_fuel = next(g for g in ("Petrol", "Diesel", "Hi-Octane") if g != log_fuel)
        refusals = [
            await http.post(f"/stations/{sid}/vehicle-logs", headers=auth, json={**log_body, "fuelType": other_fuel}),
            await http.post(f"/stations/{sid}/vehicle-logs", headers=auth,
                            json={**log_body, "nozzleId": foreign_nozzle, "fuelType": "Diesel"}),
        ] + [await http.post(f"/stations/{sid}/vehicle-logs", headers=auth, json={**log_body, "litres": v})
             for v in (0, 0.004, -1, "5", 50000.01)]
        refusal_codes = [x.status_code for x in refusals]
        others_log = (await http.post(f"/stations/{other['station_id']}/vehicle-logs", headers=auth,
                                      json=log_body)).status_code if other is not None else 404
        logs_after = await con.fetchval("SELECT count(*) FROM vehicle_transactions WHERE station_id = $1", sid)
        rep.check("C29", "Save Log (the app's Logs tab) stores the entry for the station's own nozzle, priced by the server",
                  logged.status_code == 201 and log_row is not None
                  and (log_row["station_id"], str(log_row["nozzle_id"]), log_row["fuel_type"], log_row["vehicle_type"],
                       log_row["status"]) == (sid, log_nozzle["id"], log_fuel, "self", "completed")
                  and log_row["liters"] == want_litres and log_row["amount"] == want_amount
                  and same(logged.json().get("amount"), want_amount) and log_audited == 1
                  and [x.get("id") for x in listed_first] == [str(log_id)]
                  and pending_log.status_code == 201 and pending_log.json().get("litres") is None
                  and refusal_codes == [422, 404, 422, 422, 422, 422, 422]
                  and error_of(refusals[1]) == "Nozzle not found." and others_log == 404
                  and logs_after == logs_before + 2,
                  f"33.335 L of {log_fuel} -> {logged.status_code}, saved as {log_row['liters'] if log_row else '-'} L "
                  f"and Rs {log_row['amount'] if log_row else '-'} (want {want_litres} x {log_price} = {want_amount}), "
                  f"in the audit log: {log_audited == 1}, listed first: {bool(listed_first)}; pending without litres -> "
                  f"{pending_log.status_code}; another fuel, the other station's nozzle, litres 0 / 0.004 / -1 / \"5\" / "
                  f"50,000.01 -> {refusal_codes}; another owner's station -> {others_log}; rows added: "
                  f"{logs_after - logs_before}.")

        # C21 -- many pumps reporting at the same moment. Redis Cloud caps
        # open connections (30 on the free plan); a server that opened one
        # per request would hit it and fail every request.
        started = time.perf_counter()
        burst = await asyncio.gather(*(
            http.put(f"/nozzles/{own_ids[i % len(own_ids)]}/live", headers=auth,
                     json={"status": "dispensing", "litres": i, "flowRate": 30})
            for i in range(60)))
        seconds = time.perf_counter() - started
        codes = sorted({x.status_code for x in burst})
        failed = [f"{x.status_code} {error_of(x)}" for x in burst if x.status_code != 204]
        rep.check("C21", "60 pump readings arriving at the same moment are all accepted",
                  codes == [204],
                  f"60 readings for the station's {len(own_ids)} nozzles at once: replies {codes}, all done in "
                  f"{seconds:.1f} s (the server keeps at most 10 Redis connections; the rest wait their turn)."
                  + examples(failed))

        # C22 -- logout
        out = await http.post("/auth/logout", headers=auth)
        gone = await redis.exists(f"session:{sha256_hex(token)}") == 0
        after = await http.get("/me", headers=auth)
        rep.check("C22", "Logout deletes the session from Redis; the token stops working at once",
                  out.status_code == 204 and gone and after.status_code == 401,
                  f"Logout -> {out.status_code}; Redis key gone: {gone}; /me afterwards -> {after.status_code}.")
    finally:
        if owner_id is not None:
            nozzle_keys = [f"nozzle-live:{r['nozzle_id']}" for r in await con.fetch(
                """SELECT n.nozzle_id FROM nozzles n JOIN pumps p ON p.pump_id = n.pump_id
                   JOIN stations st ON st.id = p.station_id WHERE st.owner_id = $1""", owner_id)]
            async with con.transaction():
                stations_of = "SELECT id FROM stations WHERE owner_id = $1"
                await con.execute(f"DELETE FROM purchase_orders WHERE station_id IN ({stations_of})", owner_id)
                await con.execute(f"DELETE FROM vehicle_transactions WHERE station_id IN ({stations_of})", owner_id)
                await con.execute(f"""DELETE FROM nozzles WHERE pump_id IN
                                      (SELECT pump_id FROM pumps WHERE station_id IN ({stations_of}))""", owner_id)
                await con.execute(f"DELETE FROM pumps WHERE station_id IN ({stations_of})", owner_id)
                await con.execute(f"DELETE FROM tanks WHERE station_id IN ({stations_of})", owner_id)
                await con.execute("DELETE FROM employees WHERE owner_id = $1", owner_id)
                await con.execute("DELETE FROM stations WHERE owner_id = $1", owner_id)
                await con.execute("DELETE FROM audit_log WHERE user_id = $1", owner_id)
                await con.execute("DELETE FROM users WHERE user_id = $1", owner_id)
            device_keys = []
            for s in station_ids:
                device_keys += [f"device-session:{t}" for t in await redis.smembers(f"device-sessions:{s}")]
                device_keys += [f"session:{t}" for t in await redis.smembers(f"station-sessions:{s}")]
                device_keys += [f"device-sessions:{s}", f"station-sessions:{s}"]
                device_keys += [k async for k in redis.scan_iter(match=f"device-login-fail:{s}:*")]
            keys = nozzle_keys + device_keys + [f"sales:v2:{s}:{p}" for s in station_ids for p in PERIODS]
            keys += [k async for k in redis.scan_iter(match=f"login-fail:*{stamp}*")]
            keys += ["ip-fail:203.0.113.77", "ip-fail:198.51.100.77"]
            await redis.delete(*keys)
            left = await con.fetchval(
                """SELECT (SELECT count(*) FROM users WHERE user_id = $1) + (SELECT count(*) FROM stations WHERE owner_id = $1)
                        + (SELECT count(*) FROM employees WHERE owner_id = $1)
                        + (SELECT count(*) FROM audit_log WHERE user_id = $1)""", owner_id)
            rep.check("C23", "The temporary owner and everything it created are removed again", left == 0,
                      f"Owner {email} (id {owner_id}), {len(station_ids)} stations and their tanks, pumps, nozzles, "
                      f"orders, staff and log entries deleted, plus {len(keys)} Redis keys; {left} rows left.")


# ---- Running it --------------------------------------------------------------------------------

async def run(args) -> int:
    try:
        settings = load_settings()
    except ConfigError as error:
        print(error, file=sys.stderr)
        return 64
    con = await asyncpg.connect(host=settings.db_host, port=settings.db_port, user=settings.db_user,
                                password=settings.db_password, database=settings.db_name,
                                ssl="require" if settings.db_ssl else "disable", command_timeout=60,
                                server_settings={"timezone": settings.time_zone, "application_name": "parco_audit"})
    redis = Redis.from_url(settings.redis_url, decode_responses=True, socket_timeout=15)
    http = httpx.AsyncClient(base_url=args.base_url, timeout=60)
    rep = Report()
    try:
        now = await con.fetchval("SELECT localtimestamp")
        offset = timedelta(seconds=int(await con.fetchval("SELECT EXTRACT(TIMEZONE FROM now())")))
        pg_version = await con.fetchval("SHOW server_version")
        redis_version = (await redis.info("server")).get("redis_version")
        rep.facts.append(f"Run at {now:%d %b %Y %H:%M} station time ({settings.time_zone}) against {args.base_url}.")
        # The Redis host is left out: this file may be published, and the
        # address of the database is nobody else's business.
        rep.facts.append(f"PostgreSQL {pg_version}, database {settings.db_name}; Redis {redis_version}.")
        async def guarded(letter: str, part) -> None:
            # A part that crashes is a failed check, not a missing report.
            try:
                await part
            except Exception as error:  # noqa: BLE001
                rep.add(f"{letter}99", f"Part {letter} ran to the end", FAIL,
                        f"It stopped early with {type(error).__name__}: {error}")

        await guarded("A", section_a(rep, con, now))
        try:
            health = await http.get("/health")
            reachable = health.status_code == 200
        except httpx.HTTPError as error:
            health, reachable = None, False
            print(f"\nThe server at {args.base_url} isn't answering ({error}).")
        if not reachable:
            rep.add("B0", "The API server answers /health", FAIL,
                    f"{args.base_url}/health -> {health.status_code if health else 'no answer'}. Start the server "
                    f"(python -m app) and run this again. Parts B and C were skipped.")
        else:
            await guarded("B", section_b(rep, con, redis, http, args, offset))
            await guarded("C", section_c(rep, con, redis, http))
    finally:
        await http.aclose()
        await redis.aclose()
        await con.close()

    out = args.out
    out.write_text(rep.markdown(), encoding="utf-8")
    c = rep.counts()
    print(f"\n{c[PASS]} passed, {c[FAIL]} failed, {c[WARN]} warnings, {c[INFO]} for information.")
    print(f"Written to {out}")
    return 1 if c[FAIL] else 0


def main() -> None:
    sys.stdout.reconfigure(errors="replace")
    parser = argparse.ArgumentParser(prog="python -m audit", description=__doc__.split("\n\n")[0])
    parser.add_argument("--base-url", default="http://localhost:8080", help="the running API (default %(default)s)")
    parser.add_argument("--email", default="owner@parco.example", help="the owner whose figures part B checks")
    parser.add_argument("--password", default="demo1234")
    parser.add_argument("--out", type=Path, default=PROJECT_DIR / "AUDIT_RESULTS.md",
                        help="where to write the results (default AUDIT_RESULTS.md)")
    sys.exit(asyncio.run(run(parser.parse_args())))


if __name__ == "__main__":
    main()
