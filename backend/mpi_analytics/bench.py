"""Measures how much faster the MPI analysis gets with more processes:
`python -m mpi_analytics.bench` (from the backend folder).

It runs `mpiexec -n P python -m mpi_analytics --scale K` for P = 1, 2, 4
processes and K = 1, 50 and 200 times the real sales (7,300 rows -> up to
1.46 million rows processed), 3 times each, keeps the middle (median)
time, and writes MPI_RESULTS.md: time, speedup (time with 1 process /
time with P) and efficiency (speedup / P), and whether every run's answer
was verified. Reading the database and the check afterwards aren't
timed: only the parallel part (scatter, compute, gather and merge, the
tank check) is.

Options: --processes 1 2 4  --scales 1 50 200  --repeats 3
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import statistics
import subprocess
import sys
import tempfile
from datetime import datetime
from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent
MPIEXEC = Path(os.environ.get("MSMPI_BIN", r"C:\Program Files\Microsoft MPI\Bin")) / "mpiexec.exe"


def run(processes: int, scale: int) -> dict:
    with tempfile.TemporaryDirectory() as folder:
        out = Path(folder, "run.json")
        done = subprocess.run(
            [str(MPIEXEC), "-n", str(processes), sys.executable, "-m", "mpi_analytics",
             "--scale", str(scale), "--json", str(out)],
            cwd=PROJECT, capture_output=True, text=True, timeout=900)
        if done.returncode != 0 or not out.exists():
            raise RuntimeError(f"{processes} processes, scale {scale} failed:\n{done.stdout}\n{done.stderr}")
        return json.loads(out.read_text(encoding="utf-8"))


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="python -m mpi_analytics.bench")
    parser.add_argument("--processes", type=int, nargs="+", default=[1, 2, 4])
    parser.add_argument("--scales", type=int, nargs="+", default=[1, 50, 200])
    parser.add_argument("--repeats", type=int, default=3)
    args = parser.parse_args(argv)

    results: dict[tuple[int, int], dict] = {}
    for scale in args.scales:
        for p in args.processes:
            runs = [run(p, scale) for _ in range(args.repeats)]
            mid = lambda key: statistics.median(r["seconds"][key] for r in runs)  # noqa: E731
            results[(scale, p)] = {
                "total": mid("parallel_total"), "compute": mid("compute_slowest"),
                "comm": statistics.median(r["seconds"]["scatter"] + r["seconds"]["gather_merge"] for r in runs),
                "tanks": mid("tanks"), "verified": all(r["verified"] for r in runs),
                "rows": runs[0]["rows_processed"], "shares": runs[0]["rows_per_process"],
            }
            r = results[(scale, p)]
            print(f"scale {scale:>4}, {p} process(es): total {r['total']:.4f} s, compute {r['compute']:.4f} s, "
                  f"verified {r['verified']}", flush=True)

    cpu = platform.processor() or "this PC"
    lines = [
        "# MPI benchmark: PARCO parallel analytics",
        "",
        f"Run on {datetime.now():%d %b %Y %H:%M} with `python -m mpi_analytics.bench` on {os.cpu_count()} logical "
        f"cores ({cpu}), MS-MPI and mpi4py. Each figure is the median of {args.repeats} runs. Time is the "
        "parallel part only (scatter + slowest process's compute + gather and merge + tank check); reading "
        "the database and the check afterwards aren't timed.",
        "",
        "| Data (rows processed) | Processes | Time (s) | Compute (s) | Communication (s) | Speedup | "
        "Efficiency | Verified |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for scale in args.scales:
        base = results[(scale, args.processes[0])]["total"]
        for p in args.processes:
            r = results[(scale, p)]
            speedup = base / r["total"] if r["total"] else 0
            lines.append(f"| x{scale} ({r['rows']:,}) | {p} | {r['total']:.4f} | {r['compute']:.4f} | "
                         f"{r['comm']:.4f} | {speedup:.2f} | {speedup / p:.0%} | {'yes' if r['verified'] else 'NO'} |")
    lines += ["", "Speedup = time with 1 process / time with P processes. Efficiency = speedup / P.", ""]
    Path(PROJECT, "MPI_RESULTS.md").write_text("\n".join(lines), encoding="utf-8")
    print(f"Written to {PROJECT / 'MPI_RESULTS.md'}")
    return 0 if all(r["verified"] for r in results.values()) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
