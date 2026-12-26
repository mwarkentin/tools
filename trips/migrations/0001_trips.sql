-- Saved trips for Road trip weather (trips.js). Trips and the key that opens
-- them are encrypted on people's own devices: every box and wrap here is
-- AES-GCM that this database can't open. Times are in milliseconds.

-- A trip list. v goes up with every change to its trips.
CREATE TABLE accounts (
  id TEXT PRIMARY KEY,
  v INTEGER NOT NULL DEFAULT 0,
  made INTEGER NOT NULL,
  seen INTEGER NOT NULL
) WITHOUT ROWID;

-- The passkeys that sign in to it. wrap is the list's key, encrypted with a
-- secret only that passkey can make, or null until its device has sent it.
CREATE TABLE passkeys (
  id TEXT PRIMARY KEY,
  account TEXT NOT NULL,
  public_key TEXT NOT NULL,
  counter INTEGER NOT NULL,
  transports TEXT NOT NULL,
  wrap TEXT,
  made INTEGER NOT NULL
) WITHOUT ROWID;
CREATE INDEX passkeys_account ON passkeys (account);

-- Signed-in devices, by the SHA-256 of the token each holds.
CREATE TABLE sessions (
  hash TEXT PRIMARY KEY,
  account TEXT NOT NULL,
  seen INTEGER NOT NULL
) WITHOUT ROWID;
CREATE INDEX sessions_account ON sessions (account);

-- One-time codes to add a phone (kind join, with an end) and recovery codes
-- (kind recovery, with none). id and the key that opens box both come from the
-- code, which is never sent here.
CREATE TABLE codes (
  id TEXT PRIMARY KEY,
  account TEXT NOT NULL,
  kind TEXT NOT NULL,
  box TEXT NOT NULL,
  expires INTEGER
) WITHOUT ROWID;
CREATE INDEX codes_account ON codes (account);

-- What a device has been asked to sign, for a few minutes and one use.
CREATE TABLE challenges (
  id TEXT PRIMARY KEY,
  challenge TEXT NOT NULL,
  account TEXT NOT NULL,
  kind TEXT NOT NULL,
  expires INTEGER NOT NULL
) WITHOUT ROWID;

-- The trips. at is when a device last changed it, and the newest wins; v is the
-- list's version then. A null box is a trip that was removed.
CREATE TABLE trips (
  account TEXT NOT NULL,
  id TEXT NOT NULL,
  v INTEGER NOT NULL,
  at INTEGER NOT NULL,
  box TEXT,
  PRIMARY KEY (account, id)
) WITHOUT ROWID;
CREATE INDEX trips_v ON trips (account, v);
