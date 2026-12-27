-- One account for tools and games (accounts.js). What's saved, and the key that
-- opens it, are encrypted on people's own devices: every box and wrap here is
-- AES-GCM that this database can't open. Times are in milliseconds.

-- v goes up with every change to an account's items, whichever site made it.
CREATE TABLE accounts (
  id TEXT PRIMARY KEY,
  v INTEGER NOT NULL DEFAULT 0,
  made INTEGER NOT NULL,
  seen INTEGER NOT NULL
) WITHOUT ROWID;

-- The passkeys that sign in to it, from any site. wrap is the account's key,
-- encrypted with a secret only that passkey can make, or null until its device
-- has sent it.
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

-- Signed-in devices, by the SHA-256 of the token each holds. A session is for
-- one site. proved is when its device last showed it has the whole account, by a
-- passkey or the recovery code, or 0 for one added with a one-time code.
CREATE TABLE sessions (
  hash TEXT PRIMARY KEY,
  account TEXT NOT NULL,
  site TEXT NOT NULL,
  proved INTEGER NOT NULL,
  seen INTEGER NOT NULL
) WITHOUT ROWID;
CREATE INDEX sessions_account ON sessions (account);

-- One-time codes to add a phone to one site (kind join, with a site and an end),
-- and recovery codes for the whole account (kind recovery, with neither). id and
-- the key that opens box both come from the code, which is never sent here.
CREATE TABLE codes (
  id TEXT PRIMARY KEY,
  account TEXT NOT NULL,
  kind TEXT NOT NULL,
  site TEXT,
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

-- What each site has saved. at is when a device last changed it, and the newest
-- wins; v is the account's version then. A null box is one that was removed.
CREATE TABLE items (
  account TEXT NOT NULL,
  site TEXT NOT NULL,
  id TEXT NOT NULL,
  v INTEGER NOT NULL,
  at INTEGER NOT NULL,
  box TEXT,
  PRIMARY KEY (account, site, id)
) WITHOUT ROWID;
CREATE INDEX items_v ON items (account, site, v);
