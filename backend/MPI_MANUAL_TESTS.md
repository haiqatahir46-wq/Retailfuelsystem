# Manual tests: parallel analytics with MPI

10 tests you run by hand, in a terminal. Every expected result below was checked on this PC on 10 December 2026 (Intel Core i7-7600U: 2 cores, 4 threads; Microsoft MPI 10.1; mpi4py 4.1.1).

The money figures come from the database **as it is now**. If sales are added or the demo data is reloaded, the totals change; what must still match is everything the tests call **must**.

## Before you start (once)

1. Open **PowerShell** and go to the backend folder:
   ```
   cd C:\Flutter\petrolpump_flutter\backend
   ```
2. PostgreSQL must be running (it starts with Windows). The API server does **not** need to be running.
3. `mpi4py` is already installed. On another PC: install Microsoft MPI (`msmpisetup.exe`), then `.\.venv\Scripts\python.exe -m pip install -r requirements-mpi.txt`.

Below, `py` stands for `.\.venv\Scripts\python.exe`.

---

**Test M1: MPI starts 4 processes**
```
mpiexec -n 4 .\.venv\Scripts\python.exe -c "from mpi4py import MPI; c = MPI.COMM_WORLD; print('rank', c.rank, 'of', c.size)"
```
- **Expect:** 4 lines, `rank 0 of 4` to `rank 3 of 4`, in any order.
- ✔ Each line is a separate process. They run at the same time, which is why the order changes between runs.

**Test M2: The self-test with made-up data (no database)**
```
mpiexec -n 4 .\.venv\Scripts\python.exe -m mpi_analytics --selftest
```
- **Expect:** `Sales: 20,000 rows, 20,000 processed; shares [5000, 5000, 5000, 5000]`, 5 stations, `Same as one process: True`, and **`VERIFIED`** on the last line.
- ✔ The four shares add up to 20,000: each process got a quarter.

**Test M3: The real data with 4 processes**

Double-click **`run_mpi.bat`** (or `mpiexec -n 4 .\.venv\Scripts\python.exe -m mpi_analytics`).
- **Expect:**
  ```
  PARCO parallel analytics with MPI: 4 process(es), database data, scale 1
    Sales: 7,300 rows, 7,300 processed; shares [1825, 1825, 1825, 1825]; 0 with a total that isn't litres x price
      station 1412: all time Rs 551,859,836.62, today Rs ...
      station 1413: all time Rs 274,857,781.16, today Rs ...
    Tanks: 10 replayed; per worker {...}; out of bounds: none
    Same as one process: True; same as PostgreSQL: True; tanks match: True
    VERIFIED
  ```
- ✔ **must:** `same as PostgreSQL: True` and `VERIFIED`.

**Test M4: The answer doesn't depend on how many processes**
```
mpiexec -n 1 .\.venv\Scripts\python.exe -m mpi_analytics
mpiexec -n 2 .\.venv\Scripts\python.exe -m mpi_analytics
```
- **Expect:** the same station totals as Test M3 every time (Rs 551,859,836.62 and Rs 274,857,781.16), and `VERIFIED`.
- ✔ **must:** identical totals for 1, 2 and 4 processes. Parallel work that changed the answer would be wrong.

**Test M5: An uneven split**
```
mpiexec -n 3 .\.venv\Scripts\python.exe -m mpi_analytics
```
- **Expect:** `shares [2434, 2433, 2433]`: 7,300 doesn't divide by 3, so the first process takes the one extra sale. Then `VERIFIED`.

**Test M6: Master and workers share out the tanks**
- In Test M3's output, look at `per worker`. With 4 processes, process 0 is the master and hands out tanks; workers 1, 2 and 3 replay them, e.g. `{'1': 6, '2': 2, '3': 2}`. The busiest tank goes out first, so the worker that got it does fewer.
- In Test M4's 1-process run it says `{'0': 10}`: with no workers, process 0 does every tank itself.
- ✔ **must:** the counts add up to 10 (every tank, once) and `out of bounds: none`.

**Test M7: Check the figure yourself in pgAdmin**

In pgAdmin, open a Query Tool on `fuelmanagementsystemdb` and run:
```sql
SELECT station_id, sum(total_amount) AS revenue, count(*) AS sales
FROM sales WHERE status = 'completed'
GROUP BY station_id ORDER BY 1;
```
- **Expect:** 1412 → 551859836.62 (4,380 sales); 1413 → 274857781.16 (2,920 sales).
- ✔ **must:** the same revenue as MPI's "all time" in Test M3, to the paisa.

**Test M8: Speedup with more data**
```
mpiexec -n 1 .\.venv\Scripts\python.exe -m mpi_analytics --scale 200
mpiexec -n 4 .\.venv\Scripts\python.exe -m mpi_analytics --scale 200
```
- **Expect:** both say `1,460,000 processed` and `VERIFIED`. Compare `parallel total` on the `Time (s)` line: about **2.7 s** with 1 process and about **1.1 s** with 4 (yours will differ a little each run).
- ✔ **must:** 4 processes take less time than 1, with the same answer.
- For the full table, run `py -m mpi_analytics.bench` (about 2 minutes). It rewrites `MPI_RESULTS.md`.

**Test M9: A failing process stops the whole job (no hanging)**
```
$env:DB_NAME = "no_such_database"
mpiexec -n 4 .\.venv\Scripts\python.exe -m mpi_analytics
Remove-Item Env:DB_NAME
```
- **Expect:** an error saying the database doesn't exist, and the command **ends within a few seconds** (it doesn't hang).
- ✔ Without this, the other 3 processes would wait for process 0 forever. `MPI.Abort` ends them all.
- **Don't forget** the last line, `Remove-Item Env:DB_NAME`, or the next tests in this window will fail.

**Test M10: The automatic tests**
```
.\.venv\Scripts\python.exe -m pytest tests/test_mpi_analytics.py
```
- **Expect:** `9 passed`. These include two real `mpiexec` runs, with 1 and 2 processes.

---

## Results checklist

| Test | What | Expected | Your result |
|---|---|---|---|
| M1 | 4 processes start | rank 0–3 of 4 | |
| M2 | Self-test, made-up data | VERIFIED | |
| M3 | Real data, 4 processes | same as PostgreSQL: True, VERIFIED | |
| M4 | 1 and 2 processes | same totals, VERIFIED | |
| M5 | 3 processes | shares [2434, 2433, 2433] | |
| M6 | Tanks per worker | adds up to 10, out of bounds: none | |
| M7 | pgAdmin cross-check | same revenue as M3 | |
| M8 | Speedup at scale 200 | 4 processes faster than 1, VERIFIED | |
| M9 | A failing process | ends in seconds, no hang | |
| M10 | Automatic tests | 9 passed | |
