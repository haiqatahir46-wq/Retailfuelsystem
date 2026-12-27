# Database review: fuelmanagementsystemdb

**Date:** 21 December 2026 · **Scope:** the PostgreSQL database the backend uses (`fuelmanagementsystemdb` on this PC), its backups, and the Redis connection. It was checked read-only: nothing in it was changed.

## 1. Verdict

**The database is healthy.** Every table and column the API needs is there. Every foreign key has an index, and the copies of figures it stores all agree with their sources. Every tank level is between empty and full. The server signs in with its own limited account, which can't change tables, and PostgreSQL now accepts connections only from this PC.

**Five things need to change.** Two of them matter before real use:

1. **Migration 009 is not applied (F21).** The station-status rule still allows only `active` and `pending`, so suspending a station fails on the real server until it is applied.
2. **No backup has ever left this PC (F23).** Backups run every day and are checked, but no backup password has been chosen, so no locked copy goes to OneDrive. A failed disk would lose the database and every backup with it.

The other three are tidying up the data:

3. Two test accounts are left over, with 5 stations between them (F24).
4. The demo data is 10 days old, so "today" and the last week show no sales (F13).
5. Station 10 has no tanks or nozzles, so it can't record anything.

The commands are in section 6.

## 2. How it was checked

| Tool | What it looked at |
|---|---|
| `py -m app.check` | Both connections (PostgreSQL and Redis), and every table and column the API needs. Changes nothing. |
| `py -m audit.db_probe` | The server's settings, the accounts that can sign in, every table's rows and size, foreign keys without an index, index use, duplicate indexes, the stored copies that can drift, and how passwords are kept. Read-only. |
| Extra queries, run inside a **READ ONLY transaction** (PostgreSQL itself refuses any change in one) | The migrations applied, the rules on `stations`, the accounts and stations by kind (real owners' emails were not printed), the demo data's dates, orders by status, every tank's level, and leftovers from the staff tables removed on 9 Dec. |
| The `backups\` folder, its `backup.log` and the Windows task "PARCO database backup" | Whether backups are made, checked and copied off this PC. |

## 3. What is in it

| | |
|---|---|
| Server | PostgreSQL 18.6, 20 MB, UTF8, time zone Asia/Karachi, listening on `localhost` only |
| Tables | 19: the 18 the API uses, plus `schema_migrations` |
| Biggest tables | `stock_ledger` 9,487 rows · `sales` 7,301 · `payments` 7,301 · `deliveries` 2,184 · `tank_readings` 174 |
| Rules the database keeps itself | 19 primary keys, 28 foreign keys, 8 unique rules, 41 checks, 106 not-null columns, 6 triggers; 54 indexes |
| Migrations | 001–008 applied (the last on 10 Dec 2026). **009 is not applied.** |
| Accounts | 4 owners: the demo owner, 2 test accounts (`@example.com`), and 1 other account (created 27 Oct 2026). None has two-step login on. |
| Stations | 10: 8 active, 2 pending (set-up not finished), 0 suspended |
| Sales | 10 Dec 2025 to 11 Dec 2026 13:54; none in the last 10 days |
| Orders | 6 delivered (45,093.08 L), 5 still pending (4,700.50 L) |
| Backups | Every day at 03:00; the latest is today's (417 KB, all 19 tables, checked) |

## 4. What is fine (confirmed today)

| Check | Result |
|---|---|
| Connections | PostgreSQL connected as `parco_app`; Redis Cloud connected (version 8.8.0, PING -> PONG) |
| Tables and columns the API needs | All 18 tables, with every column |
| Foreign keys without an index (F17) | **0** |
| The server's own account (F18) | `parco_app` is not a superuser, can't create tables, and owns none |
| Listening only on this PC (F19) | `listen_addresses = localhost`. The fix set on 9 Dec took effect when PostgreSQL restarted on 20 Dec. |
| Passwords | Kept as SCRAM-SHA-256 by PostgreSQL. All 4 owner passwords and the one station device password are bcrypt hashes. The public schema doesn't let everyone create tables. |
| Stored copies that can drift (F10) | `stations.no_of_nozzles` wrong: 0 · `fuel_products.current_price` differs from the open price: 0 · vehicle-log amounts not litres × price: 0 |
| Tank levels | All 12 are between 0 and the tank's capacity |
| The staff tables removed on 9 Dec | No table or column of them is left |
| Planner statistics | Present for all 19 tables. The "last analyzed" times read empty only because PostgreSQL's activity counters started again at its restart on 20 Dec. |
| Daily backup | Ran today at 03:00 with result 0, and the dump was read back and checked |

## 5. What needs to change

| # | What | Why it matters | How |
|---|---|---|---|
| 1 | **Apply migration 009** (F21) | The rule on `stations.status` allows only `active` and `pending`. Until the rule also allows `suspended`, suspending a station from the app's new Add Station tab fails on the real server with "Something went wrong on the server." No existing row breaks the new rule: all 10 stations are active or pending. | Back up, then `py -m app.migrate`, then restart the server. It runs in a transaction, so if it fails nothing is kept. |
| 2 | **Choose the backup password** (F23) | Every backup since 9 Dec says "NOT copied off this PC: there is no backup password yet". All the copies are on this one disk. No backup was made from 17 to 19 Dec either, most likely because the PC was off or asleep at 03:00. | Double-click `backup_db.bat` once and choose a password, then keep it somewhere safe. Make sure OneDrive is signed in. From then on each backup also puts a locked copy in `OneDrive\PARCO backups`. |
| 3 | **Remove the two test accounts** (F24) | `postman-test1@example.com` (2 stations, from 10 Dec) and `app-live-test@example.com` (3 stations, from 12 Dec) were left by test runs. They aren't real, but they count in every total and in the audit's data checks. | `py -m app.remove_test_owner <email>` for each. It refuses anything that isn't an `@example.com` address. |
| 4 | **Reload the demo data before presenting** (F13) | Its newest sale is from 11 Dec, so "Revenue Today" and the last week show nothing. The demo owner also has 2 stations added during testing (1442 and 1445) whose tanks are empty, so they show as Critical. | `py -m app.migrate --remove-demo --seed` the day you present; it also removes those 2 stations. Station ids change, so set a station password again (`py -m app.station_password <id>`) and update the Postman environment's ids. Remove the demo data after presenting. |
| 5 | **Station 10 has no tanks or nozzles** | It belongs to the account created on 27 Oct 2026. With no tanks or nozzles, nothing can be recorded for it. | If it is a real station, add its tanks and nozzles; if it was an early test, delete it. `remove_test_owner` won't, because it isn't an `@example.com` address. |

Two problems in the code, not the database, also affect what it stores. **Orders never leave "pending"** (F3), and **new tanks start at 0 L with no opening stock** (F4). Both are still open from the backend audit; see `AUDIT_REPORT.md`.

Optional tidying (F25), none of which causes a problem:

- `maintenance_tickets` (4 demo rows) isn't used by any route or screen. Keep it for later work, or drop it in a migration.
- `audit_log` still has 3 rows about the `employees` table removed on 9 Dec. They are history; leave them.
- `audit.db_probe` reports `price_history_product_id_idx` and `price_history_one_open_per_product` as duplicates. They aren't: the second is a partial unique index (only the open price per grade), and the first is the foreign key's index (A23). The probe should compare the index condition too.

## 6. The commands, in order

Run these from `C:\Flutter\petrolpump_flutter\backend`.

```powershell
.\backup_db.bat                                    # first: a backup; the first time it asks for the backup password
.\.venv\Scripts\python.exe -m app.migrate          # applies 009_station_suspended.sql
.\.venv\Scripts\python.exe -m app.remove_test_owner postman-test1@example.com
.\.venv\Scripts\python.exe -m app.remove_test_owner app-live-test@example.com
.\.venv\Scripts\python.exe -m app.check            # should still say: Everything the API needs is there
# on the day you present:
.\.venv\Scripts\python.exe -m app.migrate --remove-demo --seed
```

Then restart the server (`start_server.bat`).

## 7. Limits of this review

- **Read-only.** Migration 009 was not tried here, and not on a throwaway copy of the database either, as 005–008 were. Take the backup first.
- **Access rules.** `pg_hba.conf`'s rules can't be read by the `parco_app` account; they were last checked on 7 Dec as the administrator.
- **Redis.** Only the connection was checked, not what it holds.
- **The independent audit** (`py -m audit`) was not run again for this review: it needs the server running and adds a temporary owner. Its last run was on 9 Dec (59 passed, 0 failed, 1 warning).
