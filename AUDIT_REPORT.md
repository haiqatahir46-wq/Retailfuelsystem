# Audit report: PARCO Fuel System backend (Python)

**Date:** 13 November 2026 · **Scope:** the Python backend in this folder, the `fuelmanagementsystemdb` data it serves, and how the Flutter app uses its figures.

## 1. Verdict

**Every figure the API returns is correct.** An independent program recomputed all of them from the raw database rows with its own code, and none differed. The figures covered are:

- sales per day, week, month and year;
- revenue per fuel grade;
- tank levels and litres on order;
- reorder limits;
- weighted average cost, cost of goods sold, gross profit and margin.

**The data agrees with itself.** Every sale total, payment, stock movement, tank level, meter reading and shift cash count checks out. The one gap is that the price list starts later than the sales (finding F5).

**The security rules hold.** All of these work as intended:

- sessions and the login lockout;
- the rule that an owner can't reach another owner's records;
- each gas station's own ID and password for its device, which can reach only that station's nozzles.

Two things need attention before the server goes on a real network: HTTPS, and a per-IP limit on login attempts (F6, F7).

**It holds up under bursts.** 60 pump readings arriving at the same moment are all accepted, in 1.5 seconds. The audit's stronger tests found that this used to fail, and it is now fixed (F15).

**The audit itself was tested.** 21 deliberate bugs were planted in a copy of the backend, one at a time, and the audit caught all 21 of them.

| Layer | Result |
|---|---|
| Unit tests (`py -m pytest`): calculations, input checks, settings, and every route against a fake database | **118 passed** |
| Independent audit (`py -m audit`), 57 checks on the real data and the running server | **56 passed, 0 failed, 1 warning** ([AUDIT_RESULTS.md](AUDIT_RESULTS.md)) |
| Mutation test of the audit (`py -m audit.mutation_test`), 21 planted bugs | **21 of 21 caught**, and the control run with no bug passed ([MUTATION_RESULTS.md](MUTATION_RESULTS.md)) |
| The Postman collection, including the station-device folder, run with Newman | **58 requests, 115 assertions, 0 failed** |
| The Flutter app's live test (`test/live_api_test.dart`) against this backend | **Passed** |

There are 15 findings in section 5:

| Severity | Count | Which | What they are |
|---|---|---|---|
| Medium | 5 | F1, F3, F4, F6, F7 | Fix before real use. |
| Low | 5 | F2, F5, F8, F9, F10 | Small risks. |
| Information | 3 | F11, F12, F13 | Design notes. |
| Fixed | 2 | F14, F15 | Fixed in this backend during the audit. |

None of the open ones is a wrong calculation in the backend.

## 2. What was checked, and how

The checks come in four independent layers. A mistake would have to get past all four.

1. **Unit tests.** These cover every calculation, with figures worked out by hand; for example, 333.33 L × a cost of 44.123456 = PKR 14,707.67. They also run every period's dates across every day of 2027–2028, including 29 February. Every route is tested against an in-memory fake database, covering the status codes, error messages, sessions, lockout and caching. ([tests/](tests/))
2. **The independent audit.** [audit/__main__.py](audit/__main__.py) imports nothing from the backend's calculation or SQL code. It builds its own report periods, by counting backwards rather than forwards, and recomputes every figure in Python from the raw rows. It has three parts:
   - **A. Data integrity:** 22 checks across every table, covering 7,300 sales, 7,300 payments, 2,184 deliveries and 9,486 stock-ledger rows.
   - **B. The API's figures:** 12 checks. It signs in as the demo owner and compares every figure the API returns for 3 stations with its own recomputation: 72 sales rows × 7 figures, 8 tanks, 23 nozzles, 9 orders and 12 profit reports.
   - **C. Changes and security:** 23 checks. It signs up a temporary owner and makes every change the API offers. After each one it checks PostgreSQL and Redis. It also tests:
     - the security rules, including each gas station's own ID and password for its device (C17–C20);
     - 60 pump readings sent at once (C21).

     Then it deletes the temporary owner and everything it created.
3. **A test of the audit.** [audit/mutation_test.py](audit/mutation_test.py) plants 21 realistic bugs in a copy of the backend, one at a time, and runs the full audit against each copy. Examples of the bugs: an unweighted average cost, a margin computed on cost, reports shifted by a day, a missing row lock, broken owner isolation, a station device reaching another station's nozzles, and no limit on Redis connections.
   - It records whether the check meant for each bug failed.
   - This found a weakness in the audit's first version. Its test for two orders placed at the same moment depended on timing, so it caught a missing lock only on some runs. It now proves the lock directly by holding the tank's row itself and confirming that an order waits.
4. **Cross-checks with the existing tests.** These are the same Postman collection that was written for the Dart backend, and the Flutter app's own live test, run unchanged against this backend.

## 3. The calculations, one by one

All of the backend's calculations are in [app/calculations.py](app/calculations.py), except the sums, which PostgreSQL does in [app/store.py](app/store.py).

Money and litres are exact decimals throughout, never floating point. Rounding is always to 2 decimals, with halves going away from zero. That is the same rule PostgreSQL's `round(x, 2)` uses and what its `numeric(…, 2)` columns store.

| # | Calculation | Rule | Example | Verified by |
|---|---|---|---|---|
| 1 | Sale total | litres × price per litre, rounded to the paisa | 10.01 L × 49.99 = 500.3999 → **500.40** | Unit tests. A1 recomputed all 7,300 stored totals: 0 differ. The database also enforces this with a CHECK. |
| 2 | Revenue in a report | The sum of what the sales actually took (`total_amount`), each at its own price | Station 34, last 12 months (on 9 Nov 2026): **PKR 513,266,073.56** for 10,183,519.10 L | B3, figure by figure. B5 compares it with the app's own method (see F1). |
| 3 | Report periods (station time, Asia/Karachi) | **Today:** midnight to midnight.<br>**Weekly:** the 7 days ending today.<br>**Monthly:** 4 seven-day weeks ending today (the last 28 days).<br>**Yearly:** 12 calendar months ending with this one. | On 15 Mar 2026:<br>monthly = 16 Feb–15 Mar;<br>yearly = 1 Apr 2025–31 Mar 2026. | Unit tests check every day of two years. B3 checks every row; B4 checks that today = the last weekly row and the last monthly row = the 7 days. |
| 4 | Space left | capacity − level, never below 0 | 25,000 − 6,978.68 = **18,021.32 L** | Unit tests, C5 |
| 5 | Room to reorder | space left − litres already on order, never below 0 | 18,021.32 − 2,100 = **15,921.32 L**; a larger order gets "Only 15,921 L of space left (2,100 L already on order)." | Unit tests (9 cases); C5 on a real tank; B6 for every tank |
| 6 | Reorder refusals | **Space under 1 L:** "Tank is full."<br>**Room under 1 L:** "Already fully on order."<br>**Order over the room:** the message above. The figure in that message is rounded **down**, so ordering exactly that figure passes. | Room 1,000.75 → "Only 1,000 L…", and 1,000 L is accepted | Unit tests, C5 |
| 7 | Orders placed at the same time | The tank row is locked while an order is checked and saved, so two orders can't both use the same room | 20 orders of 500 L at once into 8,000.56 L of room: **exactly 16 accepted** | C6. The planted no-lock bug is caught. |
| 8 | Default threshold | 25% of capacity, to the paisa | 8,000.56 L tank → **2,000.14 L** | Unit tests, C4 |
| 9 | Threshold limit | From 1 L up to the tank's capacity, rounded to 2 decimals **before** it is checked and saved | 8,000.565 → saved **8,000.57**; 10,000.01 on a 10,000 L tank → "Can't be more than the tank holds (10,000 L)." | Unit tests, C7 (including the audit-log entry) |
| 10 | Tank health (shown by the app) | **Healthy:** at or above the threshold.<br>**Low:** from half the threshold.<br>**Critical:** below half, or no capacity. | 6,978.68 L with a threshold of 18,000 is below 9,000 → **critical** | Unit tests; the same rule as the app's `TankStock.health` |
| 11 | Nozzle layout for a new station | Two nozzles per pump, one grade per pump, pumps numbered across the grades | 3 Petrol + 2 Diesel → pumps 1–2 Petrol, pump 3 Diesel | Unit tests, C4 |
| 12 | Weighted average cost | Σ(litres × cost) ÷ Σ litres over the grade's deliveries up to the end of the period | 20,000 L at 45 and 5,000 L at 50 → **46.00** (not 47.50) | Unit tests; B10 for 12 reports. The planted unweighted-average bug is caught. |
| 13 | Cost of goods sold | litres sold × weighted average cost, to the paisa | 333.33 L × 44.123456 → **14,707.67** | Unit tests, B10 |
| 14 | Gross profit, margin, average price | **Profit:** revenue − cost of goods sold.<br>**Margin:** profit ÷ **revenue** × 100.<br>**Average price:** revenue ÷ litres.<br>Each figure is rounded once. Anything unknown (no sales, no deliveries) is left empty, never shown as 0%. | Station 34, last 28 days (on 9 Nov 2026): profit **PKR 3,482,111.08** on PKR 34,826,990.82 = **10.00%** | Unit tests, B10, C13. The planted margin-on-cost bug is caught. |
| 15 | Totals across grades | The total cost is only known when every grade that sold something has a known cost | — | Unit tests, B10 |

Part A also checks the data rules that the app relies on:

| Check | Rule |
|---|---|
| A3 | Each sale is paid exactly its total. |
| A4 | Every stock movement is in the ledger once. |
| A5 | Each tank's level = its opening stock + its ledger movements. |
| A6 | Replaying the ledger, no tank ever went below 0 or above its capacity. |
| A9 | Each shift's meter movement = the litres its sales recorded. |
| A10 | Meters never jump between shifts. |
| A11 | Closing cash = opening float + cash sales. |
| A15 | Each delivered order has one delivery of exactly what was ordered. |
| A22 | Tank dips are within 19.79 L of the book stock. |

All of them pass.

## 4. Fixed while building and auditing

These were found and fixed in this backend before the final runs:

- **Typed litres** are now rounded to 2 decimals before they are checked, so the figure checked is the figure saved. Without this, the Dart backend checks 8,000.565 but saves 8,000.57.
- **Audit-log amounts** are saved as numbers. They had been going in as text ("8000.57").
- **A number with hundreds of digits** in a request could crash the number check. It is now refused with a normal message.
- **Ids written in other scripts' digits**, such as "١٢", were accepted. Ids must now be plain digits, and an id too big for the database answers 404 instead of a server error.
- **The audit's concurrency test** depended on timing, so it sometimes missed a missing lock. It now proves the lock directly (section 2).
- **Redis connections had no limit (F15).** The strengthened concurrency test sends 20 orders at once. It made the server fail with "max number of clients reached", because Redis Cloud allows 30 open connections and the server opened one per request. Each server now keeps at most 10 and makes extra requests wait; C21 sends 60 readings at once to prove it.

The backend also gained a sign-in for each gas station's device: each station has its own ID and password. The owner sets the password (`PUT /stations/<id>/device-password` or `py -m app.station_password <id>`), and it is stored only as a bcrypt hash. The device signs in at `POST /device/login` and can then report only its own station's nozzles. Changing the password signs the device out at once.

## 5. Findings and recommendations

| # | Severity | Finding | Evidence | Recommendation |
|---|---|---|---|---|
| F1 | Medium | **The app shows revenue from fixed prices, not from what was charged.** It reads only litres from the API and multiplies them by constants (Petrol 50, Diesel 48, Hi-Octane 60 in `lib/models/sales.dart`). | B5: today the two agree exactly (a gap of PKR 0.00), because every sale was made at today's prices. After any price change, the Dashboard and Nozzles revenue would be wrong for older sales. | Read `petrolRevenue`, `dieselRevenue`, `octaneRevenue` and `totalRevenue` from the API, which this backend now sends. |
| F2 | Low | **The app can show revenue one rupee short.** It multiplies in floating point and then rounds down for display. | 2,565 of 300,000 litre amounts (0.01–1,000 L at the three prices) display one rupee less. For example, 0.58 L × 50 = 28.999999999999996, shown as "28" instead of "29". | Round to the paisa before formatting, or use the API's revenue (F1). |
| F3 | Medium | **Orders never leave "on order".** There is no way to record a delivery or cancel an order, so pending litres keep reducing a tank's room until Create Reorder refuses everything. | Station 34's Petrol tank has 2,100 L pending: the 2,000 L in the demo data plus 100 L from an earlier Postman run. | Add "deliver" and "cancel" endpoints. Delivering should save the delivery, its ledger row, the new tank level and the order's status in one transaction. |
| F4 | Medium | **The tank level is a stored number that nothing in the API updates**, and no opening stock is recorded. | A5: every tank's level agrees with its ledger today, but only on the demo's assumption that each tank started full. | When a tank is created, record its opening stock as a ledger entry. After that, change the level only in the same transaction as a ledger row, or calculate it as the ledger total. |
| F5 | Low (data) | **The price list starts after the sales.** Its first entry is dated 20 Oct 2026, but the sales go back to Nov 2025. | A2: 6,995 of 7,300 sales have no price-list entry to check against. All 305 that do were charged the listed price. | Have `seed/demo.sql` date the price-list entries from the first sale. |
| F6 | Medium (security) | **The lockout is per email.** Anyone who knows an owner's email can keep them locked out with 5 wrong passwords every 15 minutes, and nothing limits one attacker trying many emails. | C14 shows the lockout working exactly as designed. | Also count failures per IP address, and lock out by email and IP together. |
| F7 | Medium (deployment) | **No HTTPS, and CORS allows any website (`*`).** On a real network, passwords and session tokens would travel unencrypted. | C16 | This is fine on your own PC. Before going online, put the API behind HTTPS and set `CORS_ORIGIN` to the web app's address. |
| F8 | Low (privacy) | **Error messages reveal who is registered.** Sign-up says whether an email is registered. Adding staff says whether a CNIC is registered with **any** owner, because CNICs are unique across the whole database. | C9 | Make CNICs unique per owner. |
| F9 | Low | **Session tokens are stored in Redis as they are.** Anyone who can read Redis could use any live session. | C3 | Store a SHA-256 hash of each token instead. |
| F10 | Low | **Some stored copies can drift.** `stations.no_of_nozzles` and `fuel_products.current_price` copy what other tables say, and `vehicle_transactions.amount` has no check against litres × price. | A17, A20 and A21: all consistent today. | Calculate them, or add triggers and CHECK constraints. |
| F11 | Information | **"Monthly" is the last 28 days, and "yearly" ends with this month so far.** So Month 12 is this calendar month. The app's built-in demo data instead makes Month 12 the sum of the 4 weeks, so demo mode and server mode label it differently. | B3, B4 | Label the yearly rows with month names (for example "Nov 2026"). |
| F12 | Information | **The weighted average cost averages every delivery** up to the period's end, not just the stock still in the tank. With costs steady at 89–91% of the price, this changes the margin by less than 0.1 point (9.96–10.06% per grade). | B10, A16 | If supplier prices start to swing, update a moving average at each delivery instead. |
| F13 | Information (data) | **The demo data is 5 days old.** It was loaded on 4 Nov 2026 at 01:14, so "today" and the last few days show no sales. | B3: PKR 0.00 today | Reload it with `py -m app.migrate --remove-demo --seed`. Station, tank and nozzle ids change, so update the ids in your Postman environment afterwards. |
| F14 | Fixed | The Dart backend checks typed litres before rounding them, and lets an id that is too big crash with a server error. | Section 4 | This backend fixes both. The Dart backend still has them. |
| F15 | Fixed | **Redis connections had no limit.** A burst of about 20 requests at once used up Redis Cloud's 30 connections, and from then on every request failed with a server error. Many pumps reporting together would have caused this. | Found by the strengthened C6 test. Redis said "max number of clients reached". | Fixed: at most 10 connections per server, and extra requests wait. C21 sends 60 readings at once, and all are accepted in 1.5 s. |

## 6. Limits of this audit

- **Revenue methods.** While every sale was made at the current price, adding up what was charged and multiplying litres by today's price give the same numbers. The audit therefore can't tell the two methods apart on this data (that is why F1 is a finding, not a failure).
- **Part B's scope.** Part B recomputes the demo owner's 3 stations. Part A covers every owner's data.
- **Voided sales.** There are none in the data, so their handling is only checked structurally: no payments, and no stock movement.
- **Time zone.** Times are converted using the database's offset. Asia/Karachi has no daylight saving, so this is exact.
- **Load.** Only short bursts were tested (60 readings, 20 orders at once). There was no sustained load test.
- **What "caught" means.** Tests can't prove that there are no bugs left. The mutation test shows that the audit catches the 21 kinds of bug that were tried.

## 7. How to run it again

Run these from `C:\Flutter\parco_fuel_backend`, with the server running (`.\.venv\Scripts\python.exe -m app`).

```powershell
.\.venv\Scripts\python.exe -m pytest                 # unit tests
.\.venv\Scripts\python.exe -m audit                  # the audit -> AUDIT_RESULTS.md
.\.venv\Scripts\python.exe -m audit.mutation_test    # tests the audit -> MUTATION_RESULTS.md (about 12 minutes)
```

Add `--base-url http://localhost:8081` to the audit if the server runs on another port. The audit adds a temporary owner and removes it again; it leaves your data as it found it.
