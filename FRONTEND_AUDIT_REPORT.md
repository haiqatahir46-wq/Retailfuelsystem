# Audit report: PARCO Fuel System frontend (Flutter)

**Date:** 21 December 2026, updated the same day after the Add Station tab and Suspend were added · **Scope:** the Flutter app in `lib/`, its automated tests in `test/`, and static analysis of the whole codebase. This is the frontend counterpart to `backend/AUDIT_REPORT.md`, which audits the Python API, and `backend/DATABASE_REVIEW.md`, which reviews the database; this report covers only the app itself and how it behaves on the demo data and against a fake server.

## 1. Verdict

**Static analysis is clean.** `flutter analyze` across the whole project: **No issues found!** No warnings, lints or errors.

**The automated test suite passes in full.** `flutter test`, run after the last change:

```
01:14 +315 ~3: All tests passed!
```

**315 tests passed, 3 skipped, 0 failed.** The morning's run, before the changes in section 2, had 308. The 3 skipped are in `live_api_test.dart` and `live_full_test.dart`, which run only against a real running server with `--dart-define=LIVE_API=...`. That is by design: every test that can run without a live server ran and passed.

**The code is layered as documented.** `lib/` has one `main.dart`. Everything else is in its layer: `screens/`, `navigation/`, `state/`, `models/`, `data/`, `services/`, `utils/`, `theme/` and `widgets/`. The three files removed today (section 2) left no references behind; `flutter analyze` would report any.

## 2. What changed on 21 December

| # | Change | What the owner sees | Tested by |
|---|---|---|---|
| 1 | **The Create Reorder page was removed.** | Stock's **Create Reorder** button, and Threshold's **Reorder** button, open the vehicle log form as its own page headed "Create Reorder", with a back arrow and no bottom bar. Its Save Log saves a vehicle log and stays open. | `navigation_test` (both buttons), `save_log_test` (the page's Save Log, with the server and on demo data), `layout_test` (no overflow at 320dp) |
| 2 | **The Logs tab became the Add Station tab.** | The bottom bar's fifth tab says **Add Station**. It lists the owner's stations ("Your Stations (n)"), each with its status (Active, Setup pending or Suspended), a **Suspend** or **Reactivate** button, and **+ Add Station**, which opens the Add New Station form. | `navigation_test`, `semantics_test` (48dp buttons; none for a Station ID sign-in), `layout_test` |
| 3 | **Signup goes straight to the Dashboard.** | Create Account (still on Login) now opens the main tabs at once; the separate "Stations Added" page is gone. The new stations are listed on the Add Station tab. | `navigation_test` (signup, then the Add Station tab shows 2 stations, then 3 after + Add Station) |
| 4 | **A station can be suspended**, for an owner who sells one. | The app asks "Suspend …?" first. The station stays in the list, marked Suspended, with its history. It is left out of Select Station and can't be opened. Suspending the open station switches to the first active one, and a sign-in starts on an active one. The app refuses to suspend a station whose set-up is pending, or the last active one, and says why. **Reactivate** undoes it. A Station ID sign-in sees no buttons, only a note that the owner manages stations. | `app_session_test` (6 tests), `server_mode_test` (2: the request sent, and a sign-in starting on an active station), `navigation_test` (3) |
| 5 | **The session's own refusals read like the server's.** | `runServerAction` now shows a session refusal as a SnackBar on demo data too, so "You can't suspend all your stations" reads the same with or without the server. | `navigation_test` |

Files removed: `lib/screens/create_reorder_screen.dart`, `lib/screens/stations_added_screen.dart`, `lib/navigation/stations_added_flow.dart`. File added: `lib/screens/stations_screen.dart`. The server side of Suspend (`PATCH /stations/<id>` with a `status`) is described in `backend/AUDIT_REPORT.md`, section 4.

## 3. What was checked, and how

Two independent layers, both run fresh for this report:

1. **Static analysis** (`flutter analyze`). It catches unused imports, unreachable code, type errors, deprecated API use and lint-rule violations in every file, whether or not a test exercises it.
2. **The automated test suite** (`flutter test`). These are 20 test files of widget and unit tests, run on the demo data and an in-memory fake server (`test/support/fake_api_server.dart`), never the real network. The 2 live-only files are skipped here by design.

This is **not** an independent recomputation of figures. The app doesn't calculate revenue, tank health or gross profit itself; it shows what the server (or the demo data) computed, and `backend/AUDIT_REPORT.md` verifies those. This report verifies that the app shows, navigates, validates and reacts correctly given that data.

## 4. Test coverage, by file

| File | What it covers |
|---|---|
| `models_test.dart` | Tank health and percent, the number and date formatters with their rounding and large-number edges, `PeriodSales`, `pricePerLitre`, `Station.fromSignup`/`fromSetup`, `Owner.fromSignup` |
| `data_test.dart` | The per-station data lookups and `buildTanks` |
| `demo_data_test.dart` | Rules every demo station's data must keep: the periods nest, every grade is a known one, pending orders fit their tank, logs and nozzles stay within today's sales |
| `app_session_test.dart` | The session store: sign-in (owner and Station ID), signup, adding stations, **suspending and reactivating a station**, thresholds, reorder limits, PO numbers, `newId`, `nextPoNumber` |
| `navigation_test.dart` | Login (owner and Station ID, and what a station sign-in hides), signup straight to the tabs, **the Add Station tab (+ Add Station, Suspend with its confirmation and refusals, Reactivate, suspending the open station)**, the Create Reorder page from Stock and from Threshold, tab state, the back button, the drawer (including an item tapped while it closes), SnackBars cleared on logout and station switch, Profile's tab bar, double-tap guards |
| `places_service_test.dart` | The Google Places service against `MockClient`, including every error message and the timeout |
| `location_search_test.dart` | The location search screen with a fake service: stale replies, double taps, error text, Select Station's edit-location path |
| `validators_test.dart` | The form validators |
| `forms_test.dart` | Validation on Login, Signup, Threshold, Add Station, Account Details and the vehicle log form (the Create Reorder page) |
| `tabs_test.dart` | The Dashboard's low-stock alert and 7-day trend, and the Nozzles tab's figures |
| `charts_test.dart` | Axis labels and ranges; labels stay whole at 135% text |
| `layout_test.dart` | No overflow on the five tabs at 360/320dp wide and 130% text, nor on Login (both sides, a long server address), Threshold, the Create Reorder page, Help Center, the two-step screens or the Server address dialog at 320dp |
| `semantics_test.dart` | Screen-reader labels and selected states, 48dp tap targets (**including the Add Station tab's buttons**), Login's Owner / Station ID switch and Server address link, the two-step screens, Copy key |
| `server_mode_test.dart` | `ApiClient` and the session's server mode against a fake server: JSON mapping, error messages, station sign-in, two-step login, the server address, reorders, thresholds, **suspending a station**, load failure and Retry |
| `two_step_navigation_test.dart` | The code screen after the password, the Server address dialog, Profile -> Two-step login on and off, against the fake server |
| `save_log_test.dart` | **The Create Reorder page's Save Log**, against the fake server and on the demo data |
| `real_owner_test.dart` | Profile's account age, Remember me keeping and resuming a sign-in, hidden (not dead) buttons, recorded revenue |
| `app_smoke_test.dart` | Splash -> Login, end to end |
| `live_full_test.dart` | *(Skipped: needs `LIVE_API`.)* Every change the app makes, through `AppSession`, against the real server |
| `live_api_test.dart` | *(Skipped: needs `LIVE_API`.)* Owner and station sign-in against the real server |

## 5. Architecture check

Confirmed in the code, not assumed from the documentation:

- `lib/screens/` holds presentational widgets that take data and callbacks and never call `Navigator`. The one documented exception is `location_search_screen.dart`, which takes an optional `GooglePlacesService` so tests can use a fake. The new `StationsScreen` follows the rule: it takes the stations and the `onAddStation` and `onSetSuspended` callbacks, and shows no buttons when they are null.
- `lib/navigation/*_flow.dart` reads the session and wires callbacks to session methods and `Navigator`. `MainTabsFlow` wires the Add Station tab: Suspend's confirmation, the change through `runServerAction`, and + Add Station through the shared `openAddStation` route that Select Station also uses.
- `lib/state/app_session.dart` is the one session store. `setStationSuspended` and `suspendRefusal` sit there beside the other changes, so the same rules apply on demo data and with the server.

## 6. Findings

| # | Severity | Finding | Evidence |
|---|---|---|---|
| FE1 | Information | The 2 live test files were skipped because no server was running with `LIVE_API` set. This is the tests' design, not a defect. Run them again with the server up. | This run's output |
| FE2 | Information | This report doesn't re-verify the figures the app shows (revenue, tank health, gross profit); `backend/AUDIT_REPORT.md` does. | Scope, by design |
| FE3 | Medium | **Suspend doesn't work against the real server yet.** The database needs migration 009 first (F21 in the backend report). Until then, the app shows "Something went wrong on the server." It works on the demo data and the fake server. | `backend/DATABASE_REVIEW.md`: migrations 001–008 applied |
| FE4 | Information | **Create Reorder now records a vehicle log, not a purchase order** (the owner's decision, 21 Dec), and the button on that page still says "Save Log". Stock's "Recent Purchased Orders" shows only orders placed earlier or through the API; nothing in the app places a new one. `AppSession.placeReorder` and its tests stay, unused by any screen. | `lib/navigation/main_tabs_flow.dart`, `lib/screens/logs_screen.dart` |
| FE5 | Information | **Handing a sold station to its buyer is not built.** Suspend keeps it with the old owner, marked Suspended. | By design for now |
| FE6 | Information (docs) | **`CLAUDE.md` still mentions staff**, which was removed on 9 Dec: a Staff form in `forms_test`, the staff form in `save_log_test`, Profile's Staff Management and `addStaff`. It also says the Postman tests set station 34's password, but the demo stations' ids changed when the demo data was reloaded. | `lib/` and `test/` have no staff screen or test |

Nothing in the automated suite failed, and static analysis found nothing to fix. FE3 is fixed by one command on the server.

## 7. Limits of this audit

- **No independent recomputation.** The app's shown values are taken as correct when the data behind them is; the backend audit checks that data.
- **No mutation testing of the app's tests.** The backend audit proved its checks catch 32 kinds of planted bug. Nothing like that was done for the app's tests.
- **Live tests skipped.** 3 of 318 test cases need a running server and weren't run (FE1). Suspend has not been tried against the real server (FE3).
- **Manual testing, a real screen reader and real devices** are outside what `flutter analyze` and `flutter test` can prove. `semantics_test.dart` checks that labels exist and tap targets are big enough, not how a real screen reader feels.
- **One run.** This holds for the code as it stood on 21 December 2026. Run `flutter analyze` and `flutter test` again after any change.

## 8. How to run it again

Run these from `C:\Flutter\petrolpump_flutter`.

```bash
flutter analyze                                                  # expect: No issues found!
flutter test                                                     # expect: 315 passed, 3 skipped (no LIVE_API)
flutter test test/live_api_test.dart --dart-define=LIVE_API=http://localhost:8080    # with the server running
```
