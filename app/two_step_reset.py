"""python -m app.two_step_reset <email>: turns two-step login off for one
owner, for a lost or replaced phone. Run it on this PC only; the owner then
signs in with the password alone and can turn two-step login on again."""
from __future__ import annotations

import asyncio
import sys

from .config import ConfigError, load_settings
from .db import connect


async def _main(email: str) -> int:
    try:
        settings = load_settings()
    except ConfigError as error:
        print(error)
        return 1
    con = await connect(settings)
    try:
        owner_id = await con.fetchval(
            """UPDATE users SET two_step_enabled = false, two_step_secret = NULL, two_step_pending = NULL
               WHERE lower(email) = lower($1) RETURNING user_id""",
            email,
        )
        if owner_id is None:
            print(f"No account with the email {email}.")
            return 1
        await con.execute(
            """INSERT INTO audit_log (user_id, action, table_name, record_id, old_value, new_value, action_time)
               VALUES ($1, 'UPDATE', 'users', $1, '{"two_step": "on"}', '{"two_step": "reset by the server owner"}',
                       localtimestamp)""",
            owner_id,
        )
        print(f"Two-step login is now off for {email}. They can sign in with their password and turn it on again.")
        return 0
    finally:
        await con.close()


def main() -> None:
    if len(sys.argv) != 2:
        print("Usage: python -m app.two_step_reset <email>")
        sys.exit(2)
    sys.exit(asyncio.run(_main(sys.argv[1])))


if __name__ == "__main__":
    main()
