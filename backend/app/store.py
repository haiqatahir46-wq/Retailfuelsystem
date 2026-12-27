"""All of the API's SQL, on the fuelmanagementsystemdb tables.

Every method that reads or changes a station's data takes the signed-in
owner's id and checks the station is theirs, so one owner can never read
or change another owner's stations, even with a guessed id. Results are
JSON-ready dicts shaped like the Flutter app's models: ids as strings,
amounts as numbers, times as ISO-8601 UTC.

Amounts stay Decimal (exact, like the numeric columns) through every
calculation and become JSON numbers only at the end (_num).
"""
from __future__ import annotations

import contextlib
import json
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any, AsyncIterator

import asyncpg

from . import calculations as calc
from .validation import ApiError

# The tables' `timestamp` columns hold station-local time; this turns one
# into an absolute time, so it reaches the app as a correct UTC string.
_ABSOLUTE = "AT TIME ZONE current_setting('TimeZone')"

# Sorts fuel_products rows into calc.GRADES order.
_GRADE_ORDER = "array_position(ARRAY['Petrol', 'Diesel', 'Hi-Octane']::text[], fp.name::text)"

# Each sales period's rows, oldest -> newest, in station-local timestamps
# like sales.sale_time (so the sale_time index is used). The same buckets as
# calc.period_buckets: the audit compares the two.
_SALES_BUCKETS = {
    "today": """
        SELECT 1::bigint AS n, 'Today'::text AS label,
               date_trunc('day', localtimestamp) AS start_at,
               date_trunc('day', localtimestamp) + interval '1 day' AS end_at""",
    "weekly": """
        SELECT n, 'Day ' || n AS label, start_at, start_at + interval '1 day' AS end_at
        FROM (SELECT row_number() OVER (ORDER BY b) AS n, b AS start_at
              FROM generate_series(date_trunc('day', localtimestamp) - interval '6 days',
                                   date_trunc('day', localtimestamp), interval '1 day') AS b) AS days""",
    "monthly": """
        SELECT n, 'Week ' || n AS label, start_at, start_at + interval '7 days' AS end_at
        FROM (SELECT row_number() OVER (ORDER BY b) AS n, b AS start_at
              FROM generate_series(date_trunc('day', localtimestamp) - interval '27 days',
                                   date_trunc('day', localtimestamp) - interval '6 days',
                                   interval '7 days') AS b) AS weeks""",
    "yearly": """
        SELECT n, 'Month ' || n AS label, start_at, start_at + interval '1 month' AS end_at
        FROM (SELECT row_number() OVER (ORDER BY b) AS n, b AS start_at
              FROM generate_series(date_trunc('month', localtimestamp) - interval '11 months',
                                   date_trunc('month', localtimestamp), interval '1 month') AS b) AS months""",
}

# Each tank with its grade and the litres already on order. Current volume
# is the stored tanks.current_volume; pending litres count against the room
# to reorder.
_TANK_SELECT = """
    SELECT t.tank_id, t.station_id, fp.name AS fuel_name,
           t.capacity_liters AS capacity, t.low_stock_threshold AS threshold,
           t.current_volume, COALESCE(pending.liters, 0) AS pending_liters
    FROM tanks t
    JOIN fuel_products fp ON fp.product_id = t.product_id
    LEFT JOIN LATERAL (
        SELECT SUM(po.liters_ordered) AS liters FROM purchase_orders po
        WHERE po.tank_id = t.tank_id AND po.status = 'pending'
    ) AS pending ON true"""


# The price per litre of a tank's fuel in effect at {at} (a station-local
# timestamp): the price_history row covering that moment, or the product's
# current price when the history has none. The audit's check A2 compares
# every sale's price with the same list.
_PRICE_AT = """COALESCE(
        (SELECT ph.price FROM price_history ph
         WHERE ph.product_id = t.product_id AND ph.effective_from <= {at}
           AND (ph.effective_to IS NULL OR {at} < ph.effective_to)
         ORDER BY ph.effective_from DESC LIMIT 1),
        fp.current_price)"""

# A UTC time passed as $n, as station-local time (like sales.sale_time).
_LOCAL = "(${n}::timestamptz AT TIME ZONE current_setting('TimeZone'))"


class NotEnoughFuel(Exception):
    """A fill bigger than what its tank holds: saving it would take the
    tank below empty. in_tank is what is left for this fill; waiting is the
    litres held back for the station's sales waiting to be saved
    (app/waiting_sales.py), already taken out of in_tank."""

    def __init__(self, in_tank: Decimal, waiting: Decimal = Decimal("0")):
        super().__init__(f"the tank holds only {in_tank} L")
        self.in_tank = in_tank
        self.waiting = waiting

    def refusal(self, litres: Decimal) -> str:
        """The message for the agent (Claude), with what it should do instead."""
        if self.waiting:
            return (f"Not saved: the tank has only {self.in_tank} L left for it ({self.waiting} L are held for "
                    f"sales waiting to be saved), less than this {litres} L fill. Flag the fill instead.")
        return f"Not saved: the tank holds only {self.in_tank} L, less than this {litres} L fill. Flag the fill instead."


# pg_advisory_lock(STATION_LOCKS, <station id>): the lock store.station_lock
# takes. The first number keeps these apart from any other advisory lock.
STATION_LOCKS = 7301


def _num(value: Decimal | int | float | None) -> float | None:
    return None if value is None else float(value)


def _iso(moment: datetime | None) -> str | None:
    if moment is None:
        return None
    return moment.astimezone(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")


def _json_value(value: Any) -> Any:
    # Litres and rupees go into the audit log as JSON numbers, like the ones
    # the Dart backend writes (a 2-decimal amount is exact as a float).
    return float(value) if isinstance(value, Decimal) else str(value)


def _json(value: dict[str, Any] | None) -> str | None:
    return None if value is None else json.dumps(value, default=_json_value)


class Store:
    def __init__(self, pool: asyncpg.Pool | asyncpg.Connection):
        # Usually the pool. Inside station_lock it is the one connection that
        # holds the lock, so everything done under the lock uses it too.
        self._pool = pool

    @contextlib.asynccontextmanager
    async def _transaction(self) -> AsyncIterator[asyncpg.Connection]:
        if isinstance(self._pool, asyncpg.Pool):
            async with self._pool.acquire() as con, con.transaction():
                yield con
        else:
            async with self._pool.transaction():
                yield self._pool

    @contextlib.asynccontextmanager
    async def station_lock(self, station_id: int) -> AsyncIterator[Store]:
        """Holds the station's lock (a PostgreSQL advisory lock) and yields a
        Store on the connection that holds it. Only one holder at a time, in
        any process: the API server and the Python agent can't both add to,
        flag or save a station's waiting sales at once (app/waiting_sales.py).
        The lock is a session lock, so it outlasts a transaction committed
        under it; it ends with the block, or when the connection closes."""
        con: asyncpg.Connection = await self._pool.acquire()
        try:
            await con.execute("SELECT pg_advisory_lock($1::int4, $2::int4)", STATION_LOCKS, station_id)
        except BaseException:
            await self._pool.release(con)
            raise
        try:
            yield Store(con)
        finally:
            try:
                await con.execute("SELECT pg_advisory_unlock($1::int4, $2::int4)", STATION_LOCKS, station_id)
            except Exception:  # noqa: BLE001 - closing the connection is what releases the lock then
                con.terminate()
            await self._pool.release(con)

    async def ping(self) -> None:
        await self._pool.fetchval("SELECT 1")

    async def local_now(self) -> datetime:
        """The station-local time, as the database sees it."""
        return await self._pool.fetchval("SELECT localtimestamp")

    # ---- Audit log ----------------------------------------------------------

    @staticmethod
    async def _audit(
        con: asyncpg.Connection,
        *,
        user_id: int,
        action: str,
        table: str,
        record_id: int,
        old: dict[str, Any] | None = None,
        new: dict[str, Any] | None = None,
    ) -> None:
        """Records who changed what, in the same transaction as the change,
        so the log never shows a change that didn't happen."""
        await con.execute(
            """INSERT INTO audit_log (user_id, action, table_name, record_id, old_value, new_value, action_time)
               VALUES ($1, $2, $3, $4, $5::jsonb, $6::jsonb, localtimestamp)""",
            user_id, action, table, record_id, _json(old), _json(new),
        )

    # ---- Owners -------------------------------------------------------------

    async def sign_up(
        self, *, name: str, email: str, password: str, station_name: str, station_count: int
    ) -> dict[str, Any] | None:
        """Creates the owner and their signup stations in one transaction.
        None when the email is taken. The password is hashed by PostgreSQL
        (pgcrypto bcrypt) and never stored as typed."""
        async with self._pool.acquire() as con, con.transaction():
            row = await con.fetchrow(
                """INSERT INTO users (username, password_hash, role, full_name, email)
                   VALUES (lower($1), crypt($2, gen_salt('bf')), 'owner', $3, $4)
                   ON CONFLICT DO NOTHING
                   RETURNING user_id, full_name, email, created_at""",
                email, password, name, email,
            )
            if row is None:
                return None
            stations = calc.signup_stations(station_name, station_count)
            for station, status in stations:
                await con.execute(
                    "INSERT INTO stations (owner_id, name, status) VALUES ($1, $2, $3)",
                    row["user_id"], station, status,
                )
            await self._audit(con, user_id=row["user_id"], action="INSERT", table="users",
                              record_id=row["user_id"],
                              new={"email": email, "role": "owner", "stations": len(stations)})
            return _owner_json(row)

    async def verify_login(self, login: str, password: str) -> dict[str, Any] | None:
        """The active account whose email (or username) and password match,
        with its role, or None. A password_hash that isn't a bcrypt hash
        (typed into the table by hand, say) never matches, instead of
        making crypt() fail."""
        row = await self._pool.fetchrow(
            """SELECT user_id, full_name, email, created_at, role, two_step_enabled FROM users
               WHERE (lower(email) = lower($1) OR lower(username) = lower($1))
                 AND is_active
                 AND CASE WHEN password_hash LIKE '$2_$%'
                          THEN password_hash = crypt($2, password_hash)
                          ELSE false END
               ORDER BY user_id LIMIT 1""",
            login, password,
        )
        if row is None:
            return None
        return {**_owner_json(row), "role": row["role"], "twoStep": row["two_step_enabled"]}

    async def owner(self, owner_id: int) -> dict[str, Any] | None:
        row = await self._pool.fetchrow(
            "SELECT user_id, full_name, email, created_at FROM users WHERE user_id = $1 AND is_active", owner_id
        )
        return None if row is None else _owner_json(row)

    # ---- Two-step login ---------------------------------------------------------
    # The shared secrets are stored encrypted (pgcrypto, with TWO_STEP_KEY);
    # PostgreSQL decrypts them only for the code check.

    async def two_step_enabled(self, owner_id: int) -> bool:
        return bool(await self._pool.fetchval("SELECT two_step_enabled FROM users WHERE user_id = $1", owner_id))

    async def set_two_step_pending(self, owner_id: int, secret: str, key: str) -> None:
        """Keeps a new secret until a first code from the phone confirms it."""
        await self._pool.execute(
            "UPDATE users SET two_step_pending = pgp_sym_encrypt($2, $3) WHERE user_id = $1", owner_id, secret, key,
        )

    async def two_step_pending(self, owner_id: int, key: str) -> str | None:
        return await self._pool.fetchval(
            "SELECT pgp_sym_decrypt(two_step_pending, $2) FROM users WHERE user_id = $1 AND two_step_pending IS NOT NULL",
            owner_id, key,
        )

    async def two_step_secret(self, owner_id: int, key: str) -> str | None:
        """The secret to check a code against, while two-step login is on."""
        return await self._pool.fetchval(
            "SELECT pgp_sym_decrypt(two_step_secret, $2) FROM users WHERE user_id = $1 AND two_step_enabled",
            owner_id, key,
        )

    async def enable_two_step(self, owner_id: int) -> bool:
        """Turns two-step login on with the confirmed pending secret."""
        async with self._pool.acquire() as con, con.transaction():
            done = await con.execute(
                """UPDATE users SET two_step_secret = two_step_pending, two_step_pending = NULL, two_step_enabled = true
                   WHERE user_id = $1 AND two_step_pending IS NOT NULL""",
                owner_id,
            )
            if done != "UPDATE 1":
                return False
            await self._audit(con, user_id=owner_id, action="UPDATE", table="users", record_id=owner_id,
                              old={"two_step": "off"}, new={"two_step": "on"})
            return True

    async def disable_two_step(self, owner_id: int) -> None:
        async with self._pool.acquire() as con, con.transaction():
            await con.execute(
                """UPDATE users SET two_step_secret = NULL, two_step_pending = NULL, two_step_enabled = false
                   WHERE user_id = $1""",
                owner_id,
            )
            await self._audit(con, user_id=owner_id, action="UPDATE", table="users", record_id=owner_id,
                              old={"two_step": "on"}, new={"two_step": "off"})

    # ---- Stations -----------------------------------------------------------

    async def owns_station(self, owner_id: int, station_id: int) -> bool:
        return await self._pool.fetchval(
            "SELECT EXISTS (SELECT 1 FROM stations WHERE id = $1 AND owner_id = $2)", station_id, owner_id
        )

    async def stations(self, owner_id: int) -> list[dict[str, Any]]:
        rows = await self._pool.fetch(
            "SELECT id, name, address, status FROM stations WHERE owner_id = $1 ORDER BY id", owner_id
        )
        return [await self._station_json(row) for row in rows]

    async def station(self, owner_id: int, station_id: int) -> dict[str, Any] | None:
        row = await self._pool.fetchrow(
            "SELECT id, name, address, status FROM stations WHERE id = $1 AND owner_id = $2",
            station_id, owner_id,
        )
        return None if row is None else await self._station_json(row)

    async def create_station(
        self,
        *,
        owner_id: int,
        name: str,
        location: str,
        nozzle_counts: dict[str, int],
        capacities: dict[str, Decimal],
    ) -> dict[str, Any]:
        """A station set up through Add Station, in one transaction. Each grade
        with a capacity above 0 gets a tank at the default threshold, empty
        until a delivery is recorded; each nozzle goes where
        calc.nozzle_layout puts it, on its grade's tank. The caller has made
        sure every grade with nozzles has a capacity."""
        slots = calc.nozzle_layout(nozzle_counts)
        async with self._pool.acquire() as con, con.transaction():
            station_id = await con.fetchval(
                """INSERT INTO stations (owner_id, name, address, no_of_nozzles)
                   VALUES ($1, $2, $3, $4) RETURNING id""",
                owner_id, name, location, len(slots),
            )
            await self._audit(con, user_id=owner_id, action="INSERT", table="stations", record_id=station_id,
                              new={"name": name, "address": location, "nozzles": len(slots),
                                   "capacities": capacities})
            products = {
                r["name"]: r["product_id"]
                for r in await con.fetch(
                    "SELECT product_id, name FROM fuel_products WHERE name = ANY($1::text[])", list(calc.GRADES)
                )
            }
            tanks: dict[str, int] = {}
            for grade in calc.GRADES:
                capacity = capacities.get(grade, calc.ZERO)
                if capacity > 0:
                    tanks[grade] = await con.fetchval(
                        """INSERT INTO tanks (station_id, product_id, capacity_liters, low_stock_threshold, current_volume)
                           VALUES ($1, $2, $3, $4, 0) RETURNING tank_id""",
                        station_id, products[grade], capacity, calc.default_threshold(capacity),
                    )
            pumps: dict[int, int] = {}
            for slot in slots:
                if slot.pump_number not in pumps:
                    pumps[slot.pump_number] = await con.fetchval(
                        "INSERT INTO pumps (station_id, pump_number) VALUES ($1, $2) RETURNING pump_id",
                        station_id, slot.pump_number,
                    )
                await con.execute(
                    "INSERT INTO nozzles (pump_id, tank_id, nozzle_number) VALUES ($1, $2, $3)",
                    pumps[slot.pump_number], tanks[slot.grade], slot.nozzle_number,
                )
        return await self.station(owner_id, station_id)  # type: ignore[return-value]

    async def update_station(
        self, *, owner_id: int, station_id: int, name: str | None, location: str | None
    ) -> dict[str, Any] | None:
        """Renames a station and/or changes its location (the address
        column). Editing the location never touches the name. None when the
        station isn't the owner's."""
        async with self._pool.acquire() as con, con.transaction():
            updated = await con.fetchval(
                """UPDATE stations
                   SET name = COALESCE($1, name), address = COALESCE($2, address)
                   WHERE id = $3 AND owner_id = $4 RETURNING id""",
                name, location, station_id, owner_id,
            )
            if updated is None:
                return None
            await self._audit(con, user_id=owner_id, action="UPDATE", table="stations", record_id=station_id,
                              new={k: v for k, v in (("name", name), ("address", location)) if v is not None})
        return await self.station(owner_id, station_id)

    async def set_station_status(self, *, owner_id: int, station_id: int, status: str) -> dict[str, Any] | None:
        """Suspends a station the owner has sold ("suspended"), or makes a
        suspended one active again ("active"). None when the station isn't
        the owner's. A station still being set up (pending) can't be either,
        and the owner's last station that isn't suspended can't be
        suspended, since the app needs one to show. The owner's stations are
        locked while this is checked, so two suspensions at the same moment
        can't both pass that check. Setting the status it already has
        changes nothing."""
        async with self._pool.acquire() as con, con.transaction():
            rows = await con.fetch(
                "SELECT id, status FROM stations WHERE owner_id = $1 ORDER BY id FOR UPDATE", owner_id
            )
            current = next((r["status"] for r in rows if r["id"] == station_id), None)
            if current is None:
                return None
            if current != status:
                if current == "pending":
                    raise ApiError(422, "This station isn't set up yet, so it can't be suspended or made active.")
                if status == "suspended" and sum(r["status"] != "suspended" for r in rows) <= 1:
                    raise ApiError(422, "You can't suspend all your stations. Keep at least one active.")
                await con.execute("UPDATE stations SET status = $1 WHERE id = $2", status, station_id)
                await self._audit(con, user_id=owner_id, action="UPDATE", table="stations", record_id=station_id,
                                  old={"status": current}, new={"status": status})
        return await self.station(owner_id, station_id)

    async def station_suspended(self, station_id: int) -> bool:
        return await self._pool.fetchval(
            "SELECT EXISTS (SELECT 1 FROM stations WHERE id = $1 AND status = 'suspended')", station_id
        )

    async def nozzle_station_suspended(self, nozzle_id: int) -> bool:
        """Whether the nozzle is on a suspended station's pumps."""
        return await self._pool.fetchval(
            """SELECT EXISTS (SELECT 1 FROM nozzles n
                              JOIN pumps p ON p.pump_id = n.pump_id
                              JOIN stations st ON st.id = p.station_id
                              WHERE n.nozzle_id = $1 AND st.status = 'suspended')""",
            nozzle_id,
        )

    # ---- Station devices ----------------------------------------------------

    async def set_device_password(self, *, owner_id: int | None, station_id: int, password: str) -> bool:
        """Sets the password a station's device signs in with, hashed by
        PostgreSQL (pgcrypto bcrypt), never stored as typed. With owner_id,
        only that owner's station; None (the command-line tool, run by
        whoever looks after the database) any station. False when there is
        no such station. The audit log records that it changed, never the
        password."""
        async with self._pool.acquire() as con, con.transaction():
            row = await con.fetchrow(
                """UPDATE stations SET device_password_hash = crypt($1, gen_salt('bf'))
                   WHERE id = $2 AND ($3::int IS NULL OR owner_id = $3::int)
                   RETURNING id, owner_id""",
                password, station_id, owner_id,
            )
            if row is None:
                return False
            await self._audit(con, user_id=row["owner_id"], action="UPDATE", table="stations",
                              record_id=station_id, new={"device_password": "changed"})
        return True

    async def verify_device_login(self, station_id: int, password: str) -> dict[str, Any] | None:
        """The station whose id and device password match, or None (also
        for a station with no password set, so no device can sign in to it
        until its owner sets one)."""
        row = await self._pool.fetchrow(
            """SELECT id, name FROM stations
               WHERE id = $1
                 AND CASE WHEN device_password_hash LIKE '$2_$%'
                          THEN device_password_hash = crypt($2, device_password_hash)
                          ELSE false END""",
            station_id, password,
        )
        return None if row is None else {"id": str(row["id"]), "name": row["name"]}

    async def verify_station_sign_in(self, station_id: int, password: str) -> dict[str, Any] | None:
        """For signing in to the app with a station's id and password (the
        same password its device uses): the station and its owner's id and
        name, or None. The owner's account must be active, as for their own
        sign-in."""
        row = await self._pool.fetchrow(
            """SELECT st.id, st.name, u.user_id, u.full_name, u.created_at
               FROM stations st JOIN users u ON u.user_id = st.owner_id
               WHERE st.id = $1 AND u.is_active
                 AND CASE WHEN st.device_password_hash LIKE '$2_$%'
                          THEN st.device_password_hash = crypt($2, st.device_password_hash)
                          ELSE false END""",
            station_id, password,
        )
        if row is None:
            return None
        return {"station": {"id": str(row["id"]), "name": row["name"]},
                "owner_id": row["user_id"], "owner_name": row["full_name"],
                "owner_since": row["created_at"].date().isoformat()}

    async def station_owner(self, station_id: int) -> dict[str, Any] | None:
        """The station's name and its owner's email (for the command-line tool)."""
        row = await self._pool.fetchrow(
            """SELECT st.name, u.email FROM stations st JOIN users u ON u.user_id = st.owner_id
               WHERE st.id = $1""",
            station_id,
        )
        return None if row is None else dict(row)

    # ---- Sales --------------------------------------------------------------

    async def sales(self, station_id: int, period: str) -> list[dict[str, Any]]:
        """Litres and revenue per grade in each of [period]'s rows, oldest
        first (voided sales left out). Revenue is what the sales actually
        took (sales.total_amount, each sale at its own price), not today's
        price times the litres. A row with no sales is all zeros, so a chart
        always gets every day/week/month."""
        buckets = _SALES_BUCKETS[period]
        rows = await self._pool.fetch(
            f"""WITH buckets AS ({buckets})
                SELECT b.label,
                       COALESCE(SUM(s.liters) FILTER (WHERE fp.name = 'Petrol'), 0) AS petrol,
                       COALESCE(SUM(s.liters) FILTER (WHERE fp.name = 'Diesel'), 0) AS diesel,
                       COALESCE(SUM(s.liters) FILTER (WHERE fp.name = 'Hi-Octane'), 0) AS octane,
                       COALESCE(SUM(s.total_amount) FILTER (WHERE fp.name = 'Petrol'), 0) AS petrol_revenue,
                       COALESCE(SUM(s.total_amount) FILTER (WHERE fp.name = 'Diesel'), 0) AS diesel_revenue,
                       COALESCE(SUM(s.total_amount) FILTER (WHERE fp.name = 'Hi-Octane'), 0) AS octane_revenue
                FROM buckets b
                LEFT JOIN sales s
                       ON s.station_id = $1 AND s.status = 'completed'
                      AND s.sale_time >= b.start_at AND s.sale_time < b.end_at
                LEFT JOIN nozzles n ON n.nozzle_id = s.nozzle_id
                LEFT JOIN tanks t ON t.tank_id = n.tank_id
                LEFT JOIN fuel_products fp ON fp.product_id = t.product_id
                GROUP BY b.n, b.label
                ORDER BY b.n""",
            station_id,
        )
        return [
            {
                "label": r["label"],
                "petrolL": _num(r["petrol"]),
                "dieselL": _num(r["diesel"]),
                "octaneL": _num(r["octane"]),
                "petrolRevenue": _num(r["petrol_revenue"]),
                "dieselRevenue": _num(r["diesel_revenue"]),
                "octaneRevenue": _num(r["octane_revenue"]),
                "totalRevenue": _num(r["petrol_revenue"] + r["diesel_revenue"] + r["octane_revenue"]),
            }
            for r in rows
        ]

    async def summary(self, station_id: int, period: str) -> dict[str, Any]:
        """Revenue, cost and gross profit per grade over a whole period (the
        milestone plan's gross-profit report). Cost is the weighted average
        cost of every delivery into that grade's tanks up to the period's end
        (see calc.weighted_average_cost and calc.gross_profit)."""
        now = await self.local_now()
        start, end = calc.period_window(period, now)
        sold = {
            r["name"]: r
            for r in await self._pool.fetch(
                """SELECT fp.name, SUM(s.liters) AS liters, SUM(s.total_amount) AS revenue
                   FROM sales s
                   JOIN nozzles n ON n.nozzle_id = s.nozzle_id
                   JOIN tanks t ON t.tank_id = n.tank_id
                   JOIN fuel_products fp ON fp.product_id = t.product_id
                   WHERE s.station_id = $1 AND s.status = 'completed'
                     AND s.sale_time >= $2 AND s.sale_time < $3
                   GROUP BY fp.name""",
                station_id, start, end,
            )
        }
        delivered: dict[str, list[tuple[Decimal, Decimal]]] = {grade: [] for grade in calc.GRADES}
        for r in await self._pool.fetch(
            """SELECT fp.name, d.liters_delivered, d.cost_per_liter
               FROM deliveries d
               JOIN tanks t ON t.tank_id = d.tank_id
               JOIN fuel_products fp ON fp.product_id = t.product_id
               WHERE t.station_id = $1 AND d.delivery_date < $2""",
            station_id, end,
        ):
            delivered.setdefault(r["name"], []).append((r["liters_delivered"], r["cost_per_liter"]))

        grades = []
        for grade in calc.GRADES:
            row = sold.get(grade)
            litres = row["liters"] if row else calc.ZERO
            revenue = row["revenue"] if row else calc.ZERO
            grades.append((grade, calc.gross_profit(litres, revenue, calc.weighted_average_cost(delivered[grade]))))
        totals = calc.total_profit([p for _, p in grades])
        return {
            "period": period,
            "from": start.isoformat(),
            "to": end.isoformat(),
            "grades": [{"fuelName": grade, **_profit_json(p)} for grade, p in grades],
            "totals": _profit_json(totals),
        }

    # ---- Tanks --------------------------------------------------------------

    async def tanks(self, station_id: int) -> list[dict[str, Any]]:
        rows = await self._pool.fetch(
            f"{_TANK_SELECT} WHERE t.station_id = $1 ORDER BY {_GRADE_ORDER}, t.tank_id", station_id
        )
        return [_tank_json(r) for r in rows]

    async def owned_tank(self, owner_id: int, tank_id: int) -> dict[str, Any] | None:
        row = await self._pool.fetchrow(
            f"""{_TANK_SELECT}
                JOIN stations st ON st.id = t.station_id
                WHERE t.tank_id = $1 AND st.owner_id = $2""",
            tank_id, owner_id,
        )
        return None if row is None else _tank_json(row)

    async def set_threshold(self, *, owner_id: int, tank_id: int, litres: Decimal, previous: float) -> None:
        """Sets a tank's reorder threshold and logs old and new. The caller
        has checked the tank is the owner's and the value fits; the table's
        CHECK constraint guards the capacity rule again."""
        async with self._pool.acquire() as con, con.transaction():
            await con.execute("UPDATE tanks SET low_stock_threshold = $1 WHERE tank_id = $2", litres, tank_id)
            await self._audit(con, user_id=owner_id, action="UPDATE", table="tanks", record_id=tank_id,
                              old={"low_stock_threshold": previous}, new={"low_stock_threshold": litres})

    # ---- Nozzles ------------------------------------------------------------

    async def nozzles(self, station_id: int) -> list[dict[str, Any]]:
        """The station's nozzles as stored, with each one's latest completed
        sale. Live readings from Redis are laid over these by the API."""
        rows = await self._pool.fetch(
            f"""SELECT n.nozzle_id, p.pump_number, n.nozzle_number, fp.name AS fuel_name, n.status,
                       (n.status_updated_at {_ABSOLUTE}) AS status_at,
                       COALESCE(last_sale.liters, 0) AS liters,
                       (last_sale.sale_time {_ABSOLUTE}) AS sold_at
                FROM nozzles n
                JOIN pumps p ON p.pump_id = n.pump_id
                JOIN tanks t ON t.tank_id = n.tank_id
                JOIN fuel_products fp ON fp.product_id = t.product_id
                LEFT JOIN LATERAL (
                    SELECT s.liters, s.sale_time FROM sales s
                    WHERE s.nozzle_id = n.nozzle_id AND s.status = 'completed'
                    ORDER BY s.sale_time DESC LIMIT 1
                ) AS last_sale ON true
                WHERE p.station_id = $1
                ORDER BY p.pump_number, n.nozzle_number""",
            station_id,
        )
        result = []
        for r in rows:
            last = r["sold_at"] if r["sold_at"] and r["sold_at"] > r["status_at"] else r["status_at"]
            result.append({
                "id": str(r["nozzle_id"]),
                "pumpNumber": r["pump_number"],
                "nozzleNumber": r["nozzle_number"],
                "fuelName": r["fuel_name"],
                "litres": _num(r["liters"]),
                "flowRate": 0.0,
                "lastUpdated": _iso(last),
                "status": r["status"],
            })
        return result

    async def station_has_nozzle(self, station_id: int, nozzle_id: int) -> bool:
        """Whether the nozzle is on that station's pumps: a station's device
        may only report its own nozzles."""
        return await self._pool.fetchval(
            """SELECT EXISTS (SELECT 1 FROM nozzles n JOIN pumps p ON p.pump_id = n.pump_id
                              WHERE n.nozzle_id = $1 AND p.station_id = $2)""",
            nozzle_id, station_id,
        )

    async def owns_nozzle(self, owner_id: int, nozzle_id: int) -> bool:
        return await self._pool.fetchval(
            """SELECT EXISTS (SELECT 1 FROM nozzles n
                              JOIN pumps p ON p.pump_id = n.pump_id
                              JOIN stations st ON st.id = p.station_id
                              WHERE n.nozzle_id = $1 AND st.owner_id = $2)""",
            nozzle_id, owner_id,
        )

    async def set_nozzle_status(self, nozzle_id: int, status: str) -> None:
        """Records a status change (not every reading: those stay in Redis)."""
        await self._pool.execute(
            """UPDATE nozzles SET status = $1::varchar, status_updated_at = localtimestamp
               WHERE nozzle_id = $2 AND status <> $1::varchar""",
            status, nozzle_id,
        )

    # ---- Pump fills and the AI sales agent ----------------------------------

    async def station_fills(self, station_id: int, limit: int = 50) -> list[dict[str, Any]]:
        """The agent's latest decisions on the station's fills, newest first."""
        rows = await self._pool.fetch(
            f"""SELECT pf.fill_id, pf.nozzle_id, p.pump_number, n.nozzle_number, pf.product, pf.liters,
                       (pf.ended_at {_ABSOLUTE}) AS ended_at, pf.decision, pf.reason, pf.sale_id,
                       s.total_amount, pf.model, (pf.decided_at {_ABSOLUTE}) AS decided_at
                FROM pump_fills pf
                JOIN nozzles n ON n.nozzle_id = pf.nozzle_id
                JOIN pumps p ON p.pump_id = n.pump_id
                LEFT JOIN sales s ON s.sale_id = pf.sale_id
                WHERE pf.station_id = $1
                ORDER BY pf.decided_at DESC, pf.fill_id DESC
                LIMIT $2""",
            station_id, limit,
        )
        return [
            {
                "id": str(r["fill_id"]),
                "nozzleId": str(r["nozzle_id"]),
                "pumpNumber": r["pump_number"],
                "nozzleNumber": r["nozzle_number"],
                "product": r["product"],
                "litres": _num(r["liters"]),
                "endedAt": _iso(r["ended_at"]),
                "decision": r["decision"],
                "reason": r["reason"],
                "saleId": None if r["sale_id"] is None else str(r["sale_id"]),
                "amount": _num(r["total_amount"]),
                "decidedBy": r["model"],
                "decidedAt": _iso(r["decided_at"]),
            }
            for r in rows
        ]

    async def fill_decided(self, stream_id: str) -> bool:
        return await self._pool.fetchval("SELECT EXISTS (SELECT 1 FROM pump_fills WHERE stream_id = $1)", stream_id)

    async def decided_fills(self, stream_ids: list[str]) -> set[str]:
        """Which of these fills already have a decision in pump_fills."""
        rows = await self._pool.fetch(
            "SELECT stream_id FROM pump_fills WHERE stream_id = ANY($1::varchar[])", stream_ids)
        return {r["stream_id"] for r in rows}

    async def fill_context(self, nozzle_id: int, ended_at: datetime) -> dict[str, Any] | None:
        """What the agent can look up about a fill's nozzle: its station,
        pump and nozzle numbers, the product its tank holds, that product's
        price when the fill ended, and the tank's stock. None when the
        nozzle no longer exists."""
        row = await self._pool.fetchrow(
            f"""SELECT st.id AS station_id, st.name AS station_name, p.pump_number, n.nozzle_number,
                       n.status AS nozzle_status, t.tank_id, t.capacity_liters, t.current_volume,
                       fp.name AS product, {_PRICE_AT.format(at='local.at')} AS price, local.at AS ended_local
                FROM nozzles n
                JOIN pumps p ON p.pump_id = n.pump_id
                JOIN stations st ON st.id = p.station_id
                JOIN tanks t ON t.tank_id = n.tank_id
                JOIN fuel_products fp ON fp.product_id = t.product_id
                CROSS JOIN (SELECT {_LOCAL.format(n=2)} AS at) AS local
                WHERE n.nozzle_id = $1""",
            nozzle_id, ended_at,
        )
        return None if row is None else dict(row)

    async def nozzle_recent_sales(self, nozzle_id: int, limit: int = 10) -> list[dict[str, Any]]:
        """The nozzle's latest completed sales, newest first (station-local times)."""
        rows = await self._pool.fetch(
            """SELECT liters, sale_time FROM sales
               WHERE nozzle_id = $1 AND status = 'completed'
               ORDER BY sale_time DESC, sale_id DESC LIMIT $2""",
            nozzle_id, limit,
        )
        return [{"litres": r["liters"], "at": r["sale_time"]} for r in rows]

    async def save_waiting_sales(self, sales: list[Any]) -> list[dict[str, Any]]:
        """Saves a station's batch of waiting sales (app/waiting_sales.py:
        WaitingSale, oldest first) in one transaction: for each, the sale at
        the price and amount worked out when it was accepted, its payment
        (Cash: the pump can't know how the customer paid), the stock-ledger
        entry, the lower tank level, and the agent's decision (pump_fills),
        at the times the fill ended and was decided.

        Each tank row is locked before its fuel is taken, so nothing else can
        take its last litres meanwhile. One result per sale, in order:
        "saved" (with its saleId), "flagged" (the tank no longer held the
        fill, so it is recorded as a flagged fill instead), "already" (it
        already had a decision) or "gone" (its nozzle was removed)."""
        results: list[dict[str, Any]] = []
        async with self._transaction() as con:
            done = {r["stream_id"] for r in await con.fetch(
                "SELECT stream_id FROM pump_fills WHERE stream_id = ANY($1::varchar[])", [s.stream_id for s in sales])}
            for s in sales:
                result: dict[str, Any] = {"fillId": s.stream_id, "decision": "already", "saleId": None,
                                          "litres": s.litres, "total": None}
                results.append(result)
                if s.stream_id in done:
                    continue
                tank = await con.fetchrow(
                    """SELECT t.tank_id, t.current_volume, p.station_id
                       FROM nozzles n JOIN tanks t ON t.tank_id = n.tank_id JOIN pumps p ON p.pump_id = n.pump_id
                       WHERE n.nozzle_id = $1 FOR UPDATE OF t""",
                    s.nozzle_id,
                )
                if tank is None:
                    result["decision"] = "gone"
                    continue
                ended, decided = _LOCAL.format(n=1), _LOCAL.format(n=2)
                if s.litres > tank["current_volume"]:
                    reason = (f"Accepted as a sale, but when the station's batch was saved its tank held only "
                              f"{tank['current_volume']} L, less than this {s.litres} L fill; please check it.")
                    await con.execute(
                        f"""INSERT INTO pump_fills (stream_id, station_id, nozzle_id, liters, ended_at, product,
                                                    decision, reason, model, decided_at)
                            VALUES ($3, $4, $5, $6, {ended}, $7, 'flagged', $8, $9, {decided})""",
                        s.ended_at, s.decided_at, s.stream_id, tank["station_id"], s.nozzle_id, s.litres,
                        s.product, reason[:500], s.model,
                    )
                    result["decision"] = "flagged"
                    continue
                sale_id = await con.fetchval(
                    f"""INSERT INTO sales (station_id, nozzle_id, liters, unit_price, total_amount, sale_time)
                        VALUES ($2, $3, $4, $5, $6, {ended})
                        RETURNING sale_id""",
                    s.ended_at, tank["station_id"], s.nozzle_id, s.litres, s.unit_price, s.total,
                )
                await con.execute(
                    f"""INSERT INTO payments (sale_id, payment_method, amount, paid_at)
                        VALUES ($2, 'Cash', $3, {ended})""",
                    s.ended_at, sale_id, s.total,
                )
                await con.execute(
                    f"""INSERT INTO stock_ledger (tank_id, change_liters, reference_type, reference_id, recorded_at)
                        VALUES ($2, $3, 'sale', $4, {ended})""",
                    s.ended_at, tank["tank_id"], -s.litres, sale_id,
                )
                await con.execute(
                    "UPDATE tanks SET current_volume = current_volume - $1 WHERE tank_id = $2",
                    s.litres, tank["tank_id"],
                )
                await con.execute(
                    f"""INSERT INTO pump_fills (stream_id, station_id, nozzle_id, liters, ended_at, product,
                                                decision, reason, sale_id, model, decided_at)
                        VALUES ($3, $4, $5, $6, {ended}, $7, 'saved', $8, $9, $10, {decided})""",
                    s.ended_at, s.decided_at, s.stream_id, tank["station_id"], s.nozzle_id, s.litres,
                    s.product, s.reason, sale_id, s.model,
                )
                result.update(decision="saved", saleId=sale_id, total=s.total)
        return results

    async def flag_fill(
        self, *, stream_id: str, nozzle_id: int, litres: Decimal, ended_at: datetime, reason: str, model: str
    ) -> bool:
        """Records a fill the agent didn't save as a sale, with its reason.
        False when the fill was already decided (or its nozzle is gone)."""
        status = await self._pool.execute(
            f"""INSERT INTO pump_fills (stream_id, station_id, nozzle_id, liters, ended_at, product,
                                        decision, reason, model)
                SELECT $1, p.station_id, n.nozzle_id, $3, {_LOCAL.format(n=4)}, fp.name, 'flagged', $5, $6
                FROM nozzles n
                JOIN pumps p ON p.pump_id = n.pump_id
                JOIN tanks t ON t.tank_id = n.tank_id
                JOIN fuel_products fp ON fp.product_id = t.product_id
                WHERE n.nozzle_id = $2
                ON CONFLICT (stream_id) DO NOTHING""",
            stream_id, nozzle_id, litres, ended_at, reason, model,
        )
        return status == "INSERT 0 1"

    # ---- Purchase orders ----------------------------------------------------

    async def purchase_orders(self, station_id: int) -> list[dict[str, Any]]:
        """The station's purchase orders, newest first (cancelled ones hidden)."""
        rows = await self._pool.fetch(
            f"""SELECT po.po_number, (po.ordered_at {_ABSOLUTE}) AS ordered_at, fp.name AS fuel_name,
                       po.tank_id, po.liters_ordered AS liters, po.vehicle, po.status
                FROM purchase_orders po
                JOIN tanks t ON t.tank_id = po.tank_id
                JOIN fuel_products fp ON fp.product_id = t.product_id
                WHERE po.station_id = $1 AND po.status <> 'cancelled'
                ORDER BY po.ordered_at DESC, po.purchase_order_id DESC""",
            station_id,
        )
        return [_order_json(r) for r in rows]

    async def place_order(
        self, *, owner_id: int, station_id: int, tank_id: int, litres: Decimal, vehicle: str
    ) -> dict[str, Any]:
        """Places a reorder for one of the station's tanks. The tank row is
        locked first, so two orders sent at once can't both fit into the
        same room; calc.reorder_problem decides whether this one fits. The
        PO number comes from the table's default (PO-<year>-<sequence>)."""
        async with self._pool.acquire() as con, con.transaction():
            locked = await con.fetchval(
                """SELECT t.tank_id FROM tanks t JOIN stations st ON st.id = t.station_id
                   WHERE t.tank_id = $1 AND t.station_id = $2 AND st.owner_id = $3
                   FOR UPDATE OF t""",
                tank_id, station_id, owner_id,
            )
            if locked is None:
                raise ApiError(404, "Tank not found.")
            tank = await con.fetchrow(f"{_TANK_SELECT} WHERE t.tank_id = $1", tank_id)
            problem = calc.reorder_problem(tank["capacity"], tank["current_volume"], tank["pending_liters"], litres)
            if problem:
                raise ApiError(422, problem)
            order = await con.fetchrow(
                f"""INSERT INTO purchase_orders (station_id, tank_id, liters_ordered, vehicle, ordered_by)
                    VALUES ($1, $2, $3, $4, $5)
                    RETURNING purchase_order_id, po_number, (ordered_at {_ABSOLUTE}) AS ordered_at,
                              tank_id, liters_ordered AS liters, vehicle, status""",
                station_id, tank_id, litres, vehicle, owner_id,
            )
            await self._audit(con, user_id=owner_id, action="INSERT", table="purchase_orders",
                              record_id=order["purchase_order_id"],
                              new={"po_number": order["po_number"], "tank_id": tank_id,
                                   "liters_ordered": litres, "status": "pending"})
            return _order_json({**dict(order), "fuel_name": tank["fuel_name"]})

    # ---- Vehicle log (vehicle_transactions) -----------------------------------

    async def vehicle_logs(self, station_id: int) -> list[dict[str, Any]]:
        """Today's vehicle log entries, newest first."""
        rows = await self._pool.fetch(
            f"""SELECT vt.id, vt.vehicle_type, vt.fuel_type, vt.liters, vt.amount, vt.status,
                       (vt.created_at {_ABSOLUTE}) AS logged_at, vt.nozzle_id, vt.plate_number
                FROM vehicle_transactions vt
                WHERE vt.station_id = $1 AND vt.created_at >= date_trunc('day', localtimestamp)
                ORDER BY vt.created_at DESC, vt.id DESC""",
            station_id,
        )
        return [_log_json(r) for r in rows]

    async def add_vehicle_log(
        self, *, owner_id: int, station_id: int, nozzle_id: int, fuel_type: str, vehicle: str,
        status: str, litres: Decimal | None, plate_number: str | None,
    ) -> dict[str, Any]:
        """Adds one entry to the station's vehicle log (the app's Logs tab),
        with its audit-log row. The amount is litres x the fuel's price now,
        worked out here and never taken from the app. Refuses a nozzle that
        isn't the station's (404) or pumps another fuel (422). A log entry is
        a record of the vehicle only: the sale itself, and its stock
        movement, come from the pump."""
        async with self._pool.acquire() as con, con.transaction():
            nozzle = await con.fetchrow(
                f"""SELECT n.nozzle_number, fp.name AS fuel_name, {_PRICE_AT.format(at="localtimestamp")} AS price
                    FROM nozzles n
                    JOIN pumps p ON p.pump_id = n.pump_id
                    JOIN tanks t ON t.tank_id = n.tank_id
                    JOIN fuel_products fp ON fp.product_id = t.product_id
                    WHERE n.nozzle_id = $1 AND p.station_id = $2""",
                nozzle_id, station_id,
            )
            if nozzle is None:
                raise ApiError(404, "Nozzle not found.")
            if nozzle["fuel_name"] != fuel_type:
                raise ApiError(422, f"That nozzle pumps {nozzle['fuel_name']}, not {fuel_type}.")
            amount = None if litres is None else calc.sale_total(litres, nozzle["price"])
            row = await con.fetchrow(
                f"""INSERT INTO vehicle_transactions (station_id, plate_number, fuel_type, liters, amount,
                                                      nozzle_number, vehicle_type, nozzle_id, status)
                    VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9)
                    RETURNING id, vehicle_type, fuel_type, liters, amount, status,
                              (created_at {_ABSOLUTE}) AS logged_at, nozzle_id, plate_number""",
                station_id, plate_number, fuel_type, litres, amount, nozzle["nozzle_number"], vehicle,
                nozzle_id, status,
            )
            await self._audit(con, user_id=owner_id, action="INSERT", table="vehicle_transactions",
                              record_id=row["id"],
                              new={"station_id": station_id, "nozzle_id": nozzle_id, "fuel_type": fuel_type,
                                   "liters": litres, "amount": amount, "vehicle_type": vehicle, "status": status})
            return _log_json(row)

    # ---- Sales forecast (app/forecast.py) -----------------------------------

    async def daily_sales(self, *, since: date, before: date,
                          station_id: int | None = None) -> list[tuple[int, str, date, Decimal]]:
        """Completed sales' litres per station, grade and station-local day,
        from [since] up to (not including) [before]; one station's or every
        station's. Days without sales have no row."""
        rows = await self._pool.fetch(
            """SELECT s.station_id, fp.name AS product, s.sale_time::date AS day, SUM(s.liters) AS litres
               FROM sales s
               JOIN nozzles n ON n.nozzle_id = s.nozzle_id
               JOIN tanks t ON t.tank_id = n.tank_id
               JOIN fuel_products fp ON fp.product_id = t.product_id
               WHERE s.status = 'completed' AND s.sale_time >= $1::date AND s.sale_time < $2::date
                 AND ($3::int IS NULL OR s.station_id = $3::int)
               GROUP BY 1, 2, 3""",
            since, before, station_id,
        )
        return [(r["station_id"], r["product"], r["day"], r["litres"]) for r in rows]

    async def latest_forecast_model(self) -> dict[str, Any] | None:
        """The newest trained network (forecast_models), or None: none yet,
        or the table isn't there (migration 010 not applied)."""
        try:
            row = await self._pool.fetchrow(
                "SELECT * FROM forecast_models ORDER BY trained_for DESC, model_id DESC LIMIT 1")
        except asyncpg.UndefinedTableError:
            return None
        return None if row is None else dict(row)

    async def newest_forecast_model_id(self) -> int | None:
        """The id of the network latest_forecast_model would return, without
        its weights (None: none yet, or no table), so the server can tell
        that its own has been replaced or deleted."""
        try:
            return await self._pool.fetchval(
                "SELECT model_id FROM forecast_models ORDER BY trained_for DESC, model_id DESC LIMIT 1")
        except asyncpg.UndefinedTableError:
            return None

    async def save_forecast_model(self, columns: dict[str, Any]) -> tuple[int | None, datetime | None]:
        """Saves a trained network and keeps only the newest
        forecast.KEEP_MODELS. (None, None) when the table isn't there."""
        from .forecast import KEEP_MODELS

        names = list(columns)
        values = ", ".join(f"${i}{'::jsonb' if name == 'weights' else ''}" for i, name in enumerate(names, 1))
        try:
            async with self._transaction() as con:
                row = await con.fetchrow(
                    f"INSERT INTO forecast_models ({', '.join(names)}) VALUES ({values}) "
                    "RETURNING model_id, trained_at",
                    *columns.values(),
                )
                await con.execute(
                    """DELETE FROM forecast_models WHERE model_id NOT IN
                           (SELECT model_id FROM forecast_models ORDER BY model_id DESC LIMIT $1)""",
                    KEEP_MODELS,
                )
        except asyncpg.UndefinedTableError:
            return None, None
        return row["model_id"], row["trained_at"]

    async def _station_json(self, row: asyncpg.Record) -> dict[str, Any]:
        return {
            "id": str(row["id"]),
            "name": row["name"],
            "location": row["address"] or "",
            "status": row["status"],
            "tanks": await self.tanks(row["id"]),
            "nozzles": await self.nozzles(row["id"]),
        }


# ---- JSON shapes (the app's models) ---------------------------------------------

def _owner_json(row: asyncpg.Record) -> dict[str, Any]:
    # "since": the day the account was made (station-local), for the app's
    # Profile ("2 Months" with PARCO).
    return {"id": str(row["user_id"]), "name": row["full_name"], "email": row["email"],
            "since": row["created_at"].date().isoformat()}


def _tank_json(row: asyncpg.Record) -> dict[str, Any]:
    return {
        "id": str(row["tank_id"]),
        "stationId": str(row["station_id"]),
        "fuelName": row["fuel_name"],
        "capacity": _num(row["capacity"]),
        "threshold": _num(row["threshold"]),
        "currentVolume": _num(row["current_volume"]),
        "pendingLitres": _num(row["pending_liters"]),
    }


def _order_json(row: dict[str, Any] | asyncpg.Record) -> dict[str, Any]:
    return {
        "poNumber": row["po_number"],
        "date": _iso(row["ordered_at"]),
        "fuelName": row["fuel_name"],
        "tankId": str(row["tank_id"]),
        "litres": _num(row["liters"]),
        "vehicle": row["vehicle"],
        "status": row["status"],
    }


def _log_json(row: asyncpg.Record) -> dict[str, Any]:
    return {
        "id": str(row["id"]),
        "vehicle": row["vehicle_type"],
        "fuelType": row["fuel_type"],
        "litres": _num(row["liters"]),
        "amount": _num(row["amount"]),
        "status": row["status"],
        "loggedAt": _iso(row["logged_at"]),
        "nozzleId": None if row["nozzle_id"] is None else str(row["nozzle_id"]),
        "plateNumber": row["plate_number"],
    }


def _profit_json(p: calc.Profit) -> dict[str, Any]:
    return {
        "litres": _num(p.litres),
        "revenue": _num(p.revenue),
        "averagePrice": _num(p.average_price),
        "costPerLitre": _num(p.cost_per_litre),
        "cogs": _num(p.cogs),
        "grossProfit": _num(p.gross_profit),
        "marginPercent": _num(p.margin_percent),
    }
