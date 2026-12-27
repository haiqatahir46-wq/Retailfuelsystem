"""Sales the AI sales agent accepted, waiting in Redis until their station has 10.

When the agent (the n8n workflow or agent/) judges a finished fill a real
sale, the sale isn't written to PostgreSQL at once. It waits in Redis, in the
hash sales-waiting:<station id>, with everything it needs: the nozzle and
tank, the product, the litres, the price in effect when the fill ended, the
amount and the agent's reason. When the station's 10th sale arrives, all 10
go to PostgreSQL in one transaction, oldest first, each with its payment,
stock-ledger row, the lower tank level and the agent's decision
(pump_fills). A flagged fill is no sale, so it is recorded at once, as
before.

A waiting sale is not in the app's reports or tank levels yet (they come
from PostgreSQL), but its fuel is held back: a new sale is refused when the
tank's stock, less the litres already waiting from it, is smaller than the
fill. GET /stations/<id>/fills lists the sales waiting.

What keeps this safe:
- One station at a time. Adding, flagging and saving hold the station's
  lock (store.station_lock, a PostgreSQL advisory lock), so the API server
  and the Python agent, in different processes, can't both count the same
  10 or sell the same litres.
- Nothing is lost between Redis and PostgreSQL. A batch is written in one
  transaction first, and only then taken out of Redis. If Redis fails in
  between, the next look at the station finds those fills in pump_fills and
  takes them out of Redis then, so none is saved twice.
- Each fill is decided once. A fill waiting here, or recorded in pump_fills,
  can't be saved or flagged again.

WaitingSales has the store methods the agents decide fills with
(fill_decided, fill_context, nozzle_recent_sales, save_fill_as_sale,
flag_fill), so both agents use it in place of the store.

A suspended station gets no 10th sale, so suspending it saves what it has
waiting, and a sale accepted for it afterwards (from a fill sent before)
is saved at once. `python -m app.save_waiting_sales` saves every station's
waiting sales at once, however many (before closing the books, say).
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

from . import cache as keys
from . import calculations as calc
from .store import NotEnoughFuel

log = logging.getLogger("parco.sales")

ZERO = Decimal("0")
NO_LITRES = Decimal("0.00")  # how a refusal shows an empty tank, like tanks.current_volume


@dataclass(frozen=True)
class WaitingSale:
    """One accepted sale, as it waits in Redis."""
    stream_id: str  # the fill's entry in the pump-fills stream
    station_id: int
    nozzle_id: int
    tank_id: int
    pump_number: int
    nozzle_number: int
    product: str
    litres: Decimal
    unit_price: Decimal
    total: Decimal
    ended_at: datetime  # UTC
    decided_at: datetime  # UTC
    reason: str
    model: str

    def to_json(self) -> str:
        # Amounts as strings: exact, like the numeric columns they go into.
        return json.dumps({
            "stationId": self.station_id, "nozzleId": self.nozzle_id, "tankId": self.tank_id,
            "pumpNumber": self.pump_number, "nozzleNumber": self.nozzle_number, "product": self.product,
            "litres": str(self.litres), "unitPrice": str(self.unit_price), "total": str(self.total),
            "endedAt": self.ended_at.isoformat(), "decidedAt": self.decided_at.isoformat(),
            "reason": self.reason, "model": self.model,
        })

    @classmethod
    def from_json(cls, stream_id: str, text: str) -> WaitingSale:
        d = json.loads(text)
        return cls(
            stream_id=stream_id, station_id=int(d["stationId"]), nozzle_id=int(d["nozzleId"]),
            tank_id=int(d["tankId"]), pump_number=int(d["pumpNumber"]), nozzle_number=int(d["nozzleNumber"]),
            product=str(d["product"]), litres=Decimal(d["litres"]), unit_price=Decimal(d["unitPrice"]),
            total=Decimal(d["total"]), ended_at=_utc(d["endedAt"]), decided_at=_utc(d["decidedAt"]),
            reason=str(d["reason"]), model=str(d["model"]),
        )

    def as_api(self) -> dict[str, Any]:
        """How GET /stations/<id>/fills shows it."""
        return {
            "fillId": self.stream_id, "nozzleId": str(self.nozzle_id), "pumpNumber": self.pump_number,
            "nozzleNumber": self.nozzle_number, "product": self.product, "litres": float(self.litres),
            "pricePerLitre": float(self.unit_price), "amount": float(self.total),
            "endedAt": _iso(self.ended_at), "reason": self.reason, "decidedBy": self.model,
            "decidedAt": _iso(self.decided_at),
        }


def _utc(text: str) -> datetime:
    moment = datetime.fromisoformat(text)
    if moment.tzinfo is None:
        raise ValueError(f"no time zone in {text!r}")
    return moment.astimezone(timezone.utc)


def _iso(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")


class WaitingSales:
    def __init__(self, store, redis, batch_size: int = keys.SALES_BATCH_SIZE):
        self.store = store
        self.redis = redis
        self.batch_size = batch_size

    # ---- What the agents read (straight from the store) -----------------------

    async def fill_context(self, nozzle_id: int, ended_at: datetime) -> dict[str, Any] | None:
        return await self.store.fill_context(nozzle_id, ended_at)

    async def nozzle_recent_sales(self, nozzle_id: int, limit: int = 10) -> list[dict[str, Any]]:
        return await self.store.nozzle_recent_sales(nozzle_id, limit)

    async def fill_decided(self, stream_id: str) -> bool:
        """Decided: waiting here as a sale, or recorded in pump_fills."""
        if await self.redis.hexists(keys.WAITING_SALES_INDEX, stream_id):
            return True
        return await self.store.fill_decided(stream_id)

    # ---- Deciding ---------------------------------------------------------------

    async def save_fill_as_sale(
        self, *, stream_id: str, nozzle_id: int, litres: Decimal, ended_at: datetime, reason: str, model: str
    ) -> dict[str, Any] | None:
        """Accepts the fill as a sale at the price in effect when it ended. It
        waits in Redis; when it is the station's 10th, the station's waiting
        sales are saved to PostgreSQL together.

        Raises NotEnoughFuel when the tank, less what the station's waiting
        sales hold back from it, has less than the fill, and LookupError when
        the nozzle no longer exists, before anything is kept. Returns None,
        changing nothing, when the fill was already decided. Otherwise: the
        sale (stationId, product, litres, unitPrice, total), how many sales
        the station now has waiting (waiting, of batchSize), and the batch
        saved with this one (saved: one result per sale, see
        store.save_waiting_sales; [] if none)."""
        first = await self.store.fill_context(nozzle_id, ended_at)
        if first is None:
            raise LookupError(f"nozzle {nozzle_id} no longer exists")
        station_id = first["station_id"]
        async with self.store.station_lock(station_id) as locked:
            waiting = await self._waiting(locked, station_id)
            if stream_id in waiting or await locked.fill_decided(stream_id):
                return None
            # The tank's stock again, now that nothing else can change this station's.
            context = await locked.fill_context(nozzle_id, ended_at)
            if context is None or context["station_id"] != station_id:
                raise LookupError(f"nozzle {nozzle_id} no longer exists")
            held = sum((s.litres for s in waiting.values() if s.tank_id == context["tank_id"]), ZERO)
            left = max(context["current_volume"] - held, NO_LITRES)
            if litres > left:
                raise NotEnoughFuel(left, held)
            sale = WaitingSale(
                stream_id=stream_id, station_id=station_id, nozzle_id=nozzle_id, tank_id=context["tank_id"],
                pump_number=context["pump_number"], nozzle_number=context["nozzle_number"],
                product=context["product"], litres=litres, unit_price=context["price"],
                total=calc.sale_total(litres, context["price"]), ended_at=ended_at.astimezone(timezone.utc),
                decided_at=datetime.now(timezone.utc), reason=reason, model=model,
            )
            await self.redis.hset(keys.waiting_sales_key(station_id), mapping={stream_id: sale.to_json()})
            await self.redis.hset(keys.WAITING_SALES_INDEX, mapping={stream_id: str(station_id)})
            waiting[stream_id] = sale
            # A fill sent before its station was suspended: no 10th sale will come.
            due = len(waiting) >= self.batch_size or await locked.station_suspended(station_id)
            saved: list[dict[str, Any]] = []
            if due:
                # The sale is kept in Redis already. If writing the batch
                # fails, nothing is lost: the batch is written with the
                # station's next sale (or by app.save_waiting_sales).
                try:
                    saved = await self._save(locked, station_id, waiting)
                except Exception:  # noqa: BLE001 - logged; the batch stays waiting
                    log.exception("Saving station %s's %d waiting sales failed; they stay waiting in Redis",
                                  station_id, len(waiting))
            return {"stationId": station_id, "product": sale.product, "litres": litres,
                    "unitPrice": sale.unit_price, "total": sale.total,
                    "waiting": 0 if saved else len(waiting), "batchSize": self.batch_size, "saved": saved}

    async def flag_fill(
        self, *, stream_id: str, nozzle_id: int, litres: Decimal, ended_at: datetime, reason: str, model: str
    ) -> bool:
        """Records a fill the agent didn't accept as a sale, in PostgreSQL at
        once. False when it was already decided (a waiting sale included),
        or its nozzle is gone."""
        context = await self.store.fill_context(nozzle_id, ended_at)
        if context is None:
            return False
        station_id = context["station_id"]
        async with self.store.station_lock(station_id) as locked:
            if await self.redis.hexists(keys.waiting_sales_key(station_id), stream_id):
                return False
            return await locked.flag_fill(stream_id=stream_id, nozzle_id=nozzle_id, litres=litres,
                                          ended_at=ended_at, reason=reason, model=model)

    # ---- Saving and listing ------------------------------------------------------

    async def save_now(self, station_id: int) -> list[dict[str, Any]]:
        """Saves the station's waiting sales now, however many (for a station
        being suspended, or `python -m app.save_waiting_sales`)."""
        async with self.store.station_lock(station_id) as locked:
            waiting = await self._waiting(locked, station_id)
            return await self._save(locked, station_id, waiting) if waiting else []

    async def waiting_for(self, station_id: int) -> list[WaitingSale]:
        """The station's waiting sales, oldest first."""
        sales = self._parse(await self.redis.hgetall(keys.waiting_sales_key(station_id)))
        return sorted(sales.values(), key=lambda s: (s.ended_at, s.stream_id))

    async def stations(self) -> list[int]:
        """The stations with sales waiting in Redis."""
        found: set[int] = set()
        async for key in self.redis.scan_iter(match=keys.WAITING_SALES_PATTERN):
            tail = key.rsplit(":", 1)[-1]
            if tail.isdecimal():
                found.add(int(tail))
        return sorted(found)

    # ---- Inside the station's lock --------------------------------------------

    async def _waiting(self, locked, station_id: int) -> dict[str, WaitingSale]:
        """The station's waiting sales. Any that already reached pump_fills (a
        batch saved just before Redis failed) are taken out of Redis here."""
        key = keys.waiting_sales_key(station_id)
        waiting = self._parse(await self.redis.hgetall(key))
        done = await locked.decided_fills(list(waiting)) if waiting else set()
        if done:
            await self.redis.hdel(key, *done)
            await self.redis.hdel(keys.WAITING_SALES_INDEX, *done)
            for stream_id in done:
                waiting.pop(stream_id, None)
        return waiting

    async def _save(self, locked, station_id: int, waiting: dict[str, WaitingSale]) -> list[dict[str, Any]]:
        """Writes the waiting sales to PostgreSQL, then takes them out of Redis."""
        batch = sorted(waiting.values(), key=lambda s: (s.ended_at, s.stream_id))
        results = await locked.save_waiting_sales(batch)
        done = [s.stream_id for s in batch]
        await self.redis.hdel(keys.waiting_sales_key(station_id), *done)
        await self.redis.hdel(keys.WAITING_SALES_INDEX, *done)
        # The Dashboard's cached reports would hide the new sales for a minute.
        await self.redis.delete(*[keys.sales_cache_key(station_id, p) for p in calc.SALES_PERIODS])
        counts = {d: sum(r["decision"] == d for r in results) for d in ("saved", "flagged", "already", "gone")}
        log.info("Station %s: saved its %d waiting sales (%s)", station_id, len(batch), counts)
        return results

    @staticmethod
    def _parse(raw: dict[str, str]) -> dict[str, WaitingSale]:
        sales: dict[str, WaitingSale] = {}
        for stream_id, text in raw.items():
            try:
                sales[stream_id] = WaitingSale.from_json(stream_id, text)
            except (ValueError, KeyError, TypeError, ArithmeticError):
                log.error("A waiting sale in Redis can't be read, so it is left there: %s = %r", stream_id, text)
        return sales
