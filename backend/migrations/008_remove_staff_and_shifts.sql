-- Staff and shifts are not part of the project (decided 9 Dec 2026), so
-- their tables go, with every column that pointed at them:
--   employees        the staff list (and who received a delivery, made a
--                    stock correction, dipped a tank or made a sale)
--   shifts           each staff member's working period and cash count
--   nozzle_readings  the nozzle meters read at each shift's open and close
-- Sales, payments, deliveries, stock, tank dips and everything else stay.
-- Dropping a column drops its foreign key and index too.
ALTER TABLE sales DROP COLUMN IF EXISTS employee_id;
ALTER TABLE sales DROP COLUMN IF EXISTS shift_id;
ALTER TABLE deliveries DROP COLUMN IF EXISTS received_by;
ALTER TABLE stock_adjustments DROP COLUMN IF EXISTS adjusted_by;
ALTER TABLE tank_readings DROP COLUMN IF EXISTS recorded_by;
DROP TABLE IF EXISTS nozzle_readings;
DROP TABLE IF EXISTS shifts;
DROP TABLE IF EXISTS employees;
