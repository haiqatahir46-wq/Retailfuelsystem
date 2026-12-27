"""End-to-end test of the AI sales agent in n8n, with no money spent.

    .venv\\Scripts\\python.exe n8n\\test_n8n_agent.py <station id>

It asks for that station's own password (the one its pump device uses, set
with python -m app.station_password <station id>), or reads it from the
STATION_PASSWORD environment variable; never from the command line, where
other programs could read it.

It runs the real n8n workflow (sales_agent.workflow.json, in n8n 2.49.7)
against the real backend, PostgreSQL and Redis. Only Claude is replaced, by
a stand-in on this PC that answers n8n the way the Messages API does, with
a scripted decision, and keeps every request n8n sends it. n8n gets its own
data folder (n8n/data-test), so your real n8n setup is never touched.

Four fills of the station are sent as its device would send them:
1. the stand-in calls save_sale   -> the sale waits in Redis (sales-waiting:<id>)
                                     with the station's others; then
                                     app.save_waiting_sales saves it, as the
                                     station's 10th sale would: a sale, its
                                     payment, ledger row and tank drop
2. the stand-in calls flag_fill   -> a flagged fill, no sale
3. the stand-in calls no tool     -> flagged "ended without deciding" by Finish fill
4. the stand-in answers HTTP 500  -> the run fails and the fill stays queued

Needs: the backend running with AGENT_API_KEY set (n8n/setup.py adds it),
and a station with its own password. Use a demo station (owner@parco.example's;
its sales are made up): the test adds one sale to it. It refuses to run
while other fills are waiting, or the station has sales waiting in Redis,
so it never decides or saves a real one. Writes n8n/E2E_RESULTS.md.
"""
from __future__ import annotations

import asyncio
import getpass
import json
import os
import shutil
import subprocess
import sys
import threading
import time
from datetime import datetime
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import httpx

PROJECT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_DIR))

from app import cache as keys  # noqa: E402
from app.config import load_settings  # noqa: E402
from app.db import connect  # noqa: E402

BACKEND = "http://127.0.0.1:8080"
STATION, STATION_PASSWORD = "", ""     # set by main() from the command line and the password prompt
N8N_VERSION = "2.49.7"
WORKFLOW_ID = "parcoSalesAgent01"
TEST_DATA = PROJECT_DIR / "n8n" / "data-test"
RESULTS = PROJECT_DIR / "n8n" / "E2E_RESULTS.md"
MODEL_LABEL = "n8n claude-opus-5-5"


# ---- The stand-in Claude ----------------------------------------------------------------

class StandIn:
    scenario = "save"
    requests: list[dict] = []


def _message(content: list[dict], stop_reason: str, model: str) -> dict:
    return {"id": f"msg_standin_{len(StandIn.requests)}", "type": "message", "role": "assistant", "model": model,
            "content": content, "stop_reason": stop_reason, "stop_sequence": None,
            "usage": {"input_tokens": 120, "output_tokens": 24}}


def _reply(body: dict) -> tuple[int, dict]:
    """The scripted answer: one tool call on the first turn, then a short closing text."""
    model = body.get("model", "")
    if StandIn.scenario == "error":
        return 500, {"type": "error", "error": {"type": "api_error", "message": "stand-in Claude is down"}}
    last = body["messages"][-1]["content"]
    answered = isinstance(last, list) and any(block.get("type") == "tool_result" for block in last)
    if answered or StandIn.scenario == "nothing":
        return 200, _message([{"type": "text", "text": "Done."}], "end_turn", model)
    names = [tool.get("name", "") for tool in body.get("tools", [])]
    wanted = next((n for n in names if ("save" if StandIn.scenario == "save" else "flag") in n), names[0])
    reason = ("Petrol: an ordinary car fill, in line with this nozzle's sales." if StandIn.scenario == "save"
              else "Petrol: 0.30 L is a pump test, not a sale.")
    call = {"type": "tool_use", "id": f"toolu_standin_{len(StandIn.requests)}", "name": wanted, "input": {"reason": reason}}
    return 200, _message([{"type": "text", "text": "Checking the fill."}, call], "tool_use", model)


def _sse(message: dict) -> bytes:
    """The same message as the Messages API's server-sent events."""
    events = [("message_start", {"type": "message_start", "message": {**message, "content": [], "stop_reason": None}})]
    for i, block in enumerate(message["content"]):
        if block["type"] == "text":
            events.append(("content_block_start", {"type": "content_block_start", "index": i,
                                                   "content_block": {"type": "text", "text": ""}}))
            events.append(("content_block_delta", {"type": "content_block_delta", "index": i,
                                                   "delta": {"type": "text_delta", "text": block["text"]}}))
        else:
            events.append(("content_block_start", {"type": "content_block_start", "index": i,
                                                   "content_block": {**block, "input": {}}}))
            events.append(("content_block_delta", {"type": "content_block_delta", "index": i, "delta": {
                "type": "input_json_delta", "partial_json": json.dumps(block["input"])}}))
        events.append(("content_block_stop", {"type": "content_block_stop", "index": i}))
    events.append(("message_delta", {"type": "message_delta", "delta": {"stop_reason": message["stop_reason"],
                                                                        "stop_sequence": None},
                                     "usage": {"output_tokens": 24}}))
    events.append(("message_stop", {"type": "message_stop"}))
    return "".join(f"event: {name}\ndata: {json.dumps(data)}\n\n" for name, data in events).encode()


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):  # noqa: N802 - http.server's naming
        body = json.loads(self.rfile.read(int(self.headers.get("content-length", 0))) or b"{}")
        StandIn.requests.append({"path": self.path, "scenario": StandIn.scenario, "body": body,
                                 "has_key": bool(self.headers.get("x-api-key"))})
        status, reply = _reply(body)
        if body.get("stream") and status == 200:
            data = _sse(reply)
            self.send_response(200)
            self.send_header("content-type", "text/event-stream")
        else:
            data = json.dumps(reply).encode()
            self.send_response(status)
            self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):  # noqa: N802 - the credential test lists models
        data = json.dumps({"data": [{"id": "claude-opus-5-5", "type": "model"}], "has_more": False}).encode()
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):  # quiet
        pass


# ---- Helpers ------------------------------------------------------------------------------

class Checks:
    def __init__(self):
        self.rows: list[tuple[str, bool, str]] = []

    def add(self, name: str, ok: bool, detail: str) -> None:
        self.rows.append((name, ok, detail))
        print(f"  {'PASS' if ok else 'FAIL'}  {name}: {detail}")


def n8n_execute() -> tuple[int, str]:
    npx = shutil.which("npx")
    env = {**os.environ, "N8N_USER_FOLDER": str(TEST_DATA), "N8N_DIAGNOSTICS_ENABLED": "false",
           "N8N_VERSION_NOTIFICATIONS_ENABLED": "false", "GENERIC_TIMEZONE": "Asia/Karachi"}
    done = subprocess.run([npx, "--yes", f"n8n@{N8N_VERSION}", "execute", f"--id={WORKFLOW_ID}"],
                          env=env, capture_output=True, text=True, timeout=600)
    return done.returncode, (done.stdout + done.stderr)[-3000:]


async def waiting_fills(redis, con) -> list[str]:
    """Undecided, valid fills in the queue (pending or not yet handed out)."""
    groups = await redis.xinfo_groups(keys.FILLS_STREAM)
    group = next((g for g in groups if g["name"] == keys.FILLS_GROUP), None)
    entries = await redis.xrange(keys.FILLS_STREAM)
    last = group["last-delivered-id"] if group else "0-0"
    pending = {p["message_id"] for p in await redis.xpending_range(keys.FILLS_STREAM, keys.FILLS_GROUP, "-", "+", 1000)} \
        if group else set()

    def newer(a: str, b: str) -> bool:
        return tuple(map(int, a.split("-"))) > tuple(map(int, b.split("-")))

    waiting = []
    for entry_id, fields in entries:
        if not (entry_id in pending or newer(entry_id, last)):
            continue
        try:
            valid = Decimal(fields.get("litres", "0")) > 0 and fields.get("nozzleId", "").isdecimal()
        except ArithmeticError:
            valid = False
        known = await con.fetchval(
            "SELECT EXISTS (SELECT 1 FROM nozzles WHERE nozzle_id = $1)", int(fields.get("nozzleId", "0") or 0)) \
            if valid else False
        decided = await con.fetchval("SELECT EXISTS (SELECT 1 FROM pump_fills WHERE stream_id = $1)", entry_id)
        if valid and known and not decided:
            waiting.append(entry_id)
    return waiting


async def main() -> int:
    global STATION, STATION_PASSWORD
    if len(sys.argv) != 2 or not sys.argv[1].isdecimal():
        print(__doc__)
        return 64
    STATION = sys.argv[1]
    STATION_PASSWORD = os.environ.get("STATION_PASSWORD") or getpass.getpass(f"Station {STATION}'s password: ")
    settings = load_settings()
    if not settings.agent_api_key:
        print("AGENT_API_KEY isn't in .env: run .venv\\Scripts\\python.exe n8n\\setup.py first, then restart the server.")
        return 1
    agent = {"X-Agent-Key": settings.agent_api_key}
    http = httpx.Client(base_url=BACKEND, timeout=30)
    probe = http.post("/agent/fills/0-0/finish", headers=agent)
    if probe.status_code == 503:
        print("The running server has no AGENT_API_KEY yet: restart it (start_server.bat), then run this again.")
        return 1
    con = await connect(settings)
    redis = keys.create_redis(settings.redis_url, max_connections=2)
    checks = Checks()
    started = datetime.now()

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    claude_url = f"http://127.0.0.1:{server.server_address[1]}"
    created: list[str] = []
    try:
        if await waiting_fills(redis, con):
            print("Other fills are waiting to be decided; run this when the queue is empty, so no real fill is "
                  "decided by the stand-in.")
            return 1
        if await redis.hlen(keys.waiting_sales_key(STATION)):
            print(f"Station {STATION} has sales waiting in Redis for its 10th; run this after they are saved "
                  f"(python -m app.save_waiting_sales {STATION}), so the test saves only its own.")
            return 1
        print(f"Setting up n8n {N8N_VERSION} in {TEST_DATA} with the stand-in Claude at {claude_url} ...")
        subprocess.run([sys.executable, str(PROJECT_DIR / "n8n" / "setup.py"), "--data-dir", str(TEST_DATA),
                        "--claude-url", claude_url, "--claude-key", "stand-in-key"], check=True)

        signed_in = http.post("/device/login", json={"stationId": STATION, "password": STATION_PASSWORD})
        if signed_in.status_code != 200:
            print(f"Station {STATION}'s device couldn't sign in (HTTP {signed_in.status_code}: "
                  f"{signed_in.text[:200]}). Check the id, or set its password with "
                  f"python -m app.station_password {STATION}.")
            return 1
        device_token = signed_in.json()["token"]
        device = {"Authorization": f"Bearer {device_token}"}
        nozzle = http.get("/device/nozzles", headers=device).json()[0]
        nozzle_id = int(nozzle["id"])

        async def fill(litres: float) -> str:
            fill_id = http.post(f"/nozzles/{nozzle_id}/fills", json={"litres": litres}, headers=device).json()["fillId"]
            created.append(fill_id)
            return fill_id

        async def run(scenario: str) -> tuple[int, str, int]:
            StandIn.scenario = scenario
            before = len(StandIn.requests)
            code, log = n8n_execute()
            return code, log, len(StandIn.requests) - before

        # 1. save
        print("\n1. The stand-in Claude saves the fill")
        tank_before = await con.fetchval(
            "SELECT t.current_volume FROM nozzles n JOIN tanks t ON t.tank_id = n.tank_id WHERE n.nozzle_id = $1", nozzle_id)
        first = await fill(25.4)
        code, log, calls = await run("save")
        checks.add("n8n run", code == 0, f"exit code {code}, {calls} requests to the stand-in Claude")
        waiting = await redis.hget(keys.waiting_sales_key(STATION), first)
        kept = json.loads(waiting) if waiting else {}
        tank_waiting = await con.fetchval(
            "SELECT t.current_volume FROM nozzles n JOIN tanks t ON t.tank_id = n.tank_id WHERE n.nozzle_id = $1", nozzle_id)
        in_db = await con.fetchval("SELECT EXISTS (SELECT 1 FROM pump_fills WHERE stream_id = $1)", first)
        checks.add("the sale waits in Redis", kept.get("model") == MODEL_LABEL and kept.get("litres") == "25.40"
                   and not in_db and tank_waiting == tank_before,
                   f"sales-waiting:{STATION} has it ({kept.get('litres')} L, Rs {kept.get('total')}); in PostgreSQL "
                   f"yet: {in_db}; tank {tank_before} -> {tank_waiting}")
        saved_now = subprocess.run([sys.executable, "-m", "app.save_waiting_sales", STATION], cwd=PROJECT_DIR,
                                   capture_output=True, text=True, timeout=120)
        checks.add("app.save_waiting_sales saves it", saved_now.returncode == 0,
                   " ".join(saved_now.stdout.split())[-200:] or saved_now.stderr[-200:])
        row = await con.fetchrow("SELECT * FROM pump_fills WHERE stream_id = $1", first)
        sale = await con.fetchrow("SELECT * FROM sales WHERE sale_id = $1", row["sale_id"]) if row and row["sale_id"] else None
        paid = await con.fetchval("SELECT sum(amount) FROM payments WHERE sale_id = $1", sale["sale_id"]) if sale else None
        ledger = await con.fetchval(
            "SELECT change_liters FROM stock_ledger WHERE reference_type = 'sale' AND reference_id = $1",
            sale["sale_id"]) if sale else None
        tank_after = await con.fetchval(
            "SELECT t.current_volume FROM nozzles n JOIN tanks t ON t.tank_id = n.tank_id WHERE n.nozzle_id = $1", nozzle_id)
        pending = await redis.xpending_range(keys.FILLS_STREAM, keys.FILLS_GROUP, first, first, 1)
        checks.add("decision saved", bool(row) and row["decision"] == "saved" and row["model"] == MODEL_LABEL,
                   f"pump_fills: {dict(row) if row else None}")
        checks.add("the sale", bool(sale) and sale["liters"] == Decimal("25.40")
                   and sale["total_amount"] == (sale["liters"] * sale["unit_price"]).quantize(Decimal("0.01")),
                   f"{sale['liters'] if sale else '-'} L x Rs {sale['unit_price'] if sale else '-'} = Rs "
                   f"{sale['total_amount'] if sale else '-'}")
        checks.add("payment, ledger, tank", bool(sale) and paid == sale["total_amount"] and ledger == Decimal("-25.40")
                   and tank_before - tank_after == Decimal("25.40"),
                   f"paid {paid}, ledger {ledger}, tank {tank_before} -> {tank_after}")
        checks.add("queue acknowledged", not pending, f"left pending: {len(pending)}")
        if code != 0:
            print(log)

        # 2. flag
        print("\n2. The stand-in Claude flags the fill")
        second = await fill(0.3)
        sales_before = await con.fetchval("SELECT count(*) FROM sales WHERE nozzle_id = $1", nozzle_id)
        code, log, calls = await run("flag")
        row = await con.fetchrow("SELECT * FROM pump_fills WHERE stream_id = $1", second)
        sales_after = await con.fetchval("SELECT count(*) FROM sales WHERE nozzle_id = $1", nozzle_id)
        checks.add("flagged, no sale", code == 0 and bool(row) and row["decision"] == "flagged" and row["sale_id"] is None
                   and sales_after == sales_before, f"exit {code}; pump_fills: {dict(row) if row else None}")

        # 3. no decision
        print("\n3. The stand-in Claude calls no tool")
        third = await fill(12.0)
        code, log, calls = await run("nothing")
        row = await con.fetchrow("SELECT * FROM pump_fills WHERE stream_id = $1", third)
        checks.add("Finish fill flags it", code == 0 and bool(row) and row["decision"] == "flagged"
                   and row["reason"].startswith("The AI agent ended without deciding"),
                   f"exit {code}; pump_fills: {dict(row) if row else None}")

        # 4. Claude down
        print("\n4. The stand-in Claude answers HTTP 500")
        fourth = await fill(15.0)
        code, log, calls = await run("error")
        decided = await con.fetchval("SELECT EXISTS (SELECT 1 FROM pump_fills WHERE stream_id = $1)", fourth)
        pending = await redis.xpending_range(keys.FILLS_STREAM, keys.FILLS_GROUP, fourth, fourth, 1)
        checks.add("the fill stays queued", not decided and len(pending) == 1,
                   f"exit {code} after {calls} tries; decided: {decided}; still pending: {len(pending)}")
        cleanup = http.post(f"/agent/fills/{fourth}/finish", headers=agent, json={"model": "e2e test cleanup"})
        checks.add("cleanup", cleanup.status_code == 200, "the test's last fill flagged by finish")

        # What n8n sent Claude
        first_request = next((r["body"] for r in StandIn.requests if r["scenario"] == "save"), {})
        tools = [t.get("name") for t in first_request.get("tools", [])]
        sampling = [k for k in ("temperature", "top_p", "top_k") if k in first_request]
        checks.add("requests suit claude-opus-5-5",
                   first_request.get("model") == "claude-opus-5-5" and not sampling
                   and first_request.get("thinking", {}).get("type") == "adaptive"
                   and first_request.get("output_config", {}).get("effort") == "low"
                   and "budget_tokens" not in json.dumps(first_request.get("thinking", {})),
                   f"model {first_request.get('model')}, thinking {first_request.get('thinking')}, output_config "
                   f"{first_request.get('output_config')}, sampling parameters sent: {sampling or 'none'}, "
                   f"max_tokens {first_request.get('max_tokens')}, stream {first_request.get('stream')}")
        checks.add("tools and prompt", sorted(tools) == ["flag_fill", "save_sale"]
                   and "25.4 L" in json.dumps(first_request.get("messages", []))
                   and "PARCO" in json.dumps(first_request.get("system", "")),
                   f"tools {tools}; the fill's litres and the station's records are in the prompt; "
                   f"tool_choice {first_request.get('tool_choice', 'not sent')}")
        for name in ("save_sale", "flag_fill"):
            schema = next((t.get("input_schema", {}) for t in first_request.get("tools", []) if t.get("name") == name), {})
            checks.add(f"{name} asks Claude only for a reason", list(schema.get("properties", {})) == ["reason"],
                       f"input schema properties: {list(schema.get('properties', {}))}")
        http.post("/device/logout", headers=device)
    finally:
        # A test fill a failed run left undecided is taken off the queue, so it never waits for a real agent,
        # and one left waiting in Redis is taken out, so it never becomes a sale with the station's 10th.
        for fill_id in created:
            if not await con.fetchval("SELECT EXISTS (SELECT 1 FROM pump_fills WHERE stream_id = $1)", fill_id):
                await redis.xack(keys.FILLS_STREAM, keys.FILLS_GROUP, fill_id)
                await redis.xdel(keys.FILLS_STREAM, fill_id)
                await redis.hdel(keys.waiting_sales_key(STATION), fill_id)
                await redis.hdel(keys.WAITING_SALES_INDEX, fill_id)
        server.shutdown()
        await redis.aclose()
        await con.close()

    passed = sum(ok for _, ok, _ in checks.rows)
    lines = [f"# End-to-end test of the AI sales agent in n8n\n",
             f"Written by `n8n/test_n8n_agent.py` on {started:%d %b %Y %H:%M} (PC clock): n8n {N8N_VERSION}, "
             f"the real backend, PostgreSQL and Redis, and a stand-in Claude.\n",
             f"- **{passed} of {len(checks.rows)} checks passed.**",
             f"- {len(StandIn.requests)} requests reached the stand-in Claude.\n",
             "| Check | Result | Detail |", "|---|---|---|"]
    lines += [f"| {name} | **{'PASS' if ok else 'FAIL'}** | {detail.replace('|', '/')} |" for name, ok, detail in checks.rows]
    RESULTS.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"\n{passed} of {len(checks.rows)} checks passed. Written to {RESULTS}")
    return 0 if passed == len(checks.rows) else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
