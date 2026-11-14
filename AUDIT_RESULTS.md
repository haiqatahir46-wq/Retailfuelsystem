# Audit results

Written by `python -m audit`; see AUDIT_REPORT.md for what these mean.

- Run at 13 Nov 2026 21:20 station time (Asia/Karachi) against http://localhost:8080.
- PostgreSQL 18.6, database fuelmanagementsystemdb; Redis 8.6.2.
- Data audited: 7,300 sales, 7,300 payments, 2,184 deliveries, 9,486 stock-ledger rows, 8 tanks, 23 nozzles, 60 shifts, 9 purchase orders, 8 stations.
- **56 passed, 0 failed, 1 warnings, 0 for information.**

PASS: correct. FAIL: wrong (a bug or bad data). WARN: not a calculation error, but worth fixing or knowing. INFO: a figure for reference.

## A. Data integrity: every table, checked against the others

| # | Check | Result | Details |
|---|---|---|---|
| A1 | Every sale's total = litres x price per litre, to the paisa | **PASS** | 7,300 sales recomputed in Python; 0 differ. |
| A2 | Every sale was charged the price on the price list at the time | **WARN** | 305 sales have a price in effect; 0 of them were charged a different price. 6,995 sales (05 Nov 2025 to 20 Oct 2026) fall outside the price list's first entry (20 Oct 2026 12:53), so their price can't be checked against it. |
| A3 | Every completed sale is paid exactly its total (no more, no less) | **PASS** | 7,300 completed sales: 0 unpaid, 0 paid a different amount, 0 voided sales with a payment. |
| A4 | The stock ledger has each delivery (+), sale (-) and adjustment once, with the right litres | **PASS** | 9,486 movements expected, 9,486 ledger rows: 0 missing, 0 recorded twice, 0 with nothing behind them, 0 with the wrong litres or tank. |
| A5 | Each tank's level = its opening stock + every ledger movement | **PASS** | 6 tanks with movements: current level - ledger total gives the opening stock; 0 give an impossible opening (below 0 or above capacity). 2 tanks have no movements yet (tanks added through the app start empty until a delivery is recorded). |
| A6 | Replaying the ledger, no tank ever went below 0 or above its capacity | **PASS** | 6 tanks replayed movement by movement. |
| A7 | Every tank: 0 <= level <= capacity and 0 <= threshold <= capacity | **PASS** | 8 tanks. |
| A8 | Sales, nozzles, orders, staff and vehicle entries all belong to one consistent station | **PASS** | 7,345 records checked. |
| A9 | Each shift's meter movement (closing - opening) = the litres its sales record | **PASS** | 580 closed shift-nozzle readings compared with the sales in each shift. |
| A10 | Meters never jump: each shift opens where the last one closed (plus any sales between) | **PASS** | 580 consecutive shift pairs. |
| A11 | Each closed shift's closing cash = opening float + its cash sales | **PASS** | 60 shifts. |
| A12 | Every sale made during a shift is filed under that shift | **PASS** | 7,300 sales: 0 outside their shift, 0 made during a shift but not filed under it. |
| A13 | Litres on order never exceed a tank's space left | **PASS** | 3 pending orders on 2 tanks. |
| A14 | PO numbers are unique and look like PO-<year>-<number> | **PASS** | 9 orders: 0 malformed, 0 used twice. |
| A15 | Each delivered order has one delivery of exactly what was ordered, into the same tank | **PASS** | 6 delivered orders. |
| A16 | Fuel is bought for less than it sells for | **PASS** | 2,184 deliveries; 0 cost as much as the selling price or more. Cost is 89.0% to 91.0% of the selling price. |
| A17 | Each completed vehicle-log entry's amount = litres x the grade's price | **PASS** | 5 completed entries. |
| A18 | No record is dated in the future | **PASS** | 10 timestamp columns compared with the database's current time (13 Nov 2026 21:20). |
| A19 | Every password is stored as a bcrypt hash, never as typed | **PASS** | 4 accounts; 0 without a bcrypt hash. |
| A20 | stations.no_of_nozzles matches the nozzles the station has | **PASS** | 8 stations. |
| A21 | Each grade's current price = its one open price-list entry | **PASS** | Petrol 50.00/L, Diesel 48.00/L, Hi-Octane 60.00/L. |
| A22 | Measured tank dips agree with the book stock (within 1% of capacity) | **PASS** | 174 dips; the largest gap between a dip and the book stock is 19.79 L, the average 10.41 L. |

## B. The API's figures, recomputed independently from the raw rows

| # | Check | Result | Details |
|---|---|---|---|
| B1 | /me is the signed-in owner's own record | **PASS** | API {'id': '20', 'name': 'Demo Owner', 'email': 'owner@parco.example'}; database {'full_name': 'Demo Owner', 'email': 'owner@parco.example'}. |
| B2 | /stations lists exactly the owner's stations | **PASS** | 3 stations: 34 Amir Filling, Pattoki, 35 Demo Station 2, 36 My Test Station. |
| B3 | Sales per day/week/month: litres and revenue per grade, row by row | **PASS** | 72 rows x 7 figures recomputed from 3 stations' raw sales with independently built periods. station 34: 10,183,519.10 L, PKR 513,266,073.56 over 12 months, PKR 0.00 today; station 35: 5,082,755.42 L, PKR 256,136,623.38 over 12 months, PKR 0.00 today; station 36: 0.00 L, PKR 0.00 over 12 months, PKR 0.00 today. |
| B4 | The periods nest: today = weekly's last row; monthly's last row = the 7 days | **PASS** | 3 stations x 7 figures. |
| B5 | The app's fixed prices give the same revenue as the sales actually took | **PASS** | Over 12 months the till took PKR 769,402,696.94; litres x the app's fixed prices (Petrol 50, Diesel 48, Hi-Octane 60) give PKR 769,402,696.94, a gap of PKR 0.00. Database prices: Petrol 50.00, Diesel 48.00, Hi-Octane 60.00. |
| B6 | Tanks: level, capacity, threshold and litres on order | **PASS** | 8 tanks. Petrol 6,978.68/25,000.00 L (critical, 2,100.00 L on order, room 15,921.32 L); Diesel 16,319.86/25,000.00 L (low, 0.00 L on order, room 8,680.14 L); Hi-Octane 22,007.40/25,000.00 L (healthy, 0.00 L on order, room 2,992.60 L); Petrol 15,259.54/25,000.00 L (low, 1,000.00 L on order, room 8,740.46 L); Diesel 20,655.06/25,000.00 L (healthy, 0.00 L on order, room 4,344.94 L); Hi-Octane 23,529.29/25,000.00 L (healthy, 0.00 L on order, room 1,470.71 L); Petrol 0.00/20,000.00 L (critical, 0.00 L on order, room 20,000.00 L); Diesel 0.00/15,000.00 L (critical, 0.00 L on order, room 15,000.00 L). |
| B7 | Nozzles: pump, number, grade, status, last sale and when it changed | **PASS** | 23 nozzles. |
| B8 | Purchase orders: every order, newest first, with its details | **PASS** | 9 orders. |
| B9 | Vehicle log: today's entries, newest first | **PASS** | 0 entries today. |
| B10 | Gross profit: revenue, weighted average cost, cost of goods sold, profit and margin | **PASS** | 12 reports (4 periods per station) recomputed. Last 28 days: station 34: profit PKR 2,884,425.59 on sales of PKR 28,849,132.22 (Petrol 10.00%, Diesel 10.00%, Hi-Octane 10.00%); station 35: profit PKR 1,449,505.30 on sales of PKR 14,526,184.68 (Petrol 9.96%, Diesel 9.98%, Hi-Octane 10.06%). |
| B11 | Staff: the owner's current staff (former staff hidden) | **PASS** | 3 staff: Bilal Ahmed (Manager, active), Usman Tariq (Attendant, active), Imran Shah (Cashier, on_leave). |
| B12 | Sales reports are cached in Redis for 60 seconds, and the cached copy is identical | **PASS** | 12 reports read twice. |

## C. Changes, security and Redis (on a temporary owner, removed afterwards)

| # | Check | Result | Details |
|---|---|---|---|
| C1 | Without a valid session every signed-in route answers 401 | **PASS** | No token: 401 "Please sign in."; unknown token: 401 "Your session has expired. Please sign in again.". |
| C2 | Sign-up: owner created, password stored only as bcrypt, signup stations made | **PASS** | Reply holds only ['owner', 'token'] and owner ['email', 'id', 'name']; role owner; hash matches the password: True; stations: Audit Station (active), Station 2 (pending). |
| C3 | The session is in Redis under session:<token> for 7 days | **PASS** | Value 153 (owner 153), TTL 604800 s (7 days = 604,800 s); token is 64 hex characters. |
| C4 | Add Station: tanks at a quarter-full threshold, two nozzles per pump, one grade per pump | **PASS** | Sent Petrol 3 nozzles/10,000 L and Diesel 2 nozzles/8,000.555 L. Tanks: Petrol 10,000.00 L, threshold 2,500.00, holding 0.00; Diesel 8,000.56 L, threshold 2,000.14, holding 0.00. Pumps/nozzles: [('Petrol', 1, 1), ('Petrol', 1, 2), ('Petrol', 2, 1), ('Diesel', 3, 1), ('Diesel', 3, 2)]. Stored nozzle count 5. |
| C5 | Reorders fit the room left: capacity - level - litres already on order | **PASS** | Empty 10,000 L Petrol tank: 4,000 L -> 201 PO-2026-1969; tank then shows 4000.0 L on order; 6,000.01 L -> 422 "Only 6,000 L of space left (4,000 L already on order)."; 6,000 L -> 201; 1 L -> 422 "Already fully on order.". |
| C6 | Orders sent at the same moment are taken one at a time, so they can never overfill a tank | **PASS** | With the audit holding the tank's row lock, an order waited for it: True (then 201). 20 orders of 500 L at once into an empty 8,000.56 L tank: 16 accepted, the rest refused with ['422 Already fully on order.']; 8,000.00 L on order in the database. |
| C7 | Threshold: saved to the paisa, logged with old and new values, never above capacity | **PASS** | 8,000.565 -> 200, saved 8000.57; audit log {'low_stock_threshold': 2500.0} -> {'low_stock_threshold': 8000.57}; 10,000.01 -> 422 "Can't be more than the tank holds (10,000 L)."; 0.5 -> 422 ""litres" must be at least 1.". |
| C8 | Editing a station's location never changes its name | **PASS** | 200; database now: name "Audit Pumps", address "New Audit Road". |
| C9 | Staff: added as Attendant by default, listed, one person per CNIC | **PASS** | Add -> 201 (Attendant); same CNIC again -> 409 "A staff member with this CNIC is already registered."; list: ['Audit Person']. |
| C10 | Another owner's station, tank and nozzle are out of reach (404, as if they didn't exist) | **PASS** | 10 attempts on station 34 (tank 61, nozzle 179): 10 refused with 404; their data unchanged: True. |
| C11 | Live pump readings go to Redis for 5 minutes; only the status change goes to PostgreSQL | **PASS** | 204; Redis {'status': 'dispensing', 'litres': '12.34', 'flowRate': '40', 'updatedAt': '2026-11-13T16:20:25.442809Z'} (TTL 300 s); PostgreSQL status dispensing; the nozzle list shows 12.34 L at 40.0 L/min. |
| C12 | A new station's sales report: 7 empty days, cached for 60 seconds | **PASS** | 7 rows, revenue 0.0; cache TTL 60 s. |
| C13 | Gross profit with nothing sold or delivered shows unknowns as empty, never a made-up 0% | **PASS** | Grades: [('Petrol', None, None), ('Diesel', None, None), ('Hi-Octane', None, None)]; totals {'litres': 0.0, 'revenue': 0.0, 'averagePrice': None, 'costPerLitre': None, 'cogs': 0.0, 'grossProfit': 0.0, 'marginPercent': None}. |
| C14 | 5 wrong passwords lock that email for 15 minutes (Redis login-fail:<email>) | **PASS** | Replies [401, 401, 401, 401, 401, 429]; the 6th said "Too many wrong passwords. Try again in 15 minutes."; Redis counted 5 failures, TTL 899 s. |
| C15 | Bad requests get a clear JSON error, never a crash | **PASS** | broken JSON -> 400; an id too big for the database -> 404; an unknown period -> 422; an unknown route -> 404. |
| C16 | The Flutter web app (another port) may call the API (CORS) | **PASS** | Preflight -> 200, allow-origin "*" (CORS_ORIGIN in .env; * allows any site). |
| C17 | Each gas station has its own password: set only by its owner, stored only as bcrypt | **PASS** | 7 characters -> 422; another owner's station -> 404 (left unchanged: True); own station -> 204; stored as a bcrypt hash: True, matches the password: True; audit log says {'device_password': 'changed'}, not the password. |
| C18 | A station's device signs in with the station's ID and password; 5 wrong ones lock it out | **PASS** | Wrong password -> 401 "Wrong station ID or password."; right one -> 200, a 64-character token kept in Redis for 2592000 s (30 days); 6 wrong tries on another station -> [401, 401, 401, 401, 401, 429], locked for 899 s. |
| C19 | A device can report only its own station's nozzles, and opens none of the owner's pages | **PASS** | Its nozzle list = the station's 5 nozzles: True; own nozzle -> 204; the same owner's other station's nozzle -> 404 (status unchanged: True); owner pages with its token -> [401, 401, 401, 401]; an owner's token on the device route -> 401. |
| C20 | Changing a station's password signs its device out at once; device logout works | **PASS** | Password changed -> 204; the device's old token -> 401; old password -> 401; new one -> 200; logout -> 204, then -> 401. |
| C21 | 60 pump readings arriving at the same moment are all accepted | **PASS** | 60 readings for the station's 5 nozzles at once: replies [204], all done in 1.6 s (the server keeps at most 10 Redis connections; the rest wait their turn). |
| C22 | Logout deletes the session from Redis; the token stops working at once | **PASS** | Logout -> 204; Redis key gone: True; /me afterwards -> 401. |
| C23 | The temporary owner and everything it created are removed again | **PASS** | Owner audit-1794586820-b0cb3c@example.com (id 153), 4 stations and their tanks, pumps, nozzles, orders, staff and log entries deleted, plus 31 Redis keys; 0 rows left. |
