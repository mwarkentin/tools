// Keeps Road trip weather's page on the device, so it opens on a road with no
// signal. The page registers it once a route has been checked, for its own
// address only (see "No signal" in road-trip-weather.html), and keeps each
// trip's route and forecast itself.
//
// The page always comes from the network first, so a deploy shows up straight
// away, and the kept copy answers only when the network fails or is slow. The
// copy is replaced each time the page loads, once everything the new one needs
// is kept too. Every tool shares this origin and its caches, so touch only the
// two named here. Anything else, the weather, routes and road reports
// included, goes to the network as if this weren't here.

const PAGE = '/road-trip-weather';
const PAGE_CACHE = 'road-trip-weather-page';
const MAP_CACHE = 'road-trip-weather-map';
const MAP_HOST = 'tiles.openfreemap.org';
const MAP_FILES = 300; // the most recent pieces of map looked at
// How long to wait for the network before showing the kept page.
const NETWORK_WAIT_MS = 4000;

addEventListener('install', (event) => {
  event.waitUntil(fetch(PAGE, { cache: 'no-cache' }).then(keepPage).then(() => skipWaiting()));
});
addEventListener('activate', (event) => event.waitUntil(clients.claim()));

addEventListener('fetch', (event) => {
  const { method, url } = event.request;
  if (method !== 'GET') return;
  const { origin, pathname, hostname } = new URL(url);
  if (origin === location.origin && pathname.replace(/(\.html|\/)$/, '') === PAGE) event.respondWith(pageFirst(event));
  else if (needs(url)) event.respondWith(keptFirst(event.request));
  else if (hostname === MAP_HOST) event.respondWith(mapFile(event));
});

// The other files the page can't work without: the footer, by its hashed
// address, and the map library, by its version. Each address is one file for good.
const FOOTER = /\/footer\.js\?v=[0-9a-f]+/;
const LIBRARY = /https:\/\/cdn\.jsdelivr\.net\/npm\/maplibre-gl@[\d.]+\/dist\/maplibre-gl/;
const needs = (url) => (url.startsWith(location.origin) && FOOTER.test(url)) || LIBRARY.test(url);

function filesOf(text) {
  const [footer] = text.match(FOOTER) ?? [];
  const [library] = text.match(LIBRARY) ?? [];
  return [footer && location.origin + footer, library && `${library}.js`, library && `${library}.css`].filter(Boolean);
}

// Keeps a page and its files, or, if any can't be had, leaves the last ones.
async function keepPage(response) {
  if (!response.ok) throw new Error(`${PAGE}: ${response.status}`);
  const text = await response.text();
  const cache = await caches.open(PAGE_CACHE);
  const files = filesOf(text);
  await Promise.all(files.map(async (url) => {
    if (await cache.match(url)) return;
    const file = await fetch(url);
    if (!file.ok) throw new Error(`${url}: ${file.status}`);
    await cache.put(url, file);
  }));
  // Made afresh, since Safari won't show a page kept from a redirect.
  await cache.put(PAGE, new Response(text, { headers: { 'Content-Type': 'text/html; charset=utf-8' } }));
  for (const { url } of await cache.keys()) {
    if (url !== location.origin + PAGE && !files.includes(url)) await cache.delete(url);
  }
}

async function pageFirst(event) {
  const network = fetch(event.request);
  // Keeps the worker going until the new copy is kept, even if the old one has answered.
  event.waitUntil(network.then((response) => {
    if (response.ok && response.type === 'basic') return keepPage(response.clone());
  }).catch(() => {}));

  const kept = await (await caches.open(PAGE_CACHE)).match(PAGE);
  if (!kept) return network;
  return Promise.race([
    network.then((response) => (response.status >= 500 ? kept : response), () => kept),
    new Promise((resolve) => setTimeout(resolve, NETWORK_WAIT_MS, kept)),
  ]);
}

async function keptFirst(request) {
  return (await (await caches.open(PAGE_CACHE)).match(request.url)) ?? fetch(request);
}

// Map tiles, by their dated addresses, never change; the styles that name them do.
async function mapFile(event) {
  const { request } = event;
  const cache = await caches.open(MAP_CACHE);
  const kept = await cache.match(request.url);
  if (kept && /\.(pbf|png)$/.test(new URL(request.url).pathname)) return kept;
  try {
    const response = await fetch(request);
    if (response.ok) event.waitUntil(keepMapFile(cache, request.url, response.clone()));
    return response;
  } catch (error) {
    if (kept) return kept;
    throw error;
  }
}

async function keepMapFile(cache, url, response) {
  await cache.put(url, response);
  const files = await cache.keys(); // oldest first
  await Promise.all(files.slice(0, Math.max(0, files.length - MAP_FILES)).map((file) => cache.delete(file)));
}
