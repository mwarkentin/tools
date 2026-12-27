# AGENTS.md

This repo is the source of [tools.michaelwarkentin.com](https://tools.michaelwarkentin.com):
small single-file HTML tools, published on every push to `main` to a
Cloudflare Worker with only static assets (`site/`, see `site/README.md`).

## Layout

- `*.html` at the top level: one file per tool. The filename is the URL:
  `foo.html` is served at `/foo`.
- `README.md`: the tool list. The build turns it into `index.html`.
- `<tool>-sw.js`: a tool's service worker, published as it is. Only Road trip
  weather has one, for roads with no signal; it's registered for that tool's
  address alone, so keep it from touching any other. See Road trip weather
  with no signal in `site/README.md`.
- `footer.js`: shared footer the build adds to every tool. Once `TIP_URL`
  holds the Stripe Payment Link, the footer and the header of the home page
  and colophon link to it as "Tip jar", tagged with
  `client_reference_id=tools-<slug>` so each payment shows which page it
  came from. Set it in both `footer.js` and `scripts/common.py`; a test
  checks they match.
- `telemetry.js`: error reporting through Sentry, which the build inlines
  into every tool's `<head>`. See Security.
- `analytics.js`: page views through Counterscale, which the build inlines
  into every page's `<head>`, the home page and colophon included. See
  Security.
- `static/`: the site's icons and home screen manifest, copied to the site's
  root. `scripts/draw_icons.py` draws the icons; see Home screen in
  `site/README.md`.
- `python/`: single-file Python scripts, published at `/python/<name>.py`.
- `macos/`: small macOS utilities, as Swift source plus an install script,
  published at `/macos/<name>`. See macOS utilities.
- `build.sh` and `scripts/`: assemble the site in `_site/` (never committed).
  The build also generates `index.html`, `colophon.html`, `sitemap.xml` and
  `tools.json`, so don't create those by hand.
- `reports/`: the Worker behind Road trip weather's 511 road reports,
  which keeps the 511 sites' keys and fetches them on a schedule. See
  `reports/README.md`.
- `accounts/`: the Worker for one passkey account across tools and games. It
  keeps what each site saves, encrypted on people's devices: Road trip weather's
  saved trips, and what three games keep. It also serves the account page at
  account.michaelwarkentin.com (`accounts/page/`), which isn't a tool and has
  stricter rules. It's the only part of the repo with npm dependencies.
  See `accounts/README.md`.
- `preview/`: the Worker that serves each pull request's preview of the site.
  The Preview workflow comments with its link; see Previews in
  `site/README.md`.
- `tests/`: pytest with Playwright.

## Rules for every tool

- One `.html` file with inline `<style>` and vanilla JavaScript in
  `<script type="module">`. No React, no JSX, no npm, no build step.
- Load libraries from `cdn.jsdelivr.net` or `cdnjs.cloudflare.com`, pinned
  to an exact version (`croner@10.0.1`, never `croner@10` or `croner`).
  Prefer a package's own ESM file; for a UMD-only package, use a classic
  `<script src>` and read its global from the module. The only other hosts
  are `browser.sentry-cdn.com`, for `telemetry.js`, and Counterscale's own
  address, for `analytics.js`.
- Phone first: usable at 375px wide with no sideways scrolling. Inputs,
  textareas and selects use `font-size: 16px` or larger so iOS doesn't zoom.
  Put a Copy button beside any output meant to be pasted elsewhere.
- Keep shareable state in the URL (query string or `#fragment`), updated
  with `history.replaceState` as it changes, so results can be bookmarked.
  Keep drafts and API keys in `localStorage`, never in the source. Prefix
  `localStorage` keys with the tool's name, because all tools share one origin.
- The `<head>` has a `<title>`,
  `<meta name="viewport" content="width=device-width, initial-scale=1">` and
  a one-sentence `<meta name="description" content="...">`. The index and
  colophon show that description.
- System font stack, two-space indentation, and dark mode support
  (`color-scheme: light dark` plus `prefers-color-scheme`).
- Small enough to rewrite from scratch: a few hundred lines.
- Don't make `<body>` a flex or grid container; wrap the tool in `<main>`
  so the footer lands below it. A tool can opt out of the footer with
  `<body data-hide-footer>`, and out of all telemetry and analytics with
  `<body data-no-telemetry>` (see Security).

## Adding or changing a tool

1. Look at the existing tools first and reuse their patterns: copy buttons,
   URL state, light and dark colours.
2. Create `foo.html` following the rules above.
3. Link it from `README.md` under the right heading:
   `- [Title](https://tools.michaelwarkentin.com/foo): what it does`.
4. Add `tests/test_foo.py` that drives the tool the way a person would:
   type input, check output. `tests/test_tools.py` already smoke-tests
   every tool.
5. Run `uv run pytest` and make sure it passes.
6. In the commit message, say what changed and include the URL of the chat
   or agent session that produced it. The colophon publishes those links.

## Commands

```sh
uv run playwright install chromium   # once
uv run pytest                        # builds the site into a temp dir, then tests it
uv run ./build.sh && python3 -m http.server -d _site 8000   # preview the real site
```

The smoke tests load every tool at 375px wide and fail on console errors,
uncaught exceptions, failed requests, sideways scrolling, text inputs under
16px or a missing footer. They also check the `<head>` metadata, CDN version
pins and the README link.

In a Claude Code on the web sandbox, the default network policy can block
`cdn.jsdelivr.net`, `cdnjs.cloudflare.com` and `browser.sentry-cdn.com`
(which `tests/test_telemetry.py` loads). A test failing with
`Failed: https://cdn.jsdelivr.net/...` means the sandbox can't reach the CDN,
not that the tool is broken. Ask for those hosts to be allowed. CI has full
network access.

## Security

- Every tool runs on the same origin, so any tool can read every other
  tool's `localStorage`, API keys included. Only add code that has been
  read; never host someone else's HTML here.
- This repo is public. Keep secrets, internal hostnames, project names and
  other work specifics out of tools, tests and commit messages.
- `telemetry.js` reports errors to Sentry, but tools hold pasted and typed
  text in the page, the URL and `localStorage`, so it sends only an error's
  type and stack trace, the page's path, the tool's name (a `tool` tag, to
  filter on), the browser and the release. No
  error messages (they can quote input), query strings, fragments,
  breadcrumbs, IP addresses or session replays. Keep it that way, and don't
  call Sentry from a tool. `telemetry.js` does nothing until `SENTRY_DSN` is
  set, and only runs on tools.michaelwarkentin.com. A tool whose input could
  be sensitive opts out with `<body data-no-telemetry>`, and the build then
  leaves `telemetry.js` and `analytics.js` off its page entirely, so nothing
  on it records anything. Log Prettifier does, because people paste logs
  into it. Anything added to either script later must keep that true.
  `tests/test_telemetry.py` types a marker string into a tool, makes it fail
  several ways and fails if the marker reaches Sentry. The SDK is pinned
  with an integrity hash; to update it, change the URL and the hash
  (`curl -s <url> | openssl dgst -sha384 -binary | openssl base64 -A`).
- `analytics.js` counts page views with
  [Counterscale](https://counterscale.dev), which runs on our Cloudflare
  account (installed with its own CLI, not from this repo). It does nothing
  until `COUNTERSCALE_URL` is set, and only runs on
  tools.michaelwarkentin.com. Each page view sends the page's path, never
  its query string or fragment, and the other site a visitor came from as
  its origin only; moves within the site have no referrer. Counterscale adds
  the browser and device from the user agent and the country from the IP
  address, which it doesn't keep, and sets no cookies. The tracker's own
  defaults would read a referrer and UTM tags from the query string, where
  tools keep their input, and watch `history.pushState`, so keep passing it
  `url`, `referrer` and `autoTrackPageviews: false`. It loads from jsDelivr
  with an integrity hash: update the version and hash together (the same
  command), and keep it on the version the Counterscale install runs.
  `tests/test_analytics.py` types a marker into a tool and fails if it
  reaches Counterscale.
- `analytics.js` also counts a few actions, such as a trip being checked in
  Road trip weather. A tool reports one with
  `dispatchEvent(new CustomEvent('tool-action', { detail: 'trip-checked' }))`,
  and only a name listed for that tool in `ACTIONS` is sent, at most once per
  page load, as a view of `/road-trip-weather/trip-checked` on a Counterscale
  site of its own, `tools-actions`, so page views stay as they are. A name
  says only that something happened: never add a place, a time, a number or
  anything typed to one, and never build one from input.
- A page with an account (`accounts/`; so far Road trip weather) must never send
  the server anything it can read. Seal whatever is added to an item with the
  site's key first, and never send a key, a code or a passkey's PRF result.
  `tests/test_road_trip_weather_account.py` fails if a place, a coordinate, a
  code or a key reaches it. Tools' key and token are in `localStorage`, like the
  trips themselves, so any tool here could read them. Never keep the account's
  own key there: it opens games' too, so it stays in the page's memory.
- The account page (`accounts/page/`) does hold that key, for ten minutes, in
  memory. Never have it keep anything in the browser, load or send anything
  elsewhere, or loosen `_headers`. `tests/test_account_page.py` checks.
- Copy `accounts/keys.js` into a page as it is, between `BEGIN KEYS` and `END
  KEYS`: changing how a key or box is made locks people out.
- `passkeys.html` explains accounts to people who aren't technical, with a copy of
  the same code locking pretend trips. When what an account keeps, or how, changes,
  change what it says too. It makes no real passkeys and sends nothing.

## APIs that work from the browser

These send CORS headers, so a tool can call them with `fetch()`:

- GitHub: `api.github.com` (60 unauthenticated requests an hour) and
  `raw.githubusercontent.com`
- Gists: `api.github.com/gists/<id>`
- PyPI: `pypi.org/pypi/<package>/json`
- Bluesky: `public.api.bsky.app/xrpc/...`
- iNaturalist: `api.inaturalist.org/v1/...`
- OSV.dev: `api.osv.dev/v1/query`
- Open-Meteo, for weather and town search, with no key:
  `api.open-meteo.com/v1/forecast` and
  `geocoding-api.open-meteo.com/v1/search` (10,000 calls a day,
  non-commercial; a tip jar is fine, ads and subscriptions aren't)
- OSRM, for driving routes: `router.project-osrm.org` and
  `routing.openstreetmap.de/routed-car` (community servers: one request a
  second at most)
- OpenFreeMap, for MapLibre map styles: `tiles.openfreemap.org/styles/...`
- Wikipedia: `en.wikipedia.org/w/api.php?origin=*&...` and
  `en.wikipedia.org/api/rest_v1/...`
- Québec's winter road conditions, live, with no key:
  `ws.mapserver.transports.gouv.qc.ca/swtq?service=wfs&...&outputformat=geojson`,
  with `bbox=<west>,<south>,<east>,<north>,urn:ogc:def:crs:OGC:1.3:CRS84`
  (CC BY 4.0)
- DriveBC's road events, Open511: `api.open511.gov.bc.ca/events?format=json&bbox=...`
- Environment Canada's weather warnings:
  `api.weather.gc.ca/collections/weather-alerts/items?f=json&bbox=...`
- US National Weather Service alerts, one point at a time, US only:
  `api.weather.gov/alerts/active?point=<lat>,<lon>`

`docs/road-conditions.md` has the research behind the last four, and the
road report services that need a key.

An API without CORS needs a server-side proxy such as a Cloudflare Worker.
Ask before adding one.

## Python scripts

Each script in `python/` is a single file that runs with `uv run`, from a
checkout or straight from its URL
(`uv run https://tools.michaelwarkentin.com/python/foo.py`). Start every
file with an inline script metadata block, and use click for command-line
options and httpx for HTTP:

```python
# /// script
# requires-python = ">=3.12"
# dependencies = [
#     "click",
#     "httpx",
# ]
# ///
```

## macOS utilities

Each utility in `macos/` is a single Swift file built with
`swiftc -O -swift-version 5` (no Xcode project, no packages) and an
`install-<name>.sh` beside it that builds it and, if it runs in the
background, installs a LaunchAgent. The installer works from a checkout and
straight from its URL (`curl -fsSL .../macos/install-<name>.sh | bash`),
downloading the Swift file when it isn't next to it, and takes `uninstall`.
CI runs on Linux, so `tests/` can only check the installers, with `swiftc`
and `launchctl` stubbed out; build the Swift on a Mac before committing.
