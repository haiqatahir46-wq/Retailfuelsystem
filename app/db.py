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
    "employees": ["employee_id", "owner_id", "station_id", "full_name", "position", "phone", "cnic", "email", "status"],
    "shifts": ["shift_id", "station_id", "employee_id", "start_time", "end_time", "opening_cash", "closing_cash", "status"],
    "nozzle_readings": ["reading_id", "shift_id", "nozzle_id", "opening_reading", "closing_reading"],
    "sales": ["sale_id", "station_id", "nozzle_id", "employee_id", "liters", "unit_price", "total_amount", "sale_time", "status"],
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
}


def _connect_kwargs(settings: Settings) -> dict:
    return {
        "host": settings.db_host,
        "port": settings.db_port,
        "user": settings.db_user,
        "password": settings.db_password,
        "database": settings.db_name,
        "ssl": "require" if settings.db_ssl else "disable",
        "server_settings": {"timezone": settings.time_zone, "application_name": "parco_fuel_backend"},
    }


async def create_pool(settings: Settings) -> asyncpg.Pool:
    """The API server's connection pool."""
    return await asyncpg.create_pool(min_size=1, max_size=10, **_connect_kwargs(settings))


async def connect(settings: Settings) -> asyncpg.Connection:
    """A single connection, for the command-line tools (check, migrate, audit)."""
    return await asyncpg.connect(**_connect_kwargs(settings))
