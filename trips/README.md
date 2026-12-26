# tools-trips: saved trips on more than one phone

Road trip weather keeps saved trips in the browser. Someone who creates an
account also keeps them here, so they're on their other phone too, or a new
one. An account is a passkey: there's no name, email or password. This Worker
checks passkeys and keeps the trips, which arrive encrypted.

It answers at `trips.michaelwarkentin.com`, to the live site's pages only.
`trips.js` lists its requests; `worker.js` is only the way in, since
Cloudflare takes anything else a Worker's main file exports for a handler.

## What it can and can't read

Each account has one key, made on the phone that created it. Trips are sealed
with it (AES-GCM) before they're sent, and it's never sent itself, only
wrapped, in ways the server can't undo:

| Wrapped by | Kept in | Used when |
|---|---|---|
| A secret only that passkey can make (WebAuthn's PRF extension) | `passkeys.wrap` | Signing in |
| A secret from a 12-character code, shown for ten minutes and used once | `codes`, kind `join` | Adding another phone |
| A secret from a 20-character code, kept until it's replaced | `codes`, kind `recovery` | Every passkey and phone is lost |

A code never gets here either. The page stretches it (PBKDF2, 600,000 rounds)
into a name to look it up by and the secret, and sends the name.

So the database holds random ids, public keys, when each trip changed and how
many there are, but no places, dates or names. It can't bring back a list whose
passkeys, phones and recovery code are all gone.

## Rules

- **Never log or keep** what's sent, tokens or addresses. Invocation logs are
  off for that reason. Sessions are kept as a SHA-256 of their token, and the
  limit on requests is Cloudflare's own count.
- **Never change `RP_ID`.** Passkeys are made for `michaelwarkentin.com`, so
  that games could take the same ones, and stop working if it changes.
- **Keep a passkey's name general.** Phones list one as "My account" for
  michaelwarkentin.com. It keeps the name it was made with: the first few say
  "My trips", and still work.
- **The page's constants are part of the format** too: `PRF_INPUT`, the rounds
  and what each box is sealed for. Changing one locks people out.

## Syncing

A phone sends the trips it has changed and the version it last heard, and gets
back everything that has changed since. Each trip carries when it last changed,
and the newest wins; one that's removed stays as an empty row, so that phones
that were off hear of it. The page does this as it opens, a second after a
change, when it's back in view or online, and every minute while it's showing.

An account nobody opens for a year is deleted, by a daily tidy-up.

## Setting it up

mwarkentin/infra (`tools.tf`) makes the databases and hands their ids to this
repo as the `TRIPS_DB_ID` and `TRIPS_PREVIEWS_DB_ID` variables. **Deploy saved
trips** (`.github/workflows/trips.yml`) then applies the migrations and
deploys, on every push to `main` that changes `trips/`. The address is a custom
domain in infra's `worker_domains.tf`, added once the first deploy has made the
Worker. There are no secrets.

A deployed migration can't be changed: add another file to `migrations/`.

## Previews

A pull request that changes `trips/` or Road trip weather gets its own copy at
`https://pr-<number>-tools-trips-preview.mwarkentin.workers.dev`, which its
copy of the site uses (`wrangler.preview.toml`). All of them share a database
of test trips, and passkeys made in one work in the others. They're for
`mwarkentin.workers.dev`, so never for the live site.

## Tests

```sh
cd trips && npm ci && npm test              # the Worker, with real signatures
uv run pytest tests/test_road_trip_weather_account.py   # the page and the Worker together
```

`test/serve.js` runs the Worker over a database in memory, for the page's
tests. Cloudflare's own runtime can differ from Node: try
`npx wrangler@4.151.0 dev` before changing how it's put together.
