"""Tests the audit itself: does it catch real bugs? `python -m audit.mutation_test`

An audit that passes everything proves little unless it is known to fail
when something is wrong. This copies app/ to a temporary folder and, one at
a time, plants a deliberate bug in the copy (a wrong formula, a wrong
period, a broken security rule, ...), starts that broken server on a spare
port, runs the full audit against it and records whether the check meant to
catch that bug failed. A first run with no bug must pass cleanly.

The real app/ and any running server are not touched; the broken copies are
deleted afterwards. Whatever the audit writes goes to its own temporary
owner, which it removes. Takes a few minutes (one audit per bug). Writes
MUTATION_RESULTS.md.
"""
from __future__ import annotations

import asyncio
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx
from redis.asyncio import Redis

from app.config import ENV_FILE, PROJECT_DIR, load_settings

# (name, the bug, the check that must catch it, [(file, text, replaced by)])
MUTATIONS: list[tuple[str, str, str, list[tuple[str, str, str]]]] = [
    ("threshold-fraction", "A new tank's threshold is 20% of its capacity, not 25%", "C4",
     [("calculations.py", 'DEFAULT_THRESHOLD_FRACTION = Decimal("0.25")', 'DEFAULT_THRESHOLD_FRACTION = Decimal("0.20")')]),
    ("unweighted-cost", "Average cost ignores how many litres each delivery brought", "B10",
     [("calculations.py", "        total_litres += litres\n        total_cost += litres * cost_per_litre",
       "        total_litres += 1\n        total_cost += cost_per_litre")]),
    ("margin-on-cost", "Margin is profit / cost (a mark-up) instead of profit / revenue", "B10",
     [("calculations.py", "    margin = money(profit / revenue * 100) if profit is not None and revenue > 0 else None",
       "    margin = money(profit / cogs * 100) if profit is not None and cogs else None")]),
    ("room-ignores-orders", "Reorder room ignores the litres already on order", "C5",
     [("calculations.py", "    room = room_to_order(capacity, current_volume, pending)",
       "    room = space_left(capacity, current_volume)")]),
    ("no-row-lock", "Orders sent at the same moment are not taken one at a time (no row lock)", "C6",
     [("store.py", "                   FOR UPDATE OF t\"\"\",", "                   \"\"\",")]),
    ("monthly-shifted", "The monthly report's weeks start a day early", "B3",
     [("store.py", "date_trunc('day', localtimestamp) - interval '27 days'",
       "date_trunc('day', localtimestamp) - interval '28 days'")]),
    ("octane-revenue", "Hi-Octane revenue adds up Petrol's sales", "B3",
     [("store.py", "COALESCE(SUM(s.total_amount) FILTER (WHERE fp.name = 'Hi-Octane'), 0) AS octane_revenue",
       "COALESCE(SUM(s.total_amount) FILTER (WHERE fp.name = 'Petrol'), 0) AS octane_revenue")]),
    ("pending-counts-delivered", "Litres on order also count orders already delivered", "B6",
     [("store.py", "WHERE po.tank_id = t.tank_id AND po.status = 'pending'",
       "WHERE po.tank_id = t.tank_id AND po.status <> 'cancelled'")]),
    ("first-sale", "A nozzle shows its first sale instead of its latest", "B7",
     [("store.py", "ORDER BY s.sale_time DESC LIMIT 1", "ORDER BY s.sale_time ASC LIMIT 1")]),
    ("any-owner-reads", "Any signed-in owner can read any station", "C10",
     [("store.py", '"SELECT EXISTS (SELECT 1 FROM stations WHERE id = $1 AND owner_id = $2)"',
       '"SELECT EXISTS (SELECT 1 FROM stations WHERE id = $1 AND $2 > 0)"')]),
    ("threshold-not-rounded", "A threshold is checked and logged unrounded (8,000.565, saved as 8,000.57)", "C7",
     [("main.py", 'litres = calc.stored_litres(require_number(body, "litres", minimum=calc.ONE, '
                  'maximum=calc.MAX_CAPACITY_LITRES))',
       'litres = require_number(body, "litres", minimum=calc.ONE, maximum=calc.MAX_CAPACITY_LITRES)')]),
    ("session-one-day", "Sessions last 1 day instead of 7", "C3",
     [("cache.py", "SESSION_TTL_SECONDS = 7 * 24 * 60 * 60", "SESSION_TTL_SECONDS = 24 * 60 * 60")]),
    ("cache-ten-minutes", "Sales reports are cached for 10 minutes instead of 1", "B12",
     [("cache.py", "SALES_CACHE_SECONDS = 60", "SALES_CACHE_SECONDS = 600")]),
    ("sixth-guess", "The lockout allows a 6th password guess", "C14",
     [("cache.py", "MAX_LOGIN_FAILURES = 5", "MAX_LOGIN_FAILURES = 6")]),
    ("live-ten-minutes", "Live pump readings are kept for 10 minutes instead of 5", "C11",
     [("cache.py", "LIVE_NOZZLE_SECONDS = 5 * 60", "LIVE_NOZZLE_SECONDS = 10 * 60")]),
    ("device-any-nozzle", "A station's device can report any nozzle, not only its own station's", "C19",
     [("main.py", "        allowed = await store.station_has_nozzle(caller.station_id, nid)", "        allowed = True")]),
    ("device-opens-owner-pages", "A station device's token also opens the owner's pages", "C19",
     [("main.py", "    parsed = keys.parse_session_value(await _redis(request).get(keys.session_key(token)))\n"
                  "    if parsed is None:",
       "    parsed = keys.parse_session_value(await _redis(request).get(keys.session_key(token)) or await "
       "_redis(request).get(keys.device_session_key(token)))\n    if parsed is None:")]),
    ("password-change-keeps-devices", "Changing a station's password leaves its devices signed in", "C20",
     [("main.py", "    await keys.revoke_device_sessions(_redis(request), sid)\n", "")]),
    ("unlimited-redis-connections", "The server opens a new Redis connection for every request at once (no limit)", "C21",
     [("cache.py", "        max_connections=max_connections,\n", "        max_connections=1000,\n")]),
    ("logout-keeps-session", "Logout leaves the session in Redis", "C22",
     [("main.py", "    await redis.delete(keys.session_key(session.token))\n", "    pass\n")]),
    ("station-sees-every-station", "Signing in with a station's ID opens all of the owner's stations", "C24",
     [("main.py", "    if session.station_id is not None and station_id != session.station_id:\n"
                  "        raise ApiError(404, \"Station not found.\")\n", "")]),
    ("station-changes-the-account", "Signing in with a station's ID can add stations and change the password", "C24",
     [("main.py", "    if session.station_id is not None:\n        raise ApiError(403, OWNER_ONLY)\n", "")]),
    ("no-id-limit", "An id too big for the database reaches PostgreSQL (and fails with a 500)", "C15",
     [("validation.py", "    if not 0 < number <= MAX_ID:", "    if not 0 < number:")]),
    ("fill-zero-litres", "A fill of 0 litres is queued for the AI sales agent", "C25",
     [("main.py", "    if litres <= 0:\n        raise ApiError(422, '\"litres\" must be more than 0.')\n", "")]),
    ("token-stored-plain", "Redis keeps sign-in tokens as they are (anyone reading Redis could sign in)", "C3",
     [("cache.py", '    return f"session:{token_id(token)}"', '    return f"session:{token}"')]),
    ("two-step-skipped", "The password alone signs in, even with two-step login on", "C27",
     [("main.py", '    if account.pop("twoStep"):', '    if account.pop("twoStep") and False:')]),
    ("code-reused", "A two-step code can sign in twice", "C27",
     [("main.py", "    if step <= int(await redis.get(used_key) or -1):\n        return False\n", "")]),
    ("agent-via-tunnel", "The n8n routes answer requests that came in through the internet tunnel", "C28",
     [("agent_api.py", '    if request.headers.get("cf-connecting-ip"):\n        raise ApiError(404, "Not found.")\n',
       "")]),
    ("agent-any-key", "The n8n agent's routes accept a wrong key", "C26",
     [("agent_api.py", '        raise ApiError(401, "Wrong or missing agent key.")\n', "        pass\n")]),
    ("fill-not-rounded", "A fill is queued unrounded (12.345 L), so its sale wouldn't match its litres", "C25",
     [("main.py", 'litres = calc.stored_litres(require_number(body, "litres", minimum=calc.ZERO, '
                  'maximum=Decimal(100_000)))',
       'litres = require_number(body, "litres", minimum=calc.ZERO, maximum=Decimal(100_000))')]),
    ("log-any-nozzle", "Save Log accepts another station's nozzle", "C29",
     [("store.py", '                    WHERE n.nozzle_id = $1 AND p.station_id = $2""",\n'
                   '                nozzle_id, station_id,\n            )\n            if nozzle is None:',
       '                    WHERE n.nozzle_id = $1 AND $2::int IS NOT NULL""",\n'
       '                nozzle_id, station_id,\n            )\n            if nozzle is None:')]),
    ("log-not-rounded", "Save Log prices the unrounded litres (33.335 L), so the amount doesn't match the 33.34 L saved",
     "C29",
     [("main.py", 'litres = calc.stored_litres(require_number(body, "litres", minimum=calc.ZERO, '
                  'maximum=calc.MAX_LOG_LITRES))',
       'litres = require_number(body, "litres", minimum=calc.ZERO, maximum=calc.MAX_LOG_LITRES)')]),
]

RESULT_LINE = re.compile(r"^\| ([ABC]\d+) \| .*? \| \*\*(PASS|FAIL|WARN|INFO)\*\* \|", re.MULTILINE)


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _build(target: Path, changes: list[tuple[str, str, str]]) -> None:
    """A copy of app/ with [changes] applied; each text must occur exactly
    once, so a mutation can't silently miss after the code changes."""
    if target.exists():
        shutil.rmtree(target)
    shutil.copytree(PROJECT_DIR / "app", target / "app", ignore=shutil.ignore_patterns("__pycache__"))
    config = target / "app" / "config.py"
    text = config.read_text(encoding="utf-8")
    config.write_text(text.replace('ENV_FILE = PROJECT_DIR / ".env"', f"ENV_FILE = Path(r\"{ENV_FILE}\")"),
                      encoding="utf-8")
    for file, old, new in changes:
        path = target / "app" / file
        source = path.read_text(encoding="utf-8")
        if source.count(old) != 1:
            raise SystemExit(f"Mutation text found {source.count(old)} times in {file}: {old[:60]!r}")
        path.write_text(source.replace(old, new), encoding="utf-8")


def _run_audit_against(folder: Path) -> tuple[dict[str, str], float]:
    port = _free_port()
    env = {**os.environ, "SERVER_PORT": str(port), "SERVER_HOST": "127.0.0.1", "PYTHONDONTWRITEBYTECODE": "1"}
    log = open(folder / "server.log", "w", encoding="utf-8")
    server = subprocess.Popen([sys.executable, "-m", "app"], cwd=folder, env=env, stdout=log, stderr=subprocess.STDOUT)
    started = time.monotonic()
    try:
        url = f"http://127.0.0.1:{port}"
        for _ in range(60):
            try:
                if httpx.get(f"{url}/health", timeout=2).status_code == 200:
                    break
            except httpx.HTTPError:
                pass
            time.sleep(0.5)
        else:
            raise SystemExit(f"The server in {folder} didn't start; see {folder / 'server.log'}")
        out = folder / "results.md"
        audit_log = folder / "audit.log"
        with open(audit_log, "w", encoding="utf-8") as audit_out:
            subprocess.run([sys.executable, "-m", "audit", "--base-url", url, "--out", str(out)], cwd=PROJECT_DIR,
                           stdout=audit_out, stderr=subprocess.STDOUT, check=False, timeout=600)
        if not out.exists():
            tail = audit_log.read_text(encoding="utf-8", errors="replace").splitlines()[-15:]
            raise SystemExit("The audit stopped without writing its results:\n" + "\n".join(tail))
        return dict(RESULT_LINE.findall(out.read_text(encoding="utf-8"))), time.monotonic() - started
    finally:
        _stop(server)
        log.close()


def _stop(process: subprocess.Popen) -> None:
    """Stops the server and anything it started. On Windows a venv's
    python.exe is a launcher that runs the real interpreter as a child, so
    stopping only the launcher would leave the server running."""
    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
    else:
        process.terminate()
    process.wait(timeout=30)


async def _clear_sales_cache() -> int:
    """A broken copy may have cached wrong reports; drop every cached report
    so the real server recomputes them."""
    redis = Redis.from_url(load_settings().redis_url, decode_responses=True)
    try:
        keys = [k async for k in redis.scan_iter(match="sales:v2:*", count=500)]
        if keys:
            await redis.delete(*keys)
        return len(keys)
    finally:
        await redis.aclose()


def main() -> None:
    """`python -m audit.mutation_test [name ...]`: every bug, or only the named ones."""
    sys.stdout.reconfigure(errors="replace")
    chosen = sys.argv[1:]
    unknown = set(chosen) - {m[0] for m in MUTATIONS}
    if unknown:
        raise SystemExit(f"Unknown bug name(s): {', '.join(sorted(unknown))}")
    mutations = [m for m in MUTATIONS if not chosen or m[0] in chosen]
    rows = []
    with tempfile.TemporaryDirectory(prefix="parco-mutants-") as tmp:
        base = Path(tmp)
        print("Control: the backend as it is ...", flush=True)
        _build(base / "control", [])
        control, seconds = _run_audit_against(base / "control")
        control_fails = sorted(k for k, v in control.items() if v == "FAIL")
        print(f"  {len(control)} checks, failed: {control_fails or 'none'} ({seconds:.0f} s)")
        for name, bug, target, changes in mutations:
            print(f"Bug '{name}': {bug} ...", flush=True)
            _build(base / name, changes)
            results, seconds = _run_audit_against(base / name)
            failed = sorted((k for k, v in results.items() if v == "FAIL"), key=lambda k: (k[0], int(k[1:])))
            caught = results.get(target) == "FAIL"
            print(f"  {'CAUGHT' if caught else 'MISSED'} by {target}; failing checks: {', '.join(failed) or 'none'} "
                  f"({seconds:.0f} s)")
            rows.append((name, bug, target, caught, failed))
    cleared = asyncio.run(_clear_sales_cache())

    caught_count = sum(1 for r in rows if r[3])
    lines = [
        "# Mutation test of the audit",
        "",
        "Written by `python -m audit.mutation_test`. Each row is a deliberate bug planted in a copy of the backend; "
        "the full audit was run against that broken copy. CAUGHT means the check meant for that bug failed.",
        "",
        f"- Control run (no bug): {len(control)} checks, "
        f"{'none failed' if not control_fails else 'FAILED: ' + ', '.join(control_fails)}.",
        f"- **{caught_count} of {len(rows)} planted bugs caught.**",
        f"- {cleared} cached sales reports cleared from Redis afterwards.",
        "",
        "| Bug planted | Meant to be caught by | Result | Every check that failed |",
        "|---|---|---|---|",
    ]
    for name, bug, target, caught, failed in rows:
        lines.append(f"| {bug} | {target} | **{'CAUGHT' if caught else 'MISSED'}** | {', '.join(failed) or 'none'} |")
    out = PROJECT_DIR / "MUTATION_RESULTS.md"
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"\n{caught_count} of {len(rows)} planted bugs caught; control run failures: {control_fails or 'none'}.")
    print(f"Written to {out}")
    sys.exit(0 if caught_count == len(rows) and not control_fails else 1)


if __name__ == "__main__":
    main()
