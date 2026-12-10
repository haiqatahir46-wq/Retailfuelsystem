-- A CNIC is unique per owner, not across the whole database. Before, one
-- person couldn't work for two owners, and adding them told the second
-- owner that someone else already employs them (audit finding F8). An
-- owner still can't add the same person twice. Every existing row already
-- obeys the new rule (the old one was stricter).
ALTER TABLE employees DROP CONSTRAINT IF EXISTS employees_cnic_key;
ALTER TABLE employees ADD CONSTRAINT employees_owner_cnic_key UNIQUE (owner_id, cnic);
