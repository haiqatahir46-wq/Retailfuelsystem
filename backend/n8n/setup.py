"""Sets up the AI sales agent in n8n, once: run by start_n8n.bat the first time.

    .venv\\Scripts\\python.exe n8n\\setup.py [--claude-url URL]

1. Makes sure .env has AGENT_API_KEY (a new random key if it hasn't), the
   secret n8n sends to the backend's /agent routes.
2. Imports two credentials into n8n: your Claude key (ANTHROPIC_API_KEY in
   .env) and that agent key. They go through a temporary file that is
   deleted at once; n8n stores them encrypted. Neither is ever printed.
3. Imports the workflow (sales_agent.workflow.json) and, when the Claude
   key is there, publishes it so it runs every 10 seconds.

n8n keeps its own data in n8n/data (git-ignored). --claude-url points the
Claude credential somewhere other than api.anthropic.com; the end-to-end
test uses it for a stand-in Claude.
"""
from __future__ import annotations

import argparse
import json
import os
import secrets
import shutil
import subprocess
import sys
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_DIR))

from app.config import ENV_FILE, read_env_file  # noqa: E402
from app.ensure_keys import ensure_env_key  # noqa: E402

N8N_VERSION = "2.49.7"
N8N_DIR = PROJECT_DIR / "n8n"
DATA_DIR = N8N_DIR / "data"  # N8N_USER_FOLDER: n8n keeps its database in data/.n8n
WORKFLOW_FILE = N8N_DIR / "sales_agent.workflow.json"
WORKFLOW_ID = "parcoSalesAgent01"
DONE_MARKER = DATA_DIR / "setup-done"
CLAUDE_CREDENTIAL = {"id": "parcoAnthropic01", "name": "Anthropic (PARCO)", "type": "anthropicApi"}
AGENT_CREDENTIAL = {"id": "parcoAgentKey001", "name": "PARCO backend agent key", "type": "httpHeaderAuth"}


def n8n_environment() -> dict[str, str]:
    """The settings every n8n command here runs with: its data in n8n/data,
    no telemetry, the stations' time zone."""
    zone = read_env_file(ENV_FILE).get("TIME_ZONE") or "Asia/Karachi"
    return {
        **os.environ,
        "N8N_USER_FOLDER": str(DATA_DIR),
        "N8N_DIAGNOSTICS_ENABLED": "false",
        "N8N_VERSION_NOTIFICATIONS_ENABLED": "false",
        "N8N_PERSONALIZATION_ENABLED": "false",
        "GENERIC_TIMEZONE": zone,
    }


def run_n8n(*args: str) -> None:
    npx = shutil.which("npx")
    if npx is None:
        raise SystemExit("Node.js isn't installed (npx not found). Install Node.js 24 from nodejs.org, then run this again.")
    subprocess.run([npx, "--yes", f"n8n@{N8N_VERSION}", *args], env=n8n_environment(), check=True)


def ensure_agent_key() -> str:
    """AGENT_API_KEY from .env, or a new one written into .env."""
    if ensure_env_key("AGENT_API_KEY", "The AI agent in n8n sends this secret to the backend's /agent routes "
                                       "(written by n8n/setup.py)."):
        print("Added AGENT_API_KEY to .env. Restart the backend server (start_server.bat) so it uses it.")
    return read_env_file(ENV_FILE)["AGENT_API_KEY"].strip()


def import_credentials(claude_key: str, claude_url: str, agent_key: str) -> None:
    credentials = [
        {**CLAUDE_CREDENTIAL, "data": {"apiKey": claude_key, "url": claude_url}},
        {**AGENT_CREDENTIAL, "data": {"name": "X-Agent-Key", "value": agent_key}},
    ]
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    temporary = DATA_DIR / f"import-{secrets.token_hex(6)}.json"
    try:
        temporary.write_text(json.dumps(credentials), encoding="utf-8")
        run_n8n("import:credentials", f"--input={temporary}")
    finally:
        temporary.unlink(missing_ok=True)


def main() -> int:
    parser = argparse.ArgumentParser(description="Set up the PARCO AI sales agent in n8n.")
    parser.add_argument("--claude-url", default="https://api.anthropic.com",
                        help="where the Claude credential sends its requests (tests use a stand-in)")
    parser.add_argument("--claude-key", default=None, help=argparse.SUPPRESS)  # the end-to-end test's stand-in key
    parser.add_argument("--data-dir", default=None, help=argparse.SUPPRESS)  # the end-to-end test's own n8n data
    args = parser.parse_args()
    if args.data_dir:
        global DATA_DIR, DONE_MARKER
        DATA_DIR = Path(args.data_dir).resolve()
        DONE_MARKER = DATA_DIR / "setup-done"

    values = read_env_file(ENV_FILE)
    claude_key = args.claude_key or values.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_API_KEY") or ""
    agent_key = ensure_agent_key()

    print("Importing the Claude and backend credentials into n8n ...")
    import_credentials(claude_key or "add-ANTHROPIC_API_KEY-to-.env", args.claude_url, agent_key)
    print("Importing the AI sales agent workflow ...")
    run_n8n("import:workflow", f"--input={WORKFLOW_FILE}")
    if not claude_key:
        print("\nANTHROPIC_API_KEY isn't in .env yet, so the workflow is imported but not switched on;")
        print("finished fills wait safely in Redis. Add the key to .env, then run this again:")
        print("    .venv\\Scripts\\python.exe n8n\\setup.py")
        return 0
    print("Switching the workflow on ...")
    run_n8n("publish:workflow", f"--id={WORKFLOW_ID}")
    DONE_MARKER.write_text("n8n setup finished; delete this file to run n8n/setup.py again from start_n8n.bat\n",
                           encoding="utf-8")
    print("\nDone. The AI sales agent runs in n8n every 10 seconds once n8n is started (start_n8n.bat).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
