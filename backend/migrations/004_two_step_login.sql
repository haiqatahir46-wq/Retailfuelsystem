-- Two-step login: after the password, an owner who turned it on types the
-- 6-digit code from an authenticator app on their phone (app/totp.py).
-- The shared secret is stored only encrypted (pgcrypto pgp_sym_encrypt with
-- TWO_STEP_KEY from .env), so reading the table alone can't make codes.
-- two_step_pending holds a new secret until a first code from the phone
-- confirms it.
ALTER TABLE users ADD COLUMN IF NOT EXISTS two_step_secret bytea;
ALTER TABLE users ADD COLUMN IF NOT EXISTS two_step_pending bytea;
ALTER TABLE users ADD COLUMN IF NOT EXISTS two_step_enabled boolean NOT NULL DEFAULT false;
ALTER TABLE users ADD CONSTRAINT users_two_step_has_secret
  CHECK (NOT two_step_enabled OR two_step_secret IS NOT NULL);
