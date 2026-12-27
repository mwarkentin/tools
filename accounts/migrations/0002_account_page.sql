-- What the account page (page/) shows, so that people can tell their passkeys
-- and signed-in devices apart. All are null for those from before this. Times
-- are in milliseconds.

-- When a passkey was last used, and the app that keeps it, as the AAGUID that
-- app gives for every passkey it makes: Apple Passwords, say, but not whose.
ALTER TABLE passkeys ADD COLUMN used INTEGER;
ALTER TABLE passkeys ADD COLUMN app TEXT;

ALTER TABLE sessions ADD COLUMN made INTEGER;
ALTER TABLE codes ADD COLUMN made INTEGER;
