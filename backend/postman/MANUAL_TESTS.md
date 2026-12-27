# Manual API tests in Postman

64 tests you type in by hand (Tests 24–26 were removed with staff), one request at a time. Every status code and error message below was checked against your server, using the Python backend:

- Tests 1–34 on 3 November 2026;
- the gas station device Tests 35–44 on 14 November 2026;
- the station sign-in Tests 45–50 on 20 November 2026;
- the AI sales agent Tests 51–55 on 24 November 2026 (with the agent's test mode, as no API key was set up);
- the two-step login Tests 56–61 and the secure tunnel Test 62 on 27 November 2026;
- the Logs tab's Save Log Tests 63–64 on 29 November 2026;
- the security Tests 65–67 on 9 December 2026.

The numbers in the examples (litres, ids, tokens, PO numbers) **will be different for you**: the demo data has random daily sales, and ids change every time it is reloaded. What must match is the **status code**, the **error messages** and the **shape** of the reply.

---

## Part A: get ready (once, about 5 minutes)

### A1. Start the server

1. Open the folder `C:\Flutter\petrolpump_flutter\backend`.
2. **Double-click `start_server.bat`.**
3. A window opens. Wait for `PARCO Fuel System API (Python) on http://localhost:8080`, and **leave that window open** while you test.

To check it's running, open `http://localhost:8080/health` in your browser. It should show `{"postgres":"ok","redis":"ok"}`.

### A2. Load fresh demo data (optional)

In a terminal:

```
cd C:\Flutter\petrolpump_flutter\backend
.\.venv\Scripts\python.exe -m app.migrate --remove-demo --seed
```

It should end with `Demo data ready. Sign in as …` and the demo login, which comes from `seed/demo.sql` (kept on your PC only, not on GitHub). This makes today's sales current and removes rows left by earlier tests. It also changes the ids, so save new ones in Test 6.

### A3. Make an environment in Postman

An environment holds values you'd otherwise paste into every request: the server address, your login token and a few ids.

1. In Postman's left sidebar, click **Environments**, then **+** (Create new environment).
2. Name it **PARCO Manual**.
3. Add these eleven rows in the **Variable** column. Only `baseUrl`, `demoPassword` and `stationPassword` get a value now:

   | Variable | Current value |
   |---|---|
   | `baseUrl` | `http://localhost:8080` |
   | `demoPassword` | the demo owner's password: the `Sign in as:` line at the top of `seed/demo.sql` on your PC |
   | `stationPassword` | a station password you choose, at least 8 characters (Test 35 sets it) |
   | `token` | *(leave empty)* |
   | `stationId` | *(leave empty)* |
   | `tankId` | *(leave empty)* |
   | `nozzleId` | *(leave empty)* |
   | `deviceToken` | *(leave empty; used in Tests 37–44)* |
   | `stationToken` | *(leave empty; used in Tests 46–50)* |
   | `testToken` | *(leave empty; used in Tests 56–61)* |
   | `ticket` | *(leave empty; used in Test 60)* |

4. Press **Ctrl+S** to save.
5. At the **top right** of Postman, open the environment dropdown and choose **PARCO Manual**.

### A4. How to send each request

Do this for every test:

1. Click **+** at the top to open a new request tab.
2. Choose the **method** in the dropdown left of the address box (GET, POST, PUT or PATCH).
3. Type the **URL** exactly as written, e.g. `{{baseUrl}}/health`. With the environment selected, `{{baseUrl}}` turns orange.
4. Open the **Authorization** tab:
   - For **Auth: none**, set Auth Type to **No Auth**.
   - For **Auth: token**, set Auth Type to **Bearer Token** and type `{{token}}` in the Token box.
   - For **Auth: device token**, set Auth Type to **Bearer Token** and type `{{deviceToken}}` in the Token box.
   - For **Auth: station token**, set Auth Type to **Bearer Token** and type `{{stationToken}}` in the Token box.
   - For **Auth: test token**, set Auth Type to **Bearer Token** and type `{{testToken}}` in the Token box.
5. **Body**, only when the test gives one: open the **Body** tab, choose **raw**, pick **JSON** in the blue dropdown on the right, and paste the body.
6. Click **Send**.
7. Compare the **status** (top right of the reply, e.g. `200 OK`) and the **JSON** below it with the test.

**How to save a value into a variable:**
1. In the reply, select the value without its quotes, e.g. the long token.
2. Right-click it, choose **Set: PARCO Manual**, then pick the variable (e.g. `token`).

Or go to **Environments → PARCO Manual**, paste the value into the **Current value** column, and press Ctrl+S.

---

## Part B: the tests

### 1. Server health

**Test 1: Health check**
- `GET {{baseUrl}}/health`, **Auth:** none
- **Expect:** `200 OK`
  ```json
  {"postgres":"ok","redis":"ok"}
  ```
- ✔ Both say `"ok"`. That means the server reached your PostgreSQL database and Redis Cloud.

### 2. Logging in

**Test 2: Wrong password is refused**
- `POST {{baseUrl}}/auth/login`, **Auth:** none
- **Body:**
  ```json
  {"email": "owner@parco.example", "password": "wrong-password"}
  ```
- **Expect:** `401 Unauthorized`
  ```json
  {"error":"Wrong email or password."}
  ```

**Test 3: Log in with the demo account**
- `POST {{baseUrl}}/auth/login`, **Auth:** none
- **Body:**
  ```json
  {"email": "owner@parco.example", "password": "{{demoPassword}}"}
  ```
- **Expect:** `200 OK`
  ```json
  {"token":"f56c74d6…1211",
   "owner":{"id":"14","name":"Demo Owner","email":"owner@parco.example"}}
  ```
- ✔ `token` is 64 letters/digits. ✔ The owner's email is `owner@parco.example`.
- ➜ **Save the token** (without quotes) into the `token` variable. Every test marked *Auth: token* uses it.

**Test 4: Who am I**
- `GET {{baseUrl}}/me`, **Auth:** token
- **Expect:** `200 OK`
  ```json
  {"id":"14","name":"Demo Owner","email":"owner@parco.example"}
  ```

**Test 5: No token means no access**
- `GET {{baseUrl}}/stations`, **Auth:** **none** (on purpose)
- **Expect:** `401 Unauthorized`
  ```json
  {"error":"Please sign in."}
  ```

### 3. Stations

**Test 6: List my stations**
- `GET {{baseUrl}}/stations`, **Auth:** token
- **Expect:** `200 OK`, a list of two stations, shortened here:
  ```json
  [{"id":"24","name":"Amir Filling, Pattoki","location":"Pattoki, Punjab","status":"active",
    "tanks":[{"id":"45","stationId":"24","fuelName":"Petrol","capacity":25000.0,"threshold":18000.0,
              "currentVolume":6927.52,"pendingLitres":2000.0}, …],
    "nozzles":[{"id":"133","pumpNumber":1,"nozzleNumber":1,"fuelName":"Petrol","litres":3302.73,
                "flowRate":0.0,"lastUpdated":"2026-11-03T20:06:07.380332Z","status":"dispensing"}, …]},
   {"id":"25","name":"Demo Station 2", …}]
  ```
- ✔ Two stations: **Amir Filling, Pattoki** and **Demo Station 2**. Each has `tanks` (Petrol, Diesel, Hi-Octane) and `nozzles`.
- ➜ **Save three ids from the first station:**
  - `stationId`: the station's `"id"` (e.g. `24`);
  - `tankId`: the first tank's `"id"`, the Petrol tank (e.g. `45`);
  - `nozzleId`: the first nozzle's `"id"` (e.g. `133`).

**Test 7: A station that isn't mine is hidden**
- `GET {{baseUrl}}/stations/999999/tanks`, **Auth:** token
- **Expect:** `404 Not Found`
  ```json
  {"error":"Station not found."}
  ```
- ✔ Another owner's station gets exactly the same reply, so nobody can see someone else's data.

### 4. Sales

**Test 8: Today**
- `GET {{baseUrl}}/stations/{{stationId}}/sales?period=today`, **Auth:** token
- **Expect:** `200 OK`, one row:
  ```json
  [{"label":"Today","petrolL":19613.51,"dieselL":9118.7,"octaneL":2996.96}]
  ```
- ✔ Note today's `petrolL`; Test 9 checks it.

**Test 9: Weekly**
- `GET {{baseUrl}}/stations/{{stationId}}/sales?period=weekly`, **Auth:** token
- **Expect:** `200 OK`, seven rows, `Day 1` to `Day 7`:
  ```json
  [{"label":"Day 1","petrolL":16875.38,"dieselL":9489.59,"octaneL":2800.03}, …,
   {"label":"Day 7","petrolL":19613.51,"dieselL":9118.7,"octaneL":2996.96}]
  ```
- ✔ **Day 7 is today**: its numbers equal Test 8's.

**Test 10: Monthly**
- `GET {{baseUrl}}/stations/{{stationId}}/sales?period=monthly`, **Auth:** token
- **Expect:** `200 OK`, four rows, `Week 1` to `Week 4`.
- ✔ `Week 4` is the last 7 days: its `petrolL` equals the seven Day rows of Test 9 added up.

**Test 11: Yearly**
- `GET {{baseUrl}}/stations/{{stationId}}/sales?period=yearly`, **Auth:** token
- **Expect:** `200 OK`, twelve rows, `Month 1` to `Month 12`.

**Test 12: Unknown period**
- `GET {{baseUrl}}/stations/{{stationId}}/sales?period=daily`, **Auth:** token
- **Expect:** `422 Unprocessable Entity`
  ```json
  {"error":"Unknown period \"daily\". Use one of: today, weekly, monthly, yearly."}
  ```

### 5. Tanks

**Test 13: List tanks**
- `GET {{baseUrl}}/stations/{{stationId}}/tanks`, **Auth:** token
- **Expect:** `200 OK`
  ```json
  [{"id":"45","stationId":"24","fuelName":"Petrol","capacity":25000.0,"threshold":18000.0,"currentVolume":6927.52,"pendingLitres":2000.0},
   {"id":"46","stationId":"24","fuelName":"Diesel","capacity":25000.0,"threshold":18000.0,"currentVolume":15878.23,"pendingLitres":0.0},
   {"id":"47","stationId":"24","fuelName":"Hi-Octane","capacity":25000.0,"threshold":18000.0,"currentVolume":21722.28,"pendingLitres":0.0}]
  ```
- ✔ Every `currentVolume` is between 0 and `capacity`. ✔ Petrol has `2000.0` litres already on order.

**Test 14: Threshold bigger than the tank is refused**
- `PUT {{baseUrl}}/tanks/{{tankId}}/threshold`, **Auth:** token
- **Body:**
  ```json
  {"litres": 30000}
  ```
- **Expect:** `422 Unprocessable Entity`
  ```json
  {"error":"Can't be more than the tank holds (25,000 L)."}
  ```

**Test 15: Set the threshold**
- `PUT {{baseUrl}}/tanks/{{tankId}}/threshold`, **Auth:** token
- **Body:**
  ```json
  {"litres": 18000}
  ```
- **Expect:** `200 OK`, the tank with its new threshold:
  ```json
  {"id":"45","stationId":"24","fuelName":"Petrol","capacity":25000.0,"threshold":18000.0,"currentVolume":6927.52,"pendingLitres":2000.0}
  ```
- ✔ `"threshold":18000.0`. 18,000 L is the demo's own value, so this changes nothing. Try `5000` too, then run Test 13 to see it saved.

### 6. Nozzles and live pump readings (Redis)

**Test 16: List nozzles**
- `GET {{baseUrl}}/stations/{{stationId}}/nozzles`, **Auth:** token
- **Expect:** `200 OK`, a list of 12 nozzles for Amir Filling:
  ```json
  [{"id":"133","pumpNumber":1,"nozzleNumber":1,"fuelName":"Petrol","litres":3302.73,"flowRate":0.0,
    "lastUpdated":"2026-11-03T20:06:07.380332Z","status":"dispensing"}, …]
  ```
- ✔ Every `status` is `dispensing`, `idle` or `fault`.

**Test 17: Send a live pump reading**
- `PUT {{baseUrl}}/nozzles/{{nozzleId}}/live`, **Auth:** token
- **Body:**
  ```json
  {"status": "dispensing", "litres": 42.5, "flowRate": 38}
  ```
- **Expect:** `204 No Content`, with an empty body. That's correct.

**Test 18: The reading shows on the nozzle**
- Send **Test 16** again.
- **Expect:** `200 OK`, and the first nozzle now reads:
  ```json
  {"id":"133","pumpNumber":1,"nozzleNumber":1,"fuelName":"Petrol","litres":42.5,"flowRate":38.0,
   "lastUpdated":"2026-11-03T20:07:49.090370Z","status":"dispensing"}
  ```
- ✔ `"litres":42.5` and `"flowRate":38.0`. This came from **Redis**. After 5 minutes it expires and the nozzle shows its stored values again.

### 7. Purchase orders (reorders)

**Test 19: List orders**
- `GET {{baseUrl}}/stations/{{stationId}}/purchase-orders`, **Auth:** token
- **Expect:** `200 OK`, newest first:
  ```json
  [{"poNumber":"PO-2026-0054","date":"2026-11-03T18:06:07.380332Z","fuelName":"Petrol","tankId":"45",
    "litres":2000.0,"vehicle":"carriage","status":"pending"},
   {"poNumber":"PO-2026-0056", …,"status":"delivered"}, …]
  ```

**Test 20: An order too big for the tank is refused**
- `POST {{baseUrl}}/stations/{{stationId}}/purchase-orders`, **Auth:** token
- **Body:** use your own `tankId` value. The `{{tankId}}` variable also works inside the body:
  ```json
  {"tankId": "{{tankId}}", "litres": 1000000}
  ```
- **Expect:** `422 Unprocessable Entity`
  ```json
  {"error":"Only 16,072 L of space left (2,000 L already on order)."}
  ```
- ✔ The room the server allows is the space left in the tank minus what's already on order. Your figure will differ.

**Test 21: Place a small order**
- `POST {{baseUrl}}/stations/{{stationId}}/purchase-orders`, **Auth:** token
- **Body:**
  ```json
  {"tankId": "{{tankId}}", "litres": 100}
  ```
- **Expect:** `201 Created`
  ```json
  {"poNumber":"PO-2026-0061","date":"2026-11-03T20:07:51.211614Z","fuelName":"Petrol","tankId":"45",
   "litres":100.0,"vehicle":"carriage","status":"pending"}
  ```
- ✔ A new `PO-<year>-<number>` with status `pending`.

**Test 22: The new order is first in the list**
- Send **Test 19** again.
- ✔ The first order is the one from Test 21 (same `poNumber`). ✔ Run **Test 13** too: Petrol's `pendingLitres` went up by 100.

### 8. Vehicle log

**Test 23: Today's vehicle log**
- `GET {{baseUrl}}/stations/{{stationId}}/vehicle-logs`, **Auth:** token
- **Expect:** `200 OK`
  ```json
  [{"id":"66","vehicle":"carriage","fuelType":"Hi-Octane","litres":null,"status":"pending",
    "loggedAt":"2026-11-03T20:06:07.380332Z","nozzleId":"143","plateNumber":"LEA-1222"},
   {"id":"64","vehicle":"carriage","fuelType":"Diesel","litres":1500.0,"status":"completed", …}, …]
  ```
- ✔ `completed` entries have litres; `pending` ones have `null`.

### 9. Staff (removed)

Staff isn't part of the project (9 Dec 2026), so Tests 24–26 were removed. The other tests keep their numbers.

### 10. Adding and editing a station

**Test 27: Nozzles without a tank are refused**
- `POST {{baseUrl}}/stations`, **Auth:** token
- **Body:**
  ```json
  {"name": "My Test Station", "nozzleCounts": {"Petrol": 2}, "capacities": {}}
  ```
- **Expect:** `422 Unprocessable Entity`
  ```json
  {"error":"Give Petrol a tank capacity, since it has nozzles."}
  ```

**Test 28: Add a station**
- `POST {{baseUrl}}/stations`, **Auth:** token
- **Body:**
  ```json
  {
    "name": "My Test Station",
    "location": "Lahore",
    "nozzleCounts": {"Petrol": 2, "Diesel": 1},
    "capacities": {"Petrol": 20000, "Diesel": 15000}
  }
  ```
- **Expect:** `201 Created`
  ```json
  {"id":"26","name":"My Test Station","location":"Lahore","status":"active",
   "tanks":[{"id":"51","fuelName":"Petrol","capacity":20000.0,"threshold":5000.0,"currentVolume":0.0, …},
            {"id":"52","fuelName":"Diesel","capacity":15000.0,"threshold":3750.0,"currentVolume":0.0, …}],
   "nozzles":[{"pumpNumber":1,"nozzleNumber":1,"fuelName":"Petrol","status":"idle", …},
              {"pumpNumber":1,"nozzleNumber":2,"fuelName":"Petrol","status":"idle", …},
              {"pumpNumber":2,"nozzleNumber":1,"fuelName":"Diesel","status":"idle", …}]}
  ```
- ✔ 2 tanks, each with a threshold of a quarter of its capacity, and starting empty (`0.0`). ✔ 3 idle nozzles.
- ➜ Note this new station's `"id"` (e.g. `26`) for Test 29.

**Test 29: Change the station's location**
- `PATCH {{baseUrl}}/stations/26`, **Auth:** token. Put your id from Test 28 instead of `26`.
- **Body:**
  ```json
  {"location": "Main GT Road, Lahore"}
  ```
- **Expect:** `200 OK`
- ✔ `"location":"Main GT Road, Lahore"`. ✔ `"name"` is still `"My Test Station"`.

### 11. Signing up

**Test 30: Create a new account**
- `POST {{baseUrl}}/auth/signup`, **Auth:** none
- **Body:**
  ```json
  {"email": "postman-test1@example.com", "password": "test1234", "stationName": "My New Station", "stationCount": 2}
  ```
- **Expect:** `201 Created`
  ```json
  {"token":"b505995e…12ba","owner":{"id":"15","name":"postman-test1","email":"postman-test1@example.com"}}
  ```
- Use an email starting with `postman-` and ending in `@example.com`. The reset command (Part C) deletes those accounts.

**Test 31: The same email twice is refused**
- Send **Test 30** again.
- **Expect:** `409 Conflict`
  ```json
  {"error":"An account with this email already exists."}
  ```

### 12. Security: wrong-password lockout (Redis)

**Test 32: Five wrong passwords lock the email**
- `POST {{baseUrl}}/auth/login`, **Auth:** none
- **Body:**
  ```json
  {"email": "lockout-test@example.com", "password": "wrong"}
  ```
- Click **Send six times**:
  - sends 1 to 5: `401 Unauthorized`, `{"error":"Wrong email or password."}`
  - send 6: `429 Too Many Requests`
    ```json
    {"error":"Too many wrong passwords. Try again in 15 minutes."}
    ```
- ✔ The lock lasts 15 minutes. To repeat this test sooner, change the email.

### 13. Logging out

**Test 33: Log out**
- `POST {{baseUrl}}/auth/logout`, **Auth:** token
- **Expect:** `204 No Content`, with an empty body.

**Test 34: The old token stops working**
- Send **Test 4** again.
- **Expect:** `401 Unauthorized`
  ```json
  {"error":"Your session has expired. Please sign in again."}
  ```
- ✔ To keep testing, run **Test 3** again and save the new token.

### 14. Gas station device (the Arduino)

These are the requests the station's Arduino (ESP32) sends: it signs in with the **station's own ID and password**, then sends pump readings, which the backend keeps in Redis.

➜ **First:** Test 33 logged you out, so send **Test 3** again and save the new token.

**Test 35: The owner sets the station's password**
- `PUT {{baseUrl}}/stations/{{stationId}}/device-password`, **Auth:** token
- **Body:**
  ```json
  {"password": "{{stationPassword}}"}
  ```
- **Expect:** `204 No Content`, with an empty body.
- ✔ A password shorter than 8 characters gets `422` `{"error":"A station password must be at least 8 characters."}`

**Test 36: The device signs in with a wrong password**
- `POST {{baseUrl}}/device/login`, **Auth:** none
- **Body:**
  ```json
  {"stationId": "{{stationId}}", "password": "wrong-password"}
  ```
- **Expect:** `401 Unauthorized`
  ```json
  {"error":"Wrong station ID or password."}
  ```

**Test 37: The device signs in**
- `POST {{baseUrl}}/device/login`, **Auth:** none
- **Body:**
  ```json
  {"stationId": "{{stationId}}", "password": "{{stationPassword}}"}
  ```
- **Expect:** `200 OK`
  ```json
  {"token":"28815c38…","station":{"id":"34","name":"Amir Filling, Pattoki"}}
  ```
- ➜ **Save the token** into the `deviceToken` variable (not `token`). It belongs to the station, not the owner.

**Test 38: The device lists its nozzles**
- `GET {{baseUrl}}/device/nozzles`, **Auth:** device token
- **Expect:** `200 OK`, the station's 12 nozzles, the same list as Test 16.

**Test 39: The device sends a pump reading**
- `PUT {{baseUrl}}/nozzles/{{nozzleId}}/live`, **Auth:** device token
- **Body:**
  ```json
  {"status": "dispensing", "litres": 12.5, "flowRate": 32.4}
  ```
- **Expect:** `204 No Content`, with an empty body. The reading is now in **Redis** for 5 minutes.

**Test 40: The owner sees the reading**
- Send **Test 16** again (Auth: token).
- ✔ The first nozzle now shows `"litres":12.5` and `"flowRate":32.4`. This is the same list the app's Nozzles tab reads.

**Test 41: Another station's nozzle is refused**
- In Test 6's reply, find the second station (**Demo Station 2**) and its first nozzle's `"id"` (e.g. `191`).
- `PUT {{baseUrl}}/nozzles/191/live`, **Auth:** device token. Use your id instead of `191`.
- **Body:** the same as Test 39.
- **Expect:** `404 Not Found`
  ```json
  {"error":"Nozzle not found."}
  ```
- ✔ A station's device can only report its own station's nozzles.

**Test 42: The device can't open the owner's pages**
- `GET {{baseUrl}}/stations`, **Auth:** device token
- **Expect:** `401 Unauthorized`
  ```json
  {"error":"Your session has expired. Please sign in again."}
  ```

**Test 43: The device logs out**
- `POST {{baseUrl}}/device/logout`, **Auth:** device token
- **Expect:** `204 No Content`, with an empty body.

**Test 44: The device token stops working**
- Send **Test 38** again.
- **Expect:** `401 Unauthorized`
  ```json
  {"error":"Your session has expired. Please sign in again."}
  ```

### 15. Station sign-in (the app's **Station ID** login)

The same station ID and password also sign **people** in to the app: on the login screen, choose **Station ID**. That sign-in sees **only that station**, and can't do the owner's jobs.

➜ **First:** Test 35 must have set the station's password (`{{stationPassword}}`).

**Test 45: A wrong station password is refused**
- `POST {{baseUrl}}/auth/station-login`, **Auth:** none
- **Body:**
  ```json
  {"stationId": "{{stationId}}", "password": "wrong-password"}
  ```
- **Expect:** `401 Unauthorized`
  ```json
  {"error":"Wrong station ID or password."}
  ```

**Test 46: Sign in with the station's ID and password**
- `POST {{baseUrl}}/auth/station-login`, **Auth:** none
- **Body:**
  ```json
  {"stationId": "{{stationId}}", "password": "{{stationPassword}}"}
  ```
- **Expect:** `200 OK`
  ```json
  {"token":"9c1e…","owner":{"id":"20","name":"Demo Owner","email":""},
   "station":{"id":"34","name":"Amir Filling, Pattoki"}}
  ```
- ✔ `"email"` is empty: the owner's email isn't shown to the station.
- ➜ **Save the token** into the `stationToken` variable (not `token`).

**Test 47: It sees only its own station**
- `GET {{baseUrl}}/stations`, **Auth:** station token
- **Expect:** `200 OK`, a list with **one** station: **Amir Filling, Pattoki**. (With the owner's token, Test 6 lists all of them.)

**Test 48: Another station is hidden**
- `GET {{baseUrl}}/stations/35/tanks`, **Auth:** station token. Use your second station's id from Test 6 instead of `35`.
- **Expect:** `404 Not Found`
  ```json
  {"error":"Station not found."}
  ```

**Test 49: It can't do the owner's jobs**
- `PUT {{baseUrl}}/stations/{{stationId}}/device-password`, **Auth:** station token
- **Body:**
  ```json
  {"password": "hijacked-pass"}
  ```
- **Expect:** `403 Forbidden`
  ```json
  {"error":"Only the owner can do this. Sign in with the owner's email and password."}
  ```
- ✔ The same `403` comes back for adding a station.

**Test 50: The station signs out**
- `POST {{baseUrl}}/auth/logout`, **Auth:** station token
- **Expect:** `204 No Content`, with an empty body.
- ✔ Send **Test 47** again: now `401` *Your session has expired. Please sign in again.*

### 16. AI sales agent (a finished fill becomes a sale)

When a pump finishes a fill, the device sends it to the backend. It waits in Redis until the **AI sales agent** (Claude) finds its product and decides whether it is a real sale. An accepted sale then waits in Redis with the station's others, and when the station has **10**, all 10 become sales in PostgreSQL together. Test 53 saves it sooner, with one command.

➜ **First:**
1. Start the agent: in `C:\Flutter\petrolpump_flutter\backend`, **double-click `start_agent.bat`** and leave its window open next to the server's. It needs `ANTHROPIC_API_KEY=...` in `.env`. Without a key, run this in a terminal **after** Test 51 instead: `.\.venv\Scripts\python.exe -m agent --no-ai --once` (a test mode without AI).
2. Test 43 signed the device out, so send **Test 37** again and save its token into `deviceToken`.

In each test below, the **Body** block is what you type in. The **Expect** block is what comes back; don't paste it anywhere.

**Test 51: The device sends a finished fill**
- `POST {{baseUrl}}/nozzles/{{nozzleId}}/fills`, **Auth:** device token
- **Body** (type this in):
  ```json
  {"litres": 25.4}
  ```
- **Expect** (comes back): `202 Accepted`
  ```json
  {"fillId":"1795342742417-0","status":"waiting for the AI sales agent"}
  ```
- ✔ Within a few seconds, the agent's window shows its decision, e.g. `Petrol | Petrol: an ordinary car fill. -> accepted as a sale, Rs 1,270.00; waiting in Redis (1 of 10)`.

**Test 52: See the agent's decision**
- `GET {{baseUrl}}/stations/{{stationId}}/fills`, **Auth:** token
- **Expect** (comes back): `200 OK`. The sale is in `waitingSales` (oldest first), not yet in `fills` (the decisions saved in PostgreSQL, newest first):
  ```json
  {"agentRunning":true,"fills":[],
   "waitingSales":[{"fillId":"1795342742417-0","nozzleId":"179","pumpNumber":1,"nozzleNumber":1,
   "product":"Petrol","litres":25.4,"pricePerLitre":50.0,"amount":1270.0,
   "endedAt":"2026-11-22T10:19:00.522126Z","reason":"Petrol: an ordinary car fill.",
   "decidedBy":"claude-opus-5-5","decidedAt":"2026-11-22T10:19:07.381002Z"}],"batchSize":10}
  ```
- ✔ `"product"` is the fuel in that nozzle's tank, found by the agent from the records.
- ✔ `"amount"` = litres × that fuel's price (25.4 × Rs 50 = 1,270 for Petrol).
- ✔ `"decidedBy"` is the Claude model, or `rules (no AI)` in the test mode.
- ✔ `"agentRunning"` is `false` when the agent isn't running.
- `fills` may already list older decisions; a flagged fill goes straight there.

**Test 53: Save it now, and today's sales go up**
- In a terminal in `C:\Flutter\petrolpump_flutter\backend`: `.\.venv\Scripts\python.exe -m app.save_waiting_sales <your stationId>`. It answers e.g. `Station 34: 1 sale(s) waiting, 25.40 L, Rs 1,270.00` and `saved to PostgreSQL: 1 as sales`. (Without this, the sale is saved with the station's 10th.)
- Send **Test 52** again: `waitingSales` is `[]`, and `fills` starts with this fill, `"decision":"saved"` and its `"saleId"`.
- `GET {{baseUrl}}/stations/{{stationId}}/sales?period=today`, **Auth:** token
- **Expect:** `200 OK`. Compare with **Test 8**: that product's litres went up by 25.4 and its revenue by Rs 1,270.

**Test 54: Another station's nozzle is refused**
- `POST {{baseUrl}}/nozzles/191/fills`, **Auth:** device token. Use the nozzle id from **Test 41** instead of `191`.
- **Body** (type this in):
  ```json
  {"litres": 5}
  ```
- **Expect** (comes back): `404 Not Found`
  ```json
  {"error":"Nozzle not found."}
  ```

**Test 55: A fill of 0 litres is refused**
- `POST {{baseUrl}}/nozzles/{{nozzleId}}/fills`, **Auth:** device token
- **Body** (type this in):
  ```json
  {"litres": 0}
  ```
- **Expect** (comes back): `422 Unprocessable Entity`
  ```json
  {"error":"\"litres\" must be more than 0."}
  ```

### 17. Two-step login (signing in from another country)

With two-step login on, the right password alone gives **no token**. The owner also types the 6-digit code from an authenticator app on their phone. These tests use the **Test 30 account**, so the demo owner signs in as before.

➜ **First:**
1. Install **Google Authenticator** (or any authenticator app) on your phone.
2. Sign in as the Test 30 account: `POST {{baseUrl}}/auth/login`, **Auth:** none, **Body:** `{"email": "postman-test1@example.com", "password": "test1234"}`. Save the token into the `testToken` variable.

A code changes every 30 seconds. When a test says *the code your app shows*, type the 6 digits the app shows **now**.

**Test 56: Start turning two-step login on**
- `POST {{baseUrl}}/auth/two-step/setup`, **Auth:** test token, no body
- **Expect:** `200 OK`
  ```json
  {"secret":"X4MB…","otpauthUri":"otpauth://totp/PARCO%20Fuel%20System%3Apostman-test1%40example.com?secret=X4MB…&issuer=PARCO%20Fuel%20System&algorithm=SHA1&digits=6&period=30"}
  ```
- ➜ In the app on your phone: **+** → **Enter a setup key**. Account: `PARCO test`. Key: the `secret` (without quotes). Type: **Time based**. Tap **Add**. The app now shows a 6-digit code for it.

**Test 57: A wrong code doesn't turn it on**
- `POST {{baseUrl}}/auth/two-step/enable`, **Auth:** test token
- **Body:**
  ```json
  {"code": "000000"}
  ```
- **Expect:** `422 Unprocessable Entity`
  ```json
  {"error":"That code doesn't match. Check your phone's time is right, then type the newest code."}
  ```

**Test 58: Turn it on with the code from your phone**
- `POST {{baseUrl}}/auth/two-step/enable`, **Auth:** test token
- **Body:** the code your app shows, e.g.
  ```json
  {"code": "492039"}
  ```
- **Expect:** `200 OK`
  ```json
  {"twoStep":true}
  ```
- ✔ `GET {{baseUrl}}/me` with the test token now shows `"twoStep":true`.

**Test 59: The password alone gives no token now**
- `POST {{baseUrl}}/auth/login`, **Auth:** none
- **Body:**
  ```json
  {"email": "postman-test1@example.com", "password": "test1234"}
  ```
- **Expect:** `200 OK`, with a **ticket** and **no token**
  ```json
  {"twoStepRequired":true,"ticket":"d49f…"}
  ```
- ➜ Save the ticket into the `ticket` variable. It lasts 5 minutes.

**Test 60: The code finishes the sign-in**
- `POST {{baseUrl}}/auth/login/two-step`, **Auth:** none
- **Body**, first with a wrong code:
  ```json
  {"ticket": "{{ticket}}", "code": "000000"}
  ```
- **Expect:** `401 Unauthorized`
  ```json
  {"error":"Wrong code. Type the 6-digit code your authenticator app shows now."}
  ```
- Now change the code to the one your app shows, and send again.
- **Expect:** `200 OK`
  ```json
  {"token":"e7d4…","owner":{"id":"21","name":"postman-test1","email":"postman-test1@example.com"}}
  ```
- ➜ Save the token into `testToken`.
- ✔ Send it once more: `401` *This sign-in has expired. Enter your email and password again.* A ticket works once.

**Test 61: Turn it off**
- `POST {{baseUrl}}/auth/two-step/disable`, **Auth:** test token
- **Body**, first with a wrong password:
  ```json
  {"password": "wrong-pass", "code": "000000"}
  ```
- **Expect:** `401 Unauthorized`
  ```json
  {"error":"Wrong password."}
  ```
- Now send the right password and the code your app shows:
  ```json
  {"password": "test1234", "code": "492039"}
  ```
- **Expect:** `200 OK`
  ```json
  {"twoStep":false}
  ```
- ✔ Test 59 again now gives a token straight away. You can delete *PARCO test* from the phone app.

### 18. Through the secure tunnel (optional)

This shows the server working over **https** from the internet, the way an owner in another country reaches it.

➜ **First:** double-click `start_tunnel.bat` in `C:\Flutter\petrolpump_flutter\backend` (the server must be running). Wait for an address like `https://word-word-word-word.trycloudflare.com`.

**Test 62: The server answers over https, but not the AI agent's routes**
- `GET https://word-word-word-word.trycloudflare.com/health` (your address), **Auth:** none
- **Expect:** `200 OK`
  ```json
  {"postgres":"ok","redis":"ok"}
  ```
- Then `POST https://word-word-word-word.trycloudflare.com/agent/fills/claim`, **Auth:** none
- **Expect:** `404 Not Found`
  ```json
  {"error":"Not found."}
  ```
- ✔ The n8n agent's routes can't be reached through the tunnel, only from this PC.
- To run any other test through the tunnel, set `baseUrl` to your https address. Set it back to `http://localhost:8080` afterwards.

### 19. The Logs tab's Save Log (vehicle log)

The app's **Logs** tab saves a vehicle log entry: which vehicle (Self or Carriage), the fuel, the pump nozzle and the litres. The server works out the amount itself.

➜ **First:** `token` is the demo owner's (Test 3), and `nozzleId` is a Petrol nozzle of your first station (Test 16).

**Test 63: Save a log entry**
- `POST {{baseUrl}}/stations/{{stationId}}/vehicle-logs`, **Auth:** token
- **Body:**
  ```json
  {"vehicle": "self", "fuelType": "Petrol", "nozzleId": "{{nozzleId}}", "litres": 25.4, "status": "completed"}
  ```
- **Expect:** `201 Created`
  ```json
  {"id":"412","vehicle":"self","fuelType":"Petrol","litres":25.4,"amount":1270.0,"status":"completed",
   "loggedAt":"2026-11-29T06:12:40.512301Z","nozzleId":"179","plateNumber":null}
  ```
- ✔ `"amount"` = 25.4 L × Rs 50, worked out by the server (an `"amount"` you send is ignored).
- ✔ `GET {{baseUrl}}/stations/{{stationId}}/vehicle-logs` now lists it first.

**Test 64: The nozzle must pump that fuel**
- Send **Test 63** again with `"fuelType": "Diesel"`.
- **Expect:** `422 Unprocessable Entity`
  ```json
  {"error":"That nozzle pumps Petrol, not Diesel."}
  ```
- ✔ Another station's nozzle (Test 41's id) gives `404` *Nozzle not found.*, and `"litres": 0` gives `422` *"litres" must be more than 0.*

### 20. Security for real owners

From 9 December a stranger who knows an owner's email can't lock the owner out: 5 wrong passwords lock that email **only from the network they came from**. Through the secure tunnel the server learns the visitor's network from Cloudflare's `CF-Connecting-IP` header, and it believes that header only from this PC. So, from Postman on this PC, adding that header pretends a request came from another network.

**Test 65: A short password is refused at sign-up**
- `POST {{baseUrl}}/auth/signup`, **Auth:** none
- **Body:**
  ```json
  {"email": "postman-short@example.com", "password": "short12", "stationName": "X", "stationCount": 1}
  ```
- **Expect:** `422 Unprocessable Entity`
  ```json
  {"error":"Password must be at least 8 characters."}
  ```

**Test 66: A stranger's wrong passwords don't lock you out**
- `POST {{baseUrl}}/auth/login`, **Auth:** none
- **Headers** tab: add `CF-Connecting-IP` with the value `203.0.113.5` (a "stranger's" network).
- **Body**, a wrong password, sent **6 times**:
  ```json
  {"email": "postman-test1@example.com", "password": "wrong-pass"}
  ```
- **Expect:** `401` five times, then `429 Too Many Requests`
  ```json
  {"error":"Too many wrong passwords. Try again in 15 minutes."}
  ```
- Change the password to `test1234` and send again, still with the header: **`429`**. The stranger's network stays locked even with the right password.
- Now **untick** the `CF-Connecting-IP` header (your own network) and send the right password again.
- **Expect:** `200 OK` with a token (or, if two-step login is on for this account, a `ticket`). ✔ The owner still gets in from their own network.
- The stranger's lock ends by itself after 15 minutes.

**Test 67: Staff is gone**
- `GET {{baseUrl}}/staff`, **Auth:** token
- **Expect:** `404 Not Found`
  ```json
  {"error":"Not found."}
  ```
- ✔ Staff isn't part of the project any more (9 December).

---

## Part C: afterwards

These tests add a 100 L order, *My Test Station*, the account `postman-test1@example.com`, the 25.4 L sale of Test 51 and the log entry of Test 63. Test 35 gives your first station the password in `stationPassword`. You can change it any time from `C:\Flutter\petrolpump_flutter\backend` with `.\.venv\Scripts\python.exe -m app.station_password <station id>`.

To reset everything to fresh demo data, run this:

```
cd C:\Flutter\petrolpump_flutter\backend
.\.venv\Scripts\python.exe -m app.migrate --remove-demo --seed
```

Your own Gmail account is not touched. Reloading changes the ids, so repeat Test 3 and Test 6 to save new values.

## Results checklist

| # | Test | Expected | ✔ |
|---|---|---|---|
| 1 | Health | 200 | |
| 2 | Wrong password | 401 | |
| 3 | Login | 200 | |
| 4 | Who am I | 200 | |
| 5 | No token | 401 | |
| 6 | List stations | 200 | |
| 7 | Not my station | 404 | |
| 8 | Sales today | 200 | |
| 9 | Sales weekly | 200 | |
| 10 | Sales monthly | 200 | |
| 11 | Sales yearly | 200 | |
| 12 | Unknown period | 422 | |
| 13 | List tanks | 200 | |
| 14 | Threshold too big | 422 | |
| 15 | Set threshold | 200 | |
| 16 | List nozzles | 200 | |
| 17 | Live reading | 204 | |
| 18 | Reading shows | 200 | |
| 19 | List orders | 200 | |
| 20 | Order too big | 422 | |
| 21 | Place order | 201 | |
| 22 | Order listed first | 200 | |
| 23 | Vehicle log | 200 | |
| 27 | Station without tank | 422 | |
| 28 | Add station | 201 | |
| 29 | Edit location | 200 | |
| 30 | Sign up | 201 | |
| 31 | Same email | 409 | |
| 32 | Lockout (6th try) | 429 | |
| 33 | Log out | 204 | |
| 34 | Old token | 401 | |
| 35 | Set station password | 204 | |
| 36 | Device: wrong password | 401 | |
| 37 | Device signs in | 200 | |
| 38 | Device: its nozzles | 200 | |
| 39 | Device: send reading | 204 | |
| 40 | Owner sees reading | 200 | |
| 41 | Other station's nozzle | 404 | |
| 42 | Device: owner pages | 401 | |
| 43 | Device logs out | 204 | |
| 44 | Device: old token | 401 | |
| 45 | Station sign-in: wrong password | 401 | |
| 46 | Station sign-in | 200 | |
| 47 | Station: only its station | 200 | |
| 48 | Station: another station | 404 | |
| 49 | Station: owner's job | 403 | |
| 50 | Station signs out | 204 | |
| 51 | Device sends a finished fill | 202 | |
| 52 | Agent's decision | 200 | |
| 53 | Today's sales went up | 200 | |
| 54 | Fill: other station's nozzle | 404 | |
| 55 | Fill of 0 litres | 422 | |
| 56 | Two-step: start | 200 | |
| 57 | Two-step: wrong code | 422 | |
| 58 | Two-step: turn on | 200 | |
| 59 | Password alone: ticket, no token | 200 | |
| 60 | Code finishes sign-in (wrong, then right) | 401, 200 | |
| 61 | Two-step: turn off (wrong password, then right) | 401, 200 | |
| 62 | Through the tunnel: health, agent route | 200, 404 | |
| 63 | Save a log entry | 201 | |
| 64 | Log: nozzle pumps another fuel | 422 | |
| 65 | Short password at sign-up | 422 | |
| 66 | Stranger's network locked, yours not | 401 x5, 429, 429, 200 | |
| 67 | Staff is gone | 404 | |

## If something doesn't match

| You see | Why | Fix |
|---|---|---|
| *Could not send request* / `ECONNREFUSED` | The server isn't running | Part A1: double-click `start_server.bat` and leave its window open |
| `401` *Wrong station ID or password.* on Test 37 | The station has no password yet, or a different one | Run Test 35 first |
| `401` on Tests 38–43 | The `deviceToken` variable is empty or old | Run Test 37 again and save its token into `deviceToken` |
| `429` on Test 36, 37, 45 or 46 | 5 wrong station passwords (from the device or the app) locked that station's sign-in | Wait 15 minutes |
| `401` on Tests 47–50 | The `stationToken` variable is empty or old | Run Test 46 again and save its token into `stationToken` |
| `401` on Test 51, 54 or 55 | The device was signed out in Test 43 | Run Test 37 again and save its token into `deviceToken` |
| Test 51's fill in neither `"fills"` nor `"waitingSales"` on Test 52 | The agent isn't running, or hasn't decided yet | Start `start_agent.bat` (or run the `--no-ai --once` command), wait a few seconds, and send Test 52 again |
| The agent's window says it *needs an Anthropic API key* | `ANTHROPIC_API_KEY` isn't in `.env` | Add your key to `.env` and start the agent again, or use the test mode: `.\.venv\Scripts\python.exe -m agent --no-ai --once` |
| `"decision": "flagged"` on Test 52 | Claude found something odd about the fill; `"reason"` says what | Nothing is wrong: checking fills is the agent's job. An ordinary fill like 25.4 L is saved |
| `422` on Test 58, or `401` *Wrong code* on Test 60 or 61 with the app's code | The code changed while you typed, or the phone's clock is off | Type the newest code; set the phone's time to automatic |
| `401` *This sign-in has expired…* on Test 60 | The ticket is older than 5 minutes, or was already used | Send Test 59 again and save the new ticket |
| `200` with `"twoStepRequired"` on Test 3 for the Test 30 account | Two-step login was left on | Finish Test 61, or run `.\.venv\Scripts\python.exe -m app.two_step_reset postman-test1@example.com` |
| `409` on Test 56 | Two-step login is already on | Run Test 61 first |
| Test 62 fails to connect, or `530` | The tunnel isn't running yet, or its address changed | Leave `start_tunnel.bat` open; it gets a new address each time it starts |
| `{{baseUrl}}` shows red, or the URL looks wrong | No environment selected | Pick **PARCO Manual** at the top right (A3) |
| `401` *Please sign in.* | No token sent | Authorization tab: **Bearer Token**, `{{token}}`; check the `token` variable isn't empty |
| `401` *Your session has expired…* | You logged out, or the token is old | Run Test 3 again and save the new token |
| `404` *Station not found.* on a test that should work | `stationId` is old (ids change when demo data is reloaded) | Run Test 6 again and save new ids |
| `409` on Test 30 the first time | You ran it before | Change the email number, or reset (Part C) |
| `429` on the first try of Test 32 | That email is still locked (15 minutes) | Use another email, e.g. `lockout-test2@example.com` |
| `400` *The request body is not valid JSON.* | The body was sent as form-data, or has a typo (a missing quote or comma) | Body tab: **raw**, then **JSON**; paste the body exactly as shown |
| `422` *"litres" must be a number.* or *"phone" is required.* | A field name is misspelled in the body (e.g. `liters` instead of `litres`) | Paste the body exactly as shown; field names are case-sensitive |
| Today's sales are all `0` | The demo data is from an earlier day | Reload it (A2) |
