# Road conditions for Road trip weather

Research into adding reported road conditions, closures and weather
warnings to Road trip weather, on a best-effort basis across Canada and
the United States. Done on 2026-12-21, by calling each source from a
sandbox, with the tools site's origin, to see whether it needs a key and
whether a page may read it (CORS).

## In short

- **No single source covers either country.** Road conditions are
  published province by province and state by state, so coverage is a
  patchwork. Best effort is the right goal.
- **A page can read some of them directly today:** Québec's winter road
  conditions, British Columbia's DriveBC events, and the official weather
  warnings for all of Canada and all of the US. Together these need no key
  and no server, and the page shows them now.
- **Most of the rest come from one vendor's 511 platform.** It serves New
  Brunswick, Nova Scotia, Newfoundland and Labrador, Ontario, Manitoba,
  Saskatchewan, Alberta, Yukon, Maine, New Hampshire, Vermont and about ten
  other states. One adapter reads them all, but each site needs its own
  free developer key and allows ten calls a minute. That means a small
  Cloudflare Worker that keeps the keys, polls each site, and serves one
  cached copy to every visitor.
- **Conditions are reports of now, not forecasts.** They're worth showing
  for the first few hours of a drive and for closures, and should be kept
  visibly apart from the forecast, which stays the main thing the page
  shows.

## What "road conditions" covers

1. **Surface conditions:** what crews report on each stretch of highway:
   bare, wet, partly snow covered, snow packed, icy, closed. Mostly winter
   only, and mostly major highways.
2. **Events:** closures, collisions, construction and other incidents, at
   a point or along a stretch, all year.
3. **Official weather warnings:** snowfall, freezing rain, blowing snow
   and the like, from Environment and Climate Change Canada and the US
   National Weather Service, as areas on a map. These are forecasts too,
   so unlike the other two they also apply to later in a drive.

## Sources tested

"Browser" means a page on tools.michaelwarkentin.com can fetch it: no key,
and CORS allows the site.

### Canada

| Where | Source | Key | Browser | What it has |
|---|---|---|---|---|
| Québec | Transports Québec winter road conditions (WFS, GeoJSON) | No | Yes | Surface condition, visibility, snowplough on the road, per highway segment, in English and French |
| British Columbia | DriveBC Open511 API | No | Yes (`*`) | Road conditions, construction and incidents, as lines and points |
| New Brunswick, Nova Scotia, Newfoundland and Labrador, Ontario, Manitoba, Saskatchewan, Alberta, Yukon | 511 platform API (`/api/v2/get/winterroads`, `/api/v2/get/event`) | Yes, free, per site | Not testable without a key | Surface conditions with each stretch as an encoded polyline, and events with coordinates, severity and full-closure flag |
| All of Canada | ECCC weather alerts (OGC API, `api.weather.gc.ca`) | No | Yes (`*`) | Warnings, watches and advisories as polygons, filterable by bounding box |
| Prince Edward Island, Northwest Territories, Nunavut | Not found | | | |

Québec's events (closures and incidents, as on Québec 511) weren't found
as an open feed. Only its winter conditions are open data.

### United States

| Where | Source | Key | Browser | What it has |
|---|---|---|---|---|
| Maine, New Hampshire, Vermont (New England 511), Idaho, Alaska, Arizona, Georgia, Florida, Wisconsin, Louisiana, Utah, Pennsylvania | Same 511 platform API as above | Yes, free, per site | Not testable without a key | As above, where the state reports winter conditions |
| New York, Minnesota, Washington, Oregon, California, Ohio, Colorado and others | Each state's own system | Mostly yes | Not tested | Varies |
| 38 states and the National Park Service | Work Zone Data Exchange (WZDx) feeds, listed in a registry on `data.transportation.gov` | 29 of 45 feeds need none | Registry yes; feeds vary | Work zones only: lane closures and construction, in one standard GeoJSON format |
| All of the US | NWS alerts (`api.weather.gov`) | No (asks for a User-Agent) | Yes (`*`) | Warnings, watches and advisories, by point, zone or area |

There's no national road-condition feed in the US. Commercial traffic
services (HERE, TomTom) sell incident data that covers both countries,
with keys, quotas and terms on caching and showing it. They weren't
tested.

### What was checked, in detail

- **Québec:** the continuous resource on Données Québec is a live WFS:
  `https://ws.mapserver.transports.gouv.qc.ca/swtq?service=wfs&version=2.0.0&request=getfeature&typename=ms:conditions_routieres&srsname=EPSG:4326&outputformat=geojson`.
  It sends `Access-Control-Allow-Origin` with the requesting origin. The
  whole province was 448 segments and 1.3 MB on the day. Adding
  `&bbox=<lat1>,<lon1>,<lat2>,<lon2>,EPSG:4326` returns just an area (12 KB
  around Saint-Hyacinthe). Fields include `NomRoute`, `LocalisationDebutEN`
  and `LocalisationFinEN`, `DescriptionEtatChausseeEN` ("Partly Snow
  Covered", "Bare and Wet", "Snow Covered", "Bare and Dry", "Snow Packed",
  "Partly Ice Covered", "Ice Covered"), `DescriptionVisibiliteEN`,
  `IndicateurPresenceLamesNeige` and `EnVigueurDepuis`. It's updated on
  every change from October 15 to April 15. Licence: CC BY 4.0.
- **British Columbia:**
  `https://api.open511.gov.bc.ca/events?format=json&status=ACTIVE` returned
  357 events: 234 road conditions ("Slippery sections between…"), 107
  construction and 16 incidents, with severity MINOR or MAJOR and a line or
  point each. It filters by area too (`bbox`).
- **The 511 platform:** every site listed answered
  `<Error><Message>Invalid Key</Message></Error>` without a key, at the
  same paths. New Brunswick's documentation says a key comes with a free
  account, goes in the `key` query parameter, and allows ten calls every
  60 seconds. Its winter roads carry `Primary-Condition` and
  `Secondary-Conditions` (the TAC terms: bare, partly covered, covered,
  closed), `Visibility`, `RoadwayName`, `LocationDescription`,
  `EncodedPolyline` and `LastUpdated`. Its events carry `EventType`,
  `Description`, `Severity`, `IsFullClosure`, `Latitude` and `Longitude`,
  and an `EncodedPolyline` for a stretch. The error responses sent no CORS
  header, so whether keyed responses do is unknown. It doesn't matter for
  the design below.
- **Weather alerts:**
  `https://api.weather.gc.ca/collections/weather-alerts/items?f=json&bbox=<lon1>,<lat1>,<lon2>,<lat2>`
  and `https://api.weather.gov/alerts/active?point=<lat>,<lon>` both
  answered with `Access-Control-Allow-Origin: *`. The NWS one refuses
  points outside the US.

## How it could work

### In the page, with no server

Québec, British Columbia and both weather-alert services can be fetched
by the page, like the forecast is now:

1. After the route is found, take its bounding box, and fetch from each
   source whose area it touches: Québec and BC by their boxes, alerts by
   box (Canada) or by a few points along the route (US).
2. Match each condition to the route: a stretch counts if the route runs
   along it, within about 100 m for most of its length. A point event
   counts if it's within about 100 m of the route. A warning counts where
   the route passes through its area.
3. Show what matched (see Showing it).

This adds no infrastructure, and covers a trip within Québec or BC, and
warnings anywhere.

### A Worker for the 511 platform

The keyed sites need a server between them and the page:

- **Keys:** each is a free developer key from that site's account page,
  kept as a Worker secret. Never in the page, which is public, and the
  sites ask for keys per developer, not per visitor.
- **Ten calls a minute per site:** visitors can't each call the site. The
  Worker polls each site on a schedule, a cron trigger every 5 or 10
  minutes for winter roads and events, which stays well inside the limit,
  and stores the latest copy (Cache API, KV or R2).
- **One shape:** it converts each site's answer to one GeoJSON shape for
  the page: source, kind (condition, closure, incident, construction),
  severity, text, when it was reported, and geometry (decoding the
  polylines). Québec, BC and WZDx could go through the same adapter later,
  if the page should fetch one feed rather than several.
- **By area:** the page asks for the route's bounding box and gets only
  what's in it, with CORS for the tools site.
- **Where it lives:** `reports/` in this repo, like `site/` and
  `preview/`, deployed by wrangler from the "Deploy road reports"
  workflow. Its KV namespace, domain (`roads.michaelwarkentin.com`) and
  deploy token are in mwarkentin/infra (`tools.tf`), like the games'
  leaderboard. The 511 keys are the Worker's own secrets, set with
  `wrangler secret put`.

Each jurisdiction is a few lines of configuration once the adapter exists:
its base URL and its key. Ones the platform doesn't serve (New York,
Minnesota, Washington, Oregon, California, Ohio, Colorado) would each need
an adapter of their own, and are the least worth the effort.

### Showing it

- **A layer of its own.** "Reported now", kept apart from the forecast.
  On the map, as a thin line beside the route or as markers. In "Along the
  way", as a line under the place, like "Partly snow covered, reported
  8:40 PM".
- **Only where it still means something.** A stretch the drive reaches
  within about three hours shows its condition plainly. Further along,
  it's shown faded, or left out, since it will likely have changed.
  Closures show whenever the drive reaches them, since they're often
  planned and still in place.
- **Closures in the headline.** A full closure on the route matters more
  than any forecast: "Route 185 closed near Dégelis" belongs above the
  weather, with the road choice right below to pick another way.
- **Warnings beside the forecast.** An official warning where the drive
  passes, at the time it passes, is the one piece of this that's a
  forecast. It can go in the headline's facts ("Snowfall warning near
  Edmundston").
- **Say what's covered.** A route through places with no source should
  say so ("No road reports for Maine"), so no reports isn't read as clear
  roads.
- **Credit the sources** as their licences ask, in the page's notes:
  Transports Québec (CC BY 4.0), DriveBC (Open Government Licence –
  British Columbia), and each 511 site.

## A plan, best effort

1. **In the page (done):** Québec's winter conditions, DriveBC events,
   and ECCC and NWS warnings, with coverage said for every route. No
   infrastructure. Each row of "Along the way" shows the worst report on
   its stretch and any warning in force when the drive gets there, the
   map draws reported stretches dashed beside the route, and the verdict
   names closures and warnings.
2. **A Worker (done; sites go live as their keys come):** the 511 platform, through
   `tools-road-reports` (`reports/`, see `reports/README.md`). Every five
   minutes it fetches each site that has a key, two calls a site, into KV,
   and answers the page by bounding box in the same shape as Québec's and
   DriveBC's reports. The page asks it for the route's box, lists and
   credits the sites it has reports from, and says so when it can't reach
   it. New Brunswick, Nova Scotia, Ontario and New England 511 come first;
   Manitoba, Saskatchewan, Alberta, Yukon, Newfoundland and Labrador and the
   nine states are already a line each in its config. The Worker is
   deployed at `roads.michaelwarkentin.com`, and the page asks it. **Live:
   Ontario**, since 2026-12-21, and **Manitoba**, since 2026-12-22. New
   Brunswick's key is waiting for approval, and Saskatchewan shows no way to ask for one. Each
   site starts once its key is set as a Worker secret
   (`reports/README.md`).
3. **Work zones:** WZDx's keyless feeds through the same Worker, for
   lane closures and construction across most of the US.
4. **Maybe:** the states on their own systems, one by one, or a
   commercial incident service if one's terms allow it.

## Open questions

- **The 511 platform's terms of use:** whether a key may serve a public
  page through a proxy, and whether they ask for credit. None of the four
  first sites publishes developer terms readable without signing in, so
  read each site's terms when signing up for its key (`reports/README.md`
  lists what to look for). The page credits each site by name and link.
- **The 511 sites' conditions endpoints:** Ontario 511 has
  `roadconditions` rather than `winterroads`, by its public
  documentation. Nova Scotia's and New England's documentation isn't
  public, so theirs are assumed to be `winterroads` until a key shows
  otherwise. New England 511's Developers link goes to a separate portal
  (New England Compass), so check its key works with
  `newengland511.org/api/v2`.
- **Québec's closures and incidents:** whether Québec 511's events are
  published anywhere open, to go with its winter conditions.
- **How well matching works:** where a route runs beside a parallel road,
  or over a short stretch. Test it with real routes in winter.
