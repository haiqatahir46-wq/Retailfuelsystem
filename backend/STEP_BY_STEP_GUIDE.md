# Step-by-step guide: what is left, and the tests

This guide is for you, the owner of the project. Each part says **why**, **what to do** (numbered steps), **what you should see**, and **what to do if you see something else**.

**Two rules for every part:**

- Passwords and keys go **only** in `backend\.env`. Never paste them in a chat, an email or a screenshot.
- Run every command in a terminal that is in the backend folder. In VS Code: *Terminal → New Terminal*, then type:

  ```
  cd C:\Flutter\petrolpump_flutter\backend
  ```

  Every command below starts with `.\.venv\Scripts\python.exe`. Copy the whole line.

## 0. What is done, and what is left

| Part | State | What you do |
|---|---|---|
| Neural network sales forecast | **Done** (backend and the app's Dashboard card) | Nothing. Part 1 lets it save its network. |
| Your PC's database | Migrations `009` (station suspend) and `010` (forecast) **not applied yet** | [Part 1](#1-bring-your-pcs-database-up-to-date-5-minutes) |
| Move to Supabase | **Done and rehearsed** (31 of 31 checks, twice). Needs your Supabase account. | [Part 2](#2-move-the-database-to-supabase-30-minutes) |
| Backup password | **Not chosen yet**, so no locked copy leaves this PC | [Part 3](#3-choose-the-backup-password-5-minutes) |
| Amazon S3 backups | **Done in code**. Needs your AWS account. | [Part 4](#4-backups-in-amazon-s3-30-minutes) |
| Redis keeps data after a restart | **No** on the free plan | [Part 5](#5-redis-decide-how-to-keep-the-waiting-sales-safe) |
| Demo data | **Old**: its sales stop on 9 December | [Part 6](#6-on-the-day-you-present-15-minutes), on the day you present |
| Tests | All pass on this PC | [Part 7](#7-the-tests-explained-simply) explains each |

Do the parts in this order: 1, 3, 2, 4, 5. Part 6 is for the day you present.

## 1. Bring your PC's database up to date (5 minutes)

**Why:** two new tables/rules are waiting: suspending a station (`009`) and saving the forecast's neural network (`010`). Without `010` the forecast still works, but it trains again after every server restart.

1. Run:

   ```
   .\.venv\Scripts\python.exe -m app.migrate
   ```

2. **You should see:**

   ```
   Applied 009_station_suspended.sql
   Applied 010_sales_forecast.sql
   Applied 2 migration(s).
   ```

3. Check everything still works:

   ```
   .\.venv\Scripts\python.exe -m pytest
   ```

   **You should see:** `330 passed`.

**If you see** `Failed: ...`: nothing was changed (each migration runs in a transaction). Send me the message (no passwords are in it).

## 2. Move the database to Supabase (30 minutes)

**Why:** Supabase is PostgreSQL in the cloud. Your data then lives off this PC, and the server can run on any computer. The app does not change at all. Redis stays on Redis Cloud.

**What the move does, in one sentence:** it copies your database into Supabase in one go (all or nothing), counts every row on both sides, locks Supabase's public web door, makes the server its own limited account there, tests it, and only then asks to switch.

### 2.1 Make the account and the project

1. Go to <https://supabase.com> and press **Start your project**. Sign up with GitHub or your email.
2. Make an **organization** if it asks (any name; plan: **Free**).
3. Press **New project** and fill in:
   - **Name:** `parco-fuel`
   - **Database password:** press **Generate a password**, then **copy it into a safe place** (a password manager, or on paper). You can't see it again later.
   - **Region:** **South Asia (Mumbai)**. It is the closest to Pakistan, so the app stays fast.
4. Press **Create new project** and wait about 2 minutes until it says the project is ready.

### 2.2 Copy the connection details into `.env`

1. In your project, press **Connect** (at the top).
2. Choose **Session pooler**. (Not "Direct connection": that one needs IPv6, which most home internet in Pakistan doesn't have. Not "Transaction pooler" either.)
3. Open **View parameters**. You see host, port, database and user.
4. Open `C:\Flutter\petrolpump_flutter\backend\.env` in VS Code and fill in these lines (they are already there, empty):

   ```
   SUPABASE_DB_HOST=   (host, e.g. aws-0-ap-south-1.pooler.supabase.com)
   SUPABASE_DB_PORT=5432
   SUPABASE_DB_NAME=postgres
   SUPABASE_DB_USER=   (user: it looks like postgres.abcdefghijklmnop)
   SUPABASE_DB_PASSWORD=   (the database password from 2.1)
   ```

   Don't type the brackets. Leave `USE_SUPABASE=false` and `SUPABASE_APP_PASSWORD=` as they are: the move fills them in.

   If those lines aren't in your `.env`, copy them from `.env.example`.
5. Save the file.

### 2.3 Test the connection (changes nothing)

```
.\.venv\Scripts\python.exe -m app.supabase --check
```

**You should see** something like:

```
Connected: PostgreSQL 17.x, a round trip takes about 40 ms.
Time zone: UTC
pgcrypto: in schema extensions
PARCO tables: not there yet (0 tables in public). Next: python -m app.supabase --move
```

`Time zone: UTC` is fine here: the move sets it to Asia/Karachi.

**If you see** `Could NOT connect`: check the host, the user (it must contain a dot: `postgres.xxxx`) and the password in `.env`, save, and try again.

### 2.4 Move

1. **Close the server window** (`start_server.bat`) and **the agent window** (`start_agent.bat`), if they are open. The move refuses while they run, so no sale is saved on your PC during the move.
2. Run:

   ```
   .\.venv\Scripts\python.exe -m app.supabase --move
   ```

3. **You should see** (your numbers will differ):

   ```
   Supabase answers (PostgreSQL 17.x) and is empty. Copying ...
   Copied and checked: 20 tables, 26,601 rows, 20 id counters, all the same as on this PC.
   Time zone of the database set to Asia/Karachi.
   Migrations: up to date.
   The server's own account parco_app is made: it can read and write rows, but can't change tables.
   Locked 20 tables: row level security on, only parco_app let in, no rights for Supabase's web API roles.
   Tested: the server signs in to Supabase as parco_app.

   Switch the server to Supabase now? [Y/n]
   ```

   You may also see one more line: `Supabase doesn't let its administrator share the extensions schema, so parco_app uses pgcrypto through 6 functions...`. That is normal.
4. Type **Y** and press Enter.
5. Start the server: double-click `start_server.bat`.
6. Check:

   ```
   .\.venv\Scripts\python.exe -m app.check
   ```

   **You should see:** `PostgreSQL: connected to Supabase (... as parco_app.xxxx)` and `Everything the API needs is there`.
7. Open the app and sign in. Your stations and sales are there, the same as before.

**If the move stops halfway:** your data is safe (on your PC it was never changed; on Supabase the copy is all or nothing). Read the message, then run `.\.venv\Scripts\python.exe -m app.supabase --fix`. Section [8](#8-if-something-goes-wrong) lists the usual messages.

**To go back to your PC's database:** in `.env` set `USE_SUPABASE=false` and restart the server. (Records made on Supabase after the move stay only on Supabase.)

**The free plan sleeps** after 7 days without use. If the app says it can't reach the server and `--check` can't connect, open your project on supabase.com and press **Restore project**. Open it the day before you present.

## 3. Choose the backup password (5 minutes)

**Why:** every day at 03:00 the PC saves a backup of the database. A copy locked with this password goes to OneDrive (and to Amazon S3 after Part 4). Until you choose the password, no copy leaves this PC.

1. Double-click `backup_db.bat` (in the backend folder).
2. It asks you to choose a password: at least 10 characters, typed twice. **Typing is invisible**; that is normal.
3. **Write it on paper** and keep it away from the PC. Without it, nobody (you too) can open a locked copy.
4. **You should see:** `Saved fuelmanagementsystemdb-....dump (... KB, 20 tables), checked. Locked copy (checked: it unlocks) in ...\OneDrive\PARCO backups.`

After Part 2, the files are named `supabase-....dump`; nothing else changes.

## 4. Backups in Amazon S3 (30 minutes)

**Why:** a locked copy in Amazon's cloud survives even if this PC and OneDrive are both lost. Only the **locked** copy is uploaded, never a readable one.

You need Part 3 done first. AWS asks for a payment card, but this costs well under 1 US cent a month.

1. **Account:** <https://aws.amazon.com> → *Create an AWS Account*. Then turn on a second sign-in step: *IAM → Dashboard → Add MFA*.
2. **Bucket:** *S3 → Create bucket*.
   - Name: `parco-backups-` plus something of yours (it must be unique in the world).
   - Region: **Asia Pacific (Mumbai) ap-south-1**.
   - Keep **Block all public access** ticked. Press *Create bucket*.
3. **Delete old copies by themselves:** open the bucket → *Management → Create lifecycle rule*. Name `expire-old-backups`, prefix `parco-backups/`, tick *Expire current versions of objects*, **30** days. Save.
4. **A user that may only add files:** *IAM → Users → Create user*, name `parco-backup`, no console access, no permissions. Open the user → *Permissions → Add permissions → Create inline policy → JSON*. Paste this (put your bucket's name in it) and name it `put-backups`:

   ```json
   {
     "Version": "2012-10-17",
     "Statement": [{
       "Effect": "Allow",
       "Action": "s3:PutObject",
       "Resource": "arn:aws:s3:::YOUR-BUCKET-NAME/parco-backups/*"
     }]
   }
   ```

5. **Its key:** on the user, *Security credentials → Create access key → Application running outside AWS*. Copy the **Access key ID** and the **Secret access key** (shown only once).
6. **Into `.env`:**

   ```
   AWS_S3_BUCKET=your-bucket-name
   AWS_REGION=ap-south-1
   AWS_ACCESS_KEY_ID=AKIA...
   AWS_SECRET_ACCESS_KEY=...
   ```

7. **Test:**

   ```
   .\.venv\Scripts\python.exe -m app.backup --check-s3
   ```

   **You should see:** `S3 works: put s3://your-bucket-name/parco-backups/connection-check.txt`. Then double-click `backup_db.bat` once: its last line names the copy in S3.

**If you see** `AWS doesn't know this AWS_ACCESS_KEY_ID`, `doesn't match`, `no bucket` or `another region`: the message says which line of `.env` to fix.

## 5. Redis: decide how to keep the waiting sales safe

**Why:** a sale the AI agent accepted waits in Redis until its station has 10, then all 10 go to the database together. So at any moment up to **9 sales per station** (and fills the agent hasn't decided yet) live **only in Redis**. The free Redis Cloud plan does not keep data on disk: if Redis Cloud restarts, those few are lost. Everything else is safe in the database.

Choose one:

- **A. Free (good for the project):** save the waiting sales yourself at the end of each day and before you present:

  ```
  .\.venv\Scripts\python.exe -m app.save_waiting_sales
  ```

  **You should see:** for each station, how many sales were saved (or that none were waiting).
- **B. For real use:** move the Redis database to the cheapest paid plan, then in its *Configuration* turn on **Data persistence: Append-only file, every 1 second**.

## 6. On the day you present (15 minutes)

**Why:** the demo data's year of sales must end **today**, so "Today", the charts and the forecast look right. Today its sales stop on 9 December, and the forecast then looks bad: it was "tested" on days when the sales suddenly dropped to zero, which nobody could predict.

1. If you use Supabase: open your project on supabase.com, so it isn't sleeping.
2. Save the waiting sales (Part 5 A).
3. Reload the demo data:

   ```
   .\.venv\Scripts\python.exe -m app.migrate --remove-demo --seed
   ```

   **You should see:** `Demo data removed`, `Demo data ready. Sign in as …` with the demo login (it comes from `seed\demo.sql`, which stays on your PC and is never put on GitHub), and `Saved forecast networks removed ...`.
4. Train the forecast and see the new station ids:

   ```
   .\.venv\Scripts\python.exe -m app.forecast
   ```

   **You should see** each demo station's grades (e.g. `station 1451 Petrol 364 days ...`; note the station numbers) and a table like this (your numbers will be close, not the same):

   ```
   neural network      3.6%
   same day last week  4.9%
   28-day average      6.3%
   ```

   Lower is better: the network beats both simple rules. This is a good table to show.
5. The demo stations are new, so give one a password again (for Login's Station ID side and the device tests):

   ```
   .\.venv\Scripts\python.exe -m app.station_password 1451
   ```

   (Use a station number from step 4.)
6. Double-click `start_server.bat`, start the app and sign in with the demo login from step 3. On the Dashboard, under the sales trend, you see **Next 7 Days (AI Forecast)**: each grade's litres for the week, when each tank goes below its threshold, and the network's error next to the two simple rules.

## 7. The tests, explained simply

| Test | What it proves | How to run it | You should see |
|---|---|---|---|
| Backend unit tests | Every calculation, every API rule, the AI agent's logic, the neural network's maths (its gradients match a slow numerical check), that the forecast beats the simple rules, and the Supabase move's SQL. Uses no real database, AI or cloud. | `.\.venv\Scripts\python.exe -m pytest` | `330 passed` |
| App checks | The Flutter code has no mistakes the analyzer can find. | in `C:\Flutter\petrolpump_flutter`: `flutter analyze` | `No issues found!` |
| App tests | Every screen, form and flow, including the forecast card on a small phone with large text. | in `C:\Flutter\petrolpump_flutter`: `flutter test` | `All tests passed!` (3 live tests are skipped) |
| Supabase check | Supabase is reachable, in the right time zone, locked, and the server's account works. | `.\.venv\Scripts\python.exe -m app.supabase --check` | the last line: `signs in and works.` |
| Forecast | The network learns and beats the simple rules on your data. | `.\.venv\Scripts\python.exe -m app.forecast` | the error table (Part 6, step 4) |
| The audit | An independent program recomputes the server's figures from the database and compares. | server running, then `.\.venv\Scripts\python.exe -m audit` | it writes `AUDIT_RESULTS.md`, whose first lines count the checks. `0 failed` is what matters: a warning is not a wrong figure. The last run (9 Dec) had 59 passed and 1 warning. |

### 7.1 The n8n end-to-end test (no money spent)

**What it proves:** the real n8n workflow, with the real server, database and Redis, handles four fills correctly. A stand-in replaces Claude, so it costs nothing:

1. Claude says "sale": the sale waits in Redis, then is saved with its payment, stock ledger row and tank drop.
2. Claude says "odd": the fill is flagged, no sale.
3. Claude decides nothing: the fill is flagged "ended without deciding".
4. Claude's service fails: the fill stays in the queue for later.

**How:**

1. Do Part 6 steps 3–5 first (a demo station with a password). Use a demo station: the test adds one sale to it.
2. Start the server (`start_server.bat`). The first time only, double-click `start_n8n.bat` once (it installs n8n and adds `AGENT_API_KEY` to `.env`), then restart the server.
3. Run (with your station number):

   ```
   .\.venv\Scripts\python.exe n8n\test_n8n_agent.py 1451
   ```

4. It asks for the station's password (typing is invisible).
5. **You should see** each check marked PASS, and a new `n8n\E2E_RESULTS.md`.

**If it says** `Other fills are waiting to be decided`: fills sent earlier (by Postman Test 51 or the pump simulator) are still in the queue, and the test won't decide them for you. Start the agent (`start_agent.bat`, needs `ANTHROPIC_API_KEY`), or decide them with its free test mode: `.\.venv\Scripts\python.exe -m agent --no-ai --once`. Then run the test again.

### 7.2 Postman Tests 51–53 (a fill becomes a sale)

Full steps are in `postman\MANUAL_TESTS.md`, section 16. In short:

- **Before:** start the agent (`start_agent.bat`; without an `ANTHROPIC_API_KEY`, run `.\.venv\Scripts\python.exe -m agent --no-ai --once` **after** Test 51). Send **Test 37** again (the device signs in) and save its token in `deviceToken`. Use the demo station and password from Part 6.
- **Test 51:** the device sends a finished fill of 25.4 L → `202 Accepted` with a `fillId`.
- **Test 52:** look at the decision → the sale is in `waitingSales` (it waits for the station's 10th sale), with `amount` = 25.4 × the price.
- **Test 53:** save it now with `.\.venv\Scripts\python.exe -m app.save_waiting_sales <station id>`, send Test 52 again (now in `fills`, `"decision":"saved"`), then today's sales: that grade went up by 25.4 L.

## 8. If something goes wrong

| You see | It means | Do this |
|---|---|---|
| `The server is running (port 8080). Close its window first` | The move won't run while sales can still be saved on your PC. | Close the server window, run `--move` again. |
| `... other PARCO program(s) are still connected` | The agent (or the audit) still uses your PC's database. | Close the agent window, run `--move` again. |
| `Could NOT connect` | A Supabase line in `.env` is wrong. | Compare host, user and password with Supabase's *Connect → Session pooler*. |
| `The Supabase project already has the PARCO tables` | The move was done already. It never copies twice, so newer records there are safe. | `--check` shows the state; `--fix` finishes the set-up. |
| `The server's account doesn't work yet: it couldn't sign in` | Supabase needs a minute to learn the new password. | Wait a minute, then `--check`. |
| `The Supabase database's time zone is ..., not Asia/Karachi` | Sales would land on the wrong day, so the server refuses. | `.\.venv\Scripts\python.exe -m app.supabase --fix` |
| The app can't reach the server, and `--check` can't connect | The free Supabase project is sleeping. | supabase.com → your project → **Restore project**. |
| The forecast card says `Needs 28 days of sales history` | That grade has too few days of sales. | Reload the demo data (Part 6). |
| The forecast's error is very big (e.g. 148%) | Old demo data with no recent sales. | Part 6. |
| `pgcrypto is on in Supabase, but not reachable` | Supabase changed how its extensions are set up. | Send me the message; nothing was copied. |

Every message above is safe to send me: none of them contains a password.
