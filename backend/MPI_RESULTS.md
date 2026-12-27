# MPI benchmark: PARCO parallel analytics

Run on 10 Dec 2026 01:39 with `python -m mpi_analytics.bench` on 4 logical cores (Intel64 Family 6 Model 142 Stepping 9, GenuineIntel), MS-MPI and mpi4py. Each figure is the median of 3 runs. Time is the parallel part only (scatter + slowest process's compute + gather and merge + tank check); reading the database and the check afterwards aren't timed.

| Data (rows processed) | Processes | Time (s) | Compute (s) | Communication (s) | Speedup | Efficiency | Verified |
|---|---|---|---|---|---|---|---|
| x1 (7,300) | 1 | 0.0203 | 0.0132 | 0.0055 | 1.00 | 100% | yes |
| x1 (7,300) | 2 | 0.0153 | 0.0070 | 0.0052 | 1.33 | 66% | yes |
| x1 (7,300) | 4 | 0.0098 | 0.0035 | 0.0047 | 2.07 | 52% | yes |
| x50 (365,000) | 1 | 0.6813 | 0.6015 | 0.0054 | 1.00 | 100% | yes |
| x50 (365,000) | 2 | 0.4473 | 0.3717 | 0.0047 | 1.52 | 76% | yes |
| x50 (365,000) | 4 | 0.2881 | 0.2512 | 0.0124 | 2.36 | 59% | yes |
| x200 (1,460,000) | 1 | 2.7222 | 2.4693 | 0.0057 | 1.00 | 100% | yes |
| x200 (1,460,000) | 2 | 1.8230 | 1.5445 | 0.0053 | 1.49 | 75% | yes |
| x200 (1,460,000) | 4 | 1.1106 | 0.9838 | 0.0037 | 2.45 | 61% | yes |

Speedup = time with 1 process / time with P processes. Efficiency = speedup / P.
