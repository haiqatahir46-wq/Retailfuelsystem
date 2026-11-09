"""Starts the API: `python -m app` from the project folder."""
from __future__ import annotations

import socket
import sys

from .config import ConfigError, load_settings

try:
    import uvicorn
except ModuleNotFoundError:
    # Plain `python` (not the project's .venv) has none of the packages.
    print("This Python doesn't have the backend's packages (they are in the project's .venv).", file=sys.stderr)
    print("Start the server with start_server.bat (double-click it), or run:", file=sys.stderr)
    print(r"  .\.venv\Scripts\python.exe -m app", file=sys.stderr)
    sys.exit(1)


def _port_in_use(port: int) -> bool:
    """Whether something already answers on this PC's [port]."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.settimeout(1)
        return probe.connect_ex(("127.0.0.1", port)) == 0


def main() -> int:
    try:
        settings = load_settings()
    except ConfigError as error:
        print(error, file=sys.stderr)
        return 64
    port = settings.server_port
    if _port_in_use(port):
        # Almost always another copy of a server (this one or the Dart one),
        # still running from an earlier terminal: say so, not a stack trace.
        print(f"Port {port} is already in use, so the server could not start.", file=sys.stderr)
        print("Most likely a server is ALREADY RUNNING (this one or the Dart one, in another terminal).", file=sys.stderr)
        print(f"  Check: open http://localhost:{port}/health", file=sys.stderr)
        print("  To restart: stop the other one first (Ctrl+C in its terminal), then run this again.", file=sys.stderr)
        print("  Or use another port: set SERVER_PORT=8081 in .env (and use http://localhost:8081).", file=sys.stderr)
        return 1
    print(f"PARCO Fuel System API (Python) on http://localhost:{port}")
    print(f"  GET /health checks PostgreSQL and Redis; http://localhost:{port}/docs lists every endpoint.")
    uvicorn.run("app.main:app", host=settings.server_host, port=port, log_level="info")
    return 0


if __name__ == "__main__":
    sys.exit(main())
