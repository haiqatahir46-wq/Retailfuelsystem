# Audit report: the database, the cloud and the neural-network forecast

**Date:** 27 December 2026 · **Scope:** the PostgreSQL database on this PC, the cloud services the backend uses or can use (Redis Cloud, Amazon S3, Supabase), the move of the database to Supabase (`app/supabase.py`), and the sales forecast made by a neural network written from scratch (`app/neural_net.py`, `app/forecast.py`, migration `010`) together with the app's card that shows it. The calculations, security and AI sales agent are covered in [AUDIT_REPORT.md](AUDIT_REPORT.md); this report doesn't repeat them. The plain-English steps for what is still to be done are in [STEP_BY_STEP_GUIDE.md](STEP_BY_STEP_GUIDE.md).

## 1. Verdict

**The neural network is correct.** Its backpropagation, written out by hand, gives the same gradients as measuring them numerically (to 1 part in 100,000, for every weight and bias). It learns XOR, which is impossible without a hidden layer, and the same data always trains the same network.

**On sales with a normal pattern, the forecast beats both simple rules.** It was tested on the last 28 days of each series, days it never trained on. There it was off by **3.6%** of the litres really sold. "Same day last week" was off by 4.9% and "the 28-day average" by 6.3%.

**On this PC's current data, it does worse, and that is expected.** The demo sales on this PC stopped 15–17 days ago. The test period is therefore mostly days with no sales, and on those all three methods score badly (148%, 92%, 154%). This is a property of the data, not a fault in the code (section 5.4). Reloading the demo data before presenting gives the 3.6% result.

**The move to Supabase is built and was rehearsed twice; it hasn't run against real Supabase yet.** There is no Supabase account yet. The whole move ran against a stand-in on this PC, set up the way a Supabase project is. Both rehearsals passed all 31 checks:

- every row copied and checked;
- the web API's roles locked out of every table;
- row level security on every table;
- the server's own limited account;
- the station's time zone;
- backups and the documented restore;
- the API working on the copy.

The first two attempts each found a real bug, and both are fixed (section 3.4).

**Nothing about Redis or the app's sign-in changes.** Redis Cloud keeps its jobs, and the app still talks only to the backend.

**Before real use, five things are left:**

1. create the Supabase project and run the move (C1);
2. apply migrations 009 and 010, which the move does by itself on Supabase (C2);
3. choose the backup password and set up S3 (F23);
4. give Redis a copy on disk, or save the waiting sales daily (F26);
5. reload the demo data the day it is shown (C9).

The latest result of each layer:

| Layer | Result |
|---|---|
| Backend unit tests (`py -m pytest`): 9 for the neural network, 15 for the forecast, 7 for the Supabase move, the rest as in AUDIT_REPORT.md | **330 passed** on 27 Dec |
| Supabase move, rehearsal 1: the stand-in's `extensions` schema owned by `supabase_admin` (so `postgres` can't share it) | **31 of 31 checks passed** on 27 Dec, after the fixes in section 3.4 |
| Supabase move, rehearsal 2: the same, with `extensions` owned by `postgres` | **31 of 31 checks passed** on 27 Dec |
| Reloading the demo data on the stand-in, then training (`py -m app.migrate --remove-demo --seed`, `py -m app.forecast`) | **5 of 5 checks passed**: the old networks deleted, the new one saved and served by the API in 0.10–0.16 s |
| Forecast test error on fresh demo data (132 test examples) | Network **3.6%**, same day last week 4.9%, 28-day average 6.3% |
| Forecast test error on this PC's data today (sales stopped 15–17 days ago) | Network 148.3%, same day last week 92.3%, 28-day average 154.3% (explained in section 5.4) |
| Flutter: `flutter analyze` | **No issues found** |
| Flutter: `flutter test`, with the 13 tests of the forecast card in `forecast_test.dart` | **328 passed** on 27 Dec (the 3 live-server tests skipped, as always without `LIVE_API`) |

The 13 findings are in section 7:

| Severity | Count | Which |
|---|---|---|
| Medium | 3 | C1, C2, C3 |
| Low | 4 | C4, C5, C6, C7 |
| Information | 6 | C8 to C13 |
| Fixed during this work | 5 | X1 to X5 (section 3.4 and section 6) |

None of them is a wrong figure.

## 2. The database on this PC

The last full read-only review was on 21 December ([DATABASE_REVIEW.md](DATABASE_REVIEW.md)). It found the database healthy:

- every table and column present;
- every foreign key indexed;
- the server signing in as its own limited account, `parco_app`;
- PostgreSQL listening only on this PC.

What was seen today (27 Dec, read-only):

| What | State |
|---|---|
| Server | PostgreSQL 18.6, time zone Asia/Karachi |
| A copy taken today (for the rehearsal) | 19 tables, 26,601 rows, 19 id counters |
| Migrations | 001–008 applied. **009** (suspended stations) and **010** (the forecast's table) are **not** applied (C2). |
| Sales history the forecast reads | 6 series (stations 1412 and 1413 × Petrol, Diesel, Hi-Octane), 382 days each. The newest sales are 15–17 days old. |
| Daily backups | Running (Windows task, 03:00), checked after each run. No copy leaves this PC yet, because no backup password has been chosen (F23). |

The rehearsal read this database only through `pg_dump`. Nothing in it was changed, and the real `.env` was never written.

## 3. The cloud

### 3.1 Redis Cloud (unchanged)

Redis keeps:

- the sign-in sessions (as SHA-256 hashes of the tokens);
- short caches;
- the live pump readings;
- the AI agent's queue of fills;
- since 23 Dec, the sales waiting for their station's 10th (`sales-waiting:<station>`, then saved to PostgreSQL in one transaction).

None of this changes with the move to Supabase.

The two open points from AUDIT_REPORT.md still apply:

- this Redis database keeps no copy on disk, and the free plan can't (F26);
- up to 9 of a station's latest sales aren't in the app's figures until the 10th arrives (F27).

The guide's Part 5 gives the two remedies: a paid plan with an append-only file, or `py -m app.save_waiting_sales` every evening.

### 3.2 Amazon S3 (built, not set up)

`py -m app.backup` can upload the password-locked copy of each backup to an S3 bucket. The locked copy is AES-256 in OpenPGP format, made by pgcrypto, and the readable copy is never uploaded. The upload carries a checksum that S3 checks, and S3 encrypts it at rest. The AWS key needs only the right to add files to one folder. This is tested against botocore's S3 stub, but no AWS account exists yet, so nothing has been uploaded (F23). The guide's Part 4 gives the steps, including the key's permission policy.

### 3.3 Supabase: what the move does

Supabase is PostgreSQL run in the cloud. The backend connects to it like any PostgreSQL server: through its **session pooler**, over TLS, signing in as `parco_app.<project ref>`. The app doesn't change. Which database the server uses is one line in `.env`, `USE_SUPABASE=true` or `false`.

`py -m app.supabase --move` works in eight steps:

1. **Refuses** while the server or the AI agent is using this PC's database, so no sale is saved here during the move. It also refuses when the Supabase project already holds the PARCO tables, so a second run can never overwrite newer data there.
2. **Copies** this PC's database with `pg_dump` and restores it into Supabase with `pg_restore --single-transaction`: either all of it arrives or none of it does. The copy is also kept in `backups\` as a backup.
3. **Verifies** every table's row count and every id counter on both sides. Any difference stops the move before anything switches.
4. **Sets the database's time zone** to Asia/Karachi, so "today" starts at the station's midnight. Supabase's pooler ignores a connection's own time zone, so the server also refuses any connection whose time zone isn't Asia/Karachi (`WrongTimeZone`). This means a sale can never be put on the wrong day.
5. **Applies the migrations** not yet applied (here 009 and 010).
6. **Makes the server's own account**, `parco_app`, with a random 48-character password that goes only into `.env`.
7. **Locks the tables** (below).
8. **Switches** `.env` to Supabase, after asking. This PC's database stays as it was.

`--check` reports the state without changing anything. `--fix` repeats steps 4–7, for example if a move stopped after copying, and `--fix --new-password` also gives `parco_app` a new password.

**The security measures:**

| Measure | What it stops | How it was checked |
|---|---|---|
| Every table has **row level security**, with one policy that lets only `parco_app` in | Supabase publishes every table in the `public` schema through its web API (the "Data API") to anyone with the project's public key. With RLS on and no policy for the API's roles, they see nothing even if a grant is added later. | All 20 tables had RLS and one policy each. A test role given `SELECT` on `stations` but no policy saw **0 of 10 rows**. |
| The API's roles (`anon`, `authenticated`) **lose every right** on tables, id counters and functions, now and by default for new ones | The same, a second lock | The stand-in started with Supabase-style default grants (`ALL` to the API roles). Afterwards: 0 tables, 0 sequences, 0 functions reachable. |
| `parco_app` can **read and write rows only** | A misused query can't create, change or drop a table, or rewrite the migration history | Its attempt to create a table was refused, and so was adding to `schema_migrations`. It holds no SUPERUSER, CREATEDB, CREATEROLE, REPLICATION or BYPASSRLS. |
| Its password is **sent already hashed** (a SCRAM-SHA-256 verifier made in Python) | The password never appears in SQL, so it can't end up in Supabase's statement logs | Unit test; the role's stored password starts with `SCRAM-SHA-256$` |
| **pgcrypto for `parco_app`**: directly if Supabase lets its administrator share the `extensions` schema, otherwise through six small functions in a schema of its own, `parco_crypto` | Passwords (bcrypt), two-step secrets and locked backups all need pgcrypto. The wrappers run pgcrypto's own function, by its full name, with an empty `search_path`, so nothing `parco_app` makes can stand in for it. Only `parco_app` may call them. | Both cases rehearsed. `anon` couldn't call them. The demo owner's bcrypt hash, copied from this PC, checked on Supabase. |
| Every later `py -m app.migrate` on Supabase **locks again** | A new table added by a future migration would otherwise be open to the web API | Rehearsed: migrate, then the checks again |

Supabase's own help centre confirms that its administrator account can be refused the right to share a schema it uses, and recommends functions in a schema of your own. That is why the `parco_crypto` route exists ([Supabase: permission errors when granting custom roles access to the auth schema](https://supabase.com/kb/troubleshooting/permission-errors-when-granting-custom-roles-access-to-the-auth-schema)). Whether real Supabase shares `extensions` is not known until the move runs. `--check` says which route was used.

### 3.4 How the move was tested

Supabase couldn't be used: there is no account, and a real project would have needed the owner's password. So the move was rehearsed against a **stand-in**. This was a temporary PostgreSQL 18.6 server on this PC (port 54329, TLS required, SCRAM passwords), set up the way a Supabase project is:

- `postgres` as an administrator that is **not** a superuser;
- a separate superuser `supabase_admin`;
- the roles `anon`, `authenticated` and `service_role`;
- pgcrypto in an `extensions` schema;
- default grants of every new table, sequence and function to the API roles.

It ran twice, once with `extensions` owned by `supabase_admin` (strict) and once owned by `postgres` (open). The rehearsal scripts never touched the real PostgreSQL server or the real `.env` (writing `.env` was intercepted and printed). Afterwards the stand-in, its passwords and every copy of the data were deleted.

The 31 checks, all passed in both rehearsals:

| Area | Checks |
|---|---|
| The commands | `--move` copied 19 tables, 26,601 rows and 19 id counters, all equal, and applied migrations 009 and 010 there. A second `--move` refused. `--check`, `--fix --new-password`, then `--check` again. |
| The locks | `anon` and `authenticated` can't read `users`, and have no right on any table, sequence or function. RLS on all 20 tables with one policy each. A role with `SELECT` but no policy sees 0 rows. |
| The server's account | A plain login role with a SCRAM password. Signs in with time zone Asia/Karachi. Can't add to `schema_migrations` or change a table. pgcrypto works, by the expected route. `anon` can't call `parco_crypto`. The copied bcrypt hash checks. |
| The database | Its time zone is Asia/Karachi. `py -m app.migrate` and `py -m app.check` work on it. |
| Backups | A backup of the Supabase database, with its locked copy unlocked and checked. The restore command in the README (`pg_restore --clean --if-exists --no-owner`) put every row back (exit 0, same counts). |
| The API on the copy | `/health` (PostgreSQL and Redis ok), the demo owner signs in, `/stations`, a station's sales, the forecast (trained and saved on the copy in 4.2 s; the second call used the saved network), logout |

**Two real bugs were found by the rehearsal and fixed:**

- **X1. `parco_app` couldn't use pgcrypto.** When the `extensions` schema belongs to a superuser, the administrator's `GRANT USAGE` on it does nothing. PostgreSQL only warns "no privileges were granted". The server's first login test failed with `function gen_salt(unknown) does not exist`. Fixed: the set-up now checks whether the grant took effect, and if not, makes the `parco_crypto` functions. A unit test checks both routes.
- **X2. `--fix` failed on an existing `parco_app`.** `ALTER ROLE … NOSUPERUSER` is refused for an administrator that isn't a superuser, even to *remove* the power. Fixed: a new account is created with every power off, and an existing one is only given `LOGIN` and a new password. Its powers are then read back from `pg_roles`, and any extra power stops the set-up with a clear message (`SetupProblem`).

## 4. The neural network (`app/neural_net.py`)

It is written in NumPy only: no machine-learning library. Each step of how a network learns is a few lines that can be read and tested.

### 4.1 Neurons and layers

A neuron multiplies each input by its own weight, adds a bias, and passes the sum through an activation:

    z = w1·x1 + w2·x2 + … + wn·xn + b        (the weighted sum)
    a = ReLU(z) = max(0, z)                  (the activation)

ReLU lets a neuron "fire" only above zero. That bend is what lets a network of neurons learn shapes that aren't straight lines. A layer is one matrix product, `Z = X·W + b`, where each column of `W` is one neuron's weights.

The forecast's network:

    35 inputs  →  16 hidden neurons (ReLU)  →  7 output neurons (no activation)

| Layer | Weights | Biases | Total |
|---|---|---|---|
| Input → hidden | 35 × 16 = 560 | 16 | 576 |
| Hidden → output | 16 × 7 = 112 | 7 | 119 |
| **Network** | | | **695** numbers learned |

### 4.2 Learning

1. **Forward pass.** `H = ReLU(X·W1 + b1)`, then `Y = H·W2 + b2`.
2. **Loss.** The mean squared error, `L = mean((Y − T)²)`, where T is the target.
3. **Backward pass (backpropagation).** The chain rule, from the output back to the input:

        dY  = 2(Y − T) / (number of outputs in the batch)
        dW2 = Hᵀ·dY            db2 = column sums of dY
        dH  = dY·W2ᵀ
        dZ1 = dH ⊙ [Z1 > 0]    (ReLU passes the error back only where the neuron fired)
        dW1 = Xᵀ·dZ1           db1 = column sums of dZ1

4. **Update with Adam.** Each weight keeps a running average of its gradient (β1 = 0.9) and of its square (β2 = 0.999), corrected for their start at zero. It then moves by `learning rate × average / (√(average square) + 10⁻⁸)`. **L2 weight decay** (10⁻⁴) pulls the weights, but not the biases, gently towards zero, so no single input is leaned on too hard.

The forecast's settings:

- **Start:** He initialisation (random weights scaled to √(2 / inputs) for the ReLU layer), biases at zero.
- **Batches:** mini-batches of 32, shuffled every epoch.
- **Learning rate:** 0.001.
- **Epochs:** at most 800.
- **Early stopping:** training stops when the validation error hasn't improved for 60 epochs, and the weights from the best epoch are kept.
- **Seed:** a fixed seed (7), so the same data always gives the same network.

### 4.3 How the network was proven correct (`tests/test_neural_net.py`, 9 tests)

| Test | What it shows |
|---|---|
| Shape and parameter count | 35-16-7 has 695 parameters |
| A neuron by hand | Its output equals `max(0, w·x + b)` worked out by hand |
| **Gradient check** | Every gradient from backpropagation equals the numerical one, found by nudging that one weight up and down by 10⁻⁶ and measuring the loss: (L(w+h) − L(w−h)) / 2h. Agreement within a relative 10⁻⁵, for all four weight and bias arrays. |
| XOR | It learns XOR (0,0→0; 0,1→1; 1,0→1; 1,1→0) within 0.1. No single neuron can learn XOR, so this proves the hidden layer works. |
| A straight-line function | It learns y = 2a − 3b + 1 (loss under 0.01; 3.5 ± 0.15 at a = 0.5, b = −0.5) |
| Early stopping | The weights kept are the ones from the best validation epoch, not the last |
| Same seed, same network | Training twice gives identical weights |
| Saving and loading | A network turned into JSON and back gives the same outputs |
| Bad input | Wrong shapes and non-finite numbers are refused with a message |

## 5. The sales forecast (`app/forecast.py`)

### 5.1 What it learns from

Every station's completed sales are added up **per grade per day** (a "series"), from the grade's first sale to **yesterday**, since today isn't over. A day without sales counts as 0 L. One **example** is 28 days of a series and the 7 days that followed:

- **Inputs (35).** The 28 days' litres, each divided by their own average, plus the weekday of the first forecast day as 7 inputs (one-hot, one of them 1). Dividing by the average makes a big station and a small one look alike, so one network can learn from all of them.
- **Targets (7).** The next 7 days' litres, divided by the same average.
- **The forecast in litres** is the 7 outputs times that average. A negative output is shown as 0.

**One network learns from every station and grade together.** This gives it far more examples than any one station has (C8 covers what that means for privacy).

### 5.2 How it is tested fairly

The examples are **split by time**, never at random:

- each series' last 28 days are the **test** period;
- the 28 days before them are the **validation** period, which decides when training stops;
- the rest is for **training**.

An example whose 7 target days straddle two periods is left out, so no validation or test day is ever a training target (a unit test checks this). A series shorter than 91 days (28 + 7 + 28 + 28) only adds training examples.

The network is compared with two **simple rules**, on the same test days:

- **Same day last week:** each day sells what it sold 7 days before.
- **28-day average:** each day sells the average of the last 28 days.

The error is **WAPE**: the share of the litres the forecast got wrong, Σ|forecast − actual| ÷ Σ actual. 0.036 means off by 3.6% of what was really sold. WAPE was chosen over a plain percentage error because a percentage error is undefined on a day that sold 0 L.

### 5.3 What the forecast gives

For each of the station's grades it gives the litres for the next 7 days, today first, and their total. A grade gets a reason instead when there is no forecast for it: "No sales yet.", "Needs 28 days of sales history; has 12." or "No sales in the last 28 days.".

For each **tank** it gives the day the tank would fall below its reorder threshold if no fuel came, or "not within the 7 days":

- Today counts only the litres still expected after today's sales so far, because the tank's level already shows those.
- Two tanks of one grade share its forecast equally.

### 5.4 Results

| Data | Examples (train / validation / test) | Weights kept from epoch | Network | Same day last week | 28-day average |
|---|---|---|---|---|---|
| **Fresh demo data** (reloaded on the stand-in so its year ends today) | 1,644 / 132 / 132 | 402 | **3.6%** | 4.9% | 6.3% |
| **This PC's data today** (the newest sales 15–17 days old) | 1,752 / 132 / 132 | 403 | 148.3% | 92.3% | 154.3% |
| Demo-like sales made up by the unit test | – / – / 132 | – | **under 5%**, below both rules (asserted) | | |

**Why the second row is so high.** Its test period is the last 28 days, and on this PC 15–17 of them have no sales because the demo data stopped. WAPE divides by the litres really sold, which are now small, so every method's error is large:

- The network, like the 28-day average, expects the station's normal level.
- "Same day last week" wins here only because, once the sales have stopped, last week's zero predicts this week's zero.

No method can foresee a station going quiet without warning. The fix is the data, not the model: `py -m app.migrate --remove-demo --seed` before presenting (C9).

**What the 3.6% does and doesn't show.** The demo data is generated, with a weekly pattern and noise. The result shows that the network learns such a pattern better than the two rules. It doesn't show how it will do on real sales, which have holidays, price changes and supply problems (C10).

### 5.5 How the API serves it

- `GET /stations/<id>/forecast` (owner or Station ID sign-in; another owner's station is 404).
- **One network a day**, trained on every station's sales, soon after the server starts and within an hour of each midnight. Training runs in a worker thread, so the server keeps answering, and only one training runs at a time. A request that comes first waits for it: 4.2 s in the rehearsal.
- The network is **saved** in `forecast_models` (migration 010), the newest 30 of them, with what it learned from, its test errors and every weight and bias as JSON, so anyone can look at what the neurons learned.
- **The database decides which network is today's.** The one kept in memory is used only while it is still the newest saved one. So a network trained by `py -m app.forecast` replaces it at once, and when the demo data is reloaded (which deletes the saved networks, because they learned from the old sales) a new one is trained (X3).
- With too little history: `{"available": false, "reason": …}`.

### 5.6 In the app

The Dashboard's **Today** view shows a card, **"Next 7 Days (AI Forecast)"**, between the 7-day sales trend and Fuel Breakdown (`lib/widgets/forecast_card.dart`). It contains:

- each grade's "About X L a day" and its 7-day total;
- each tank's outlook, for example "Petrol tank: below its threshold on Tue 29 Dec 2026, if no fuel comes";
- one honest sentence about the network, for example "Neural network (695 weights, trained 27 Dec 2026). On past days it never saw, it was off by 3.6%: better than both simple rules (same day last week 4.9%, 28-day average 6.3%)." If it isn't better, it says so.

It loads after the station's own data, so the tabs never wait for it. A failed forecast shows no card rather than an error, and the next refresh tries again. It needs the server, so the demo mode shows no card. A reply that arrives after sign-out is dropped (X4). `test/forecast_test.dart` checks:

- the wording for each case;
- no overflow at 320 dp with 130% and 135% text;
- the screen-reader heading;
- the JSON mapping;
- the loading, failure and sign-out behaviour;
- the card's place on the Dashboard.

## 6. Also fixed during this work

- **X3. A network trained by `py -m app.forecast`, or deleted by reloading the demo data, wasn't noticed by a running server until the next day.** The server kept its own copy in memory. Fixed: it now checks the newest saved network's id, and reloading the demo data deletes the saved networks. A unit test covers both.
- **X4. The app could update a closed session.** A forecast that arrived after sign-out tried to redraw a session that no longer existed (11 widget tests failed this way while the card was being built). Fixed: closing the session discards any reply still on its way.
- **X5. The n8n end-to-end test needed a station that no longer exists**, and took the station's password on the command line. That puts the password in the shell's history. It now takes the station id (`py n8n\test_n8n_agent.py 1412`) and asks for the password, or reads `STATION_PASSWORD`.

## 7. Findings and recommendations

| # | Severity | Finding | Recommendation |
|---|---|---|---|
| C1 | Medium | **The move hasn't run against real Supabase.** It was rehearsed on a stand-in that copies Supabase's roles and rights, but real Supabase can differ in ways a stand-in can't show: its PostgreSQL version may be older than this PC's 18.6 (so the copy is made with `--no-statistics`, which an older server couldn't load), its pooler, and who owns `extensions` (both cases are handled). A failure there leaves Supabase empty (one transaction) and says why, and this PC's database is untouched either way. | Follow the guide's Part 2: `--check`, then `--move`, then `--check` again. Keep this PC's database, unused, for a week or two after the move. |
| C2 | Medium | **Migrations 009 and 010 are not applied on this PC.** Without 009, suspending a station fails (F21). Without 010, the forecast still works but isn't saved, so the server trains it again after every restart. | `py -m app.migrate` after a backup (guide Part 1). The move applies both on Supabase by itself. |
| C3 | Medium | **Supabase's free plan pauses a project after a week without use, and includes no backups of its own.** A paused project refuses connections until it is woken in the dashboard. | Keep `backup_db.bat`'s daily backups after the move: they then back up Supabase. Wake the project before a presentation (guide Part 6). For real use, the Pro plan. |
| C4 | Low | **The connection to Supabase is encrypted, but its certificate isn't checked** (`ssl = require`). Someone who could intercept the PC's internet connection could pretend to be Supabase. | Download the project's CA certificate from Supabase and use `verify-full` with it. |
| C5 | Low | **On Supabase, a backup is locked by Supabase.** The locked copy is made by the database's pgcrypto, so the readable backup and the backup password travel (over TLS) to Supabase to be encrypted. Supabase already holds the data, but not the backup password. | Later, lock the copy on this PC instead (for example GnuPG or Python's `cryptography`), so the backup password never leaves it. |
| C6 | Low | **The first forecast of a day can take a few seconds** if it is asked before the background training has run (4.2 s in the rehearsal). The app doesn't wait for it, so only the card appears late. | None needed now. With many stations, train at a fixed time each night. |
| C7 | Low | **Switching back (`USE_SUPABASE=false`) strands what was recorded on Supabase.** This PC's database is left as it was at the move. | After the move, treat Supabase as the only database. To come back, copy it back with `pg_dump` and `pg_restore` (README, "Moving the database to Supabase"). |
| C8 | Information | **One network learns from every owner's stations.** Each owner's forecast uses it, and the API's reply includes its counts (series, examples) and test errors over all stations. These are counts, not anyone's sales. | Fine for now. With many real owners, either drop the counts from the reply or train one network per owner once each has enough history. |
| C9 | Information | **The demo data goes stale.** The forecast's test result depends on it (section 5.4), as does "Revenue Today" (F13). | `py -m app.migrate --remove-demo --seed` on the day it is shown, then `py -m app.forecast`, and remove the demo data afterwards (guide Part 6). |
| C10 | Information | **The accuracy is measured on generated sales.** Real sales have events the network has never seen (holidays, price changes, supply problems). It learns only from the last 28 days and the weekday. | Watch the card's own test error once real sales build up: it is recomputed every day, and says plainly when the network isn't better than the simple rules. Later inputs could include holidays and prices. |
| C11 | Information | **The forecast needs history.** A grade needs 28 days of sales, and a test result needs a series of 91 days. | None: the card says what is missing. |
| C12 | Information | **Redis and S3 are unchanged by the move**, so F23 (no backup off this PC) and F26 (no copy of Redis on disk) are still open. | The guide's Parts 3–5. |
| C13 | Information | **The move's own copy** (`backups\supabase-move-<date>.dump`) is a readable copy on this PC, like the daily backups. | Keep it as the first backup, or delete it once the move is confirmed. |

## 8. Limits of this audit

- **No real Supabase, AWS or Claude was used.** The move was proven on a stand-in, S3 against botocore's stub, and the AI agent against a fake Claude (AUDIT_REPORT.md).
- **The card was checked by widget tests, not by eye in the running app.** Its layout was checked at 320 dp wide with 130% and 135% text.
- **The forecast's accuracy** was measured on demo data (section 5.4). A forecast can't be proven right in advance; what is proven is that it is tested on days it never saw, against two honest baselines, and that the result is shown.
- **The gradient check** proves the backpropagation for a small network (5-4-3). The same code, with the same matrix shapes, runs the 35-16-7 one.
- **Timings** (4.2 s to train, 0.10–0.16 s to serve) are from this PC and vary with how busy it is.

## 9. How to run it again

From `C:\Flutter\petrolpump_flutter\backend` (`py` = `.\.venv\Scripts\python.exe`):

```powershell
# all unit tests, including the neural network, the forecast and the Supabase move
py -m pytest
# only those three
py -m pytest tests/test_neural_net.py tests/test_forecast.py tests/test_supabase.py
# train now on this PC's data and show the test errors (saves nothing)
py -m app.forecast 1412 --no-save
# once the Supabase settings are in .env: the state there (changes nothing)
py -m app.supabase --check
```

From `C:\Flutter\petrolpump_flutter`:

```powershell
flutter analyze
flutter test test/forecast_test.dart
flutter test
```
