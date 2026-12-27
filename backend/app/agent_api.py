"""The routes the AI sales agent built in n8n uses (n8n/sales_agent.workflow.json).

n8n never reaches Redis or PostgreSQL itself. Its workflow claims the next
finished fill here, lets Claude decide, and calls save or flag; these routes
do the rest with the same tested store methods as the Python agent (agent/).
So the facts Claude sees and the rules a sale must pass are the same:

- The product, the price and the amount come from the station's records.
- The nozzle, litres and time come from the fill's queue entry in Redis,
  never from the request, so Claude can't change them.
- A fill bigger than the tank's stock is refused (409), and each fill is
  decided once.
- An accepted sale waits in Redis until its station has 10, then the 10 are
  saved to PostgreSQL together (app/waiting_sales.py). A flag is saved at once.

A fill is acknowledged in Redis only once its decision is saved. A claimed
fill whose run fails (Claude down, n8n stopped) stays pending and is
claimed again after 2 minutes; after 5 tries it is flagged, so one bad fill
can't block the queue. Every route needs the header X-Agent-Key, equal to
AGENT_API_KEY in .env.
"""
from __future__ import annotations

import re
import secrets
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, Response
from redis.exceptions import ResponseError

from . import cache as keys
from .store import NotEnoughFuel
from .validation import ApiError, parse_json
from .waiting_sales import WaitingSales

CONSUMER = "n8n"
# A claimed fill not decided within this long (a failed run) is handed out again.
RETRY_AFTER_MS = 2 * 60 * 1000
MAX_TRIES = 5
REASON_LIMIT = 500  # pump_fills.reason
MODEL_LIMIT = 60  # pump_fills.model
DEFAULT_MODEL = "n8n"
NOT_DECIDED = "The AI agent ended without deciding; please check this fill."
_FILL_ID = re.compile(r"^\d{1,20}-\d{1,20}$")
LITRES = Decimal("0.01")


async def agent_key(request: Request) -> None:
    # n8n runs on this PC. A request that came in through the Cloudflare
    # tunnel (which adds CF-Connecting-IP) is from the internet: as far as it
    # can tell, these routes don't exist.
    if request.headers.get("cf-connecting-ip"):
        raise ApiError(404, "Not found.")
    expected = request.app.state.settings.agent_api_key
    if not expected:
        raise ApiError(503, "The agent API is off. Set AGENT_API_KEY in .env.")
    given = request.headers.get("x-agent-key", "")
    if not secrets.compare_digest(given.encode(), expected.encode()):
        raise ApiError(401, "Wrong or missing agent key.")


router = APIRouter(prefix="/agent", tags=["AI sales agent (n8n)"], dependencies=[Depends(agent_key)])


# ---- Helpers ------------------------------------------------------------------------

def _store(request: Request) -> WaitingSales:
    # The store, with accepted sales held in Redis until their station has 10.
    return WaitingSales(request.app.state.store, request.app.state.redis)


def _redis(request: Request):
    return request.app.state.redis


def _parse_fill(fields: dict[str, str] | None) -> tuple[int, Decimal, datetime] | None:
    """(nozzle id, litres, ended at) from a queue entry, or None when it isn't a fill."""
    if not fields:
        return None
    nozzle = fields.get("nozzleId", "")
    try:
        litres = Decimal(fields.get("litres", ""))
        ended_at = datetime.fromisoformat(fields.get("endedAt", "").replace("Z", "+00:00"))
    except (InvalidOperation, ValueError):
        return None
    if not nozzle.isdecimal() or len(nozzle) > 9 or not litres.is_finite() or litres <= 0 or ended_at.tzinfo is None:
        return None
    return int(nozzle), litres.quantize(LITRES), ended_at


async def _entry(request: Request, fill_id: str) -> tuple[int, Decimal, datetime]:
    """The fill as queued in Redis; 404 when there is no such fill."""
    if not _FILL_ID.match(fill_id):
        raise ApiError(404, "Fill not found.")
    found = await _redis(request).xrange(keys.FILLS_STREAM, min=fill_id, max=fill_id)
    fill = _parse_fill(found[0][1]) if found else None
    if fill is None:
        raise ApiError(404, "Fill not found.")
    return fill


async def _done(request: Request, fill_id: str) -> None:
    redis = _redis(request)
    await redis.xack(keys.FILLS_STREAM, keys.FILLS_GROUP, fill_id)
    await redis.delete(keys.agent_tries_key(fill_id))


def _text(body: dict[str, Any], key: str, limit: int, default: str | None = None) -> str:
    value = body.get(key)
    text = " ".join(value.split()) if isinstance(value, str) else ""
    if not text:
        if default is not None:
            return default
        raise ApiError(422, f'"{key}" is required.')
    return text[:limit]


def _plain(value: Any) -> Any:
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d %H:%M")
    return value


async def _ensure_group(redis) -> None:
    try:
        await redis.xgroup_create(keys.FILLS_STREAM, keys.FILLS_GROUP, id="0", mkstream=True)
    except ResponseError as error:
        if "BUSYGROUP" not in str(error):
            raise


async def _next_entry(redis) -> tuple[str, dict[str, str] | None] | None:
    """A fill claimed earlier (by this or another agent) but not decided for
    2 minutes, else the next new one."""
    stale = await redis.xautoclaim(keys.FILLS_STREAM, keys.FILLS_GROUP, CONSUMER, RETRY_AFTER_MS,
                                   start_id="0-0", count=1)
    if stale and stale[1]:
        return stale[1][0]
    new = await redis.xreadgroup(keys.FILLS_GROUP, CONSUMER, {keys.FILLS_STREAM: ">"}, count=1)
    items = [item for _stream, entries in (new or []) for item in entries]
    return items[0] if items else None


# ---- Routes ---------------------------------------------------------------------------

@router.post("/fills/claim")
async def claim(request: Request) -> Response:
    """The next fill to decide, with what Claude needs to judge it: the
    nozzle (its product, price, tank stock and status) and its recent sales.
    204 when no fill is waiting."""
    redis, store = _redis(request), _store(request)
    await _ensure_group(redis)
    for _ in range(50):  # entries that turn out not to need a decision are cleared on the way
        entry = await _next_entry(redis)
        if entry is None:
            return Response(status_code=204)
        fill_id, fields = entry
        fill = _parse_fill(fields)
        if fill is None or await store.fill_decided(fill_id):
            await _done(request, fill_id)
            continue
        nozzle_id, litres, ended_at = fill
        context = await store.fill_context(nozzle_id, ended_at)
        if context is None:  # its station was removed
            await _done(request, fill_id)
            continue
        tries = await redis.incr(keys.agent_tries_key(fill_id))
        if tries == 1:
            await redis.expire(keys.agent_tries_key(fill_id), keys.AGENT_TRIES_SECONDS)
        if tries > MAX_TRIES:
            await store.flag_fill(stream_id=fill_id, nozzle_id=nozzle_id, litres=litres, ended_at=ended_at,
                                  reason=f"The AI agent failed {MAX_TRIES} times on this fill; please check it.",
                                  model=DEFAULT_MODEL)
            await _done(request, fill_id)
            continue
        recent = await store.nozzle_recent_sales(nozzle_id)
        sold = [r["litres"] for r in recent]
        live = await redis.hgetall(keys.live_nozzle_key(nozzle_id))
        return JSONResponse({
            "fill": {"fillId": fill_id, "nozzleId": str(nozzle_id), "litres": float(litres),
                     "endedAt": _plain(context["ended_local"]), "attempt": tries},
            "nozzle": {
                "station": context["station_name"],
                "stationId": str(context["station_id"]),
                "pump": context["pump_number"],
                "nozzle": context["nozzle_number"],
                "product": context["product"],
                "pricePerLitre": _plain(context["price"]),
                "tankLitresNow": _plain(context["current_volume"]),
                "tankCapacity": _plain(context["capacity_liters"]),
                "nozzleStatus": context["nozzle_status"],
                "lastLiveReading": live or None,
            },
            "recentSales": {
                "sales": [{"litres": _plain(r["litres"]), "at": _plain(r["at"])} for r in recent],
                "count": len(sold),
                "averageLitres": _plain((sum(sold) / len(sold)).quantize(LITRES)) if sold else None,
                "largestLitres": _plain(max(sold)) if sold else None,
                "smallestLitres": _plain(min(sold)) if sold else None,
            },
        })
    return Response(status_code=204)


@router.post("/fills/{fill_id}/save")
async def save(request: Request, fill_id: str) -> JSONResponse:
    """Claude judged the fill a real sale. Accepted at the queued litres and
    the price list's price, it waits in Redis until the station has 10
    sales, which are then saved to PostgreSQL together. 409 when the tank
    doesn't hold that much, or the fill was already decided."""
    body = parse_json(await request.body())
    reason = _text(body, "reason", REASON_LIMIT)
    model = _text(body, "model", MODEL_LIMIT, DEFAULT_MODEL)
    nozzle_id, litres, ended_at = await _entry(request, fill_id)
    try:
        sale = await _store(request).save_fill_as_sale(stream_id=fill_id, nozzle_id=nozzle_id, litres=litres,
                                                       ended_at=ended_at, reason=reason, model=model)
    except NotEnoughFuel as short:
        raise ApiError(409, short.refusal(litres)) from None
    except LookupError:
        await _done(request, fill_id)
        raise ApiError(404, "This fill's nozzle no longer exists.") from None
    if sale is None:
        await _done(request, fill_id)
        raise ApiError(409, "This fill was already decided.")
    await _done(request, fill_id)
    return JSONResponse(accepted_json(sale))


def accepted_json(sale: dict[str, Any]) -> dict[str, Any]:
    """What the agent (Claude) is told about a sale it accepted."""
    saved = sum(r["decision"] == "saved" for r in sale["saved"])
    return {"accepted": True, "product": sale["product"], "litres": float(sale["litres"]),
            "pricePerLitre": float(sale["unitPrice"]), "total": float(sale["total"]),
            "salesWaiting": sale["waiting"], "batchSize": sale["batchSize"], "salesSavedNow": saved}


@router.post("/fills/{fill_id}/flag")
async def flag(request: Request, fill_id: str) -> JSONResponse:
    """Claude found the fill odd: no sale, and its reason is kept for the owner."""
    body = parse_json(await request.body())
    reason = _text(body, "reason", REASON_LIMIT)
    model = _text(body, "model", MODEL_LIMIT, DEFAULT_MODEL)
    nozzle_id, litres, ended_at = await _entry(request, fill_id)
    flagged = await _store(request).flag_fill(stream_id=fill_id, nozzle_id=nozzle_id, litres=litres,
                                              ended_at=ended_at, reason=reason, model=model)
    await _done(request, fill_id)
    if not flagged:
        raise ApiError(409, "This fill was already decided.")
    return JSONResponse({"flagged": True})


@router.post("/fills/{fill_id}/finish")
async def finish(request: Request, fill_id: str) -> JSONResponse:
    """The workflow's last step for each fill. A fill Claude left undecided
    is flagged, so it is never lost or retried for ever."""
    body = parse_json(await request.body())
    model = _text(body, "model", MODEL_LIMIT, DEFAULT_MODEL)
    nozzle_id, litres, ended_at = await _entry(request, fill_id)
    store = _store(request)
    flagged_now = False
    if not await store.fill_decided(fill_id):
        flagged_now = await store.flag_fill(stream_id=fill_id, nozzle_id=nozzle_id, litres=litres,
                                            ended_at=ended_at, reason=NOT_DECIDED, model=model)
    await _done(request, fill_id)
    return JSONResponse({"finished": True, "flaggedNow": flagged_now})
