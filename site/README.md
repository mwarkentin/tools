# tools-site: the live site on Workers static assets

`tools-site` serves tools.michaelwarkentin.com from Cloudflare: the whole of
`_site/`, as `build.sh` assembles it, as static assets with no code
(`wrangler.toml`). It took over from GitHub Pages the way
games.michaelwarkentin.com did.

## How it serves the site

- **Addresses.** `/foo` serves `foo.html` and `/` serves `index.html`; query
  strings and fragments are left alone, so URL state keeps working.
- **`.html` and trailing-slash addresses redirect:** `/foo.html` is a 307 to
  `/foo`, query string kept, and so is `/foo/`.
- **Caching:** every file is `public, max-age=0, must-revalidate` with an
  ETag, so a deploy shows up at once and an unchanged file revalidates as a
  304.
- **Only tools.michaelwarkentin.com:** `telemetry.js` and `analytics.js` only
  run there, and every tool shares that one origin and its `localStorage`.
- **No other address.** `workers_dev` and `preview_urls` are off: the Worker
  answers only through its route. Pull request previews come from a Worker of
  their own (see Previews).

## Deploying

`.github/workflows/deploy.yml` builds the site with `build.sh` and runs
`wrangler deploy` here, on every push to `main` and by hand. It's skipped
until mwarkentin/infra (`tools.tf`) sets the `CLOUDFLARE_ACCOUNT_ID`
variable and the `CLOUDFLARE_API_TOKEN` secret.

## Home screen

The home page can be added to a phone's home screen as **Tools**, where it
opens without the browser's address bar. The files are in `static/`, which
the build copies to the site's root:

- `manifest.webmanifest` names the app and lists its icons. The home page
  and colophon link to it, with the icons, from `HOME_SCREEN` in
  `scripts/common.py`.
- `icon.svg`, `icon-192.png` and `icon-512.png` are a white map pin with a
  yellow sun behind it, for a place and its weather, on the site's link blue.
  `icon-maskable-512.png` keeps the drawing inside the part Android doesn't
  crop.
- `apple-touch-icon.png` and `favicon.ico` sit at the root because iOS and
  browsers look for them there on any page, so tools get the icon without
  linking it.

To change the icon, edit `scripts/draw_icons.py` and run
`uv run scripts/draw_icons.py`, then commit the files it writes. The site
needs a connection, apart from Road trip weather (below).

## Road trip weather with no signal

`road-trip-weather-sw.js` is a service worker that keeps that one page, its
footer and its map library on the device, so it opens on a road with no
signal. The page registers it after a route has been checked, with its own
address as the scope, so no other tool ever goes through it.

The page still comes from the network first, so a deploy shows up on the next
load, and the kept copy answers only if the network fails or takes over four
seconds. If the worker itself ever misbehaves, deploy one that does nothing
but `registration.unregister()` at the same address; deleting the file leaves
it running where it's installed.

## Places to stop

Road trip weather suggests places with gas, coffee and food near each break,
from OpenStreetMap's data. The site serves its own copy, at `/stops`: one
small JSON file for each degree of latitude and longitude, and `index.json`,
which lists them and says what day the data is from.

- **Building it:** the **Places to stop** workflow
  (`.github/workflows/stops.yml`) runs on the 5th of each month, and when it
  or `scripts/build_stops.py` changes. It downloads
  [Geofabrik's](https://download.geofabrik.de/north-america.html) extracts
  for Canada and the US one after another, keeps the gas stations and the
  coffee and food within 500 m of one, and puts them on the `stops-data`
  release as `stops.tar.gz`. Then it starts a deploy. Geofabrik refuses some
  of GitHub's machines, so a run can fail with `Could not connect to server`.
  It tries again on the 6th and 7th if it has to, and the site keeps the last
  data meanwhile. To cover somewhere else, add its extract to the list.
- **Serving it:** the deploy and preview workflows download that file into
  the built site (`scripts/fetch_stops.sh`), so the data is never committed.
  A local build has none.
- **Licence:** © OpenStreetMap contributors, under the
  [ODbL](https://www.openstreetmap.org/copyright). The page has to say so.

## Previews

Every pull request gets its own copy of the site at
`https://pr-<number>-tools-preview.mwarkentin.workers.dev`, built from its
branch merged with `main`. The **Preview** workflow
(`.github/workflows/preview.yml`) makes it, and comments on the pull request
with links to it and to the tools that changed.

- **Hosting:** a [Worker Preview](https://developers.cloudflare.com/workers/previews/)
  of `tools-preview` (`preview/wrangler.toml`), a Worker with nothing but
  static assets, as games and colourio do it. It's never deployed to
  production, and `wrangler preview` makes it on first use, so it needs
  nothing in mwarkentin/infra.
- **Apart from the live site:** each preview is its own origin with its own
  `localStorage`, and `telemetry.js` and `analytics.js` don't run there.
- **Public:** anyone with the link can open it, as they can the pull request.
  Cloudflare asks search engines not to index it.
- **Saved trips:** one that changes `trips/` or Road trip weather gets its own
  copy of the saved trips Worker too, with test trips (`trips/README.md`). One
  that changes `accounts/` gets its own copy of the accounts Worker, with test
  accounts (`accounts/README.md`).
- **Cleanup:** the preview is deleted when the pull request closes.
- **Token:** it uses the deploy workflow's `CLOUDFLARE_API_TOKEN`, which can
  upload Workers. Pull requests from forks get no secrets and no preview.

## How the domain reaches it

All in mwarkentin/infra: a Workers route sends
`tools.michaelwarkentin.com/*` to `tools-site` (`worker_domains.tf`), and the
`tools` record is a proxied placeholder (`dns_michaelwarkentin.tf`) that
only exists so Cloudflare answers for the name. Wrangler leaves the route
alone because `wrangler.toml` declares no `routes`. Keep it that way.

## Rolling back a bad deploy

Roll the Worker back to the version before. The next push to `main` deploys
again, so fix or revert there too.

```sh
cd site
npx wrangler@4.151.0 deployments list    # each version's message is its commit
npx wrangler@4.151.0 rollback <version-id> --message "Back to <commit>"
```
