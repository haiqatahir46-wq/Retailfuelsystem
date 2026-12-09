-- The AI sales agent (agent/). Every finished fill a station's device
-- reports waits in Redis (the pump-fills stream) until the agent has looked
-- at it; this table records what the agent decided. A fill it judged a real
-- sale points at the sale it saved. A flagged fill has no sale, and its
-- reason says why, for the owner to look at.
CREATE TABLE pump_fills (
  fill_id    serial PRIMARY KEY,
  stream_id  varchar(40) NOT NULL UNIQUE,  -- the fill's Redis stream entry: each fill is decided once
  station_id integer NOT NULL REFERENCES stations (id) ON DELETE CASCADE,
  nozzle_id  integer NOT NULL REFERENCES nozzles (nozzle_id) ON DELETE CASCADE,
  liters     numeric(10, 2) NOT NULL CHECK (liters > 0),
  ended_at   timestamp NOT NULL,            -- station-local, like sales.sale_time
  product    varchar(20) NOT NULL,          -- the fuel the nozzle's tank holds
  decision   varchar(10) NOT NULL CHECK (decision IN ('saved', 'flagged')),
  reason     varchar(500) NOT NULL CHECK (length(trim(reason)) > 0),
  sale_id    integer UNIQUE REFERENCES sales (sale_id) ON DELETE SET NULL,
  model      varchar(60) NOT NULL,          -- the Claude model that decided ("rules" without AI)
  decided_at timestamp NOT NULL DEFAULT localtimestamp,
  CONSTRAINT pump_fills_flagged_has_no_sale CHECK (decision = 'saved' OR sale_id IS NULL)
);
CREATE INDEX pump_fills_station_id_decided_at_idx ON pump_fills (station_id, decided_at);

-- A sale the pump reported by itself has no attendant to file it under when
-- no shift is open at the station.
ALTER TABLE sales ALTER COLUMN employee_id DROP NOT NULL;
