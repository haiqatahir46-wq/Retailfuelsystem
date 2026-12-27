"""The agent's loop: take a fill from the Redis queue, decide it, save, acknowledge.

The fills arrive through a Redis consumer group, so a fill the agent has
read stays "pending" until it is acknowledged. The agent acknowledges a
fill only after its decision is kept (a flag in PostgreSQL, an accepted sale
among its station's waiting sales in Redis, app/waiting_sales.py), and on
every pass it first retries its own pending fills. A fill read just before
a crash, a lost connection or a busy Claude is therefore never lost; each
fill is decided once, so none is saved twice.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable

from redis.exceptions import ResponseError

from app import cache as keys

from .tools import AgentStopped, Decision, Fill, FillTools, TemporaryProblem, ToolRefused

log = logging.getLogger("parco.agent")

Decider = Callable[[Fill, FillTools], Awaitable[None]]

BLOCK_MS = 5000  # how long one read waits for a new fill
MAX_RETRY_SECONDS = 60


class Agent:
    def __init__(self, *, store, redis, decider: Decider, model: str, consumer: str,
                 out: Callable[[str], None] = print):
        self.store = store
        self.redis = redis
        self.decider = decider
        self.model = model
        self.consumer = consumer
        self.out = out

    async def run(self, *, once: bool = False) -> None:
        """Decides fills until stopped; with once, decides the fills waiting
        now and returns (or returns at the first problem)."""
        await self._ensure_group()
        retry_in = 0
        while True:
            await self._heartbeat()
            try:
                entries = await self._next_entries(block=not once)
                if not entries and once:
                    return
                for stream_id, fields in entries:
                    await self.handle(stream_id, fields)
                retry_in = 0
            except AgentStopped:
                raise
            except (TemporaryProblem, OSError, ConnectionError) as problem:
                if once:
                    self.out(f"Stopped: {problem}")
                    return
                retry_in = min(max(5, retry_in * 2), MAX_RETRY_SECONDS)
                self.out(f"  {problem} The fill stays queued; trying again in {retry_in} s.")
                await asyncio.sleep(retry_in)
            except Exception as problem:  # noqa: BLE001 - a database or Redis failure: keep the fill, retry
                if once:
                    raise
                retry_in = min(max(5, retry_in * 2), MAX_RETRY_SECONDS)
                log.exception("Deciding a fill failed")
                self.out(f"  {type(problem).__name__}: {problem}. The fill stays queued; "
                         f"trying again in {retry_in} s.")
                await asyncio.sleep(retry_in)

    async def handle(self, stream_id: str, fields: dict[str, str] | None) -> Decision | None:
        """Decides one queued fill and acknowledges it. Raises (leaving it
        queued) when the decision couldn't be saved."""
        if not fields:  # trimmed from the stream before it was decided
            await self._ack(stream_id)
            return None
        try:
            fill = Fill.from_entry(stream_id, fields)
        except ValueError as bad:
            self.out(f"Skipped queue entry {stream_id}: {bad}")
            await self._ack(stream_id)
            return None
        if await self.store.fill_decided(stream_id):
            await self._ack(stream_id)
            return None
        context = await self.store.fill_context(fill.nozzle_id, fill.ended_at)
        if context is None:
            self.out(f"Skipped fill {stream_id}: nozzle {fill.nozzle_id} no longer exists.")
            await self._ack(stream_id)
            return None
        live = await self.redis.hgetall(keys.live_nozzle_key(fill.nozzle_id))
        tools = FillTools(fill, self.store, self.model, context, live)
        self.out(f"Fill {fill.litres} L | {context['station_name']} | pump {context['pump_number']}, "
                 f"nozzle {context['nozzle_number']}")
        try:
            await self.decider(fill, tools)
        except ToolRefused:
            pass  # a refused call that ended the decider's run: judged below like any run without a decision
        if tools.decision is None:
            if tools.problem is not None:
                raise TemporaryProblem(f"Saving the decision failed ({type(tools.problem).__name__}).")
            why = f" (it stopped with {tools.stop_reason})" if tools.stop_reason not in (None, "end_turn") else ""
            await tools.flag_without_ai(f"The AI agent ended without deciding{why}; please check this fill.")
        decision = tools.decision
        await self._ack(stream_id)
        self._report(decision)
        return decision

    def _report(self, decision: Decision) -> None:
        if decision.kind == "saved":
            sale = decision.sale
            if sale["saved"]:
                saved = sum(r["decision"] == "saved" for r in sale["saved"])
                where = f"the station's {len(sale['saved'])} waiting sales saved to the database ({saved} as sales)"
            else:
                where = f"waiting in Redis ({sale['waiting']} of {sale['batchSize']})"
            self.out(f"  {decision.product} | {decision.reason} -> accepted as a sale, "
                     f"Rs {sale['total']:,.2f}; {where}")
        elif decision.kind == "flagged":
            self.out(f"  {decision.product} | {decision.reason} -> flagged for the owner")
        else:
            self.out("  Already decided earlier.")

    # ---- Redis ----------------------------------------------------------------

    async def _ensure_group(self) -> None:
        """The consumer group starts at the stream's beginning ("0"), so fills
        queued before the agent's first start are decided too."""
        try:
            await self.redis.xgroup_create(keys.FILLS_STREAM, keys.FILLS_GROUP, id="0", mkstream=True)
        except ResponseError as error:
            if "BUSYGROUP" not in str(error):
                raise

    async def _heartbeat(self) -> None:
        await self.redis.set(keys.AGENT_ALIVE_KEY, datetime.now(timezone.utc).isoformat(timespec="seconds"),
                             ex=keys.AGENT_ALIVE_SECONDS)

    async def _next_entries(self, *, block: bool) -> list[tuple[str, dict[str, str] | None]]:
        """This consumer's pending fills first (read before but not
        acknowledged), then the next new one."""
        pending = _entries(await self.redis.xreadgroup(
            keys.FILLS_GROUP, self.consumer, {keys.FILLS_STREAM: "0"}, count=10))
        if pending:
            return pending
        return _entries(await self.redis.xreadgroup(
            keys.FILLS_GROUP, self.consumer, {keys.FILLS_STREAM: ">"}, count=1,
            block=BLOCK_MS if block else None))

    async def _ack(self, stream_id: str) -> None:
        await self.redis.xack(keys.FILLS_STREAM, keys.FILLS_GROUP, stream_id)


def _entries(reply: Any) -> list[tuple[str, dict[str, str] | None]]:
    """[(id, fields)] from an XREADGROUP reply ([[stream, [(id, fields), ...]]])."""
    if not reply:
        return []
    return [(entry_id, fields) for _stream, items in reply for entry_id, fields in items]
