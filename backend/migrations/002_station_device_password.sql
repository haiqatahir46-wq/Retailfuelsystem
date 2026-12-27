-- Each gas station's own password. The station's device (its microcontroller)
-- signs in to the API with the station's id and this password, so it never
-- needs the owner's email login, and can only send data for its own
-- station. Stored only as a bcrypt hash (pgcrypto), like the owners'
-- passwords; NULL until the owner sets one, and then no device can sign in.
ALTER TABLE stations ADD COLUMN IF NOT EXISTS device_password_hash varchar(100);
