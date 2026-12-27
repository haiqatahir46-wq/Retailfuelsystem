-- 010: the sales forecast's neural network (app/forecast.py, app/neural_net.py).
--
-- One row per trained network: what it learned from, how well it did on the
-- test days it never trained on, and every weight and bias (weights, as
-- JSON), so the API uses the same network all day and anyone can look at
-- what the neurons learned. The API trains one a day; the newest 30 are kept.
--
-- The test errors are WAPE: the share of the litres the forecast got wrong
-- (0.0612 = 6.12%), for the network and for two simple rules ("same day
-- last week" and "28-day average"). They are empty when no station has the
-- 91 days of sales a test period needs.
CREATE TABLE IF NOT EXISTS public.forecast_models (
  model_id             serial PRIMARY KEY,
  trained_at           timestamptz NOT NULL DEFAULT now(),
  trained_for          date NOT NULL,           -- the station-local day; its sales data ends the day before
  window_days          integer NOT NULL CHECK (window_days > 0),
  horizon_days         integer NOT NULL CHECK (horizon_days > 0),
  hidden_neurons       integer NOT NULL CHECK (hidden_neurons > 0),
  series_count         integer NOT NULL CHECK (series_count >= 0),
  train_samples        integer NOT NULL CHECK (train_samples > 0),
  validation_samples   integer NOT NULL CHECK (validation_samples >= 0),
  test_samples         integer NOT NULL CHECK (test_samples >= 0),
  epochs               integer NOT NULL CHECK (epochs >= 0),
  test_error_network   numeric(8,4) CHECK (test_error_network >= 0),
  test_error_last_week numeric(8,4) CHECK (test_error_last_week >= 0),
  test_error_average   numeric(8,4) CHECK (test_error_average >= 0),
  weights              jsonb NOT NULL
);

CREATE INDEX IF NOT EXISTS forecast_models_newest ON public.forecast_models (trained_for DESC, model_id DESC);
