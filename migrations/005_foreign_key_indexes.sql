-- An index on every foreign-key column that didn't have one (24 of 38).
-- Without one, finding a parent's rows (a sale's payments, a tank's ledger)
-- reads the whole child table, and so does deleting or re-keying a parent,
-- because PostgreSQL must check the child table for rows that point at it.
-- Each index only adds a lookup path: no data or rule changes.
-- Found by the database audit of 7 Dec 2026; audit check A23 keeps it true.

-- Money and stock (the biggest tables)
CREATE INDEX IF NOT EXISTS payments_sale_id_idx ON payments (sale_id);
CREATE INDEX IF NOT EXISTS sales_shift_id_idx ON sales (shift_id);
CREATE INDEX IF NOT EXISTS sales_employee_id_idx ON sales (employee_id);
CREATE INDEX IF NOT EXISTS stock_ledger_tank_id_idx ON stock_ledger (tank_id);
CREATE INDEX IF NOT EXISTS deliveries_tank_id_delivery_date_idx ON deliveries (tank_id, delivery_date);
CREATE INDEX IF NOT EXISTS deliveries_purchase_order_id_idx ON deliveries (purchase_order_id);
CREATE INDEX IF NOT EXISTS deliveries_received_by_idx ON deliveries (received_by);
CREATE INDEX IF NOT EXISTS stock_adjustments_tank_id_idx ON stock_adjustments (tank_id);
CREATE INDEX IF NOT EXISTS stock_adjustments_adjusted_by_idx ON stock_adjustments (adjusted_by);

-- Meters, dips and pumps
CREATE INDEX IF NOT EXISTS nozzle_readings_nozzle_id_idx ON nozzle_readings (nozzle_id);
CREATE INDEX IF NOT EXISTS tank_readings_tank_id_idx ON tank_readings (tank_id);
CREATE INDEX IF NOT EXISTS tank_readings_recorded_by_idx ON tank_readings (recorded_by);
CREATE INDEX IF NOT EXISTS nozzles_tank_id_idx ON nozzles (tank_id);
CREATE INDEX IF NOT EXISTS tanks_product_id_idx ON tanks (product_id);
CREATE INDEX IF NOT EXISTS price_history_product_id_idx ON price_history (product_id);
CREATE INDEX IF NOT EXISTS pump_fills_nozzle_id_idx ON pump_fills (nozzle_id);
CREATE INDEX IF NOT EXISTS vehicle_transactions_nozzle_id_idx ON vehicle_transactions (nozzle_id);

-- People, shifts, orders and records
CREATE INDEX IF NOT EXISTS employees_station_id_idx ON employees (station_id);
CREATE INDEX IF NOT EXISTS employees_user_id_idx ON employees (user_id);
CREATE INDEX IF NOT EXISTS shifts_employee_id_idx ON shifts (employee_id);
CREATE INDEX IF NOT EXISTS purchase_orders_ordered_by_idx ON purchase_orders (ordered_by);
CREATE INDEX IF NOT EXISTS maintenance_tickets_station_id_idx ON maintenance_tickets (station_id);
CREATE INDEX IF NOT EXISTS maintenance_tickets_reported_by_idx ON maintenance_tickets (reported_by);
CREATE INDEX IF NOT EXISTS audit_log_user_id_idx ON audit_log (user_id);

-- Give the planner fresh row counts (most tables had never been analyzed).
ANALYZE;
