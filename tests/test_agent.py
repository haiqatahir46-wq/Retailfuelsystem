"""The AI sales agent (agent/): its tools, its queue handling and its use of Claude.

PostgreSQL and Redis are small in-memory fakes, and Claude is a fake HTTP
server answering through the SDK's real tool runner, so these run anywhere,
spend nothing and never touch real data. The SQL that saves a sale is
checked against the real database by the audit (A1-A6 cover every sale).
"""
from __future__ import annotations

import asyncio
import json
from datetime import datetime, timezone
from decimal import Decimal

import anthropic
import httpx2
import pytest

from agent.claude import SYSTEM_PROMPT, ClaudeDecider, translate
from agent.rules import decide_by_rules
from agent.tools import AgentStopped, Fill, FillTools, TemporaryProblem, ToolRefused
from agent.worker import Agent
from app.store import NotEnoughFuel

ENDED = "2026-11-22T08:15:00.000000Z"


class FakeStore:
    """Nozzle 179 (pump 1, nozzle 1 at station 34, "Amir Filling, Pattoki")
    draws Petrol at Rs 50 from tank 500, which holds 1,000 L."""

    def __init__(self):
        self.tank = Decimal("1000.00")
        self.status = "idle"
        self.decided: dict[str, dict] = {}
        self.sales: list[dict] = []
        self.fail_saves = 0

    async def fill_decided(self, stream_id):
        return stream_id in self.decided

    async def fill_context(self, nozzle_id, ended_at):
        if nozzle_id != 179:
            return None
        return {"station_id": 34, "station_name": "Amir Filling, Pattoki", "pump_number": 1, "nozzle_number": 1,
                "nozzle_status": self.status, "tank_id": 500, "capacity_liters": Decimal("25000.00"),
                "current_volume": self.tank, "product": "Petrol", "price": Decimal("50.00"),
                "ended_local": datetime(2026, 11, 22, 13, 15)}

    async def nozzle_recent_sales(self, nozzle_id, limit=10):
        return [{"litres": Decimal("20.00"), "at": datetime(2026, 11, 22, 12, 0)},
                {"litres": Decimal("32.00"), "at": datetime(2026, 11, 22, 11, 0)}]

    async def save_fill_as_sale(self, *, stream_id, nozzle_id, litres, ended_at, reason, model):
        if self.fail_saves:
            self.fail_saves -= 1
            raise ConnectionError("database went away")
        if stream_id in self.decided:
            return None
        if litres > self.tank:
            raise NotEnoughFuel(self.tank)
        self.tank -= litres
        total = (litres * Decimal("50.00")).quantize(Decimal("0.01"))
        sale = {"saleId": 900 + len(self.sales), "stationId": 34, "product": "Petrol", "litres": litres,
                "unitPrice": Decimal("50.00"), "total": total}
        self.sales.append(sale)
        self.decided[stream_id] = {"decision": "saved", "reason": reason, "model": model, "sale": sale}
        return sale

    async def flag_fill(self, *, stream_id, nozzle_id, litres, ended_at, reason, model):
        if stream_id in self.decided:
            return False
        self.decided[stream_id] = {"decision": "flagged", "reason": reason, "model": model}
        return True


class FakeQueue:
    """The Redis commands the agent uses: one stream with one consumer
    group, its pending list, and plain keys."""

    def __init__(self):
        self.entries: list[tuple[str, dict]] = []
        self.delivered = 0  # entries handed out with ">" so far
        self.pending: list[str] = []
        self.groups: set[str] = set()
        self.data: dict[str, str] = {}
        self.ttl: dict[str, int] = {}
        self.deleted: list[str] = []

    def add(self, fields: dict) -> str:
        entry_id = f"1795000000000-{len(self.entries)}"
        self.entries.append((entry_id, fields))
        return entry_id

    async def xgroup_create(self, name, group, id="$", mkstream=False):
        if group in self.groups:
            from redis.exceptions import ResponseError
            raise ResponseError("BUSYGROUP Consumer Group name already exists")
        assert id == "0"  # fills queued before the agent's first start are decided too
        self.groups.add(group)

    async def xreadgroup(self, group, consumer, streams, count=None, block=None):
        [(name, start)] = streams.items()
        if start == "0":
            items = [(i, f) for i, f in self.entries if i in self.pending][:count]
        else:
            items = self.entries[self.delivered:self.delivered + (count or 1)]
            self.delivered += len(items)
            self.pending += [i for i, _ in items]
        return [[name, items]] if items or start == "0" else []

    async def xack(self, name, group, *ids):
        for i in ids:
            if i in self.pending:
                self.pending.remove(i)
        return len(ids)

    async def set(self, key, value, ex=None):
        self.data[key] = value
        self.ttl[key] = ex

    async def delete(self, *keys):
        self.deleted += keys
        for k in keys:
            self.data.pop(k, None)

    async def hgetall(self, key):
        return {"status": "idle", "litres": "25.4", "flowRate": "0"} if key == "nozzle-live:179" else {}


def fill_fields(nozzle="179", litres="25.40"):
    return {"nozzleId": nozzle, "litres": litres, "endedAt": ENDED}


def make_agent(decider, store=None, queue=None):
    lines: list[str] = []
    agent = Agent(store=store or FakeStore(), redis=queue or FakeQueue(), decider=decider, model="test-model",
                  consumer="agent-test", out=lines.append)
    agent.lines = lines
    return agent


def run(coro):
    return asyncio.run(coro)


# ---- Deciders scripted like Claude --------------------------------------------------------------

async def saves(fill, tools):
    nozzle = json.loads(await tools.look_up_nozzle())
    await tools.recent_sales()
    await tools.save_sale(f"{nozzle['product']}: an ordinary car fill.")


async def flags(fill, tools):
    await tools.look_up_nozzle()
    await tools.flag_fill("Petrol: far more than one vehicle takes.")


async def says_nothing(fill, tools):
    await tools.look_up_nozzle()


def queued(*fields_list):
    queue = FakeQueue()
    ids = [queue.add(f) for f in fields_list]
    return queue, ids


# ---- The tools ---------------------------------------------------------------------------------

def test_a_fill_from_the_queue():
    fill = Fill.from_entry("1-0", fill_fields(litres="25.4"))
    assert (fill.nozzle_id, fill.litres) == (179, Decimal("25.40"))
    assert fill.ended_at == datetime(2026, 11, 22, 8, 15, tzinfo=timezone.utc)
    for bad in ({"litres": "5", "endedAt": ENDED}, fill_fields(litres="0"), fill_fields(litres="abc"),
                fill_fields(litres="NaN"), fill_fields(nozzle="-3"), {**fill_fields(), "endedAt": "2026-11-22T08:15"}):
        with pytest.raises(ValueError):
            Fill.from_entry("1-0", bad)


def test_the_lookup_gives_the_product_from_the_records():
    store = FakeStore()
    fill = Fill.from_entry("1-0", fill_fields())
    tools = FillTools(fill, store, "m", run(store.fill_context(179, fill.ended_at)), {"status": "idle"})
    nozzle = json.loads(run(tools.look_up_nozzle()))
    assert nozzle["product"] == "Petrol" and nozzle["pricePerLitre"] == 50.0
    assert nozzle["fill"] == {"litres": 25.4, "endedAt": "2026-11-22 13:15"}
    recent = json.loads(run(tools.recent_sales()))
    assert (recent["count"], recent["averageLitres"], recent["largestLitres"]) == (2, 26.0, 32.0)


def test_a_fill_is_decided_once_and_needs_a_reason():
    store = FakeStore()
    fill = Fill.from_entry("1-0", fill_fields())
    tools = FillTools(fill, store, "m", run(store.fill_context(179, fill.ended_at)))
    with pytest.raises(ToolRefused, match="reason"):
        run(tools.save_sale("   "))
    run(tools.save_sale("Petrol: an ordinary fill."))
    with pytest.raises(ToolRefused, match="already decided"):
        run(tools.flag_fill("changed my mind"))
    with pytest.raises(ToolRefused, match="already decided"):
        run(tools.save_sale("again"))
    assert len(store.sales) == 1 and store.tank == Decimal("974.60")


def test_a_reason_is_kept_to_500_characters():
    store = FakeStore()
    fill = Fill.from_entry("1-0", fill_fields())
    tools = FillTools(fill, store, "m", run(store.fill_context(179, fill.ended_at)))
    run(tools.flag_fill("x" * 900))
    assert len(store.decided["1-0"]["reason"]) == 500


def test_a_fill_bigger_than_the_tank_is_refused():
    store = FakeStore()
    store.tank = Decimal("10.00")
    fill = Fill.from_entry("1-0", fill_fields())
    tools = FillTools(fill, store, "m", run(store.fill_context(179, fill.ended_at)))
    with pytest.raises(ToolRefused, match="holds only 10.00 L"):
        run(tools.save_sale("Petrol: ordinary."))
    assert tools.decision is None and store.sales == []
    run(tools.flag_fill("Petrol: more than the tank holds."))
    assert store.decided["1-0"]["decision"] == "flagged"


# ---- The queue ---------------------------------------------------------------------------------

def test_a_saved_fill_becomes_a_sale_and_leaves_the_queue():
    queue, [entry] = queued(fill_fields())
    agent = make_agent(saves, queue=queue)
    run(agent.run(once=True))
    sale = agent.store.decided[entry]
    assert sale["decision"] == "saved" and sale["model"] == "test-model"
    assert sale["sale"]["total"] == Decimal("1270.00")
    assert queue.pending == []  # acknowledged
    assert {"sales:v2:34:today", "sales:v2:34:weekly", "sales:v2:34:monthly", "sales:v2:34:yearly"} <= set(queue.deleted)
    assert queue.ttl["sales-agent:alive"] == 60
    assert agent.lines[-2:] == ["Fill 25.40 L | Amir Filling, Pattoki | pump 1, nozzle 1",
                                "  Petrol | Petrol: an ordinary car fill. -> saved as sale 900, Rs 1,270.00"]


def test_a_flagged_fill_saves_no_sale():
    queue, [entry] = queued(fill_fields(litres="2500"))
    agent = make_agent(flags, queue=queue)
    run(agent.run(once=True))
    assert agent.store.decided[entry]["decision"] == "flagged" and agent.store.sales == []
    assert queue.pending == [] and queue.deleted == []  # no sales cache to clear
    assert agent.lines[-1].endswith("-> flagged for the owner")


def test_a_model_that_doesnt_decide_gets_the_fill_flagged():
    queue, [entry] = queued(fill_fields())
    agent = make_agent(says_nothing, queue=queue)
    run(agent.run(once=True))
    assert agent.store.decided[entry]["decision"] == "flagged"
    assert "ended without deciding" in agent.store.decided[entry]["reason"]
    assert queue.pending == []


def test_a_fill_already_decided_isnt_decided_again():
    queue, [entry] = queued(fill_fields())
    store = FakeStore()
    store.decided[entry] = {"decision": "saved"}
    calls = []

    async def decider(fill, tools):
        calls.append(fill)

    run(make_agent(decider, store=store, queue=queue).run(once=True))
    assert calls == [] and queue.pending == []


def test_entries_that_arent_fills_are_dropped():
    queue, ids = queued({}, fill_fields(litres="-5"), fill_fields(nozzle="404"))
    agent = make_agent(saves, queue=queue)
    run(agent.run(once=True))
    assert agent.store.decided == {} and queue.pending == []
    assert "nozzle 404 no longer exists" in agent.lines[-1]


def test_a_failed_save_leaves_the_fill_queued_until_it_works():
    queue, [entry] = queued(fill_fields())
    store = FakeStore()
    store.fail_saves = 1
    agent = make_agent(saves, store=store, queue=queue)
    run(agent.run(once=True))  # the database fails mid-decision
    assert store.decided == {} and queue.pending == [entry]
    assert "trying" not in agent.lines[-1] and "Stopped" in agent.lines[-1]
    run(agent.run(once=True))  # next pass: the pending fill is tried again
    assert store.decided[entry]["decision"] == "saved" and queue.pending == []
    assert len(store.sales) == 1


def test_a_database_failure_isnt_flagged_as_the_models_decision():
    queue, [entry] = queued(fill_fields())
    store = FakeStore()
    store.fail_saves = 1

    async def keeps_going(fill, tools):  # a model that tries to flag after the failure
        try:
            await tools.save_sale("Petrol: ordinary.")
        except ToolRefused:
            pass
        with pytest.raises(ToolRefused, match="temporary problem"):
            await tools.flag_fill("Petrol: the save failed.")

    run(make_agent(keeps_going, store=store, queue=queue).run(once=True))
    assert store.decided == {} and queue.pending == [entry]


def test_an_agent_stopped_error_stops_the_run():
    queue, _ = queued(fill_fields())

    async def no_key(fill, tools):
        raise AgentStopped("no key")

    with pytest.raises(AgentStopped):
        run(make_agent(no_key, queue=queue).run(once=True))
    assert queue.pending  # the fill waits for next time


def test_the_test_mode_without_ai():
    queue, [ok, fault] = queued(fill_fields(), fill_fields())
    store = FakeStore()
    agent = make_agent(decide_by_rules, store=store, queue=queue)
    run(agent.handle(ok, dict(queue.entries[0][1])))
    assert store.decided[ok]["decision"] == "saved"
    store.status = "fault"
    run(agent.handle(fault, dict(queue.entries[1][1])))
    assert store.decided[fault]["decision"] == "flagged"
    store.status = "idle"
    tiny = queue.add(fill_fields(litres="0.25"))
    run(agent.handle(tiny, fill_fields(litres="0.25")))
    assert store.decided[tiny]["decision"] == "flagged" and "pump test" in store.decided[tiny]["reason"]
    store.tank = Decimal("1.00")
    entry = queue.add(fill_fields())
    run(agent.handle(entry, fill_fields()))
    assert store.decided[entry]["decision"] == "flagged" and "holds only 1.00 L" in store.decided[entry]["reason"]


# ---- Claude, through the SDK's tool runner, against a fake API --------------------------------------

def _message(content, stop_reason, model="claude-opus-5-5"):
    return {"id": "msg_test", "type": "message", "role": "assistant", "model": model, "content": content,
            "stop_reason": stop_reason, "stop_sequence": None, "usage": {"input_tokens": 10, "output_tokens": 5}}


def _tool_use(tool_id, name, tool_input):
    return {"type": "tool_use", "id": tool_id, "name": name, "input": tool_input}


def _text(content) -> str:
    """A tool result's content (a string, or text blocks) as plain text."""
    if isinstance(content, str):
        return content
    return "".join(block.get("text", "") for block in content)


class FakeClaude:
    """Answers each Messages API request with the next scripted reply, and keeps the requests."""

    def __init__(self, replies):
        self.replies = list(replies)
        self.requests: list[dict] = []
        self.headers: list = []

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(json.loads(request.content))
        self.headers.append(request.headers)
        status, body = self.replies.pop(0)
        return httpx2.Response(status, json=body)

    def client(self) -> anthropic.AsyncAnthropic:
        return anthropic.AsyncAnthropic(
            api_key="test-key", max_retries=0,
            http_client=anthropic.DefaultAsyncHttpxClient(transport=httpx2.MockTransport(self)),
        )


def test_claude_finds_the_product_and_saves_the_sale():
    fake = FakeClaude([
        (200, _message([_tool_use("t1", "look_up_nozzle", {})], "tool_use")),
        (200, _message([_tool_use("t2", "save_sale", {"reason": "Petrol: an ordinary car fill."})], "tool_use")),
        (200, _message([{"type": "text", "text": "Saved."}], "end_turn")),
    ])
    queue, [entry] = queued(fill_fields())
    agent = make_agent(ClaudeDecider(fake.client(), "claude-opus-5-5"), queue=queue)
    run(agent.run(once=True))
    assert agent.store.decided[entry]["decision"] == "saved"
    assert agent.store.decided[entry]["reason"] == "Petrol: an ordinary car fill."

    first = fake.requests[0]
    assert first["model"] == "claude-opus-5-5"
    assert first["system"] == SYSTEM_PROMPT
    assert first["output_config"] == {"effort": "low"}
    assert first["fallbacks"] == "default"
    assert "server-side-fallback-2026-07-01" in fake.headers[0]["anthropic-beta"]
    assert [t["name"] for t in first["tools"]] == ["look_up_nozzle", "recent_sales", "save_sale", "flag_fill"]
    assert "25.40 L on nozzle 179" in first["messages"][0]["content"]
    # The lookup's answer went back to Claude: the product from the records.
    result = fake.requests[1]["messages"][-1]["content"][0]
    assert result["type"] == "tool_result" and json.loads(_text(result["content"]))["product"] == "Petrol"


def test_a_refused_call_goes_back_to_claude_who_can_flag_instead():
    fake = FakeClaude([
        (200, _message([_tool_use("t1", "save_sale", {"reason": "Petrol: ordinary."})], "tool_use")),
        (200, _message([_tool_use("t2", "flag_fill", {"reason": "Petrol: more than the tank holds."})], "tool_use")),
        (200, _message([{"type": "text", "text": "Flagged."}], "end_turn")),
    ])
    store = FakeStore()
    store.tank = Decimal("5.00")
    queue, [entry] = queued(fill_fields())
    run(make_agent(ClaudeDecider(fake.client(), "claude-opus-5-5"), store=store, queue=queue).run(once=True))
    refused = fake.requests[1]["messages"][-1]["content"][0]
    assert refused["is_error"] is True and "holds only 5.00 L" in _text(refused["content"])
    assert store.decided[entry]["decision"] == "flagged"


def test_a_claude_refusal_leaves_the_fill_flagged_for_the_owner():
    fake = FakeClaude([(200, _message([], "refusal"))])
    queue, [entry] = queued(fill_fields())
    agent = make_agent(ClaudeDecider(fake.client(), "claude-opus-5-5"), queue=queue)
    run(agent.run(once=True))
    assert agent.store.decided[entry]["decision"] == "flagged"
    assert "stopped with refusal" in agent.store.decided[entry]["reason"]


def test_a_cheaper_model_is_sent_without_the_fallback():
    fake = FakeClaude([(200, _message([{"type": "text", "text": "x"}], "end_turn", "claude-haiku-5-5"))])
    queue, _ = queued(fill_fields())
    run(make_agent(ClaudeDecider(fake.client(), "claude-haiku-5-5"), queue=queue).run(once=True))
    assert "fallbacks" not in fake.requests[0]
    assert "server-side-fallback" not in fake.headers[0].get("anthropic-beta", "")


def test_a_busy_claude_leaves_the_fill_queued():
    fake = FakeClaude([(429, {"type": "error", "error": {"type": "rate_limit_error", "message": "slow down"}})])
    queue, [entry] = queued(fill_fields())
    agent = make_agent(ClaudeDecider(fake.client(), "claude-opus-5-5"), queue=queue)
    run(agent.run(once=True))
    assert agent.store.decided == {} and queue.pending == [entry]
    assert "busy or unavailable (HTTP 429)" in agent.lines[-1]


def test_a_wrong_key_stops_the_agent():
    fake = FakeClaude([(401, {"type": "error", "error": {"type": "authentication_error", "message": "bad key"}})])
    queue, _ = queued(fill_fields())
    with pytest.raises(AgentStopped, match="ANTHROPIC_API_KEY"):
        run(make_agent(ClaudeDecider(fake.client(), "claude-opus-5-5"), queue=queue).run(once=True))


@pytest.mark.parametrize(
    ("status", "kind", "text"),
    [(500, TemporaryProblem, "HTTP 500"), (529, TemporaryProblem, "HTTP 529"), (408, TemporaryProblem, "HTTP 408"),
     (402, AgentStopped, "no credit"), (404, AgentStopped, "AGENT_MODEL"), (400, AgentStopped, "HTTP 400")],
)
def test_claude_errors_are_retried_or_stop_the_agent(status, kind, text):
    request = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")
    response = httpx2.Response(status, request=request, json={"type": "error", "error": {"message": "m"}})
    error = anthropic.APIStatusError("m", response=response, body=None)
    translated = translate(error, "claude-opus-5-5")
    assert isinstance(translated, kind) and text in str(translated)
    assert isinstance(translate(anthropic.APIConnectionError(request=request), "m"), TemporaryProblem)
