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
