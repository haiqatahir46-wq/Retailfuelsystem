# PARCO Fuel System backend (Python)

The backend for the PARCO Fuel System Flutter app (`petrolpump_flutter`), written in Python with FastAPI.

It works on the same PostgreSQL database (`fuelmanagementsystemdb`) and the same Redis Cloud database as the Dart backend in `petrolpump_flutter/server/`. It also answers the same requests with the same JSON and the same error messages, so the app and the Postman tests work with either backend. It adds two things:

- Sales rows also carry revenue: what the sales actually took, each at its own price.
- `GET /stations/<id>/summary?period=` gives a gross-profit report.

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
| `migrations/`, `seed/` | The schema migration and the demo data, the same files the Dart backend uses. |
| `tests/` | Unit tests: calculations, validation, settings, and the HTTP layer against an in-memory fake database. |
| `audit/` | The independent audit (`python -m audit`) and its own test (`python -m audit.mutation_test`). |
| `postman/` | The Postman collection and environment. |
| `AUDIT_REPORT.md` | The audit report: what was checked, how, and what was found. |
| `AUDIT_RESULTS.md`, `MUTATION_RESULTS.md` | The latest output of the two audit commands. |

## Quick start

**Double-click `start_server.bat`.** It does the following:

- **First run:** creates the `.venv` and installs the packages.
- **Port check:** if the port (8080) is taken, usually by the Dart backend, it tells you and offers to stop that program.
- **Start:** starts the server.

To stop the server, press Ctrl+C or close the window.

**In VS Code:** open this folder itself (File → Open Folder → `C:\Flutter\parco_fuel_backend`). It is a separate project, so it doesn't show up inside `petrolpump_flutter`'s window. The included `.vscode/settings.json` makes VS Code use the `.venv`, so imports resolve and the tests appear in the Testing panel.

**The packages are only in `.venv`.** Plain `python -m app` uses your main Python, which doesn't have them. Use `start_server.bat` or `.\.venv\Scripts\python.exe -m app`, from this folder.

## Setup by hand (once)

You need Python 3.11 or newer. `start_server.bat` does these steps for you.

```powershell
cd C:\Flutter\parco_fuel_backend
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

Next, create `.env`:

1. Copy `.env.example` to `.env`.
2. Fill in your PostgreSQL password and your Redis Cloud URL.

The Dart backend's `server/.env` has the same settings, so you can copy that file as it is.

## Commands

Run these from `C:\Flutter\parco_fuel_backend`. `py` below stands for `.\.venv\Scripts\python.exe`.

| Command | What it does |
|---|---|
| `py -m app.check` | Tests PostgreSQL and Redis, and lists any table or column the API needs that is missing. It changes nothing. |
| `py -m app.migrate` | Applies new files in `migrations/`. It shares the `schema_migrations` table with the Dart tool, so each file runs only once overall. |
| `py -m app.migrate --seed` | Also loads the demo data: `owner@parco.example` / `demo1234`. |
| `py -m app.migrate --remove-demo --seed` | Reloads the demo data, so its year of sales ends today. |
| `py -m app` | Starts the API on port 8080 (`SERVER_PORT`). `/health` checks both databases; `/docs` lists every endpoint and lets you try them. |
| `py -m app.station_password 34` | Sets the password of gas station 34. Its device signs in with station ID 34 and this password. You type the password twice and it is never shown; devices signed in with the old one are signed out. |
| `py -m pytest` | Runs the unit tests. They never touch the real database. |
| `py -m audit` | Runs the audit against the running server and writes `AUDIT_RESULTS.md`. Options: `--base-url http://localhost:8081`, plus `--email` and `--password` for the owner to check. |
| `py -m audit.mutation_test` | Tests the audit itself. It plants deliberate bugs in a copy of the backend and checks that the audit catches each one. It takes a few minutes and writes `MUTATION_RESULTS.md`. |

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

## Endpoints

Every route except `/health`, `/auth/signup`, `/auth/login` and `/device/login` needs `Authorization: Bearer <token>`. The token comes from login or signup, or for a station's device from `/device/login`. Errors are always `{"error": "<message>"}`.

A station, tank or nozzle that isn't yours answers **404**, as if it didn't exist.

| Method and path | What it does |
|---|---|
| `GET /health` | `{"postgres": "ok", "redis": "ok"}`, or 503 if either is unreachable. |
| `POST /auth/signup` | `{email, password, stationName, stationCount, name?}`. Returns `{token, owner}`. |
| `POST /auth/login` | `{email, password}`. Returns `{token, owner}`. 5 wrong passwords lock that email for 15 minutes. |
| `POST /auth/logout` | Ends the session (204). |
| `GET /me` | The signed-in owner. |
| `GET /stations`, `POST /stations` | List the owner's stations (with tanks and nozzles), or add one: `{name, location?, nozzleCounts, capacities}`. |
| `PATCH /stations/<id>` | Rename a station and/or change its location: `{name?, location?}`. |
| `GET /stations/<id>/sales?period=today\|weekly\|monthly\|yearly` | Litres and revenue per grade in each row, oldest first. |
| `GET /stations/<id>/summary?period=...` | Gross profit per grade: revenue, average cost, cost of goods sold, profit and margin. |
| `GET /stations/<id>/tanks` | Level, capacity, threshold and litres on order for each tank. |
| `PUT /tanks/<id>/threshold` | `{litres}`: from 1 up to the tank's capacity. |
| `GET /stations/<id>/nozzles` | The nozzles, with any live pump reading laid over the stored ones. |
| `PUT /nozzles/<id>/live` | `{status, litres, flowRate}`, from the station's device (its own nozzles only), the owner or the simulator. |
| `PUT /stations/<id>/device-password` | The owner sets the station's own password: `{password}`, at least 8 characters. Signs out the station's devices. |
| `POST /device/login` | A station's device signs in: `{stationId, password}`. Returns `{token, station}`. 5 wrong passwords lock that station's device sign-in for 15 minutes. |
| `GET /device/nozzles` | (Device token.) The station's nozzles, to match the device's pump channels to nozzle ids. |
| `POST /device/logout` | (Device token.) Ends the device's session. |
| `GET/POST /stations/<id>/purchase-orders` | List orders, or reorder `{tankId, litres, vehicle?}`. An order larger than the tank's room is refused (422). |
| `GET /stations/<id>/vehicle-logs` | Today's vehicle log. |
| `GET/POST /staff` | List staff, or add someone: `{name, phone, role?, cnic?, email?}`. |

## What Redis holds

Losing Redis signs everyone out and empties the caches. It never loses business data, which lives only in PostgreSQL.

| Key | What it holds | How long it lasts |
|---|---|---|
| `session:<token>` | The signed-in owner's id. Logout deletes it. | 7 days |
| `login-fail:<email>` | The failed sign-ins; 5 lock the email. | 15 minutes from the first failure |
| `sales:v2:<station>:<period>` | A cached sales report. | 60 seconds |
| `nozzle-live:<nozzle>` | A pump's latest reading. | 5 minutes |
| `device-session:<token>` | The station a device signed in to. | 30 days |
| `device-sessions:<station>` | The station's device tokens, so a password change can sign them all out. | 30 days |
| `device-login-fail:<station>` | Failed device sign-ins; 5 lock that station's device sign-in. | 15 minutes from the first failure |

## Gas station devices

Each gas station has its own ID (its station id, as `GET /stations` lists it) and its own password. The device at the station (its microcontroller) works like this:

1. **The owner sets the password once.** Use `PUT /stations/<id>/device-password`, or `py -m app.station_password <id>` from this folder.
2. **The device signs in** with `POST /device/login` `{"stationId": "34", "password": "..."}` and keeps the token it gets.
3. **The device sends each reading** with `PUT /nozzles/<nozzle id>/live`, carrying that token. `GET /device/nozzles` lists the station's nozzle ids.
4. **When a request answers 401**, the device signs in again. That happens after 30 days, or at once when the owner changes the password.

A device's token only reaches its own station's nozzles. It opens none of the owner's pages, and another station's nozzle answers 404.

## Differences from the Dart backend

| | This backend | The Dart backend |
|---|---|---|
| Sales rows | Also include `petrolRevenue`, `dieselRevenue`, `octaneRevenue` and `totalRevenue`. | Litres only. |
| Gross-profit report | `GET /stations/<id>/summary`. | Not available. |
| Gas station devices | Each station has its own ID and password; its device signs in with them and reaches only that station's nozzles. | A device needs the owner's email login. |
| Cached sales key | `sales:v2:...`, so the two never read each other's cache. | `sales:...` |
| Unknown route | `404 {"error": "Not found."}`. | 401 without a token. |
| Id too big for the database | 404. | A server error. |
| Typed litres | Rounded to 2 decimals before they are checked, so the figure checked is the figure saved. | Not rounded. |
