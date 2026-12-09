# PARCO Fuel System

A Retail Fuel Management System (RFMS) for fuel station owners, built as a final-year project. The app covers sales, tank stock and reorders, nozzles and live pump readings, vehicle logs and staff, for one or more stations.

## How it fits together

| Part | Built with | Where |
|---|---|---|
| App (frontend) | Flutter, Dart | This repository |
| Backend (API) | Python, FastAPI | Its own repository: **PARCO backend** (see below) |
| Database | PostgreSQL (`fuelmanagementsystemdb`) | Set up by the backend's migrations |
| Fast store | Redis Cloud | Sessions, the wrong-password lockout, cached reports, live pump readings |
| Station device | A microcontroller at each gas station | Signs in with its station's own ID and password and sends pump readings and finished fills |
| AI sales agent | n8n workflow with Claude (Anthropic API) | In the backend repository (`n8n/`, started by `start_n8n.bat`): turns each finished fill into a sale. A Python version (`agent/`) is kept as a backup. |

The app never talks to the databases directly. It only talks to the backend over HTTP.

**Backend repository:** PARCO backend, in its own GitHub repository (link to be added here). Its README covers setup and every endpoint. Its `AUDIT_REPORT.md` explains every calculation and the independent audit that checks them.

## Status

| Area | Status |
|---|---|
| App screens | Built: Dashboard, Nozzles, Tanks, Stock, Logs, staff, station setup, threshold and reorders |
| Live data | Built: everything the app shows comes from the database through the backend |
| Backend | Built in Python; the original Dart backend in `server/` is kept for reference |
| Live pump readings | Built: a station's device can send readings, which reach the screen within 60 seconds |
| Station sign-in | Built: each station has its own ID and password. On the login screen, **Station ID** opens that one station's data. The owner's email login sees all their stations. |
| Sign in from another country | Built: the backend's `start_tunnel.bat` gives an **https://** address that reaches the server from anywhere, and the owner types it once under **Server address** on the login screen. **Two-step login** (Profile → Two-step login) adds a 6-digit code from an authenticator app after the password, so a stolen password alone can't open the stations. |
| AI sales agent | Built: when a pump finishes a fill, Claude finds the product (Petrol, Diesel or Hi-Octane) and decides whether it is a real sale. A real one is saved in PostgreSQL with its payment and stock movement, and the Dashboard shows each product's sales. Odd fills are flagged with a reason. It runs as an n8n workflow you can watch in the browser; see the backend's `N8N_AGENT_AUDIT.md`. Needs an Anthropic API key. |
| Roles, shifts, price setup, reports | Planned (see `RFMS_Trello_Milestones.txt`) |

**Quality:** 316 app tests and 235 backend tests pass, including the AI sales agent's (run against a fake Claude) and two-step login's. `flutter analyze` reports no issues. A 62-check independent audit of the backend passes; its one warning is about old demo data. The audit was itself tested: it catches all 30 deliberately planted bugs. The n8n agent's end-to-end test passes 13 of 13 checks. The app's live tests also pass through the https tunnel.

## Running it

**Quickest way:** double-click `start_all.bat` in this folder. It starts the backend in its own window (leave it open), waits until it's ready, then runs the app. The backend folder must sit next to this one, in `C:\Flutter`. Or do it by hand:

1. **Start the backend.** In the backend repository, double-click `start_server.bat`, or follow its README. It serves the API on `http://localhost:8080`.
2. **Run the app:**

   ```bash
   flutter pub get        # install dependencies
   flutter run            # pick a device; Windows desktop or web work for quick checks
   ```

3. **Sign in** with the demo account `owner@parco.example` / `demo1234`. To load the demo data, run `migrate --seed` in the backend.

**Windows desktop builds** need **Developer Mode** on (Settings → For developers → Developer Mode), because three of the app's packages (`shared_preferences`, `qr_flutter`, `flutter_secure_storage`) are plugins, and Flutter links plugins with symlinks. Android, iOS and web builds don't need it.

**For real owners:** **Remember me** on the login screen keeps the owner signed in on that phone (the sign-in is kept in the phone's secure storage) until the server ends the session after 7 days, or they tap **Log Out**. Profile shows how long the account has existed, from the server. Buttons that have nothing behind them yet (Forgot Password, Edit Profile, Account Details, editing staff or a station, notification switches) are hidden until they're built. Revenue on the Dashboard and Nozzles tabs is what the sales were actually charged, as the server recorded it.

**From another country:** on the PC with the backend, start `start_tunnel.bat` after `start_server.bat`. It prints an `https://…trycloudflare.com` address. In the app, tap **Server address** on the login screen, paste it and tap **Save**. The address changes each time the tunnel starts. See the backend README's "Signing in from another country".

Other commands:

```bash
flutter run --dart-define=DEMO_DATA=true                          # built-in demo data, no backend needed
flutter run --dart-define=API_BASE_URL=http://192.168.1.20:8080   # a backend on another PC (e.g. from a phone)
flutter run --dart-define=PLACES_API_KEY=your-key                 # station location search (Google Places)
flutter analyze                                                   # expected: "No issues found!"
flutter test                                                      # all tests
flutter test test/live_api_test.dart --dart-define=LIVE_API=http://localhost:8080   # against the running backend
flutter test test/live_full_test.dart --dart-define=LIVE_API=http://localhost:8080  # every change the app makes, on the real backend
```

The Places key setup is described in `lib/services/google_places_service.dart`; the key is never stored in source. Notes on the app's architecture are in `CLAUDE.md`.

## Repository layout

| Path | What it is |
|---|---|
| `lib/screens/` | The screens: they show data and report taps |
| `lib/navigation/` | The flows: they read data from the session and move between screens |
| `lib/state/app_session.dart` | The session store: the signed-in owner and each station's data |
| `lib/services/api_client.dart` | Talks to the backend and turns its JSON into the app's models |
| `lib/services/server_address_store.dart` | Remembers the server address typed on the login screen |
| `lib/models/`, `lib/data/` | The data models, and the built-in demo data used by the tests |
| `test/` | The app's 316 tests (`test/support/` holds the fake server they share), plus 3 live tests against the real backend |
| `server/` | The first backend, written in Dart, kept for reference |
| `*_preview.html`, `navbar-preview/` | Design mock-ups of each screen |
