# tools-road-reports: 511 road reports for Road trip weather

Road trip weather reads Québec's and British Columbia's road reports straight
from the browser. Most other provinces and many states publish theirs on one
vendor's 511 platform, whose API needs a developer key per site and allows ten
calls every 60 seconds per key. So the page can't call it; this Worker does.

- **Every five minutes** (a cron trigger) it fetches each site that has a key:
  its road conditions (`/api/v2/get/winterroads`, or `roadconditions` on
  Ontario 511) and its events (`/api/v2/get/event`). That's two calls a site
  per five minutes, however many people use the page.
- It turns them into the shape the page already uses for Québec and DriveBC:
  a level from 0 (bare) to 3 (closed), a line of text, the time reported, and
  a line or point. Polylines are decoded; events not in force now are dropped.
- It keeps the latest copy of each feed in KV (`REPORTS`). A feed that fails
  keeps its last copy, which stops being served after an hour.
- `GET /reports?bbox=west,south,east,north` answers with the reports in that
  box, from KV only, cached at the edge for two minutes, with CORS for
  tools.michaelwarkentin.com and its pull request previews. Page views never
  reach a 511 site.

```json
{
  "sources": [{ "id": "on", "name": "Ontario 511", "ok": true }],
  "covered": [{ "name": "Ontario 511", "url": "https://511on.ca", "areas": ["Ontario"] }],
  "reports": [{ "level": 3, "closed": true, "text": "Highway 401 closed at ...", "since": 1797775200,
                "geometry": { "type": "Point", "coordinates": [-76.5, 44.26] } }]
}
```

`sources` are the sites with a key whose area touches the box, `ok` when
their copy is fresh; `covered` is every site with fresh reports, which the
page lists and credits. A site without a key is left out of both: until its
key is set, the Worker answers with no reports for it.

## The sites

Each is one line of `SITES` in `worker.js`: its address, the name of the
secret holding its key, the places it covers and a rough bounding box.
Starting with these four:

| Site | Covers | Secret | Sign up |
|---|---|---|---|
| [511 New Brunswick](https://511.gnb.ca) | New Brunswick | `NB_511_KEY` | https://511.gnb.ca/my511/register, then https://511.gnb.ca/developers/doc |
| [511 Nova Scotia](https://511.novascotia.ca) | Nova Scotia | `NS_511_KEY` | https://511.novascotia.ca/my511/register; its developer page isn't public |
| [Ontario 511](https://511on.ca) | Ontario | `ON_511_KEY` | https://511on.ca/my511/register, then https://511on.ca/developers/doc |
| [New England 511](https://newengland511.org) | Maine, New Hampshire, Vermont | `NE_511_KEY` | The site's Developers link goes to the New England Compass developer portal, http://nec-por.ne-compass.com/DeveloperPortal; https://newengland511.org/my511/register is its account page |

And the rest of the platform, already in `SITES`, each working once its
secret is set: Manitoba (`MB_511_KEY`), Saskatchewan (`SK_511_KEY`), Alberta
(`AB_511_KEY`), Yukon (`YT_511_KEY`), Newfoundland and Labrador
(`NL_511_KEY`), Idaho (`ID_511_KEY`), Alaska (`AK_511_KEY`), Arizona
(`AZ_511_KEY`), Georgia (`GA_511_KEY`), Florida (`FL_511_KEY`), Wisconsin
(`WI_511_KEY`), Louisiana (`LA_511_KEY`), Utah (`UT_511_KEY`) and
Pennsylvania (`PA_511_KEY`).

Saskatchewan shows no way to ask for a key (December 2026): its developer
page is gone, so ask through https://hotline.gov.sk.ca/contact. Esri Canada
has a keyless copy of its data (`Saskatchewan_Highway_Hotline` on
services.arcgis.com), but it stopped updating on 2025-12-16, so don't use it.

A key comes with a free account on the site: register, sign in, then request
a key on the site's developer page (`/developers/doc`). New Brunswick's and
Ontario's say so publicly, along with the limit of ten calls every 60
seconds. Nova Scotia's developer page isn't public, and may show only once
signed in. New England 511's API answers at the same paths, but its
Developers link goes to a separate portal: check that its key is for
`newengland511.org/api/v2`, not another API. None of the four publishes
developer terms that could be read without signing in (New England 511's
Terms and Conditions page needs JavaScript, and Ontario's disclaimer says
nothing of the API). Read each site's terms when asking for the key, for two
things this needs:

- **Serving a public page through a server.** The Worker uses one key to
  serve everyone, from a copy it refreshes every five minutes. If a site's
  terms forbid that, don't set its key.
- **Credit.** The page's Help names and links each site it shows reports from
  ("Those for Ontario come from Ontario 511."). If a site asks for other
  wording, change its `name` in `SITES`.

Two things are checked only against the public documentation, not with a
key: Ontario's conditions are at `roadconditions` (New Brunswick's at
`winterroads`), and Nova Scotia's and New England's are assumed to be at
`winterroads`. If a site's conditions endpoint is different, set
`conditions` on its line; its events work either way.

## Setting a key

Keys are the Worker's own secrets, never in a file or in GitHub. They stay
across deploys. With wrangler signed in to the account:

```sh
cd reports
npx wrangler@4.151.0 secret put ON_511_KEY   # paste the key when asked
```

The next five-minute run fetches that site. To stop using a site, delete its
secret (`wrangler secret delete ON_511_KEY`); its reports stop within an hour.

## Deploying

`.github/workflows/reports.yml` runs the unit tests and `wrangler deploy` on
every push to `main` that changes `reports/`, and by hand. It's skipped until
mwarkentin/infra (`tools.tf`) has made the KV namespace and set the
`ROAD_REPORTS_KV_ID` variable; the workflow puts that id in place of the
placeholder in `wrangler.toml`.

The Worker has no workers.dev address. It answers at
`roads.michaelwarkentin.com`, a custom domain made in mwarkentin/infra
(`worker_domains.tf`) once the first deploy has made the Worker, so
`wrangler.toml` declares no `routes`. `REPORTS_URL` in
`road-trip-weather.html` points there, and any page can be pointed at
another Worker with `?reports=<url>`.

## Testing

`node --test reports/worker.test.js` (and `uv run pytest`, which runs it)
fakes the 511 sites and KV: it checks the polyline decoding, both conditions
shapes, events, that each keyed site gets two calls a run and others none,
that a failing feed keeps its last copy until it's an hour old, the bounding
box, and CORS. `tests/test_road_trip_weather.py` fakes the Worker for the
page.

To try the real thing with a key, without deploying:

```sh
cd reports
echo 'ON_511_KEY=...' > .dev.vars   # ignored by git
npx wrangler@4.151.0 dev --test-scheduled
curl 'http://localhost:8787/__scheduled'                       # one fetch run
curl 'http://localhost:8787/reports?bbox=-80,43,-75,46'
```

## Rolling back

```sh
cd reports
npx wrangler@4.151.0 deployments list
npx wrangler@4.151.0 rollback <version-id> --message "Back to <commit>"
```
