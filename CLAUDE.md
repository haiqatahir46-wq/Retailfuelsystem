# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project

PARCO Fuel System, a Retail Fuel Management System (RFMS) Flutter app for fuel station owners. It is a final-year project (FYP). The roadmap is in `RFMS_Trello_Milestones.txt`: Manager/Operator roles, three fuel grades (Petrol, Diesel, Hi-Octane), shifts, deliveries and a stock ledger.

The app gets its data from a **Python (FastAPI) API server in this repository's `backend/` folder (`C:\Flutter\petrolpump_flutterackend`)**. That server stores the data in **PostgreSQL** (the existing `fuelmanagementsystemdb` database) and keeps sessions, caches and live pump readings in **Redis** (Redis Cloud). This replaces the milestone plan's Supabase. The app never talks to PostgreSQL or Redis directly.

The backend also has an **AI sales agent**, an n8n workflow (`n8n/` there, `start_n8n.bat`, its routes in `app/agent_api.py`; needs `ANTHROPIC_API_KEY` in its `.env`), with a Python version in `agent/` as a backup. A station's device posts each finished fill to `POST /nozzles/<id>/fills`; the fill waits in a Redis stream until Claude decides it is a sale (or flags it), and the backend saves it with the product and price from its own records. The app needs no change for this: the sales it shows already come from PostgreSQL.

The backend's README covers setup, the endpoints and what Redis holds; its `AUDIT_REPORT.md` covers the calculations and findings. The original Dart server in `server/` answers the same API, the same way, and is kept only for reference; the app works with either, except for Login's Station ID side, which only the Python server has (`/auth/station-login`). The built-in demo data in `lib/data/` is still there, for the tests and for running without the server.

Dependencies are minimal: `fl_chart` (dashboard/sales charts), `http` (the API and Google Places), `shared_preferences` (the server address typed on Login, through `ServerAddressStore`), `qr_flutter` (the QR code on Two-step login) and `flutter_secure_storage` (the sign-in Remember me keeps, through `SessionStore`). There is no state-management package. The last three are plugins, so a **Windows desktop build needs Developer Mode on** (Flutter links plugins with symlinks); tests, Android, iOS and web don't.

## Commands

```bash
flutter pub get
flutter run                      # pick a device; Windows desktop/web work for quick UI checks
flutter analyze                  # expected: "No issues found!"
flutter test                     # all tests
flutter test test/data_test.dart              # single file
flutter test --plain-name "<test name>"       # single test by name
flutter run --dart-define=PLACES_API_KEY=...  # enables station location search (see Google Places below)
flutter run --dart-define=DEMO_DATA=true      # run on the built-in demo data, without the server
flutter run --dart-define=API_BASE_URL=http://192.168.1.20:8080  # a server other than this PC's (e.g. from a real phone)
flutter test test/live_api_test.dart --dart-define=LIVE_API=http://localhost:8080  # against the running server; skipped otherwise
flutter test test/live_full_test.dart --dart-define=LIVE_API=http://localhost:8080 # every change the app makes, as a temporary owner; remove it before and after with py -m app.remove_test_owner app-live-test@example.com

# the server: from backend\ (see backend\README.md); py = .\.venv\Scripts\python.exe
start_server.bat                     # double-click: sets up .venv, frees port 8080, starts the API
py -m app.check                      # test PostgreSQL + Redis, report missing tables/columns (changes nothing)
py -m app.migrate --seed             # apply migrations/, load the demo data (owner@parco.example / demo1234)
py -m app.migrate --remove-demo --seed   # reload the demo data so its year ends today
py -m app                            # API on :8080; GET /health checks both stores, /docs lists the endpoints
py -m app.station_password 34        # set gas station 34's own password; its device (POST /device/login) and Login's Station ID side (POST /auth/station-login) sign in with ID 34 + it
start_tunnel.bat                     # double-click after start_server.bat: an https://…trycloudflare.com address for owners abroad (new each start)
py -m app.two_step_reset <email>     # turn two-step login off for an owner who lost their phone
start_n8n.bat                        # the AI sales agent in n8n (localhost:5678); first run installs n8n and runs n8n\setup.py
py n8n\test_n8n_agent.py             # its end-to-end test with a stand-in Claude
py -m agent                          # the Python version of the agent (start_agent.bat); --no-ai --once: test mode without Claude
py -m pytest                         # the backend's unit tests
py -m audit                          # the independent audit of its figures (server running)
```

Running the app needs the server running (and on web, a different `--web-port` than the server's 8080). Sign in with `owner@parco.example` / `demo1234` once the demo data is loaded, or on Login's **Station ID** side with a station's id and the password set for it (the Postman tests set station 34's to `Station-Test-2026`).

Tests: `models_test.dart` (tank health/percent, formatters and their rounding/large-number edges, `PeriodSales`, `pricePerLitre`, `Station.fromSignup`/`fromSetup`, `Owner.fromSignup`), `data_test.dart` (the per-station lookups and `buildTanks`), `demo_data_test.dart` (invariants every demo station's data must keep: the periods nest, every grade is in `kFuelGrades`, pending orders fit their tank, logs and nozzles stay within today's sales), `app_session_test.dart` (the session store, including reorder limits, PO numbers, `newId`, `nextPoNumber` and the demo station sign-in), `navigation_test.dart` (login (owner and Station ID, and what a station sign-in hides) and signup through to the tabs, tab state, back button, drawer (including an item activated mid-close), SnackBars cleared on logout/station switch, Profile's tab bar, double-tap guards, Threshold/Reorder), `places_service_test.dart` (the Places service against `MockClient`, including each error message and the timeout), `location_search_test.dart` (the search screen with a fake service: stale replies, double taps, error text, and Select Station's edit-location path), `validators_test.dart` (the form validators), `forms_test.dart` (the validation of Login, Signup, Threshold, Create Reorder, Add Station, Staff, Account Details and Logs), `tabs_test.dart` (the Dashboard low-stock alert and 7-day trend, and the Nozzles figures), `charts_test.dart` (axis labels and ranges, labels kept whole at 135% text), `layout_test.dart` (no overflow on the main tabs at 360/320dp wide and 130% text, nor on Login (both sides, and a long server address), Threshold, Create Reorder, Help Center, the two-step screens and the Server address dialog at 320dp), `semantics_test.dart` (screen-reader labels and selected states, 48dp tap targets, Login's Owner / Station ID switch and Server address link, the two-step screens, Copy key), `server_mode_test.dart` (`ApiClient` and the session's server mode against a fake server: JSON mapping, error messages, station sign-in, two-step login, the server address, reorders, thresholds, load failure and Retry), `two_step_navigation_test.dart` (the code screen after the password, the Server address dialog, Profile → Two-step login on and off, against the fake server), `save_log_and_staff_test.dart` (the Logs tab's Save Log and the staff form's CNIC/email, on the fake server and the demo data), `real_owner_test.dart` (Profile's account age, Remember me keeping and resuming a sign-in, hidden dead buttons, recorded revenue), `live_full_test.dart` (every change the app makes, through `AppSession`, against the real server as a temporary `@example.com` owner; skipped unless `LIVE_API` is defined), `test/support/fake_api_server.dart` (the fake server and an in-memory `ServerAddressStore` those tests share; a widget test on it must sign out and unmount before it ends, or the session's refresh timer is left pending), `live_api_test.dart` (the same against the real running server; skipped unless `LIVE_API` is defined) and `app_smoke_test.dart` (splash -> login). Every test except the live one runs on the demo data or a fake server, never the network. `MyApp` starts at `SplashFlow`, which schedules a 3s `Timer`, so a widget test that pumps `MyApp` must pump past it before it ends. To test a flow without signing in through the UI, wrap it in `AppSessionScope(session: AppSession()..signInDemo(email: ...), child: MaterialApp(...))`.

## Repository layout gotchas

- `Retailfuelsystem/` is a **separate, nested Flutter project** with its own `.git`. It is committed here as a gitlink and excluded in `analysis_options.yaml`. It is not part of this app, so don't edit it or import from it.
- The root `*_preview.html` files and `navbar-preview/` are static HTML design mockups, one per screen. They use the same palette as `AppColors`, and you can treat them as the visual spec when you change a screen.
- `assets/images/` is declared in `pubspec.yaml`. `assets/images/station.webp` is shown by the shared `StationPhoto` widget, which every photo banner uses by default.

## Architecture

### Screens vs. flows

The UI is split into two layers. Keep them that way:

- **`lib/screens/`** holds presentational widgets. They take data plus callbacks (`onBack`, `onSave`, `onNavTap`, ...) and do not call `Navigator` themselves. The one exception is `location_search_screen.dart` (it takes an optional `GooglePlacesService`, which `SelectStationFlow` passes through, so tests can use a fake).
- **`lib/navigation/*_flow.dart`** holds wrappers that build a screen, read what it shows from the session (`AppSessionScope.of(context)`) and wire its callbacks to session methods and `Navigator` calls. A pushed route's builder that reads the session rebuilds when it changes, so a list edited on a pushed form (staff, stations) or a threshold set on Threshold shows up everywhere at once. Flows check `isTopRoute(context)` (`route_guard.dart`) before pushing, so a double tap opens one screen.

Route chain: `main.dart` → `SplashFlow` (auto-advances after 3s) → `LoginFlow` → `MainTabsFlow`. The signup path is `LoginFlow` → `SignupFlow` → `StationsAddedFlow` → `MainTabsFlow`. Logout uses `logOut(context)` everywhere; it and a switch to another station clear any SnackBar still showing. `AppDrawer` items close the drawer through the `Scaffold`, never `Navigator.pop` (mid-close, a pop would remove the root route).

### Session store

`lib/state/app_session.dart`: `AppSession` (a `ChangeNotifier`) holds the signed-in owner, their stations and the current one, staff, and each station's tanks, nozzles, sales, orders and vehicle log. `MyApp` owns it and puts `AppSessionScope` (an `InheritedNotifier`) **above** `MaterialApp`, because pushed routes are not descendants of `MainTabsFlow`. Use `AppSessionScope.of` in build methods and `.read` in callbacks.

It runs in one of two modes, fixed when it is created:
- **Server** (the app's default): `AppSession(api: ApiClient())`. `lib/services/api_client.dart` turns the server's JSON into the app's models, and every failure into an `ApiException` whose `message` is safe to show. The session caches what the server last sent, so its getters stay synchronous. It loads a station on sign-in, on `selectStation`, after each change and every `refreshInterval`; until that has arrived, `hasDataFor` is false and `MainTabsFlow` shows a loading/Retry screen.
- **Demo** (tests, and `--dart-define=DEMO_DATA=true`): `AppSession()`, on the demo data in `lib/data`, with changes kept for the app run only. Tests build `AppSession()..signInDemo(email: ...)`.

Sign-in and every change are `async` (`signIn`, `signInStation`, `signUp`, `addStation`, `updateStationLocation`, `addStaff`, `setThreshold`, `placeReorder`, `addVehicleLog`); reads (`tanksFor`, `salesFor`, `nozzlesFor`, ...) are synchronous. Flows run changes through `runServerAction` (`server_action.dart`). With the server it shows a spinner, which also blocks a second tap, then either shows the `ApiException`'s message as a SnackBar or returns success, so the flow only moves on when the change worked.

Login calls `signIn`. With the server that is the real password check; on demo data any login is the demo account, and what was typed becomes the owner's email only if it is a valid email (`isValidEmail` in `validators.dart`). Login's **Owner / Station ID** switch (`SignInMode`) offers the other way in: `signInStation` with a station's own id and password, the ones its pump device uses (`POST /auth/station-login`). That session holds only that station, with no staff and no owner email (`isStationSignIn`); the server answers 404 for every other station and 403 for the owner-only routes (adding/editing stations, the station password, staff), and the app hides those (Select Station's "+ Add Station" and pencils, Profile's Staff Management) and shows "Station ID <id>" in the drawer instead of the email. On demo data, `signInStationDemo` takes the demo station with that id (or `station-<id>`), else the first.

**Two-step login** (server only, owners only). When the owner has it on, `/auth/login` answers with a ticket and no token: `ApiClient.login` returns null and keeps the ticket, `signIn` returns with `awaitingTwoStepCode` true and nobody signed in, and `LoginFlow` pushes `TwoStepCodeFlow`. Its Verify calls `signInWithCode` (the code goes through `cleanTwoStepCode`), then `pushAndRemoveUntil(MainTabsFlow)`; going back (the arrow or the system back, via `PopScope`) calls `cancelTwoStep`. A wrong code is the server's 401 with its message, and the screen stays. Profile's **Two-step login** row (hidden for a station sign-in and on demo data, like Staff Management) opens `TwoStepSettingsFlow`, a `StatefulWidget` that loads the state (`twoStepEnabled`, i.e. `/me`'s `twoStep`) and turns it on (`startTwoStepSetup` → QR code and key → `enableTwoStep(code)`) or off (`disableTwoStep(password, code)`). The disable route's 401 "Wrong password." is an ordinary refusal, not an expired session.

**Remember me.** Login's tick sets `AppSession.keepSignedIn` (shown only with the server). After a sign-in (`signIn`, `signInWithCode`, `signInStation`, `signUp`), `_keepOrForget` saves the token and server address in `SessionStore` (`flutter_secure_storage`), or clears it when not ticked, in the background (sign-in never waits on storage). `MyApp` calls `startUp()` once: `loadServerAddress`, then `resumeSavedSession` (`ApiClient.resumeSession` + `me()`, then `_startServerSession`; a 401 forgets the kept sign-in, a network failure keeps it). `SplashFlow` awaits `startUpResult` (at most 8 s) and opens `MainTabsFlow` or `LoginFlow`. `signOut` clears it. Widget tests pass a `MemorySessionStore` (test/support): the real secure storage never answers in a widget test.

**Real-owner details.** `Owner.since` (from the server's `since`) gives Profile's figure through `accountAge` (years, else months, else days); it's left out on demo data. `PeriodSales` carries the revenue the server recorded (`petrolRs`, `dieselRs`, `octaneRs`); `petrolRevenue`/`revenueOf` fall back to litres × the fixed prices only when it's absent (demo data). Screens hide a button whose handler is null rather than showing it dead: Forgot Password, Edit Profile, Account Details, the Stations Added pencil, a staff card's tap; Settings has no notification switches until notifications exist.

**Server address.** `ApiClient.useServerAddress` changes the base URL (null: back to `defaultApiBaseUrl()`). `AppSession.setServerAddress` checks the text with `normaliseServerAddress` (`scheme://host[:port]`, no path), applies it and saves it with `ServerAddressStore` (`shared_preferences`); `MyApp` calls `loadServerAddress` once at start-up, and an address chosen meanwhile wins. It can change only with the server and while no one is signed in (`canChangeServer`), so Login shows the **Server address** link only then; the dialog is `ServerAddressDialog`. Tests pass an in-memory store (`AppSession(addressStore: ...)`).

Create Account calls `signUp`. With the server, Signup asks for an email address (`SignupScreen.requireEmail`); on demo data, stations get fresh ids from `newId` (`lib/state/ids.dart`), so a new owner never sees demo data. Every logout goes through `logOut` in `login_flow.dart` (`signOut`, which also ends the server session in the background, then `pushAndRemoveUntil(LoginFlow)`). With the server, the server assigns ids and PO numbers, and enforces the reorder room again; the rest of this section describes demo mode. Never build an id from a list length. `placeReorder` numbers an order with `nextPoNumber` (`PO-<year>-<seq>`, continuing after the highest number the owner has) and rejects one bigger than the tank's room: its space left minus the litres already on order (`TankStock.roomToOrder` with `pendingLitresFor`). Create Reorder gets the same `pendingLitres`, so the form allows exactly what the session accepts.

### Main tabs

`MainTabsFlow` shows the session's current station. It holds `_tabIndex` and keeps the five tabs (Dashboard, Nozzles, Tanks, Stock and Logs, each a full `Scaffold`) in an `IndexedStack`, so a tab keeps its state while hidden. Each tab's key includes the station id, so switching station starts the tabs afresh. A `PopScope` sends system back on any tab but Dashboard to Dashboard. The Tanks tab is the private `_TanksTab` in the same file. Each tab screen includes its own `AppBottomNavBar` with its fixed index (`AppTab` in `app_bottom_nav_bar.dart`) and reports taps through `onNavTap`. Drill-downs (Threshold, Create Reorder, Help Center, Settings, Select Station, Profile) are pushed on top of the active tab; Threshold and Create Reorder stay open after Confirm/Submit and show a SnackBar. Every tab's `Scaffold` shows the app's SnackBars, so the hidden tabs are wrapped in `HeroMode(enabled: false)`; otherwise route transitions find several SnackBar heroes with one tag.

`ProfileFlow` (opened from the Dashboard/Nozzles avatar or the drawer) is pushed but has its own bottom nav, showing the tab it came from. A tab tap there calls `Navigator.pop(tabIndex)`, and `MainTabsFlow._openProfile` switches to the returned tab. Don't push a second `MainTabsFlow`.

Switching station in `SelectStationFlow` calls `AppSession.selectStation`, which every tab follows.

### Data and domain rules

- `lib/models/` holds plain immutable classes that store values, not display text (dates are `DateTime`, litres are `double`). `Station` is the one station model (name, location, status, its `TankConfig`s and `Nozzle`s). `lib/data/demo_*.dart` holds the demo data (including `demoOwner` and `demoStations`) and the lookup functions a real backend will replace: `salesFor`, `tanksForStation`, `purchaseOrdersFor`, `logsFor` and `nozzlesFor`. `buildTanks` (in `demo_tanks.dart`) is the pure tank-level calculation behind `tanksForStation` and `AppSession.tanksFor`. Screens get their tanks, orders, nozzles and logs from the session's lookups (`tanksFor`, `purchaseOrdersFor`, `nozzlesFor`, `logsFor`), passed in by the flows, and their sales from `AppSession.salesFor` (Dashboard and Nozzles take it as a `salesFor` callback). With the server, all of it comes from the database through the API.
- **Per-station scoping:** all sales, stock, order, log and nozzle data is keyed by `stationId`. Every lookup returns an empty list for unknown ids (the session's, for any station the owner doesn't have) and never falls back to another station's data (screens show an `EmptyState` message instead). Keep that guarantee when adding data sources.
- **Derived values are never stored.** Each of these is computed from its source:
  - Revenue is litres × the price constants in `lib/models/sales.dart` (`pricePerLitre(fuelName)` for one grade).
  - Anything that reads "today" combines that period's rows with `PeriodSales.sum`, so the Dashboard, the tank levels and the reports add up the same rows.
  - Every sales period list runs **oldest → newest**, and the periods nest: today is the last weekly row, the last monthly row ("Week 4") is the sum of the weekly rows and the last yearly row ("Month 12") the sum of the monthly rows. `demo_sales.dart` derives those newest rows instead of typing them, and `demo_data_test.dart` checks them.
  - The Dashboard's 7-day trend is the weekly sales rows' `totalRevenue`, so its last point is "Revenue Today" and its badge is the change from the first day to today; its "active / total" count is the dispensing nozzles from the session's `nozzlesFor`.
  - A purchase order belongs to a tank by `tankId` (`fuelName` is for display). Its pending litres count against that tank's room.
  - Demo nozzles keep minute offsets, and `nozzlesFor` turns them into `lastUpdated` times from `DateTime.now()` on every read (the session never caches them), so "x min ago" doesn't drift while the app runs.
  - Tank health (healthy/low/critical) comes from `currentVolume` vs `threshold` in `TankStock`.
  - Tank `currentVolume`: with the server it is the `tanks.current_volume` column (kept by deliveries, sales and adjustments; the demo data derives it from the stock ledger); on demo data it is capacity minus today's sales for that station (`buildTanks`). Stock, the Tanks tab, Threshold, Create Reorder and the Dashboard's low-stock alert all read `AppSession.tanksFor`, so their numbers agree and a threshold set this session shows on all of them. Tanks are identified by `TankStock.id`, not fuel name.
- `TODO:` comments mark every place where a backend, auth or a missing screen is needed (password reset, edit profile, edit staff, edit station). Check them before assuming something is unfinished by accident.

### Shared UI

- Use `AppColors` (`lib/theme/app_colors.dart`, the PARCO/TotalEnergies palette, including each grade's color via `AppColors.fuel(name)`) instead of literal colors, `AppDecorations.card` / `AppDecorations.cardShadow` for card styling, and the `TankHealthStyle` extension (`health.color`, `health.label`) for tank badges.
- Format numbers with `formatThousands` and dates with `formatDate` (both in `lib/models/sales.dart`).
- Reuse the shared widgets in `lib/widgets/`: `AppTopBar`, `AppDrawer`, `AppBottomNavBar` (tab definitions in `kAppNavItems`), `AppTextField`, `WaveClipper` (the curved header on Splash, Login, Dashboard and others), `StationPhoto`, `EmptyState`, the tank card pieces in `tank_widgets.dart` and the Dashboard report pieces in `sales_report_widgets.dart`.
- Forms wrap their fields in a `Form` and check them on submit with the shared validators in `lib/utils/validators.dart` (`AppTextField` is a `TextFormField`). Read typed numbers with `parseNumber` / `parseWholeNumber`, which accept "20,000" and Arabic-Indic/Urdu digits (`normaliseDigits`; phone and CNIC checks use it too). Number errors are distinct: "Enter a number…", "Can't be negative", "Too large (max X)". Name a limit in a message with `formatLimit` (rounded down, so the figure it names always passes). Upper bounds for typed amounts are constants on the models: `Station.maxCapacityLitres`, `VehicleLogEntry.maxLitres`, `Station.maxSignupStations` and `Station.maxNozzlesPerGrade`; Threshold and Reorder amounts are at least 1 L.

### Google Places

`lib/services/google_places_service.dart` calls Places API (New). The key comes from `--dart-define=PLACES_API_KEY=...` (`kPlacesApiKey`); it is never stored in source. Every failure (no key, web build, timeout, any network or TLS exception, HTTP error, malformed response) is a `PlacesException` whose `message` is a fixed sentence that is safe to show the user: 400/401/403 (key or API setup), 429 (quota) and 5xx each have their own. Google's own error text can include the Cloud project number and console URLs, so it never goes in `message`; it is kept in `debugMessage` and printed only in debug builds. On web, location search always throws, because Google's Places web service can't be called from a browser; a backend proxy is the long-term fix. The setup steps are in that file's header comment.
