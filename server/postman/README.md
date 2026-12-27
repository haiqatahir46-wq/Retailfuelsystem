# Testing the API with Postman

There are two ways to test:
- **By hand**, one request at a time: follow [MANUAL_TESTS.md](MANUAL_TESTS.md). It has 55 tests, each with the URL, the body, the expected status and an example reply. Tests 35–44 cover the gas station's device (the Arduino), Tests 45–50 the app's sign-in with a station's ID and password, and Tests 51–55 the AI sales agent.
- **Automatically**, all at once: import the collection below and run it.

These two files test every endpoint of the backend:

- `PARCO_Fuel_System_API.postman_collection.json`: 80 requests in 15 folders, with 161 automatic checks.
- `PARCO_Local.postman_environment.json`: the server address and the demo owner's email. The passwords are left empty: you fill them in (below).

The backend is the Python one in `C:\Flutter\petrolpump_flutter\backend`. The same API also runs on the old Dart server in this `server` folder.

Each request has a **Tests** tab that checks the reply: the status code, the fields, the figures, the error message. Some requests also save values for the ones after them, such as the login token and a station, tank and nozzle id.

## Before you start

1. **Start the server:** double-click `start_server.bat` in `C:\Flutter\petrolpump_flutter\backend`, and leave its window open.
2. **Load the demo data**, if it isn't loaded yet. From that folder, run `.\.venv\Scripts\python.exe -m app.migrate --seed`.

## In Postman

1. **Import:** click **Import** at the top left and drag both `.json` files from this folder in. You'll see the **PARCO Fuel System API** collection and the **PARCO Local** environment.
2. **Pick the environment:** in the top-right environment dropdown, choose **PARCO Local**.
3. **Fill in the two passwords** (they are not in these files):
   1. In **Environments → PARCO Local**, set `password` to the demo owner's password: the `Sign in as:` line at the top of `backend/seed/demo.sql`, which is kept on your PC only (not on GitHub).
   2. In the collection's **Variables** tab, set `stationPassword` to a station password you choose, at least 8 characters. Folders 12–14 give it to your first station.
   3. Press **Ctrl+S** after each.
4. **Run everything:**
   1. Hover over the collection, click **⋯**, then **Run collection**.
   2. Keep the order as it is.
   3. Click **Run PARCO Fuel System API**.
   4. Every check should be green, 161 passed. A red line names the request, the check and what came back instead.
   5. To test only the gas station's device: hover over the folder **12. Station device**, click **⋯**, then **Run folder**. It signs in by itself. The same works for **13. Station sign-in** and **14. AI sales agent**.
5. **Or try one request at a time:**
   1. Open **2. Sign in → Login (demo owner)** and click **Send**. This saves the token.
   2. Open any other request and click **Send**.
   3. The reply is at the bottom: the **Body** tab shows the JSON, and **Test Results** shows the checks.
   4. Requests after *Login* need it to have run first, and some also need *List my stations*, which saves the ids.

## What the folders test

| Folder | Checks |
|---|---|
| 1. Health | The server is up and reaches PostgreSQL and Redis. |
| 2. Sign in | A wrong password, missing fields, the token, and requests without a token. |
| 3. Stations | Your stations, another owner's (hidden), adding a station, editing its location. |
| 4. Sales | Today, weekly, monthly and yearly sales, and that the periods add up. |
| 5. Tanks | Levels make sense; a threshold can't exceed the tank or be 0. |
| 6. Nozzles | Statuses, and a live pump reading going through Redis. |
| 7. Purchase orders | An order too big for the tank is refused; a valid one gets a PO number. |
| 8. Vehicle log | Today's entries. |
| 9. Staff | Adding staff; the same CNIC twice is refused. |
| 10. Sign up | A new account, a duplicate email, a bad email, a short password. |
| 11. Security | Another owner's station is hidden; 5 wrong passwords lock an email (Redis). |
| 12. Station device | The Arduino signs in with the station's own ID and password, sends a pump reading (kept in Redis), and can't reach another station or the owner's pages. |
| 13. Station sign-in | The app's **Station ID** login: signing in with the station's own ID and password sees only that station, without the owner's email, and can't add stations, change the password or open staff. |
| 14. AI sales agent | The device sends a finished fill, which joins the AI sales agent's queue in Redis. Another station's nozzle and a fill of 0 litres are refused, and the owner (not the device) can read the agent's decisions. The agent itself need not run. |
| 15. Log out | The token stops working. |

## Afterwards

A run adds a 100 L order, a staff member called *Postman Tester*, a *Postman Test Station* and a `postman-…@example.com` account. Folders 12–14 also give your first station the password in `stationPassword`. Folder 14 queues a 0.25 L pump test; when the AI sales agent runs, it flags it rather than saving a sale.

To reset all of it, run this from `C:\Flutter\petrolpump_flutter\backend`: `.\.venv\Scripts\python.exe -m app.migrate --remove-demo --seed`.

To run the same tests from a terminal instead of Postman, from the project root, with the two passwords filled in:

```
npx newman run server/postman/PARCO_Fuel_System_API.postman_collection.json -e server/postman/PARCO_Local.postman_environment.json --env-var "password=<the demo password>" --env-var "stationPassword=<a station password>"
```
