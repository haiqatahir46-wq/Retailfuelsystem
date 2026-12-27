# Audit report: PARCO Fuel System backend (Python)

**Date:** 13 November 2026, updated 23 December 2026 · **Scope:** the Python backend in this folder (with its AI sales agent), the `fuelmanagementsystemdb` data it serves, and how the Flutter app uses its figures.

## 1. Verdict

**Every figure the API returns is correct.** An independent program recomputed all of them from the raw database rows with its own code, and none differed. The figures covered are:

- sales per day, week, month and year;
- revenue per fuel grade;
- tank levels and litres on order;
- reorder limits;
- weighted average cost, cost of goods sold, gross profit and margin.

**The data agrees with itself.** Every sale total, payment, stock movement and tank level checks out. The one gap is that the price list starts later than the sales (finding F5).

**The security rules hold.** All of these work as intended:

- sessions and the login lockout;
- the rule that an owner can't reach another owner's records;
- each gas station's own ID and password for its device, which can reach only that station's nozzles;
- signing in to the app with a station's ID and password, which opens that station only and none of the owner's account-wide actions;
- a finished fill from a station's device, which joins the AI sales agent's queue only for that station's own nozzles;
- two-step login, for owners who sign in from another country: the password alone gives no session, a wrong code counts toward the lockout, and a code works once;
- Redis holds only a SHA-256 of each sign-in token, never the token itself (F9, fixed);
- a suspended station (one its owner has sold, since 21 Dec): its device and Station ID sign-ins are signed out and refused, and nothing new can be recorded for it. So far this is proven by unit tests only, and the real database needs migration 009 first (F21). A fill sent before the suspension is still saved, which is right (F22).

**Owners abroad reach it over https.** `start_tunnel.bat` opens a Cloudflare tunnel from this PC, so no router port is opened and PostgreSQL and Redis stay private. The n8n agent's routes refuse anything that came through the tunnel. Since 9 Dec wrong passwords are also counted per network address, so a stranger can't lock an owner out, and one address can't keep guessing or keep creating accounts (F6, fixed).

**It holds up under bursts.** 60 pump readings arriving at the same moment are all accepted, in 1.5 seconds. The audit's stronger tests found that this used to fail, and it is now fixed (F15).

**The database is backed up and indexed.** Since 7 Dec, `backup_db.bat` saves a checked copy of the whole database (proven by a full restore), and every foreign key has an index, which made typical lookups 4–110 times faster (F16, F17). Since 9 Dec the server signs in to PostgreSQL with its own limited account, which can't change tables (F18, fixed), and the database keeps its own rules (F20). Since 23 Dec the locked copy can also go to Amazon S3, once an AWS account is set up (F23).

**Sales reach PostgreSQL 10 at a time** (since 23 Dec). An accepted sale waits in Redis until its station has 10, and then all 10 are saved together. No sale can be saved twice or oversell a tank, and a failed write loses nothing. The cost: up to 9 of a station's latest sales aren't in the app's figures yet (F27), and this Redis database keeps no copy on disk (F26).

**The audit itself was tested.** 32 deliberate bugs were planted in a copy of the backend, one at a time, and the audit caught all 32 of them.

The latest result of each layer:

| Layer | Result |
|---|---|
| Unit tests (`py -m pytest`): calculations, input checks, settings, every route against a fake database, two-step login (including the RFC 6238 reference codes), Save Log, suspending a station, the AI sales agent (Python version and n8n routes) against a fake Claude, the sales waiting in Redis for their station's 10th, and the backup copies to Amazon S3 against botocore's S3 stub | **291 passed** on 23 Dec |
| The waiting sales' SQL on the real database, without running it (`EXPLAIN` of each of the batch's 8 statements; the station lock tried on an unused station id) | **All 8 valid** on 23 Dec; the lock kept a second connection out while held and was released after. Nothing was written. |
| Database review, read-only (`py -m app.check`, `py -m audit.db_probe` and queries in a read-only transaction; [DATABASE_REVIEW.md](DATABASE_REVIEW.md)) | **Healthy** on 21 Dec: every table and column present, 0 foreign keys without an index, 0 drifted copies. 5 things to change (F13, F21, F23, F24, station 10). |
| Independent audit (`py -m audit`), 60 checks on the real data and the running server | **59 passed, 0 failed, 1 warning** on 9 Dec, signed in as the limited `parco_app` account ([AUDIT_RESULTS.md](AUDIT_RESULTS.md)) |
| Mutation test of the audit (`py -m audit.mutation_test`), 32 planted bugs | **32 of 32 caught** on 30 Nov: 31 in the full run, and the one whose run the PC slept through caught when run again on its own; the control run with no bug passed ([MUTATION_RESULTS.md](MUTATION_RESULTS.md)) |
| The Flutter app's full live test (`test/live_full_test.dart`): every change the app makes, through its own code, as a temporary owner | **Passed** on 29 Nov: 19 actions, each stored and read back after signing in again |
| The AI agent in n8n, end to end with a stand-in Claude (`n8n/test_n8n_agent.py`) | **13 of 13 checks passed** ([N8N_AGENT_AUDIT.md](N8N_AGENT_AUDIT.md)) |
| The Postman collection (80 requests, 161 assertions), run with Newman | The full run of folders 1–12 had 0 failures. The station device, station sign-in and log-out folders were rerun on 20 Nov (28 requests, 46 assertions), and the new AI sales agent folder on 22 Nov (11 requests, 18 assertions): **0 failed**. |
| Manual Postman Tests 51–55 (the AI sales agent), with the agent's test mode | **All 5 as written** on 24 Nov: the fill was queued (202), saved as a Petrol sale of Rs 1,270.00, and today's Petrol sales rose by 25.4 L. Since 23 Dec the sale first waits in Redis; Tests 52–53 were rewritten for that (Test 53 saves it with `app.save_waiting_sales`) and not run again yet. |
| Manual Postman Tests 56–62 (two-step login and the tunnel) | **All 7 as written** on 27 Nov, with the codes computed from the secret as an authenticator app does. |
| The Flutter app's live tests (`test/live_api_test.dart`) against this backend: owner sign-in and station sign-in | **Passed**, on 27 Nov through the https tunnel too |
| Signing in through the https tunnel, end to end (signup, two-step on, password → ticket → code → session, `/stations`, agent route) | **Passed** on 27 Nov |

There are 27 findings in section 5:

| Severity | Count | Which | What they are |
|---|---|---|---|
| Medium | 5 | F3, F4, F21, F23, F26 | Fix before real use. F21 and F23 each take one command. |
| Low | 6 | F2, F5, F7, F8, F10, F24 | Small risks. |
| Information | 6 | F11, F12, F13, F22, F25, F27 | Design notes and tidying. |
| Fixed | 10 | F1, F6, F9, F14, F15, F16, F17, F18, F19, F20 | Fixed during the audit. |

None of the open ones is a wrong calculation in the backend.

## 2. What was checked, and how

The checks come in four independent layers. A mistake would have to get past all four.

1. **Unit tests.** These cover every calculation, with figures worked out by hand; for example, 333.33 L × a cost of 44.123456 = PKR 14,707.67. They also run every period's dates across every day of 2027–2028, including 29 February. Every route is tested against an in-memory fake database, covering the status codes, error messages, sessions, lockout and caching. ([tests/](tests/))
2. **The independent audit.** [audit/__main__.py](audit/__main__.py) imports nothing from the backend's calculation or SQL code. It builds its own report periods, by counting backwards rather than forwards, and recomputes every figure in Python from the raw rows. It has three parts:
   - **A. Data integrity:** 24 checks across every table and its sales, payments, deliveries and stock-ledger rows. The last two check the database's design: every foreign key has an index (A23), and the database itself refuses 9 kinds of broken row, each tried inside a transaction that is rolled back (A24).
   - **B. The API's figures:** 12 checks. It signs in as the demo owner and compares every figure the API returns for 3 stations with its own recomputation: 72 sales rows × 7 figures, 8 tanks, 23 nozzles, 9 orders and 12 profit reports.
   - **C. Changes and security:** 29 checks. It signs up a temporary owner and makes every change the API offers. After each one it checks PostgreSQL and Redis. It also tests:
     - the security rules, including each gas station's own ID and password for its device (C17–C20);
     - 60 pump readings sent at once (C21);
     - two-step login end to end, computing each code from the secret as an authenticator app would (C27);
     - that Redis holds no sign-in token in plain form, and that the n8n agent's routes refuse requests that came through the tunnel (C28);
     - the app's Save Log: the entry is stored for the station's own nozzle only, at the price the audit works out itself (C29).

     Then it deletes the temporary owner and everything it created.
3. **A test of the audit.** [audit/mutation_test.py](audit/mutation_test.py) plants 32 realistic bugs in a copy of the backend, one at a time, and runs the full audit against each copy. Examples of the bugs: an unweighted average cost, a margin computed on cost, reports shifted by a day, a missing row lock, broken owner isolation, a station device reaching another station's nozzles, and no limit on Redis connections.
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
| A15 | Each delivered order has one delivery of exactly what was ordered. |
| A22 | Tank dips are within 19.79 L of the book stock. |
| A23 | Every foreign key has an index, so finding or deleting a parent's rows doesn't read the whole table. |
| A24 | The database refuses broken rows by itself: a log entry for "Petrool" or a "truck", a delivery that takes fuel out, a correction of 0 L, the same sale in the ledger twice, a second current price, and a sale, order or nozzle linked to another station. |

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

On 20 November the same station ID and password became a way into the app as well, through `POST /auth/station-login` (the login screen's **Station ID** side). That session sees only that one station; every other station answers 404, as another owner's would. It can do that station's work: view its data, set thresholds and place reorders. The owner-only routes answer 403: adding or editing a station, the station password, and staff. The owner's email isn't sent to it. Wrong passwords from the app and from the device count together, so 5 lock that station's sign-in for 15 minutes. Changing the password signs out the device and these sessions; the owner stays signed in. Check C24 proves all of this on the real server, and two planted bugs show the audit catches either rule being broken.

On 22 November the backend gained an **AI sales agent** (`agent/`).

- **The queue.** A station's device posts each finished fill to `POST /nozzles/<id>/fills`. The fill waits in a Redis stream (`pump-fills`).
- **Claude's part.** The agent has Claude look up the nozzle, compare the fill with the nozzle's recent sales, and either save it as a sale or flag it with a reason.
- **The code's part.** The code, not the model, fixes the product (nozzle → tank → fuel), the amount (litres × the price list's price), the limit of the tank's stock, and that each fill is decided once.
- **One transaction.** A saved fill writes the sale, a Cash payment, the stock-ledger row, the lower tank level and the decision (`pump_fills`) together.
- **Proof on the real server.** Check C25 proves the queue's rules. Two planted bugs show the audit catches a 0-litre fill and unrounded litres.
- **A real sale.** On 22 Nov a 25.40 L Petrol fill was saved by the agent's test mode (no AI), as sale 65701 at Rs 1,270.00. It passed A1–A6 like every other sale: total, price, payment, ledger row and tank level.
- **The agent's own logic** is covered by 26 unit tests. They run the SDK's real tool runner against a fake Claude.

On 26 November the same agent was built as an **n8n workflow**, which is now the main one; the Python version is the backup. n8n reaches the queue and the database only through three new key-protected routes, `/agent/fills/...`. They use the same store methods, so the rules above still hold whatever n8n or Claude sends. Check C26 and one more planted bug cover those routes. [N8N_AGENT_AUDIT.md](N8N_AGENT_AUDIT.md) is its own audit report, including an end-to-end test of the real workflow.

On 27 November the backend gained a safe way for owners in **another country** to sign in:

- **A secure tunnel.** `start_tunnel.bat` runs Cloudflare's `cloudflared` (a pinned version), which carries https requests from the internet to the server on this PC. No router port is opened; PostgreSQL and Redis are never exposed.
- **Two-step login** (TOTP, RFC 6238, the standard library only). An owner turns it on from the app; the authenticator secret is stored encrypted with pgcrypto and a `TWO_STEP_KEY` kept in `.env`. With it on, the right password returns a 5-minute ticket and no token; the code then starts the session. A wrong code counts toward the email's lockout, and an accepted code can't be used again. `py -m app.two_step_reset <email>` turns it off for an owner who lost their phone.
- **Hashed tokens (F9).** Redis keys now use each token's SHA-256, so reading Redis no longer gives anyone a usable session.
- **The agent's routes stay local.** A request carrying Cloudflare's `CF-Connecting-IP` header gets 404 from `/agent/...`.
- **Proof.** Checks C27 and C28 prove these on the real server, and four new planted bugs (tokens stored as they are, the password alone signing in, a code used twice, the agent's routes answering through the tunnel) are each caught. A live run through a real tunnel signed in with a code over https and saw the agent's route answer 404.

On 29 November the backend was checked against everything the Flutter app sends. The app has 22 server actions; all 22 now work on the real server. Its 19 actions that need no phone code were driven by the app's own code (`test/live_full_test.dart` there) as a temporary owner, which then signed out and back in to see that every change was stored. Three problems were found and fixed:

- **Save Log saved nothing.** The app's Logs form said "Saving logs isn't available yet", and the backend could only read the vehicle log. The new `POST /stations/<id>/vehicle-logs` checks that the nozzle is the station's and pumps that fuel, and works out the amount (litres × price) itself, in one transaction with its audit-log row. Check C29 and two planted bugs (another station's nozzle accepted; the amount worked out on unrounded litres) cover it.
- **The staff form's CNIC and email never reached the backend.** The app now sends them.
- **One person could be registered twice.** A CNIC was stored as typed, so `3520276543219` and `35202-7654321-9` were two people. Every CNIC is now stored as `35202-7654321-9`.

Every form limit in the app was compared with the backend's and they match, so the app never accepts what the backend would refuse. Five buttons in the app still have no backend behind them (Account Details' Submit, Edit Profile, Forgot Password, editing staff, editing a station); none of them causes an error. The full report is the "PARCO App and Server Audit" document.

On 2 December the app was made ready for real owners. Those buttons are now hidden until they're built, and so are Settings' notification switches. **Remember me** keeps the sign-in in the phone's secure storage until the server's 7-day session ends or the owner logs out; a kept sign-in the server has ended is forgotten. Profile shows how long the account has existed, from the new `since` field on every owner reply (checks B1 and C2 compare it with `users.created_at`). The app now shows the revenue the server records (F1, fixed). The two test accounts left in the database were removed with `py -m app.remove_test_owner`; the demo owner stays, for showing the app.

On 7 December the database itself was audited (`py -m audit.db_probe`, read-only); the full report is the "PARCO Database Audit" document. The data and its rules were sound, and two things were fixed:

- **No backups existed (F16).** `backup_db.bat` (`py -m app.backup`) now saves the whole database to `backups\` with PostgreSQL's `pg_dump`, reads the file back to check it, and keeps the newest 14. The first backup was proven by restoring it into a temporary database: all 22 tables, 66 indexes and 232 constraints came back, with every table's row count equal to the real one.
- **24 of the 38 foreign keys had no index (F17).** Finding a sale's payment read all 7,304 payments, and so did deleting a row anything points at. Migration `005_foreign_key_indexes.sql` adds the 24 indexes and gathers fresh statistics (12 tables, the four biggest among them, had never been analyzed). Timed with `py -m audit.db_timing`, a sale's payment went from 1.349 ms to 0.012 ms (7,304 rows read → 1), a shift's sales from 1.505 to 0.024 ms. Check A23 keeps every foreign key indexed.

Two security settings were left for the owner to decide (F18, F19).

On 9 December, later, **staff and shifts were taken out of the project** (they are out of its scope). Migration `008_remove_staff_and_shifts.sql` dropped the `employees`, `shifts` and `nozzle_readings` tables and the columns that pointed at them (who made a sale, received a delivery, made a stock correction or dipped a tank); sales, payments, deliveries, stock and dips stay. The `/staff` routes, the app's Staff Management screens and the demo data's staff and shifts went too, and so did the 6 audit checks about them (A9–A12 meters and shift cash, B11 and C9 staff): the audit now has 60 checks. The migration was tried first on a throwaway copy, with the demo data reloaded there, after a backup. The CNIC part of F8 no longer applies.

On 9 December the security was finished for real owners (F6, F8, F18, F19):

- **Sign-in limits per network address.** 5 wrong passwords lock that email only from the address they came from, so a stranger who knows an owner's email can't lock the owner out; 20 failed sign-ins of any kind lock the address for 15 minutes; at most 5 new accounts an hour come from one address. Wrong passwords when turning two-step login off count too. Through the tunnel the address is Cloudflare's `CF-Connecting-IP`, which the server believes only from this PC, so nobody can fake it to dodge the limits. Checks C14 and C30, and 5 new unit tests.
- **Passwords of at least 8 characters** for new accounts, in the app and the server alike.
- **A CNIC is unique per owner** (migration 007), so the same person can work for two owners, and the message no longer tells one owner about another's staff. A24 checks the new rule.
- **The server's own database account.** `py -m app.make_app_role` made `parco_app`, which can read and write rows but can't create, change or drop tables; the server, the agent and the tools use it, and only migrations and backups use the administrator. The whole audit ran as `parco_app` and passed, and so did the app's live test of every change it makes.
- **PostgreSQL listens only on this PC** from its next restart.

On 9 December the backups were finished and the database was given its own rules (F16, F20):

- **Backups run every day by themselves** (Windows task "PARCO database backup"), and each one also puts a copy **locked with the backup password** (AES-256, OpenPGP format, through the database's pgcrypto) in `OneDrive\PARCO backups`, so a copy survives this PC. The copy is checked to unlock to the same file before it is kept; a wrong password is refused.
- **Migration `006_tighter_rules.sql`** makes the database refuse what only the code refused before: a vehicle log's fuel must be a real grade and its vehicle and payment one of the known choices; each sale, delivery or correction is in the stock ledger once and in the right direction; one current price per grade; and triggers stop a sale, order, log entry, AI decision or nozzle from being linked to another station. Every existing row already obeyed them. It was tried first on a throwaway copy of the database, with the demo data reloaded there too. Check A24 tries 9 kinds of broken row and sees each refused by its own rule.

On 21 December the backend learned to **suspend a station**, for an owner who sells one. The app's new Add Station tab lists the stations with a Suspend (or Reactivate) button.

- **The route.** `PATCH /stations/<id>` now also takes `"status": "suspended"` or `"active"`. It is owner-only: a Station ID sign-in gets 403, and another owner's station is 404, as before.
- **What it refuses (422).** Any other status; a station whose set-up is still pending; and suspending the owner's last station that isn't suspended, since the app needs one to show. The owner's stations are locked while this is checked, so two requests at once can't both pass. Each change writes an audit-log row with the old and new status.
- **What suspending does.** It signs out the station's device and every Station ID sign-in at once. A correct station password then gets 403 "This station is suspended. Its owner can make it active again." New thresholds, live nozzle readings, pump fills, purchase orders and vehicle logs for it get 409. Its history stays, and making it active again lifts all of this.
- **The database.** Migration `009_station_suspended.sql` lets `stations.status` be `suspended`. It is **not applied yet** (F21).
- **Proof so far.** 10 new unit tests against the fake database (254 in all), and the app's own tests against its fake server. The independent audit, the mutation test, Postman and the Dart reference server don't cover suspending yet (section 6).
- **Handing a sold station to its buyer** is not built. The station stays with the old owner, marked Suspended.

On 21 December the database was also **checked again, read-only** ([DATABASE_REVIEW.md](DATABASE_REVIEW.md)):

- **Still sound.** Every table and column the API needs is there; every foreign key has an index (F17); `parco_app` still can't change tables (F18); the stored copies all agree (F10); every tank level is between empty and full.
- **F19 is now in force.** PostgreSQL restarted on 20 Dec, and it now listens only on this PC.
- **To change:** migration 009 (F21); no backup has left this PC yet (F23); two test accounts with 5 stations are left over (F24); the demo data is 10 days old (F13); station 10 has no tanks or nozzles.

On 23 December **sales started waiting in Redis, 10 at a time**, and **backups can go to Amazon S3**:

- **Sales in tens.** A sale the AI agent accepts now waits in Redis (`sales-waiting:<station>`), with its nozzle, tank, product, litres, price, amount and Claude's reason. When the station's 10th arrives, all 10 go to PostgreSQL in one transaction, oldest first, each with the same rows as before (sale, Cash payment, stock-ledger entry, lower tank level, `pump_fills` decision). A flag still goes to PostgreSQL at once. Both agents use it (`app/waiting_sales.py`); the n8n workflow didn't change.
- **Kept safe.** Each station's adding, flagging and saving holds a PostgreSQL advisory lock, so the server and the Python agent can't both count the same 10 or sell the same litres. A new sale is refused when the tank, less the litres already waiting from it, can't hold it. A batch leaves Redis only after PostgreSQL has it, and one found already saved is dropped from Redis, so nothing is saved twice. A failed write keeps every sale waiting for the next try. A sale whose tank no longer holds it when the batch is saved is recorded as flagged instead of taking the tank below empty.
- **Saving sooner.** Suspending a station saves its waiting sales at once (it won't get a 10th), and so is a sale accepted for a suspended station. `py -m app.save_waiting_sales` saves every station's now; `GET /stations/<id>/fills` lists them (`waitingSales`).
- **What it costs.** Up to 9 of a station's latest sales are not in the app's figures yet (F27), and they live only in Redis, which on this database keeps no copy on disk (F26).
- **Backups to Amazon S3.** `py -m app.backup` can now also upload the password-locked copy (never the readable one) to an S3 bucket, with a checksum S3 checks and encryption at rest; `py -m app.backup --check-s3` tests the settings. The AWS key needs only the right to add files to one folder, and a lifecycle rule on the bucket deletes old copies. No AWS account exists yet, so nothing has been uploaded (F23).
- **Proof so far.** 37 new unit tests (291 in all), including a whole backup run with stand-ins for pg_dump and S3; the batch's SQL planned on the real database with `EXPLAIN` (nothing written); and one real, signed upload request built offline, to see that boto3 accepts it.

## 5. Findings and recommendations

| # | Severity | Finding | Evidence | Recommendation |
|---|---|---|---|---|
| F1 | Fixed | **The app showed revenue from fixed prices, not from what was charged.** It read only litres from the API and multiplied them by constants (Petrol 50, Diesel 48, Hi-Octane 60). | B5: the two agreed exactly (a gap of PKR 0.00), because every sale was made at today's prices; after a price change, older sales would have shown the wrong revenue. | Fixed on 2 Dec 2026: the app now reads `petrolRevenue`, `dieselRevenue` and `octaneRevenue` from each sales row and shows those on the Dashboard, its reports and the Nozzles tab. The fixed prices are only used for the demo data. Proven by the app's tests (rows charged at other prices show their own revenue) and its live test on the real server. |
| F2 | Low | **The app can show revenue one rupee short.** It multiplies in floating point and then rounds down for display. | 2,565 of 300,000 litre amounts (0.01–1,000 L at the three prices) display one rupee less. For example, 0.58 L × 50 = 28.999999999999996, shown as "28" instead of "29". | Round to the paisa before formatting, or use the API's revenue (F1). |
| F3 | Medium | **Orders never leave "on order".** There is no way to record a delivery or cancel an order, so pending litres keep reducing a tank's room until Create Reorder refuses everything. | Station 34's Petrol tank has 2,100 L pending: the 2,000 L in the demo data plus 100 L from an earlier Postman run. On 21 Dec the database had 5 pending orders (4,700.50 L). Since 21 Dec the app's Create Reorder button records a vehicle log instead of placing an order, so only the API (and Postman) still add orders. | Add "deliver" and "cancel" endpoints. Delivering should save the delivery, its ledger row, the new tank level and the order's status in one transaction. |
| F4 | Medium | **The tank level is a stored number, and no opening stock is recorded.** Since 22 Nov the AI sales agent lowers it in the same transaction as each sale's ledger row; nothing yet raises it (deliveries, F3). | A5: every tank's level agrees with its ledger today, but only on the demo's assumption that each tank started full. On 21 Dec the 6 tanks of stations added through the app (1442, 1445, 1450) were all at 0 L, so they show as Critical from the start. | When a tank is created, record its opening stock as a ledger entry. After that, change the level only in the same transaction as a ledger row, or calculate it as the ledger total. |
| F5 | Low (data) | **The price list starts after the sales.** Its first entry is dated 20 Oct 2026, but the sales go back to Nov 2025. | A2: 6,995 of 7,304 sales have no price-list entry to check against. All 309 that do were charged the listed price. | Have `seed/demo.sql` date the price-list entries from the first sale. |
| F6 | Fixed | **The lockout is per email.** Anyone who knows an owner's email can keep them locked out with 5 wrong passwords every 15 minutes, and nothing limits one attacker trying many emails. Two-step login stops a guessed or stolen password from opening the account, but not this lock-out. | C14 shows the lockout working exactly as designed. | Also count failures per IP address, and lock out by email and IP together. Through the tunnel every request arrives from this PC, so take the address from Cloudflare's `CF-Connecting-IP` header. **Fixed on 9 Dec:** failures now count per email *and* network address (5 lock that email from that address only), 20 failures of any kind lock the address, and at most 5 accounts an hour come from one address. Through the tunnel the address is `CF-Connecting-IP`, believed only from this PC. Checks C14 and C30. |
| F7 | Low (deployment) | **CORS allows any website (`*`), and plain http stays on for this PC and the local Wi-Fi.** HTTPS now comes from the secure tunnel (27 Nov) for everyone outside. Cloudflare decrypts the https at its edge and passes it on through the tunnel, so Cloudflare is trusted with the traffic. | C16; the live tunnel run | Set `CORS_ORIGIN` to the web app's address if a web version is added. Use only the https address outside the station. |
| F8 | Low (privacy) | **Error messages reveal who is registered.** Sign-up says whether an email is registered. Adding staff says whether a CNIC is registered with **any** owner, because CNICs are unique across the whole database. | C9 | Make CNICs unique per owner. **The CNIC part is fixed (9 Dec, migration 007):** a CNIC is unique per owner, and the message no longer reveals another owner's staff. Sign-up still says when an email is registered, as most sites do. |
| F9 | Fixed | **Session tokens were stored in Redis as they are**, so anyone who could read Redis could use any live session. | C3, C28 | Fixed on 27 Nov: Redis keys hold each token's SHA-256 instead, for owners, station sign-ins and devices alike. Everyone signed in once more after the update. |
| F10 | Low | **Some stored copies can drift.** `stations.no_of_nozzles` and `fuel_products.current_price` copy what other tables say, and `vehicle_transactions.amount` has no check against litres × price. | A17, A20 and A21: all consistent today. | Calculate them, or add triggers and CHECK constraints. |
| F11 | Information | **"Monthly" is the last 28 days, and "yearly" ends with this month so far.** So Month 12 is this calendar month. The app's built-in demo data instead makes Month 12 the sum of the 4 weeks, so demo mode and server mode label it differently. | B3, B4 | Label the yearly rows with month names (for example "Nov 2026"). |
| F12 | Information | **The weighted average cost averages every delivery** up to the period's end, not just the stock still in the tank. With costs steady at 89–91% of the price, this changes the margin by less than 0.1 point (9.96–10.06% per grade). | B10, A16 | If supplier prices start to swing, update a moving average at each delivery instead. |
| F13 | Information (data) | **The demo data goes stale.** On 9 Nov it was 5 days old. On 21 Dec its newest sale was from 11 Dec, so "today" and the last week showed no sales, and the demo owner had 2 stations added during testing with empty tanks. | B3: PKR 0.00 today; the database review of 21 Dec | Reload it with `py -m app.migrate --remove-demo --seed` on the day it is shown, and remove it afterwards. Station, tank and nozzle ids change, so set a station password again and update the ids in your Postman environment afterwards. |
| F14 | Fixed | The Dart backend checks typed litres before rounding them, and lets an id that is too big crash with a server error. | Section 4 | This backend fixes both. The Dart backend still has them. |
| F15 | Fixed | **Redis connections had no limit.** A burst of about 20 requests at once used up Redis Cloud's 30 connections, and from then on every request failed with a server error. Many pumps reporting together would have caused this. | Found by the strengthened C6 test. Redis said "max number of clients reached". | Fixed: at most 10 connections per server, and extra requests wait. C21 sends 60 readings at once, and all are accepted in 1.5 s. |
| F16 | Fixed | **The database had no backup.** A failed disk or a mistaken delete would have lost every owner's data. | Database audit, 7 Dec: no backup script, task or file. | Fixed on 7 Dec: `backup_db.bat`, proven by a full restore into a temporary database. Since 9 Dec it runs every day by itself and keeps a password-locked copy in OneDrive. Choose the backup password once (double-click `backup_db.bat`) and sign in to OneDrive, or no copy leaves this PC. |
| F17 | Fixed | **24 of 38 foreign keys had no index**, so lookups and deletes along them read the whole table, and 12 tables had never been analyzed. | `py -m audit.db_probe`; every timed lookup was a full table scan. | Fixed on 7 Dec by migration 005; lookups became 4–110 times faster. A23 keeps it true. |
| F18 | Fixed | **The server connects to PostgreSQL as `postgres`, a superuser** (and the only login account). If a query were ever abused, nothing in the database would limit it: a superuser can drop the database or read files on the PC. | `py -m audit.db_probe` | Create an account that can only read and write the tables (and run `py -m app.migrate` as `postgres`), and put it in `.env`. **Fixed on 9 Dec** (`py -m app.make_app_role`): the server, the agent and the tools sign in as `parco_app`, which can read and write rows but can't create or change tables; migrations and backups use the administrator. The full audit (as `parco_app`) and the app's live test passed afterwards. |
| F19 | Fixed | **PostgreSQL listens on every network card** (`listen_addresses = '*'`). Its access rules let in only this PC, so nobody else gets in today. | `py -m audit.db_probe` | Set `listen_addresses = 'localhost'` in `postgresql.conf` as a second lock, and restart PostgreSQL. **Fixed on 9 Dec** with `ALTER SYSTEM SET listen_addresses = 'localhost'`; it takes effect when PostgreSQL next restarts (the next PC restart). **In force since 20 Dec:** the review of 21 Dec read `listen_addresses = localhost`. |
| F20 | Fixed | **Some rules were kept only by the code**, not the database: a vehicle log's fuel was free text, the same sale could be counted twice in the stock ledger, a grade could have two current prices, and nothing in the database stopped a sale or nozzle being linked to another station. | Database review, 8 Dec; A8, A4 and A21 found no such row in the data. | Fixed on 9 Dec by migration 006; A24 proves each rule refuses a broken row. |
| F21 | Medium | **Migration 009 is not applied**, so the database's rule on `stations.status` still allows only `active` and `pending`. Until it is, suspending a station on the real server fails, and the app shows "Something went wrong on the server." (500). | Database review, 21 Dec: migrations 001–008 applied; `stations_status_check` lists only active and pending. No row breaks the new rule. | Take a backup, run `py -m app.migrate`, and restart the server. |
| F22 | Information | **A fill sent before a station was suspended is still saved afterwards.** The agent's save step (`save_fill_as_sale` in `app/waiting_sales.py`, used by both the n8n and the Python agent) accepts it whatever the station's status, and since 23 Dec saves it to PostgreSQL at once, because a suspended station gets no 10th sale. This is right: such a fuel sale really happened while the station was active, and nothing newer can reach the queue, because suspending signs the device out and new fills get 409. | Reading `app/agent_api.py`, `agent/tools.py` and `app/waiting_sales.py`; unit tests of the suspended case, 23 Dec | Keep it this way. If refusing these is ever wanted, flag them in `app/waiting_sales.py` rather than in either agent. |
| F23 | Medium | **No backup has left this PC.** Backups run every day and are checked, but no backup password has been chosen, so the locked OneDrive copy (F16) was never made. A failed disk would lose the database and every backup. No backup was made from 17 to 19 Dec either. | `backups\backup.log`: every entry since 9 Dec says "NOT copied off this PC: there is no backup password yet". | Double-click `backup_db.bat` once and choose the backup password, keep it safe, and make sure OneDrive is signed in. Since 23 Dec the locked copy can also go to Amazon S3: create the AWS account, bucket and key (README, "Backups in Amazon S3") and run `py -m app.backup --check-s3`. |
| F24 | Low (data) | **Two test accounts are left in the database**, with 5 stations between them: `postman-test1@example.com` (10 Dec) and `app-live-test@example.com` (12 Dec). They count in every total and in Part A's checks. | Database review, 21 Dec | `py -m app.remove_test_owner <email>` for each. Have the test runs remove their owner when they finish. |
| F25 | Information | **Tidying.** `maintenance_tickets` (4 demo rows) isn't used by any route or screen. `audit_log` keeps 3 rows about the removed `employees` table (history; leave them). `audit.db_probe` reports two `price_history` indexes as duplicates, but one is a partial unique index, so they aren't. | Database review, 21 Dec | Drop `maintenance_tickets` in a migration if it won't be used. Have the probe compare index conditions too. |
| F26 | Medium | **The sales waiting in Redis have no copy on disk.** Since 23 Dec a station's accepted sales wait in Redis until its 10th (up to 9 per station). This Redis Cloud database keeps no copy on disk, so if Redis Cloud restarted or lost the database, those sales would be lost: they'd never reach PostgreSQL, the reports or the tank levels. Fills not yet decided were already at the same risk. | `INFO persistence`, 23 Dec: `aof_enabled:0` and 92,021 changes since the last snapshot. Redis's documentation says the free Essentials plan doesn't support data persistence at all. | Before real use, move to a paid Redis Cloud plan and turn on *Data persistence: Append-only file, every 1 second*. Until then, run `py -m app.save_waiting_sales` at the end of each day, so at most a day's last few sales are at risk. |
| F27 | Information | **Up to 9 of a station's latest sales aren't in the app's figures yet.** The Dashboard, the reports and the tank levels come from PostgreSQL, which gets a station's sales 10 at a time. On a quiet day the last few sales can wait for hours. Their fuel is held back from new sales all the same, so a tank can't be oversold. | Design chosen on 23 Dec; unit tests in `tests/test_waiting_sales.py` | Run `py -m app.save_waiting_sales` before reading the day's figures, or later let the app show `GET /stations/<id>/fills`' `waitingSales` next to them. |

## 6. Limits of this audit

- **Revenue methods.** While every sale was made at the current price, adding up what was charged and multiplying litres by today's price give the same numbers. The audit therefore can't tell the two methods apart on this data (that is why F1 is a finding, not a failure).
- **Part B's scope.** Part B recomputes the demo owner's 3 stations. Part A covers every owner's data.
- **Voided sales.** There are none in the data, so their handling is only checked structurally: no payments, and no stock movement.
- **Time zone.** Times are converted using the database's offset. Asia/Karachi has no daylight saving, so this is exact.
- **Load.** Only short bursts were tested (60 readings, 20 orders at once). There was no sustained load test.
- **The AI's judgement.** Whether Claude saves or flags a given fill is not audited. No live Claude run was made, because there was no API key on this PC. What is proven is narrower:
  - whatever the agent decides is saved consistently;
  - Claude can't change a fill's product, litres or amount;
  - an API failure leaves the fill queued instead of losing it.
- **Two-step login with a real phone.** The audit and the live runs computed codes from the secret, exactly as an authenticator app does (RFC 6238, checked against the RFC's own reference codes). Scanning the QR code with a phone was not part of the automated runs.
- **The tunnel's address** changes each time `start_tunnel.bat` starts, so owners need the new one after a restart. A fixed address needs a domain on Cloudflare.
- **What "caught" means.** Tests can't prove that there are no bugs left. The mutation test shows that the audit catches the 32 kinds of bug that were tried.
- **A23 and the mutation test.** The mutation test plants bugs in the code, and A23 checks the database's own design, so no planted bug covers it. The same query, run before migration 005, listed the 24 foreign keys without an index.
- **Suspending a station** (21 Dec) is proven by unit tests against the fake database and by the app's tests against its fake server, not yet on the real database (F21). The independent audit, the mutation test, the Postman collection and the Dart reference server in `server/` don't cover it yet.
- **Sales in tens and the S3 copies** (23 Dec) are proven by unit tests (a fake database and Redis, botocore's S3 stub) and by planning the batch's SQL on the real database. No real batch has been written to PostgreSQL yet, the n8n end-to-end test hasn't been run again (station 34, which it uses, is gone), and no copy has gone to S3, because there is no AWS account yet.
- **The independent audit was last run on 9 Dec.** The database review of 21 Dec was read-only and didn't re-run it.
- **Speed.** The lookups were timed on today's 19 MB of data, and times vary with how busy the PC is; the rows each lookup reads are exact. There was no test with years of data from many stations.

## 7. How to run it again

Run these from `C:\Flutter\petrolpump_flutter\backend`, with the server running (`.\.venv\Scripts\python.exe -m app`).

```powershell
.\.venv\Scripts\python.exe -m pytest                 # unit tests
.\.venv\Scripts\python.exe -m audit                  # the audit -> AUDIT_RESULTS.md
.\.venv\Scripts\python.exe -m audit.mutation_test    # tests the audit -> MUTATION_RESULTS.md (about 25 minutes)
.\.venv\Scripts\python.exe -m audit.db_probe         # the database's health, read-only
.\.venv\Scripts\python.exe -m audit.db_timing        # how fast typical lookups are, read-only
.\.venv\Scripts\python.exe -m app.backup             # a backup in backups\ (or double-click backup_db.bat)
.\.venv\Scripts\python.exe -m app.backup --check-s3  # the Amazon S3 settings, with a small test upload
.\.venv\Scripts\python.exe -m app.save_waiting_sales --list   # the sales waiting in Redis, per station
```

Add `--base-url http://localhost:8081` to the audit if the server runs on another port. The audit adds a temporary owner and removes it again; it leaves your data as it found it.
