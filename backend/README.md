# PARCO Fuel System backend (Python)

The backend for the PARCO Fuel System Flutter app (`petrolpump_flutter`), written in Python with FastAPI.

It works on the same PostgreSQL database (`fuelmanagementsystemdb`) and the same Redis Cloud database as the Dart backend in `petrolpump_flutter/server/`. It also answers the same requests with the same JSON and the same error messages, so the app and the Postman tests work with either backend. It adds two things:

- Sales rows also carry revenue: what the sales actually took, each at its own price.
- `GET /stations/<id>/summary?period=` gives a gross-profit report.

It also has an **AI sales agent**. When a pump finishes a fill, Claude finds the product and decides whether the fill is a real sale; the sale is then saved in PostgreSQL. The agent is an **n8n workflow** (`n8n/`, see [AI agent in n8n](#ai-agent-in-n8n)), with a Python version in `agent/` as a backup (see [AI sales agent](#ai-sales-agent)).

Every calculation is in one file, [app/calculations.py](app/calculations.py). [AUDIT_REPORT.md](AUDIT_REPORT.md) explains each one and how it was verified.

## Folder layout

| Path | What it is |
|---|---|
| `app/calculations.py` | Every business calculation, as pure functions with no database: rounding, sale totals, tank room and reorder limits, tank health, report periods, weighted average cost, gross profit. |
| `app/validation.py` | Checks request bodies; every refusal is a message safe to show the user. |
| `app/store.py` | All the SQL. Every query on a station checks that it belongs to the signed-in owner. |
| `app/main.py` | The HTTP routes, sessions, the login lockout and the Redis caches. |
| `app/cache.py`, `app/db.py`, `app/config.py` | The Redis and PostgreSQL connections, and the `.env` reader. |
| `app/check.py`, `app/migrate.py` | Test the connections; bring the tables up to date and load or remove the demo data. |
| `app/station_password.py` | Sets a gas station's own password, for its device to sign in with. |
| `app/totp.py`, `app/two_step_reset.py` | Two-step login: the 6-digit codes of an authenticator app (RFC 6238, standard library only), and the command that turns it off for an owner who lost their phone. |
| `app/ensure_keys.py` | Adds a missing secret key (such as `TWO_STEP_KEY`) to `.env`. `start_server.bat` runs it. |
| `app/backup.py`, `backup_db.bat` | Backs up the PostgreSQL database into `backups\` (git-ignored), checks that the file reads back complete, and puts a copy locked with the backup password (AES-256) in `OneDrive\PARCO backups`. Runs every day by itself (Windows task "PARCO database backup"). Keeps the newest 14 in each place. |
| `start_tunnel.bat` | Opens the secure tunnel that lets owners in other countries reach this server over https. See [Signing in from another country](#signing-in-from-another-country). |
| `n8n/` | The AI sales agent in n8n: the workflow (`sales_agent.workflow.json`), its one-time setup (`setup.py`) and its end-to-end test (`test_n8n_agent.py`). `app/agent_api.py` holds the backend routes it calls. |
| `agent/` | The Python version of the AI sales agent (`python -m agent`), kept as a backup: takes each finished fill from Redis, has Claude find its product and decide whether it is a sale, and saves the decision and the sale in PostgreSQL. |
| `devices/` | The pump-to-Redis chain: the serial protocol (microcontroller → ESP32), the ESP32 and pump-simulator sketches, and a simulator to test without hardware. See [devices/README.md](devices/README.md). |
| `migrations/`, `seed/` | The schema migrations and the demo data. `001` is the same file the Dart backend uses; `002`–`007` add the station device password, the AI agent's fills, two-step login, an index on every foreign key, rules the database keeps itself (a real fuel grade, stock counted once and in the right direction, one current price per grade, nothing linked across stations), and a CNIC unique per owner. |
| `tests/` | Unit tests: calculations, validation, settings, the HTTP layer and the AI sales agent, against in-memory fakes of the databases and of Claude. |
| `audit/` | The independent audit (`python -m audit`) and its own test (`python -m audit.mutation_test`), plus two read-only database checks: `db_probe.py` (settings, sizes, missing indexes, security) and `db_timing.py` (how fast typical lookups are). |
| `mpi_analytics/`, `run_mpi.bat` | Parallel and distributed processing with MPI (mpi4py on MS-MPI): the sales analysis and the stock check split across several processes. See [Parallel analytics with MPI](#parallel-analytics-with-mpi). |
| `postman/` | The Postman collection and environment. |
| `AUDIT_REPORT.md` | The audit report: what was checked, how, and what was found. |
| `N8N_AGENT_AUDIT.md` | The audit report of the AI agent in n8n. |
| `AUDIT_RESULTS.md`, `MUTATION_RESULTS.md` | The latest output of the two audit commands. |

## Quick start

**Double-click `start_server.bat`.** It does the following:

- **First run:** creates the `.venv` and installs the packages.
- **Port check:** if the port (8080) is taken, usually by the Dart backend, it tells you and offers to stop that program.
- **Start:** starts the server.

To stop the server, press Ctrl+C or close the window.

**In VS Code:** open this folder itself (File → Open Folder → `C:\Flutter\petrolpump_flutter\backend`). It is the backend folder of the app's repository; opened on its own, the included `.vscode/settings.json` makes VS Code use the `.venv`, so imports resolve and the tests appear in the Testing panel.

**The packages are only in `.venv`.** Plain `python -m app` uses your main Python, which doesn't have them. Use `start_server.bat` or `.\.venv\Scripts\python.exe -m app`, from this folder.

## Setup by hand (once)

You need Python 3.11 or newer. `start_server.bat` does these steps for you.

```powershell
cd C:\Flutter\petrolpump_flutter\backend
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

Next, create `.env`:

1. Copy `.env.example` to `.env`.
2. Fill in your PostgreSQL password and your Redis Cloud URL.

The Dart backend's `server/.env` has the same settings, so you can copy that file as it is.

## Commands

Run these from `C:\Flutter\petrolpump_flutter\backend`. `py` below stands for `.\.venv\Scripts\python.exe`.

| Command | What it does |
|---|---|
| `py -m app.check` | Tests PostgreSQL and Redis, and lists any table or column the API needs that is missing. It changes nothing. |
| `py -m app.migrate` | Applies new files in `migrations/`. It shares the `schema_migrations` table with the Dart tool, so each file runs only once overall. |
| `py -m app.migrate --seed` | Also loads the demo data: `owner@parco.example` / `demo1234`. |
| `py -m app.migrate --remove-demo --seed` | Reloads the demo data, so its year of sales ends today. |
| `py -m app` | Starts the API on port 8080 (`SERVER_PORT`). `/health` checks both databases; `/docs` lists every endpoint and lets you try them. |
| `py -m app.station_password 34` | Sets the password of gas station 34. Its device signs in with station ID 34 and this password. You type the password twice and it is never shown; devices signed in with the old one are signed out. |
| `start_tunnel.bat` | Opens the secure tunnel (double-click, after `start_server.bat`) and prints the `https://…trycloudflare.com` address for owners abroad. The first time, it downloads Cloudflare's `cloudflared.exe` into `tools\`. |
| `py -m app.remove_test_owner app-live-test@example.com` | Removes a test owner and everything they own, e.g. the one the Flutter app's full live test (`test/live_full_test.dart`) signs up. Refuses any email not ending in `@example.com`, so a real owner can't be removed by mistake. |
| `py -m app.two_step_reset owner@example.com` | Turns two-step login off for that owner, e.g. after they lost their phone. They then sign in with the password alone and can turn it on again. |
| `start_n8n.bat` | Starts the AI sales agent in n8n at `http://localhost:5678` (double-click). The first time, it installs n8n and runs `n8n\setup.py`. |
| `py n8n\setup.py` | Sets up the n8n agent: adds `AGENT_API_KEY` to `.env`, imports the workflow and the keys into n8n, and switches the workflow on once `ANTHROPIC_API_KEY` is in `.env`. |
| `py n8n\test_n8n_agent.py` | The n8n agent's end-to-end test with a stand-in Claude (no cost); writes `n8n/E2E_RESULTS.md`. |
| `py -m agent` | Starts the Python version of the agent instead (or double-click `start_agent.bat`). It needs `ANTHROPIC_API_KEY` in `.env`. `--once` decides the fills waiting now and stops; `--no-ai` is a test mode without Claude. |
| `py -m pytest` | Runs the unit tests. They never touch the real database, and never call Claude. |
| `py -m audit` | Runs the audit against the running server and writes `AUDIT_RESULTS.md`. Options: `--base-url http://localhost:8081`, plus `--email` and `--password` for the owner to check. |
| `py -m audit.mutation_test` | Tests the audit itself. It plants deliberate bugs in a copy of the backend and checks that the audit catches each one. It takes a few minutes and writes `MUTATION_RESULTS.md`. |
| `backup_db.bat` | Backs up the database to `backups\fuelmanagementsystemdb-<date>_<time>.dump`, reads the file back to check it, and puts a **locked** copy (`.dump.pgp`, AES-256 with your backup password) in `OneDrive\PARCO backups` (or `BACKUP_COPY_DIR`), so a copy survives this PC. The first time, it asks you to choose the backup password: **write it down somewhere other than this PC**. Keeps the newest 14 in each place. |
| `py -m app.backup --schedule 03:00` | Sets up the daily backup (already done: Windows task "PARCO database backup", 03:00 on this PC's clock, or at the next chance if the PC was off). Each run writes a line to `backups\backup.log`. |
| `py -m app.backup --unlock <file>.dump.pgp` | Turns a locked copy back into a `.dump`. To restore a `.dump`, stop the server first, then: `pg_restore --clean --if-exists -h localhost -U postgres -d fuelmanagementsystemdb backups\<file>.dump` (pg_restore is in `C:\Program Files\PostgreSQL\18\bin`). |
| `py -m app.make_app_role` | Gives the server its own limited PostgreSQL account, `parco_app` (already done): it can read and write rows but not change or drop tables, switch off checks or read files on this PC. `.env` then holds `DB_USER=parco_app` and the administrator as `DB_ADMIN_USER`/`DB_ADMIN_PASSWORD`, which only migrations and backups use. Run again to give `parco_app` a new password. |
| `py -m audit.db_probe` | A read-only health check of the database: settings, who may connect, each table's rows and size, foreign keys without an index, duplicate indexes and how passwords are kept. |
| `py -m audit.db_timing` | Times five typical lookups and shows whether each uses an index or reads the whole table. Read-only. |

## Parallel analytics with MPI

The sales analysis and the stock check can run as several cooperating processes with **MPI** (Message Passing Interface), through `mpi4py` on Microsoft MPI. It reads the real database; it changes nothing.

**Double-click `run_mpi.bat`** (4 processes; `run_mpi.bat 2` for 2). The first time it installs `mpi4py` (`requirements-mpi.txt`); Microsoft MPI must be installed already. By hand: `mpiexec -n 4 .venv\Scripts\python.exe -m mpi_analytics`.

What happens:

1. **Process 0 reads** the completed sales and every tank's stock movements from PostgreSQL. The other processes never touch the database.
2. **Sales, data parallel:** process 0 splits the sales into equal shares and sends one to each process (`scatter`). Each adds up litres, revenue and the number of sales per station and fuel for today, 7 days, 28 days and all time, and re-checks that every total = litres x price. The partial totals come back (`gather`), the counts are added (`reduce`) and process 0 merges them.
3. **Stock check, master-worker:** process 0 hands out one tank at a time, biggest first, to whichever worker is free (`send`/`recv`); each replays its tank's movements to check it never went below 0 or above capacity.
4. **Proof:** the parallel answer must equal one process doing all the work and PostgreSQL's own `GROUP BY`, to the paisa; it prints `VERIFIED`. If any process fails, the whole job is aborted (`MPI.Abort`), so nothing waits forever.

Amounts travel as whole numbers of hundredths (12.34 L -> 1234), never floating point, so every sum is exact.

| Command | What it does |
|---|---|
| `mpiexec -n 4 py -m mpi_analytics` | The analysis on the real data with 4 processes. |
| `mpiexec -n 4 py -m mpi_analytics --selftest` | The same on 20,000 made-up sales, without the database. |
| `mpiexec -n 4 py -m mpi_analytics --scale 200` | 200 times the work (1.46 million sales), to measure speedup. |
| `py -m mpi_analytics.bench` | Runs 1, 2 and 4 processes at 3 data sizes and writes [MPI_RESULTS.md](MPI_RESULTS.md) (time, speedup, efficiency). |
| `py -m pytest tests/test_mpi_analytics.py` | Its tests, including real `mpiexec` runs. |

The manual tests are in [MPI_MANUAL_TESTS.md](MPI_MANUAL_TESTS.md).

## Using it with the Flutter app

The app calls `http://localhost:8080` by default (`10.0.2.2:8080` on the Android emulator).

**To use this backend instead of the Dart one:**

1. Stop the Dart server with Ctrl+C in its terminal.
2. Run `py -m app` here.

Nothing in the app changes.

**To run both side by side:**

1. Start this one on another port:

   ```powershell
   $env:SERVER_PORT = "8081"; .\.venv\Scripts\python.exe -m app
   ```

2. Point the app at it:

   ```bash
   flutter run --dart-define=API_BASE_URL=http://localhost:8081
   ```

**In Postman:** set the environment's `baseUrl` to the server you want to test.

## Signing in from another country

An owner whose stations are in Pakistan can sign in from anywhere in the world. Two things make that safe:

- **A secure tunnel (https).** Cloudflare carries the app's requests to this PC over https. No router port is opened, and PostgreSQL and Redis stay on this PC, never reachable from the internet.
- **Two-step login.** After the password, the owner types the 6-digit code from an authenticator app on their phone (Google Authenticator, Microsoft Authenticator or any other). A stolen password alone can't open their stations.

```
Owner abroad (app) --https--> Cloudflare --secure tunnel--> this PC --> Python server --> PostgreSQL / Redis
```

**On this PC:**

1. Double-click `start_server.bat`.
2. Double-click `start_tunnel.bat`. It prints an address such as `https://word-word-word-word.trycloudflare.com`.
3. Give that address to the owner. Keep both windows open, and this PC on, while owners use it.

The free tunnel gets a **new address each time it starts**, so give owners the new one after a restart. A fixed address needs a domain of your own on Cloudflare (about $10 a year).

**In the app (owner):**

1. On the login screen, tap **Server address**, paste the https:// address and tap **Save**. The app remembers it.
2. Sign in with the email and password as usual.
3. To turn two-step login on: **Profile → Two-step login → Turn on**. Scan the QR code with the authenticator app, or copy the key into it (on the same phone), then type the code it shows.

From then on, each sign-in asks for the code after the password. A wrong code counts toward the same lock as a wrong password (5 tries, then 15 minutes), and a code can't be used twice.

**Lost phone:** run `py -m app.two_step_reset <owner's email>` on this PC. It turns two-step login off for that owner.

**What the tunnel can't reach:** the n8n agent's routes (`/agent/...`) answer 404 to any request that came through the tunnel (Cloudflare adds a `CF-Connecting-IP` header to each one). n8n reaches them on this PC only.

**Keep `TWO_STEP_KEY` safe.** `start_server.bat` adds it to `.env` the first time. It encrypts the owners' authenticator secrets in the database; without it, two-step login can't check codes, and every owner who has it on would need `two_step_reset`.

## Endpoints

Every route except `/health`, `/auth/signup`, `/auth/login`, `/auth/station-login` and `/device/login` needs `Authorization: Bearer <token>`. The token comes from login, signup or station sign-in, or for a station's device from `/device/login`. Errors are always `{"error": "<message>"}`.

A station, tank or nozzle that isn't yours answers **404**, as if it didn't exist.

**Station sign-in.** Someone at a gas station can sign in to the app with that station's own ID and password (`/auth/station-login`), the same ones its device uses. That session works like the owner's, but for that one station only: every other station answers 404. The owner-only routes answer **403** `"Only the owner can do this. Sign in with the owner's email and password."` They are: adding or editing a station, the station password, and staff.

| Method and path | What it does |
|---|---|
| `GET /health` | `{"postgres": "ok", "redis": "ok"}`, or 503 if either is unreachable. |
| `POST /auth/signup` | `{email, password, stationName, stationCount, name?}`. Returns `{token, owner}`. |
| `POST /auth/login` | `{email, password}`. Returns `{token, owner}`. 5 wrong passwords lock that email for 15 minutes. With two-step login on, the right password returns `{twoStepRequired: true, ticket}` instead, with no token. |
| `POST /auth/login/two-step` | The second step: `{ticket, code}`, the ticket from `/auth/login` (it lasts 5 minutes) and the 6-digit code from the authenticator app. Returns `{token, owner}`. A wrong code is 401 and counts toward the email's lock; an expired ticket is 401 "This sign-in has expired…". |
| `POST /auth/two-step/setup` | (Owner.) Starts turning two-step login on: returns `{secret, otpauthUri}` for the authenticator app (the URI is what the QR code holds). 409 if it is already on. |
| `POST /auth/two-step/enable` | (Owner.) `{code}`: turns it on once a code from the app matches the secret from setup. 422 for a code that doesn't match. |
| `POST /auth/two-step/disable` | (Owner.) `{password, code}`: turns it off. 401 "Wrong password.", 422 for a wrong code, 409 if it is already off. |
| `POST /auth/station-login` | Sign in to the app as one station: `{stationId, password}`. Returns `{token, owner, station}`; the owner's `email` comes back empty. Shares the station's 5-wrong-passwords lock with its device. |
| `POST /auth/logout` | Ends the session (204). |
| `GET /me` | The signed-in owner, with `since` (the day the account was made, station time) and `twoStep` (on or off); for a station sign-in, without the email and with `stationId`. The app also uses it to check a sign-in kept with Remember me. Every `owner` the sign-in routes return carries `since` too. |
| `GET /stations`, `POST /stations` | List the owner's stations (with tanks and nozzles), or add one: `{name, location?, nozzleCounts, capacities}`. A station sign-in lists its own station only and can't add one. |
| `PATCH /stations/<id>` | Rename a station and/or change its location: `{name?, location?}`. Owner only. |
| `GET /stations/<id>/sales?period=today\|weekly\|monthly\|yearly` | Litres and revenue per grade in each row, oldest first. |
| `GET /stations/<id>/summary?period=...` | Gross profit per grade: revenue, average cost, cost of goods sold, profit and margin. |
| `GET /stations/<id>/tanks` | Level, capacity, threshold and litres on order for each tank. |
| `PUT /tanks/<id>/threshold` | `{litres}`: from 1 up to the tank's capacity. |
| `GET /stations/<id>/nozzles` | The nozzles, with any live pump reading laid over the stored ones. |
| `PUT /nozzles/<id>/live` | `{status, litres, flowRate}`, from the station's device (its own nozzles only), the owner or the simulator. |
| `POST /nozzles/<id>/fills` | A finished fill: `{litres}`, more than 0, kept to 2 decimals. Same callers and nozzles as `/live`. Returns `202 {fillId}`: it waits in Redis for the AI sales agent. |
| `GET /stations/<id>/fills` | The agent's latest 50 decisions for the station, newest first (product, litres, saved or flagged, reason, sale and amount), and `agentRunning` (the Python agent only). |
| `POST /agent/fills/claim` | (Agent key.) The next fill to decide, with the nozzle's product, price, tank stock and status, and its recent sales; `204` when none is waiting. For the n8n agent. |
| `POST /agent/fills/<fill id>/save`, `/flag` | (Agent key.) Claude's decision, `{reason, model?}`. The litres and nozzle come from the queued fill, never from the request. `409` when the tank holds less than the fill, or the fill was already decided. |
| `POST /agent/fills/<fill id>/finish` | (Agent key.) The workflow's last step: flags the fill if it is still undecided, and takes it off the queue. |
| `PUT /stations/<id>/device-password` | The owner sets the station's own password: `{password}`, at least 8 characters. Signs out the station's devices and everyone signed in with the old password. Owner only. |
| `POST /device/login` | A station's device signs in: `{stationId, password}`. Returns `{token, station}`. 5 wrong passwords (from the device or the app) lock that station's sign-in for 15 minutes. |
| `GET /device/nozzles` | (Device token.) The station's nozzles, to match the device's pump channels to nozzle ids. |
| `POST /device/logout` | (Device token.) Ends the device's session. |
| `GET/POST /stations/<id>/purchase-orders` | List orders, or reorder `{tankId, litres, vehicle?}`. An order larger than the tank's room is refused (422). |
| `GET /stations/<id>/vehicle-logs` | Today's vehicle log, newest first. |
| `POST /stations/<id>/vehicle-logs` | The app's Logs tab, Save Log: `{vehicle: self\|carriage, fuelType, nozzleId, litres, status?, plateNumber?}`. The nozzle must be the station's and pump that fuel (404 / 422); the server works out `amount` = litres × the fuel's price. A completed entry needs litres above 0 and up to 50,000; a pending one may leave them out. |

## What Redis holds

Losing Redis signs everyone out and empties the caches. It can also lose fills the agent hasn't decided yet. Every decided fill, every sale and all other business data live in PostgreSQL.

**Redis never holds a sign-in token itself.** Each key below that names a token uses its SHA-256 instead (`<token id>`), so someone who reads Redis still can't sign in with what they find.

| Key | What it holds | How long it lasts |
|---|---|---|
| `session:<token id>` | The signed-in owner's id, or `<owner id>:<station id>` for a station sign-in. Logout deletes it. | 7 days |
| `station-sessions:<station>` | The token ids of app sign-ins with the station's password, so a password change can sign them all out. | 7 days |
| `login-fail:<email>:<address>` | Failed sign-ins and wrong two-step codes for that email from one network address; 5 lock the email **from that address only**, so a stranger can't lock the owner out everywhere. | 15 minutes from the first failure |
| `ip-fail:<address>` | Every failed sign-in of any kind from one address; 20 lock that address out of all sign-ins. Through the tunnel the address is Cloudflare's `CF-Connecting-IP`, believed only from this PC. | 15 minutes from the first failure |
| `signups:<address>` | New accounts from one address; at most 5 an hour. | 1 hour |
| `two-step-ticket:<ticket id>` | A right password waiting for its two-step code: the owner's id. | 5 minutes |
| `two-step-used:<owner>` | The time step of the owner's last accepted code, so it can't be used again. | 2 minutes |
| `sales:v2:<station>:<period>` | A cached sales report. | 60 seconds |
| `nozzle-live:<nozzle>` | A pump's latest reading. | 5 minutes |
| `device-session:<token id>` | The station a device signed in to. | 30 days |
| `device-sessions:<station>` | The station's device token ids, so a password change can sign them all out. | 30 days |
| `device-login-fail:<station>:<address>` | Failed sign-ins with the station's password, from its device or the app; 5 lock that station's sign-in from that address. | 15 minutes from the first failure |
| `pump-fills` | A stream (queue) of finished fills waiting for the AI sales agent, read through the consumer group `sales-agent`. A fill is acknowledged only after its decision is saved in PostgreSQL. | The newest 10,000 are kept |
| `sales-agent:alive` | Set by the Python agent while it runs. | 60 seconds, renewed every few seconds |
| `agent-attempts:<fill id>` | How many times the n8n agent has been handed a fill; after 5 it is flagged. | 1 day |

## AI agent in n8n

The AI sales agent runs as an n8n workflow you can open in the browser. It has five boxes:

```
[Every 10 seconds] -> [Get next fill] -> [A fill is waiting?] -> [AI Agent] -> [Finish fill]
[Run once now] ----^                                                |
                                     Claude (claude-opus-5-5)  +  tools save_sale, flag_fill
```

**Starting it:**

1. Put your Claude key in `.env`: `ANTHROPIC_API_KEY=<your key from console.anthropic.com>`.
2. Start the backend (`start_server.bat`), then double-click **`start_n8n.bat`**.
   - The first time, it installs n8n 2.49.7 (a few minutes). It then runs `n8n\setup.py`, which adds `AGENT_API_KEY` to `.env`, imports the workflow and both keys into n8n, and switches the workflow on.
   - Restart the backend once after that, so it uses `AGENT_API_KEY`.
3. Open `http://localhost:5678`. The first time, n8n asks you to create its owner account (any email and password). Open **PARCO AI sales agent** to see the workflow. **Executions** shows every run, and what Claude was asked and answered.

Without `ANTHROPIC_API_KEY`, the workflow is imported but not switched on, and fills wait in Redis. After adding the key, run `.venv\Scripts\python.exe n8n\setup.py` once more.

**How it decides:** see [AI sales agent](#ai-sales-agent) below; the n8n version follows the same rules.
- Claude gets the fill's facts and the nozzle's latest sales, and calls `save_sale` or `flag_fill` with a one-sentence reason.
- The backend fixes everything else: the product, the price, the amount, the tank limit, and that each fill is decided once.

**When something fails:**
- A run that fails, for example while Claude is down, leaves its fill queued. The fill is handed out again after 2 minutes, and flagged after 5 tries.
- A run where Claude decides nothing ends with *Finish fill*, which flags the fill.

The n8n data, including the two keys (encrypted), is in `n8n/data`, which is git-ignored. See [N8N_AGENT_AUDIT.md](N8N_AGENT_AUDIT.md) for how it was tested.

## AI sales agent

The Python version (`agent/`) does the same job and is kept as a backup. When a pump finishes a fill, the station's device sends it to `POST /nozzles/<id>/fills`. The fill then goes through these steps:

```
pump microcontroller -> ESP32 -> backend -> Redis (pump-fills queue)
   -> AI agent (Claude): finds the product, checks the fill, decides
   -> PostgreSQL: sale + payment + stock-ledger entry + lower tank level
   -> the app's Dashboard: sales per product
```

**Starting it:** double-click `start_agent.bat` (after `start_server.bat`), or run `py -m agent`. It needs an Anthropic API key in `.env`:

```
ANTHROPIC_API_KEY=<your key from console.anthropic.com>
AGENT_MODEL=                # empty: claude-opus-5-5; claude-haiku-5-5 costs much less
```

Without a key, the agent says what to do and stops. The fills wait in Redis until it runs.

**What Claude does for each fill.** It has four tools, all bound to that one fill:

| Tool | What it does |
|---|---|
| `look_up_nozzle` | The station, pump and nozzle, the **product** its tank holds, the price per litre, the tank's stock and the nozzle's status. |
| `recent_sales` | The nozzle's last 10 sales, with their average, largest and smallest. |
| `save_sale` | Saves the fill as a sale (see below). |
| `flag_fill` | Doesn't save it. The fill is flagged for the owner, with Claude's reason. |

Claude saves an ordinary fill. It flags a fill that is far bigger than one vehicle takes, a tiny test squirt, the same litres sent twice within a minute, a nozzle in fault, or a fill the tank doesn't hold.

**What the code decides, not Claude:**

- The product comes from the records: nozzle → tank → fuel.
- The amount is the fill's litres × the price on the price list when the fill ended.
- `save_sale` refuses a fill bigger than the tank's stock.
- A fill is decided only once (`pump_fills.stream_id` is unique).

**What a saved sale writes, in one transaction:**

- the `sales` row;
- a `payments` row, marked Cash, because the pump can't know how the customer paid;
- a `stock_ledger` row (−litres);
- the lower tank level;
- the `pump_fills` row with Claude's reason.

The station's cached sales reports are then cleared, so the Dashboard shows the sale at once.

**When something fails:**

| Failure | What the agent does |
|---|---|
| Network, a busy Claude (429, 5xx) or a database error | The fill stays queued and is tried again after 5 s, 10 s, … up to 60 s. |
| A wrong key, no credit or an unknown model | The agent says what to fix and stops. |
| Claude ends without deciding, or declines | The fill is flagged "The AI agent ended without deciding", so it is never lost or retried forever. |

**Cost:** each fill is about 3 short requests. That is about 3–4 US cents with Claude Opus 5.5, and well under 1 cent with `AGENT_MODEL=claude-haiku-5-5`.

**Test mode without AI:** `py -m agent --no-ai --once` decides the waiting fills by fixed rules. It flags a nozzle in fault and a pump test under 0.5 L, and saves any other fill the tank holds. Its decisions say `rules (no AI)`. Use it to try the path without a key.

## Gas station devices

Each gas station has its own ID (its station id, as `GET /stations` lists it) and its own password. The device at the station (its microcontroller) works like this:

1. **The owner sets the password once.** Use `PUT /stations/<id>/device-password`, or `py -m app.station_password <id>` from this folder.
2. **The device signs in** with `POST /device/login` `{"stationId": "34", "password": "..."}` and keeps the token it gets.
3. **The device sends each reading** with `PUT /nozzles/<nozzle id>/live`, carrying that token. `GET /device/nozzles` lists the station's nozzle ids.
4. **When a fill ends, the device sends it** with `POST /nozzles/<nozzle id>/fills` `{"litres": 25.4}`. The AI sales agent turns it into a sale.
5. **When a request answers 401**, the device signs in again. That happens after 30 days, or at once when the owner changes the password.

A device's token only reaches its own station's nozzles. It opens none of the owner's pages, and another station's nozzle answers 404.

The same station ID and password also sign people in to the app (**Station ID** on the login screen), to see that one station's data. See *Station sign-in* under Endpoints.

## Differences from the Dart backend

| | This backend | The Dart backend |
|---|---|---|
| Sales rows | Also include `petrolRevenue`, `dieselRevenue`, `octaneRevenue` and `totalRevenue`. | Litres only. |
| Gross-profit report | `GET /stations/<id>/summary`. | Not available. |
| Gas station devices | Each station has its own ID and password; its device signs in with them and reaches only that station's nozzles. | A device needs the owner's email login. |
| Station sign-in in the app | `POST /auth/station-login`: the station's ID and password open that station only. | Not available (the app's Station ID side gets an error). |
| Finished fills and the AI sales agent | `POST /nozzles/<id>/fills`, `GET /stations/<id>/fills` and `agent/`. | Not available. |
| Cached sales key | `sales:v2:...`, so the two never read each other's cache. | `sales:...` |
| Unknown route | `404 {"error": "Not found."}`. | 401 without a token. |
| Id too big for the database | 404. | A server error. |
| Typed litres | Rounded to 2 decimals before they are checked, so the figure checked is the figure saved. | Not rounded. |
