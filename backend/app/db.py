"""PostgreSQL connections.

Every connection runs in the configured time zone (Asia/Karachi), so
"today" in the sales queries starts at the station's midnight, and the
tables' `timestamp` (without time zone) columns are read and written as
station-local time.
"""
from __future__ import annotations

import asyncpg

from .config import Settings

# Every table the API needs, and the columns it reads or writes in each.
# `python -m app.check` reports any that are missing, which means a
# migration hasn't been run.
REQUIRED_COLUMNS: dict[str, list[str]] = {
    "users": ["user_id", "username", "password_hash", "role", "is_active", "full_name", "email",
              "two_step_secret", "two_step_pending", "two_step_enabled"],
    "stations": ["id", "owner_id", "name", "address", "status", "no_of_nozzles", "device_password_hash"],
    "fuel_products": ["product_id", "name", "current_price"],
    "price_history": ["price_history_id", "product_id", "price", "effective_from", "effective_to"],
    "tanks": ["tank_id", "station_id", "product_id", "capacity_liters", "current_volume", "low_stock_threshold"],
    "pumps": ["pump_id", "station_id", "pump_number"],
    "nozzles": ["nozzle_id", "pump_id", "tank_id", "nozzle_number", "status", "status_updated_at"],
    "sales": ["sale_id", "station_id", "nozzle_id", "liters", "unit_price", "total_amount", "sale_time", "status"],
    "payments": ["payment_id", "sale_id", "payment_method", "amount"],
    "purchase_orders": ["purchase_order_id", "station_id", "tank_id", "po_number", "liters_ordered", "vehicle", "status", "ordered_at"],
    "deliveries": ["delivery_id", "tank_id", "liters_delivered", "cost_per_liter", "invoice_ref", "purchase_order_id"],
    "stock_ledger": ["ledger_id", "tank_id", "change_liters", "reference_type", "reference_id"],
    "tank_readings": ["reading_id", "tank_id", "reading_liters", "reading_time"],
    "stock_adjustments": ["adjustment_id", "tank_id", "adjustment_liters", "reason"],
    "vehicle_transactions": ["id", "station_id", "nozzle_id", "fuel_type", "liters", "amount", "vehicle_type", "status", "created_at"],
    "audit_log": ["audit_id", "user_id", "action", "table_name", "record_id"],
    "maintenance_tickets": ["id", "station_id", "reported_by", "issue_description", "status"],
    "pump_fills": ["fill_id", "stream_id", "station_id", "nozzle_id", "liters", "ended_at", "product",
                   "decision", "reason", "sale_id", "model", "decided_at"],
    "forecast_models": ["model_id", "trained_at", "trained_for", "series_count", "train_samples", "epochs",
                        "test_error_network", "weights"],
}


class WrongTimeZone(Exception):
    """The Supabase database's own time zone isn't TIME_ZONE (see connect)."""


def _connect_kwargs(settings: Settings, application_name: str) -> dict:
    kwargs = {
        "host": settings.db_host,
        "port": settings.db_port,
        "user": settings.db_user,
        "password": settings.db_password,
        "database": settings.db_name,
        "ssl": "require" if settings.db_ssl else "disable",
    }
    if not settings.supabase:
        # Sent when signing in, so they stay when a pooled connection is
        # reset (asyncpg's RESET ALL keeps start-up values).
        kwargs["server_settings"] = {"timezone": settings.time_zone, "application_name": application_name}
    return kwargs


async def check_time_zone(con: asyncpg.Connection, settings: Settings) -> None:
    """Supabase's pooler isn't sent start-up settings, so there the time
    zone is the database's own default, which python -m app.supabase sets
    to TIME_ZONE. A wrong one would put sales on the wrong day, so a
    connection with one is refused."""
    zone = await con.fetchval("SELECT current_setting('TimeZone')")
    if zone != settings.time_zone:
        raise WrongTimeZone(
            f"The Supabase database's time zone is {zone}, not {settings.time_zone}, so sales would land on the "
            f"wrong day. Run: python -m app.supabase --fix")


async def create_pool(settings: Settings, *, application_name: str = "parco_fuel_backend") -> asyncpg.Pool:
    """The API server's connection pool."""
    async def init(con: asyncpg.Connection) -> None:
        await check_time_zone(con, settings)

    return await asyncpg.create_pool(min_size=1, max_size=settings.db_pool_max,
                                     init=init if settings.supabase else None,
                                     **_connect_kwargs(settings, application_name))


async def connect(settings: Settings, *, application_name: str = "parco_fuel_backend",
                  command_timeout: float | None = None, check_zone: bool = True) -> asyncpg.Connection:
    """A single connection, for the command-line tools (check, migrate, audit).
    check_zone=False skips the Supabase time zone check, for the tools that
    set or report it."""
    con = await asyncpg.connect(command_timeout=command_timeout, **_connect_kwargs(settings, application_name))
    if settings.supabase and check_zone:
        try:
            await check_time_zone(con, settings)
        except BaseException:
            await con.close()
            raise
    return con
