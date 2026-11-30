# tools-site: the live site on Workers static assets

`tools-site` serves tools.michaelwarkentin.com from Cloudflare instead of
GitHub Pages: the whole of `_site/`, as `build.sh` assembles it, as static
assets with no code (`wrangler.toml`). It's moving the way
games.michaelwarkentin.com did: GitHub Pages keeps deploying the same build
behind it for a week or two, so moving back stays one change.

## How it serves the site

- **Addresses, as on Pages.** `/foo` serves `foo.html` and `/` serves
  `index.html`; query strings and fragments are left alone, so URL state
  keeps working.
- **One difference: `.html` and trailing-slash addresses redirect.** Pages
  answers `/foo.html` with the page itself; here it's a 307 to `/foo`, query
  string kept, and so is `/foo/`.
- **Caching:** every file is `public, max-age=0, must-revalidate` with an
  ETag, so a deploy shows up at once and an unchanged file revalidates as a
  304. Pages let browsers keep files for 10 minutes.
- **Nothing that reads the hostname changes:** `telemetry.js` and
  `analytics.js` still only run on tools.michaelwarkentin.com, and every
  tool keeps the same origin, so `localStorage` carries over.
- **No other address.** `workers_dev` and `preview_urls` are off: the Worker
  answers only through its route, so there's never a second copy of the
  tools (and their shared `localStorage`) on another origin.

## Deploying

`.github/workflows/deploy.yml` builds the site as `pages.yml` does and runs
`wrangler deploy` here, on every push to `main` and by hand. It's skipped
until mwarkentin/infra (`tools.tf`) sets the `CLOUDFLARE_ACCOUNT_ID`
variable and the `CLOUDFLARE_API_TOKEN` secret.

## How the domain reaches it

All in mwarkentin/infra: a Workers route sends
`tools.michaelwarkentin.com/*` to `tools-site` (`worker_domains.tf`), and the
`tools` record is proxied (`dns_michaelwarkentin.tf`), still naming
`mwarkentin.github.io`. Wrangler leaves the route alone because
`wrangler.toml` declares no `routes`. Keep it that way.

## Rolling back

- **A bad deploy:** roll the Worker back to the version before. The next
  push to `main` deploys again, so fix or revert there too.

  ```sh
  cd site
  npx wrangler@4.151.0 deployments list    # each version's message is its commit
  npx wrangler@4.151.0 rollback <version-id> --message "Back to <commit>"
  ```

- **Back to Pages:** one infra pull request setting `proxied = false` and
  `ttl = 600` on the `tools` record. This works only while GitHub's
  certificate for the name lasts, since GitHub can't renew it behind the
  proxy.

## After a week or two

Once nothing has needed moving back: delete `pages.yml` and update
`AGENTS.md` and this file; in mwarkentin/infra, make the `tools` record's
target something that isn't Pages; then remove the custom domain from the
repository's Pages settings and turn Pages off.
