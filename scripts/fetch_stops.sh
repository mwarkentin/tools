#!/usr/bin/env bash
# Put Road trip weather's places to stop in the built site, at /stops, from the
# stops-data release the "Places to stop" workflow keeps them on. The deploy
# and preview workflows run it after build.sh. Needs gh, with GH_TOKEN set.
#
# Usage: fetch_stops.sh SITE_DIR
set -euo pipefail

site="$1"
repo="${GITHUB_REPOSITORY:-mwarkentin/tools}"

# Before the first run there's no release, and the site does without. Any other
# failure stops the deploy, which would otherwise take the data off the site.
if ! answer="$(gh api "repos/$repo/releases/tags/stops-data" 2>&1)"; then
  if grep -q "HTTP 404" <<< "$answer"; then
    echo "::notice::There's no stops-data release yet, so the site has no places to stop."
    exit 0
  fi
  echo "$answer" >&2
  exit 1
fi

download="$(mktemp -d)"
gh release download stops-data --repo "$repo" --pattern stops.tar.gz --dir "$download"
tar -xzf "$download/stops.tar.gz" -C "$site" stops
rm -r "$download"
echo "Added $(find "$site/stops" -name '*.json' | wc -l) files to $site/stops"
