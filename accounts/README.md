# accounts: one passkey account for tools and games

Someone who creates an account has what they've saved on every phone they use,
on [tools](https://tools.michaelwarkentin.com) and
[games](https://games.michaelwarkentin.com) alike. An account is a passkey:
there's no name, email or password. This Worker checks passkeys and keeps each
site's saved items, which arrive encrypted.

Road trip weather keeps its saved trips here, and in mwarkentin/games so do
Letterfield (which surveyor you are), War and Fogbound. Wet Paint, there too,
keeps nothing here, and uses it to let someone signed in share more paintings
(see Passes). It took the place of a Worker for trips alone, whose accounts
didn't come along: that page says to make a new one, and the trips on the phone
go into it.

It answers at `account.michaelwarkentin.com`, to our own pages only, and serves
one page there itself, for looking after an account (see The account page).
`accounts.js` lists its requests, `keys.js` is how pages encrypt what they send,
and `worker.js` is only the way in, since Cloudflare takes anything else a
Worker's main file exports for a handler.

## What it can and can't read

Each account has one key, made on the phone that created it, and never sent. It
opens nothing by itself: each site's own key is made from it, and items are
sealed with that (AES-GCM) before they're sent. What the server holds of the
keys is wrapped in ways it can't undo:

| What | Wrapped by | Kept in | Used when |
|---|---|---|---|
| The account's key | A secret only that passkey can make (WebAuthn's PRF extension) | `passkeys.wrap` | Signing in |
| The account's key | A secret from a long code, kept until it's replaced | `codes`, kind `recovery` | Every passkey and phone is lost |
| One site's key | A secret from a short code, shown for ten minutes and used once | `codes`, kind `join` | Adding a phone to that site |

A code never gets here either. The page stretches it (PBKDF2, 600,000 rounds)
into a name to look it up by and the secret, and sends the name.

So the database holds random ids, public keys, when each passkey was made and last
used and which app it's in, when each device signed in, which site an item is for,
when it changed and how many there are, but not what's in any. It can't bring back an
account whose passkeys, phones and recovery code are all gone.

## Keeping the sites apart

Every tool can read every other tool's `localStorage`, and so can every game, so
a mistake on one site mustn't give away the other's:

- **Sessions are for one site.** The Worker goes by the page's origin (`SITES`),
  not by anything the page says. A session made on games is refused from tools,
  and reads, changes and forgets only games' items.
- **A page keeps only its site's key,** never the account's. After a passkey or
  the recovery code is used it holds the account's in memory, for the ten minutes
  that counts for at most, and never in `localStorage`. So a passkey that won't
  give its secret as it's made is used once more before the account is made.
- **What reaches the whole account needs a passkey,** or the recovery code, used
  in the last ten minutes: adding a passkey, making a recovery code, and
  forgetting anything. Otherwise the answer is 428, and the page has them sign in
  again. A phone added with a one-time code can't do these until it signs in with
  a passkey.

Tools can still read each other's, as can games: they share an origin.

## The account page

`page/` is the page at `account.michaelwarkentin.com`: someone's passkeys, their
recovery code, where they're signed in, how much each tool and game keeps, and
deleting it all. Signing in, signing out and syncing stay in each tool and game,
and so does making an account.

It has an address of its own because it holds the key to the whole account, and
tools and games can each read what the others on their site keep. So keep it apart:

- **It keeps nothing in the browser.** The session and the key are in the page's
  memory for ten minutes, or until it's left, and then the passkey is asked for again.
- **It runs only its own files.** `page/_headers` has a policy that refuses any
  other script, any request elsewhere, being framed, and text made into markup
  (`account.js` makes elements, never HTML). No telemetry, analytics or libraries;
  `no-transform` keeps Cloudflare from adding its own.
- **It's a site of its own in `SITES`,** `account`, and only that site can ask for
  what it does: listing what there is, removing a passkey, and signing out other
  devices. Each needs a passkey or the recovery code used in the last ten minutes.
- **The last passkey that can open an account can't be removed.** Someone who has
  lost it uses the recovery code to add another first.

`page/keys.js` is a copy of `keys.js`, since only that folder is served; a test
checks. Dates and apps are missing for passkeys and devices from before the page.
An app is known by its AAGUID, which not all give: `APPS` in `account.js` names
those we're sure of.

## Rules

- **Never log or keep** what's sent, tokens or addresses. Invocation logs are
  off for that reason. Sessions are kept as a SHA-256 of their token, and the
  limit on requests is Cloudflare's own count.
- **Never change `RP_ID`.** Passkeys are made for `michaelwarkentin.com`, and
  stop working if it changes.
- **Never change `keys.js`** once a page uses it, or a site's name in `SITES`: it
  locks people out. Pages have copies of it, and `test/keys.test.js` holds the
  answers that each must give.
- **Keep a passkey's name general.** Phones list one as "My account" for
  michaelwarkentin.com, for good, whichever site it was made on.

## Syncing

A device sends the items it has changed and the version it last heard, and gets
back everything on its site that has changed since. Each item carries when it
last changed, and the newest wins; one that's removed stays as an empty row, so
that devices that were off hear of it. A site can have 300 items in an account,
of up to about 6 KB each. Tools or games that share a site share those, so start
an item's id with whose it is, like `road-trip-weather_`. Ids aren't encrypted:
make the rest random, or a fixed word like `settings`, never anything about
what's inside.

An account nobody opens for a year, on any site, is deleted by a daily tidy-up.

## Passes

Another Worker of ours sometimes needs to know who's asking, as the games' does to
count the paintings someone has shared from Wet Paint. A page never sends it the
account's token or id. It gets a pass here instead (`passes`, for one thing, like
`paintings`), and sends that:

1. The page asks for a pass with its token, and gets a random one, good for five
   minutes and one use.
2. The other Worker trades it in (`passes/use`), sending the page's own `Origin`.
   It gets back `who`, a SHA-256 of the site, the thing and the account's id: the
   same every time, and different for another thing or site.

So that Worker can tell one account from another, and can't act for one or work
out which it is. What it keeps under a `who` isn't here, and isn't encrypted.

**Shared paintings go with the account.** Before an account is deleted, by its
owner or by the yearly tidy-up, this Worker gives the games' one a pass at
`PAINTINGS_FORGET`, to delete all it shared. If that fails the account stays, and
the answer is 503: try again later. The test copies don't have `PAINTINGS_FORGET`,
since each preview has a games Worker of its own; what they share goes after a
month anyway.

## Setting it up

mwarkentin/infra (`accounts.tf`) makes the databases and hands their ids to this
repo as the `ACCOUNTS_DB_ID` and `ACCOUNTS_PREVIEWS_DB_ID` variables. **Deploy
accounts** (`.github/workflows/accounts.yml`) then applies the migrations and
deploys, on every push to `main` that changes `accounts/`. The address is a
custom domain in infra's `worker_domains.tf`, added once the first deploy has
made the Worker. There are no secrets.

A deployed migration can't be changed: add another file to `migrations/`.

## Previews

Two kinds of test copy (`wrangler.preview.toml`), both for the previews of tools
and games only:

- `https://main-accounts-preview.mwarkentin.workers.dev` is always there. **Deploy
  accounts** keeps it as the live one is. Tools' previews use it, and games' can.
- `https://pr-<number>-accounts-preview.mwarkentin.workers.dev` is for a pull
  request here that changes `accounts/`, whose copy of the site uses it, and goes
  when that closes.

Each has the account page too. They share a database of test accounts, so a passkey made in one works in the
others, and a pull request's migrations reach them all. Passkeys there are for
`mwarkentin.workers.dev`, so never for the live sites.

## Tests

```sh
cd accounts && npm ci && npm test   # the Worker, with real signatures, and keys.js
uv run pytest tests/test_road_trip_weather_account.py tests/test_account_page.py   # the pages and the Worker together
```

`pytest` runs the first too (`tests/test_accounts_worker.py`). `test/serve.js`
runs the Worker over a database in memory, with the account page, for the second. Cloudflare's own
runtime can differ from Node: try `npx wrangler@4.151.0 dev` before changing how
it's put together.
