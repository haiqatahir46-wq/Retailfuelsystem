"""The agent's tools, each set made for one fill.

Claude decides; this code does the rest. The tools take no ids, litres or
amounts from the model: they act on the one fill they were made for, find
its product in the database, and work out the money themselves. Whatever
the model writes, a sale can only ever be this fill, at its own litres and
the price list's price, and only if its tank holds that much fuel.

The store they are given is app.waiting_sales.WaitingSales: an accepted sale
waits in Redis until its station has 10, then the 10 are saved together.
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from app.store import NotEnoughFuel

log = logging.getLogger("parco.agent")

REASON_LIMIT = 500  # pump_fills.reason
LITRES = Decimal("0.01")

TEMPORARY = ("A temporary problem with the station's database stopped this. Don't call any more tools; "
             "the fill will be tried again later.")


class ToolRefused(Exception):
    """A tool call that can't go ahead; the message goes back to the model."""


class TemporaryProblem(Exception):
    """PostgreSQL, Redis or Claude failed for now: leave the fill queued and try it again later."""


class AgentStopped(Exception):
    """Something only a person can fix (no API key, an unknown model, no credit): the agent stops."""


@dataclass(frozen=True)
class Fill:
    stream_id: str
    nozzle_id: int
    litres: Decimal
    ended_at: datetime  # UTC

    @classmethod
    def from_entry(cls, stream_id: str, fields: dict[str, str]) -> Fill:
        """A queued fill, or ValueError for an entry that isn't one."""
        nozzle = fields.get("nozzleId", "")
        if not nozzle.isdecimal() or len(nozzle) > 9:
            raise ValueError(f"no valid nozzleId in {fields!r}")
        try:
            litres = Decimal(fields.get("litres", ""))
        except InvalidOperation:
            raise ValueError(f"no valid litres in {fields!r}") from None
        if not litres.is_finite() or litres <= 0:
            raise ValueError(f"no valid litres in {fields!r}")
        ended_at = datetime.fromisoformat(fields.get("endedAt", "").replace("Z", "+00:00"))
        if ended_at.tzinfo is None:
            raise ValueError(f"endedAt has no time zone in {fields!r}")
        return cls(stream_id, int(nozzle), litres.quantize(LITRES), ended_at)


@dataclass
class Decision:
    kind: str  # "saved", "flagged", or "already" (decided before, elsewhere)
    reason: str
    product: str
    sale: dict[str, Any] | None = None


def _plain(value: Any) -> Any:
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d %H:%M")
    return str(value)


def _json(value: dict[str, Any]) -> str:
    return json.dumps(value, default=_plain)


class FillTools:
    """The four tools for one fill, and the decision they record."""

    def __init__(self, fill: Fill, store, model: str, context: dict[str, Any],
                 live: dict[str, str] | None = None):
        self.fill = fill
        self.store = store
        self.model = model
        self.context = context
        self.live = live or None
        self.decision: Decision | None = None
        self.problem: Exception | None = None
        self.stop_reason: str | None = None

    # ---- The tools ----------------------------------------------------------

    async def look_up_nozzle(self) -> str:
        c = self.context
        return _json({
            "station": c["station_name"],
            "pump": c["pump_number"],
            "nozzle": c["nozzle_number"],
            "product": c["product"],
            "pricePerLitre": c["price"],
            "tankLitresNow": c["current_volume"],
            "tankCapacity": c["capacity_liters"],
            "nozzleStatus": c["nozzle_status"],
            "lastLiveReading": self.live,
            "fill": {"litres": self.fill.litres, "endedAt": c["ended_local"]},
        })

    async def recent_sales(self) -> str:
        self._check_open()
        try:
            rows = await self.store.nozzle_recent_sales(self.fill.nozzle_id)
        except Exception as error:  # noqa: BLE001 - any failure here is the database's
            self._fail(error)
        litres = [r["litres"] for r in rows]
        return _json({
            "recentSales": [{"litres": r["litres"], "at": r["at"]} for r in rows],
            "count": len(rows),
            "averageLitres": (sum(litres) / len(litres)).quantize(LITRES) if litres else None,
            "largestLitres": max(litres) if litres else None,
            "smallestLitres": min(litres) if litres else None,
        })

    async def save_sale(self, reason: str) -> str:
        reason = self._check_reason(reason)
        try:
            sale = await self.store.save_fill_as_sale(
                stream_id=self.fill.stream_id, nozzle_id=self.fill.nozzle_id, litres=self.fill.litres,
                ended_at=self.fill.ended_at, reason=reason, model=self.model,
            )
        except NotEnoughFuel as short:
            raise ToolRefused(short.refusal(self.fill.litres)) from None
        except Exception as error:  # noqa: BLE001
            self._fail(error)
        if sale is None:
            self.decision = Decision("already", "decided before", self.context["product"])
            return "This fill was already decided. Stop now."
        self.decision = Decision("saved", reason, sale["product"], sale)
        return _json({"accepted": True, "product": sale["product"], "litres": sale["litres"],
                      "pricePerLitre": sale["unitPrice"], "total": sale["total"],
                      "salesWaiting": sale["waiting"], "batchSize": sale["batchSize"],
                      "salesSavedNow": sum(r["decision"] == "saved" for r in sale["saved"])})

    async def flag_fill(self, reason: str) -> str:
        reason = self._check_reason(reason)
        await self._record_flag(reason)
        return "Flagged for the owner to look at." if self.decision.kind == "flagged" else \
            "This fill was already decided. Stop now."

    async def flag_without_ai(self, reason: str) -> None:
        """The agent's own flag, when the model ended without deciding."""
        await self._record_flag(reason[:REASON_LIMIT])

    # ---- Guards ---------------------------------------------------------------

    def _check_open(self) -> None:
        if self.problem is not None:
            raise ToolRefused(TEMPORARY)
        if self.decision is not None:
            raise ToolRefused("This fill is already decided. Stop now.")

    def _check_reason(self, reason: str) -> str:
        self._check_open()
        reason = " ".join((reason or "").split())
        if not reason:
            raise ToolRefused("Give a one-sentence reason.")
        return reason[:REASON_LIMIT]

    async def _record_flag(self, reason: str) -> None:
        try:
            flagged = await self.store.flag_fill(
                stream_id=self.fill.stream_id, nozzle_id=self.fill.nozzle_id, litres=self.fill.litres,
                ended_at=self.fill.ended_at, reason=reason, model=self.model,
            )
        except Exception as error:  # noqa: BLE001
            self._fail(error)
        self.decision = Decision("flagged" if flagged else "already", reason, self.context["product"])

    def _fail(self, error: Exception) -> None:
        log.error("Fill %s: %s: %s", self.fill.stream_id, type(error).__name__, error)
        self.problem = error
        raise ToolRefused(TEMPORARY) from None
