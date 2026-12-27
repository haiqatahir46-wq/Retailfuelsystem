# Audit report: the AI sales agent in n8n

**Date:** 26 November 2026 · **Scope:**
- the n8n workflow [`n8n/sales_agent.workflow.json`](n8n/sales_agent.workflow.json), on n8n 2.49.7;
- the backend routes it uses, [`app/agent_api.py`](app/agent_api.py);
- its one-click setup, [`n8n/setup.py`](n8n/setup.py) and `start_n8n.bat`.

> **Update, 23 December 2026.** A sale the agent accepts no longer goes to PostgreSQL at once. It waits in Redis until its station has 10, and then all 10 are saved together ([README: Sales wait in Redis until there are 10](README.md#sales-wait-in-redis-until-there-are-10)). The workflow itself didn't change: `save_sale` now answers `accepted`, with how many sales are waiting. `n8n/test_n8n_agent.py` was updated to match: the sale is checked waiting in Redis, then saved with `app.save_waiting_sales`. It has not been run again since. It is set up for station 34, which is no longer in the database, so it needs a station with a device password before it can run. The results below are from 26 November.

## 1. Verdict

**The agent works end to end.** The real n8n workflow ran against the real backend, PostgreSQL and Redis, with only Claude replaced by a stand-in on this PC. All 13 checks passed: a fill was saved as a sale, a pump test was flagged, an undecided fill was flagged, and a fill whose Claude call failed stayed queued.

**Claude decides; it can't change the money.** Claude only chooses between two tools, and each tool takes nothing from Claude except a one-sentence reason. The backend takes the following from its own records, never from n8n or Claude:
- the product, from the nozzle's tank;
- the price, from the price list;
- the litres, from the queued fill.

Check C26 proves it on the running server: a save request that claimed 1 litre and a total of 1 rupee was refused, as the tank was empty, and the stored fill kept its real 12.50 L.

**No fill is lost or decided twice:**
- A fill is acknowledged in Redis only after its decision is saved in PostgreSQL.
- If Claude is down, the fill stays queued and is handed out again after 2 minutes. After 5 failed tries it is flagged for the owner.
- If Claude ends without deciding, the workflow's last step flags the fill.
- A second decision on the same fill is refused (409).

**The routes are locked.** Without the agent key, with a wrong one, or with an owner's login token, every agent route answers 401. With no key set in `.env`, the routes are switched off (503). The keys are never printed, and n8n stores them encrypted.

**Not yet verified: Claude's own judgement.** There is no Anthropic API key on this PC, so the real Claude never ran. Whether it saves ordinary fills and flags odd ones as its instructions say is checked only once a key is added (section 6).

Results on 26 November 2026:

| Check | Result |
|---|---|
| End-to-end test of the workflow (`n8n/test_n8n_agent.py`), real n8n and backend, stand-in Claude | **13 of 13 passed** ([n8n/E2E_RESULTS.md](n8n/E2E_RESULTS.md)) |
| Backend unit tests (`py -m pytest`), including 8 for the agent routes | **197 passed** |
| Independent audit (`py -m audit`), with the new check C26 on the agent routes | **60 checks: 59 passed, 0 failed, 1 warning** (old demo data, unrelated) |
| Mutation test of the audit, with a new planted bug ("the agent routes accept a wrong key") | **26 of 26 planted bugs caught**; the new one by C26; the control run with no bug passed all 60 checks ([MUTATION_RESULTS.md](MUTATION_RESULTS.md)) |
| Postman, with Newman: the folders the change touches (1, 2 + 3 + 6, 12, 13) | **0 failures** (3 + 38 + 20 + 23 checks) |

## 2. The data path, step by step

One sale goes through seven steps, from the pump to the owner's app:

```
 1. Microcontroller (at the pump)   measures the fill: litres and flow rate
            |  serial line
 2. Arduino (ESP32)                 checks the message, sends it over Wi-Fi
            |  HTTP
 3. Python backend + Redis          checks the station; the fill waits in Redis
            |
 4. AI agent (n8n + Claude)         detects the product, decides: save as a sale, or flag
            |
 5. Python calculations             amount = litres x price, new tank level, stock movement
            |
 6. PostgreSQL database             saves the sale, payment, stock and the AI's decision
            |
 7. PARCO app (Flutter)             the Dashboard shows the sales of each product
```

| Step | Where | What happens |
|---|---|---|
| 1 | Microcontroller at the pump | Measures each fill and sends a line over a serial wire, e.g. `E,1,1,25.40` (pump 1, nozzle 1, 25.40 L). |
| 2 | Arduino (ESP32) | Checks the line (checksum, number ranges), answers ACK or NAK, and sends the fill to the backend over Wi-Fi. It keeps fills while the Wi-Fi is down. |
| 3 | Python backend and Redis | Checks that the device belongs to the station and the nozzle is that station's own. The fill then waits in a line in **Redis** (`pump-fills`), so no fill is lost if the AI is busy or offline. |
| 4 | AI agent (n8n + Claude) | Takes the next fill. Python gives it the nozzle's records: the **product** its tank holds (Petrol, Diesel or Hi-Octane), its price, the tank's stock, and the nozzle's recent sales. Claude uses them to identify the product and decide: a real sale (`save_sale`), or something wrong (`flag_fill`), with a reason. |
| 5 | Python calculations | **Every calculation is done in Python** (`app/calculations.py`, `app/store.py`): the amount (litres × the price on the price list, to the paisa), the new tank level, the stock-ledger movement and the payment. The AI does no arithmetic. |
| 6 | PostgreSQL database | Python saves the sale, its payment, the stock movement, the lower tank level and the AI's decision, all in one step. Then the fill leaves the Redis line. |
| 7 | PARCO app | The Dashboard shows sales per product for today, the week, the month and the year. Python adds them up from PostgreSQL and keeps each report in **Redis** for 60 seconds. |

So Redis is used twice. It is the **waiting line** before the AI (step 3), and it keeps the **sales reports** for 60 seconds (step 7). Business data, every sale included, is kept only in PostgreSQL.

## 3. Inside the n8n workflow

```
Pump -> ESP32 -> backend: POST /nozzles/<id>/fills -> Redis queue (pump-fills)
n8n, every 10 seconds:
  [Get next fill]  POST /agent/fills/claim       -> the fill + the station's records + recent sales
  [AI Agent]       Claude (claude-opus-5-5, adaptive thinking, low effort) reads them and calls ONE tool:
                     save_sale -> POST /agent/fills/<id>/save   (reason only)
                     flag_fill -> POST /agent/fills/<id>/flag   (reason only)
  [Finish fill]    POST /agent/fills/<id>/finish  -> flags the fill if Claude left it undecided
Backend -> PostgreSQL: sale + Cash payment + stock-ledger row + lower tank level + the decision, in one transaction
```

| Who | Decides or does |
|---|---|
| Claude, in n8n | Whether the fill is a real sale, and the one-sentence reason. |
| n8n | When to look (every 10 s); passing the fill's facts to Claude; calling the backend. |
| The backend (Python) | The product, price, litres and amount; the tank-stock limit; deciding each fill once; acknowledging the queue; the retries and the 5-try limit. These rules are the same tested code (`app/store.py`) the Python agent uses. |

## 4. What was checked, and how

| # | Check | How | Result |
|---|---|---|---|
| 1 | A fill becomes a sale | The stand-in Claude called `save_sale` on a 25.40 L fill of station 34 | Sale 65704: 25.40 L × Rs 50.00 = Rs 1,270.00, paid Rs 1,270.00, ledger −25.40 L, tank 6,902.48 → 6,877.08 L, queue acknowledged |
| 2 | An odd fill is flagged | The stand-in called `flag_fill` on 0.30 L | Flagged with its reason, no sale made |
| 3 | An undecided fill isn't lost | The stand-in called no tool | The *Finish fill* step flagged it "The AI agent ended without deciding" |
| 4 | Claude down | The stand-in answered HTTP 500 | The run failed after 7 tries (n8n's client retries), and the fill stayed queued, undecided |
| 5 | What n8n sends Claude | Every request was recorded | Model `claude-opus-5-5`, `thinking: adaptive`, `effort: low`, `max_tokens` 8000, no `temperature`/`top_p`/`top_k` (which this model refuses), no forced tool choice |
| 6 | The tools give Claude no say over money | The tool schemas n8n sent | `save_sale` and `flag_fill` each ask only for `reason` |
| 7 | The routes need the key | Audit C26 and unit tests | No key, a wrong key, an owner's token: 401; key not set: 503 |
| 8 | The request can't change the fill | Audit C26: a save sent with `litres: 1`, `total: 1` | Refused for the real 12.50 L (more than the empty tank holds); no sale made |
| 9 | One decision per fill | Unit tests and C26 | A second save or flag: 409 |
| 10 | Stuck fills don't block the queue | Unit test: a fill handed out 5 times without a decision | The 6th time it is flagged "failed 5 times" and the next fill is handed out |
| 11 | The existing system still works | pytest, the full audit, Postman folders | All pass (section 1) |

## 5. Findings

| # | Severity | Finding | Status |
|---|---|---|---|
| N1 | Fixed | **n8n couldn't reach the backend at `localhost`.** Node.js tries `localhost` as IPv6 (`::1`) first, but the backend listens on IPv4. The first end-to-end run failed with "the service refused the connection". | Fixed: the workflow calls `http://127.0.0.1:8080`. |
| N2 | Low | **No refusal fallback.** If Claude declines a request, the Python agent asks another model to finish; n8n's Claude box can't. The fill is then flagged "ended without deciding", so it is never lost. | Accepted. The owner sees the flag. |
| N3 | Low (cost) | **Many tries for a failing fill.** n8n's Claude client retries an error up to 6 more times in one run (7 requests in test 4). The backend hands the fill out again every 2 minutes, up to 5 times. One fill can so take up to 35 requests before it is flagged. | Accepted: Claude outages are rare and short. Lower the client's retries if that changes. |
| N4 | Information | **A failed run waits 2 minutes before its fill is tried again.** This is on purpose: two overlapping runs (one every 10 seconds) can never pick the same fill. | By design. |
| N5 | Medium (deployment) | **n8n's data folder holds both keys.** They are encrypted, but with n8n's own key, kept in the same folder (`n8n/data`). | Git-ignored; keep that folder on this PC only. On a server, set `N8N_ENCRYPTION_KEY` apart from the data. |
| N6 | Information | **The model's name is written in three places** (the Claude box, and the `model` label in two tools and *Finish fill*). Changing the Claude box alone leaves the label saying `claude-opus-5-5`. | Change all of them together. |
| N7 | Information | **First start needs two steps by hand:** n8n asks for an owner account (any email and password), and the workflow is switched on only once `ANTHROPIC_API_KEY` is in `.env`. Until then, fills wait safely in Redis. | Documented in the README. |
| N8 | Information | **The Python agent and n8n can run together.** They share the queue and never decide the same fill twice. Running only one keeps costs easy to follow. | Use n8n (`start_n8n.bat`); the Python agent is the backup. |

## 6. Limits of this audit

- **Claude's judgement.** Every decision above came from a stand-in that always gives the decision the test scripted. Whether the real Claude saves ordinary fills and flags pump tests, duplicates, and fills over 400 L is untested. To check it once a key is in `.env`, send a few fills with Postman Test 51, using different litres, and read the reasons with Test 52.
- **The stand-in speaks the Messages API as n8n's client uses it.** The real API can still differ in ways a stand-in can't show, such as rate limits or new error types.
- **Test records.** The runs added these to the demo data:
  - sale 65704 (25.40 L of Petrol at station 34);
  - three flagged test fills (0.30 L, 12.00 L and 15.00 L);
  - the audit's own fills, which are removed with its temporary owner.

## 7. How to run it again

From `C:\Flutter\petrolpump_flutter\backend`, with the server running (`start_server.bat`) and `AGENT_API_KEY` in `.env`:

```powershell
.\.venv\Scripts\python.exe n8n\test_n8n_agent.py     # end to end -> n8n/E2E_RESULTS.md (about 4 minutes)
.\.venv\Scripts\python.exe -m pytest                  # unit tests
.\.venv\Scripts\python.exe -m audit                   # the audit, with C26 -> AUDIT_RESULTS.md
.\.venv\Scripts\python.exe -m audit.mutation_test     # tests the audit -> MUTATION_RESULTS.md
```

The end-to-end test uses its own n8n data (`n8n/data-test`), so your real n8n setup is not touched. It refuses to run while real fills are waiting, so the stand-in never decides one of them.
