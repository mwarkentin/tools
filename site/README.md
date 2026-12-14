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
  answers only through its route, so there's never a second copy of the
  tools (and their shared `localStorage`) on another origin.

## Deploying

`.github/workflows/deploy.yml` builds the site with `build.sh` and runs
`wrangler deploy` here, on every push to `main` and by hand. It's skipped
until mwarkentin/infra (`tools.tf`) sets the `CLOUDFLARE_ACCOUNT_ID`
variable and the `CLOUDFLARE_API_TOKEN` secret.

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
