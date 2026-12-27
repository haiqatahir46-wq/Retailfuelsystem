-- 009: a station its owner has sold can be suspended.
--
-- A suspended station stays in its owner's list with all its history, but
-- it can't be used: the server records nothing new for it, and neither its
-- device nor the app's Station ID side can sign in to it. The owner can make
-- it active again (if the sale falls through). Moving it to the buyer's
-- account is done separately, on the server.
--
-- The status CHECK came with the column in 001, so PostgreSQL named it.
-- Find it by what it checks instead of assuming that name.
DO $$
DECLARE
  con_name text;
BEGIN
  FOR con_name IN
    SELECT conname FROM pg_constraint
    WHERE conrelid = 'public.stations'::regclass
      AND contype = 'c'
      AND pg_get_constraintdef(oid) LIKE '%status%'
  LOOP
    EXECUTE format('ALTER TABLE public.stations DROP CONSTRAINT %I', con_name);
  END LOOP;
END $$;

ALTER TABLE public.stations
  ADD CONSTRAINT stations_status_check CHECK (status IN ('active', 'pending', 'suspended'));
