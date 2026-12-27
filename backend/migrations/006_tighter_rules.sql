-- Rules the database now keeps itself, so a wrong row can't be stored
-- whatever program writes it. Until now the app, the server's code and the
-- audit kept them. Every existing row already obeys them (checked on
-- 9 Dec 2026), so no data changes. Found by the database review of
-- 8 Dec 2026 ("Group A"); audit check A24 proves each one refuses a bad row.

-- 1. The vehicle log: a real fuel grade, and only the known choices.
ALTER TABLE vehicle_transactions
  ADD CONSTRAINT vehicle_transactions_fuel_type_fkey
    FOREIGN KEY (fuel_type) REFERENCES fuel_products (name) ON UPDATE CASCADE,
  ADD CONSTRAINT vehicle_transactions_vehicle_type_check
    CHECK (vehicle_type IS NULL OR vehicle_type IN ('self', 'carriage')),
  ADD CONSTRAINT vehicle_transactions_payment_method_check
    CHECK (payment_method IS NULL OR payment_method IN ('Cash', 'Card', 'Credit'));
ALTER TABLE vehicle_transactions ALTER COLUMN created_at SET NOT NULL;
CREATE INDEX IF NOT EXISTS vehicle_transactions_fuel_type_idx ON vehicle_transactions (fuel_type);

-- The AI agent's decisions name a real fuel grade too.
ALTER TABLE pump_fills
  ADD CONSTRAINT pump_fills_product_fkey
    FOREIGN KEY (product) REFERENCES fuel_products (name) ON UPDATE CASCADE;
CREATE INDEX IF NOT EXISTS pump_fills_product_idx ON pump_fills (product);

-- 2. The stock ledger: each sale, delivery or correction is counted once,
-- and in the right direction (a sale takes fuel out, a delivery puts it in).
ALTER TABLE stock_ledger
  ADD CONSTRAINT stock_ledger_one_row_per_source UNIQUE (reference_type, reference_id),
  ADD CONSTRAINT stock_ledger_direction_check CHECK (
    (reference_type = 'sale' AND change_liters < 0) OR
    (reference_type = 'delivery' AND change_liters > 0) OR
    (reference_type = 'adjustment' AND change_liters <> 0));

-- 3. The price list: at most one current price per fuel grade.
CREATE UNIQUE INDEX IF NOT EXISTS price_history_one_open_per_product
  ON price_history (product_id) WHERE effective_to IS NULL;

-- 4. Small ones.
ALTER TABLE stock_adjustments
  ADD CONSTRAINT stock_adjustments_not_zero CHECK (adjustment_liters <> 0);
ALTER TABLE maintenance_tickets ALTER COLUMN status SET NOT NULL;
ALTER TABLE maintenance_tickets ALTER COLUMN created_at SET NOT NULL;
ALTER TABLE maintenance_tickets
  ADD CONSTRAINT maintenance_tickets_status_check CHECK (status IN ('Open', 'In progress', 'Resolved'));
ALTER TABLE stations ALTER COLUMN no_of_nozzles SET NOT NULL;
ALTER TABLE stations ADD CONSTRAINT stations_no_of_nozzles_check CHECK (no_of_nozzles >= 0);

-- 5. One station: a nozzle draws from a tank at its own pump's station, and a
-- sale, order, log entry or AI decision belongs to the station of its nozzle
-- or tank. A foreign key can't say this (nozzles have no station column), so
-- triggers check it on every insert and change.
CREATE OR REPLACE FUNCTION station_of_nozzle(p_nozzle integer) RETURNS integer
  LANGUAGE sql STABLE AS
  $$ SELECT p.station_id FROM nozzles n JOIN pumps p ON p.pump_id = n.pump_id WHERE n.nozzle_id = p_nozzle $$;

CREATE OR REPLACE FUNCTION check_nozzle_tank_same_station() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF (SELECT station_id FROM pumps WHERE pump_id = NEW.pump_id)
     IS DISTINCT FROM (SELECT station_id FROM tanks WHERE tank_id = NEW.tank_id) THEN
    RAISE EXCEPTION 'Nozzle % draws from tank %, which is at another station.', NEW.nozzle_id, NEW.tank_id
      USING ERRCODE = 'check_violation';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER trg_nozzle_tank_same_station BEFORE INSERT OR UPDATE OF pump_id, tank_id ON nozzles
  FOR EACH ROW EXECUTE FUNCTION check_nozzle_tank_same_station();

-- For sales, log entries and AI decisions: the nozzle's station (a log
-- entry's nozzle may be empty).
CREATE OR REPLACE FUNCTION check_row_nozzle_same_station() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF NEW.nozzle_id IS NOT NULL AND station_of_nozzle(NEW.nozzle_id) IS DISTINCT FROM NEW.station_id THEN
    RAISE EXCEPTION '% row for station % names nozzle %, which is at another station.',
      TG_TABLE_NAME, NEW.station_id, NEW.nozzle_id USING ERRCODE = 'check_violation';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER trg_sales_same_station BEFORE INSERT OR UPDATE OF station_id, nozzle_id ON sales
  FOR EACH ROW EXECUTE FUNCTION check_row_nozzle_same_station();
CREATE TRIGGER trg_vehicle_transactions_same_station BEFORE INSERT OR UPDATE OF station_id, nozzle_id
  ON vehicle_transactions FOR EACH ROW EXECUTE FUNCTION check_row_nozzle_same_station();
CREATE TRIGGER trg_pump_fills_same_station BEFORE INSERT OR UPDATE OF station_id, nozzle_id ON pump_fills
  FOR EACH ROW EXECUTE FUNCTION check_row_nozzle_same_station();

-- For orders: the tank's station.
CREATE OR REPLACE FUNCTION check_order_tank_same_station() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF (SELECT station_id FROM tanks WHERE tank_id = NEW.tank_id) IS DISTINCT FROM NEW.station_id THEN
    RAISE EXCEPTION 'Order for station % names tank %, which is at another station.', NEW.station_id, NEW.tank_id
      USING ERRCODE = 'check_violation';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER trg_purchase_orders_same_station BEFORE INSERT OR UPDATE OF station_id, tank_id ON purchase_orders
  FOR EACH ROW EXECUTE FUNCTION check_order_tank_same_station();
