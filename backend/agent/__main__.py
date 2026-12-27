"""python -m agent [--once] [--no-ai]: the AI sales agent (see agent/__init__.py)."""
from __future__ import annotations

import argparse
import asyncio
import logging
import os
import socket
import sys

from app import cache as keys
from app.config import ConfigError, load_settings
from app.db import create_pool
from app.store import Store
from app.waiting_sales import WaitingSales

from .tools import AgentStopped
from .worker import Agent

NO_KEY = """\
The AI sales agent needs an Anthropic API key.
  1. Get one at console.anthropic.com (API keys), and add a little credit.
  2. Open .env in this folder and add the line:  ANTHROPIC_API_KEY=<your key>
  3. Start the agent again.
Until then, finished fills wait safely in Redis. (To try the path without AI,
run:  .venv\\Scripts\\python.exe -m agent --no-ai)"""


async def _main(args: argparse.Namespace) -> int:
    try:
        settings = load_settings()
    except ConfigError as error:
        print(error)
        return 1

    if args.no_ai:
        from .rules import MODEL, decide_by_rules
        decider, model = decide_by_rules, MODEL
    else:
        key = settings.anthropic_api_key or os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN")
        if not key:
            print(NO_KEY)
            return 1
        from anthropic import AsyncAnthropic

        from .claude import ClaudeDecider
        model = settings.agent_model
        decider = ClaudeDecider(AsyncAnthropic(api_key=settings.anthropic_api_key or None), model)

    try:
        pool = await create_pool(settings)
    except Exception as error:  # noqa: BLE001 - say why, then stop
        print(f"Could not connect to PostgreSQL at {settings.db_host}:{settings.db_port}/{settings.db_name}: {error}")
        return 1
    redis = keys.create_redis(settings.redis_url, max_connections=3)
    # Accepted sales wait in Redis until their station has 10 (app/waiting_sales.py).
    agent = Agent(store=WaitingSales(Store(pool), redis), redis=redis, decider=decider, model=model,
                  consumer=f"agent-{socket.gethostname()}")
    print(f"AI sales agent running with {model}. Waiting for finished fills (Ctrl+C to stop)...")
    try:
        await agent.run(once=args.once)
        return 0
    except AgentStopped as stopped:
        print(f"\nThe agent stopped: {stopped}")
        return 1
    finally:
        try:
            await redis.delete(keys.AGENT_ALIVE_KEY)
        finally:
            await redis.aclose()
            await pool.close()


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m agent", description="The PARCO AI sales agent.")
    parser.add_argument("--once", action="store_true", help="decide the fills waiting now, then stop")
    parser.add_argument("--no-ai", action="store_true",
                        help="test mode without Claude: flag pump tests and faults, save the rest")
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
    try:
        sys.exit(asyncio.run(_main(parser.parse_args())))
    except KeyboardInterrupt:
        print("\nStopped. Fills not decided yet stay queued for next time.")


if __name__ == "__main__":
    main()
