"""Parallel and distributed processing for PARCO with MPI (mpi4py on MS-MPI).

`mpiexec -n 4 python -m mpi_analytics` analyses the sales and the stock
ledger with 4 processes; `python -m mpi_analytics.bench` measures the
speedup. See __main__.py for what each process does, work.py for the
work itself and MPI_REPORT.md for the results.
"""
