# PARCO Fuel System — Progress Status

**As of:** 20 December 2026 · **Compared against:** `RFMS_Trello_Milestones.txt` (the 30-week FYP plan)

This maps what's actually built and verified right now against each Trello list. Evidence for every "Done" claim is a file, test or audit check already in the repo — see the citation after each line.

---

## Track A: FYP Deliverable

### List 1 — Kickoff & Requirements (Wk 1–3)
| Item | Status |
|---|---|
| Interview staff / confirm pain points | *Can't verify from the repo — a process step, not code.* |
| Finalize MVP scope (3 grades; Manager + Operator roles) | 🟡 **Changed.** 3 grades (Petrol/Diesel/Hi-Octane) ✅. Manager/Operator roles were **removed from scope on 9 Dec** — staff and shifts were taken out entirely (`migrations/008_remove_staff_and_shifts.sql`). The app now has Owner + a per-station device/station-login, not Manager vs Operator. |
| Success/acceptance criteria | *Not in the repo as a separate doc — the audit report's §1 Verdict functions as this.* |
| Supervisor approval on scope | *Process step — can't verify.* |
| GitHub repo, Trello board, sync cadence | ✅ Git repo exists (`git log`), `RFMS_Trello_Milestones.txt` is the Trello import file. |

### List 2 — Design & Architecture (Wk 4–9)
| Item | Status |
|---|---|
| Use-case / workflow diagrams | *Not confirmed in repo — may exist outside it.* |
| Low-fi screen sketches | ✅ **Superseded** — full detailed screens are already built (`lib/screens/*`), not just sketches. |
| ER diagram | 🟡 Built, but **changed**: `employees`, `shifts`, `nozzle_readings` were dropped 9 Dec. Current tables: users, fuel_products, tanks, nozzles, price_history, sales, payments, deliveries, stock_ledger, audit_log. |
| DB constraints, FKs, positive-value checks, security roles | ✅ Migrations 005–008 add FK indexes (A23), CHECK constraints (A24, migration 006), and a least-privilege DB role `parco_app` (F18, fixed). |
| Supabase dev project | ❌ **Changed, not missing** — the plan now uses a Python/FastAPI backend on PostgreSQL + Redis instead (`CLAUDE.md`: "This replaces the milestone plan's Supabase"). |
| System architecture diagram | *Not confirmed as a drawn diagram in the repo — `CLAUDE.md` and this backend's README describe it in prose.* |

### List 3 — Admin Foundation (Wk 10–12)
| Item | Status |
|---|---|
| Login + role-based access control | 🟡 Login ✅ (owner email/password, two-step login, station ID sign-in). **Manager/Operator RBAC does not exist** — removed with staff/shifts. |
| Employee CRUD | ❌ **Removed from scope** (9 Dec). |
| Shift open/close logic | ❌ **Removed from scope** (9 Dec). |
| Fuel-product, tank, pump/nozzle, price setup | ✅ Stations/tanks/nozzles CRUD exists; price list (`fuel_products.current_price`) exists. `GET/POST /stations`, `PUT /tanks/<id>/threshold`. |

### List 4 — Core Sales Module (Wk 13–16)
| Item | Status |
|---|---|
| Sale entry via pump/tank simulator | ✅ **Done differently than planned** — not a Dart simulator, but a real device/ESP32 path (`devices/`) plus an **AI sales agent** (Claude) that decides whether a finished fill is a real sale. `POST /nozzles/<id>/fills`. |
| Atomic sale+payment+stock transaction | ✅ Confirmed — one transaction writes the sale, payment, stock-ledger row and new tank level together (AUDIT_REPORT.md §4). |
| Sale amount & theoretical stock calculation | ✅ `app/calculations.py`; recomputed independently by the audit (A1, B-checks), 0 discrepancies. |
| Unit tests for sale calculations | ✅ Part of the 240 passing unit tests. |

### List 5 — Inventory & Costing (Wk 17–19)
| Item | Status |
|---|---|
| Delivery entry module | ❌ **Not built — open finding F3.** No endpoint exists to record a delivery or cancel an order; pending litres only ever increase. |
| Weighted-average cost on delivery | ✅ Implemented and verified (`calculations.py`, audit check B10). |
| Stock ledger | ✅ Implemented; A4–A6 confirm every movement is recorded once and tank levels never go negative or over capacity. |
| Physical tank reading & stock-variance | 🟡 Partial — A22 checks tank dips are within tolerance of book stock, but **F4 (open)**: there's no recorded *opening* stock, so today's tank level is only correct under the assumption every tank started full. |

### List 6 — Reporting & Alerts (Wk 20–22)
| Item | Status |
|---|---|
| Low-stock warning + reorder suggestion | ✅ Tank health (healthy/low/critical), threshold, Create Reorder flow — all built and tested. |
| Shift/daily/monthly sales reports | 🟡 Shift reports ❌ (no shifts). Daily/weekly/monthly/yearly sales reports ✅. |
| Gross-profit report (revenue − COGS) | ✅ `GET /stations/<id>/summary?period=` — profit, margin, average price, all audited (B10, C13). |
| Export/print functionality | ❌ **Not found in the repo.** |

### List 7 — Integration & Hardening (Wk 23–25)
| Item | Status |
|---|---|
| Integrate all modules end-to-end | ✅ `test/live_full_test.dart` drives 19 real actions through the actual server and confirms each is stored. |
| Input validation, error handling, nav polish | ✅ Shared validators (`lib/utils/validators.dart`), consistent error messages, hidden-not-dead buttons for unbuilt features. |
| Working beta build | 🟡 Functionally yes (extensively tested), but no release-candidate build has been cut yet (that's List 9). |

### List 8 — Testing & QA (Wk 26–27)
| Item | Status |
|---|---|
| Unit tests (sale amount, weighted cost, COGS, gross profit, variance, reorder) | ✅ All covered — 240 tests passing. |
| Database tests | ✅ 24 data-integrity checks (Part A of the audit) + the database's own constraints (migration 006). |
| Integration tests: full flow | 🟡 **Changed** — "open shift → sale → delivery → close shift" can't run as written (no shifts, no delivery endpoint). Instead: sign-in → sale (via AI agent) → stock check → report, proven end-to-end. |
| Security & UAT | ✅ Security: extensively audited (lockouts, owner isolation, device auth, two-step login) — all pass. User-acceptance testing: *not confirmed — no evidence of real users trying it yet.* |
| Fix major defects | ✅ 20 findings total; the 2 Medium ones (F3, F4) are open and known, not hidden. |

### List 9 — Deployment & Documentation (Wk 28–30)
| Item | Status |
|---|---|
| Deploy release-candidate build | ❌ Not yet — still running from source/dev servers. |
| User guide + technical guide | 🟡 Technical documentation is extensive (`backend/README.md`, `AUDIT_REPORT.md`, `N8N_AGENT_AUDIT.md`, `CLAUDE.md`). A separate **plain user guide** doesn't appear to exist yet. |
| Finalize diagrams and final report | 🟡 The audit report and this status doc cover much of this; dedicated diagrams not confirmed. |
| Final demonstration, supervisor feedback | ❌ Not yet — process step for later. |
| Submit final project package | ❌ Not yet. |

---

## Track B: Real Hardware Integration — started, not field-tested

- ✅ MCU path chosen and simulated: `devices/` has the serial protocol, ESP32 sketch and a pump simulator (no real hardware needed to test).
- ❌ Not yet: live bench test with real sensors, field test at your dad's station, safety/compliance review, swap from simulator to real chip feed.

## Track C: Market Launch — not started

No evidence of app-store accounts, branding assets, privacy policy, or beta distribution yet. This is explicitly the last track, so that's expected at this stage.

---

## Bottom line

**You're well past List 6 in code terms** — sales, inventory, stock ledger, reporting, gross profit, and heavy security/testing work (which Lists 7–8 ask for) are already done and independently audited. But two things don't map cleanly onto the original plan and are worth flagging to your supervisor as **deliberate scope decisions**, not missed work:

1. **Manager/Operator roles and shifts were cut** (9 Dec) — the app now has Owner + per-station device/station-login instead.
2. **Supabase was swapped for a custom Python/FastAPI + PostgreSQL + Redis backend** — arguably more work, not less, but it's a real deviation from the written plan that a supervisor should hear from you first, not notice themselves.

**What's genuinely still open, not just "later in the plan":**
- F3 — no delivery-recording endpoint (inventory never actually goes back up)
- F4 — no recorded opening stock for a tank
- Export/print reports — not built
- A plain non-technical user guide — not written yet
