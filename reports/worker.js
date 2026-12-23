// Road reports from the 511 platform, for Road trip weather.
//
// Many provinces and states run their 511 service on one vendor's platform,
// with the same API at /api/v2/get/... on each site. Each site wants its own
// free developer key and allows ten calls a minute per key, so visitors can't
// call it themselves. This Worker keeps the keys, fetches each site's road
// conditions and events every five minutes (two calls a site), keeps the
// latest copy in KV, and answers the page by bounding box from that copy, so
// page views never reach the 511 sites. See reports/README.md.

// Each site is one line. `key` names the Worker secret holding its developer
// key: a site without one is skipped, and the Worker answers with no reports
// for it. `box` is west, south, east, north, roughly the area it covers.
// `conditions` is its road conditions endpoint, if not `winterroads`.
// `areas` are the places it covers, as the page lists them.
export const SITES = [
  { id: 'nb', name: '511 New Brunswick', url: 'https://511.gnb.ca', key: 'NB_511_KEY', areas: ['New Brunswick'], box: [-69.1, 44.5, -63.7, 48.1] },
  { id: 'ns', name: '511 Nova Scotia', url: 'https://511.novascotia.ca', key: 'NS_511_KEY', areas: ['Nova Scotia'], box: [-66.4, 43.3, -59.6, 47.1] },
  { id: 'on', name: 'Ontario 511', url: 'https://511on.ca', key: 'ON_511_KEY', areas: ['Ontario'], box: [-95.2, 41.6, -74.3, 56.9], conditions: 'roadconditions' },
  { id: 'ne', name: 'New England 511', url: 'https://newengland511.org', key: 'NE_511_KEY', areas: ['Maine', 'New Hampshire', 'Vermont'], box: [-73.5, 42.7, -66.9, 47.5] },
  // The others on the platform: each works once its secret is set.
  { id: 'mb', name: 'Manitoba 511', url: 'https://www.manitoba511.ca', key: 'MB_511_KEY', areas: ['Manitoba'], box: [-102.1, 48.9, -88.9, 60.1] },
  { id: 'sk', name: 'Saskatchewan Highway Hotline', url: 'https://hotline.gov.sk.ca', key: 'SK_511_KEY', areas: ['Saskatchewan'], box: [-110.1, 48.9, -101.3, 60.1] },
  { id: 'ab', name: '511 Alberta', url: 'https://511.alberta.ca', key: 'AB_511_KEY', areas: ['Alberta'], box: [-120.1, 48.9, -109.9, 60.1] },
  { id: 'yt', name: '511 Yukon', url: 'https://511yukon.ca', key: 'YT_511_KEY', areas: ['Yukon'], box: [-141.1, 59.9, -123.8, 69.7] },
  { id: 'nl', name: '511 Newfoundland and Labrador', url: 'https://511nl.ca', key: 'NL_511_KEY', areas: ['Newfoundland and Labrador'], box: [-67.9, 46.5, -52.5, 60.5] },
  { id: 'id', name: 'Idaho 511', url: 'https://511.idaho.gov', key: 'ID_511_KEY', areas: ['Idaho'], box: [-117.3, 41.9, -111, 49.1] },
  { id: 'ak', name: 'Alaska 511', url: 'https://511.alaska.gov', key: 'AK_511_KEY', areas: ['Alaska'], box: [-170, 51, -129.9, 71.5] },
  { id: 'az', name: 'AZ511', url: 'https://az511.gov', key: 'AZ_511_KEY', areas: ['Arizona'], box: [-114.9, 31.3, -109, 37.1] },
  { id: 'ga', name: '511 Georgia', url: 'https://511ga.org', key: 'GA_511_KEY', areas: ['Georgia'], box: [-85.7, 30.3, -80.8, 35.1] },
  { id: 'fl', name: 'FL511', url: 'https://fl511.com', key: 'FL_511_KEY', areas: ['Florida'], box: [-87.7, 24.4, -79.9, 31.1] },
  { id: 'wi', name: '511 Wisconsin', url: 'https://511wi.gov', key: 'WI_511_KEY', areas: ['Wisconsin'], box: [-92.9, 42.4, -86.7, 47.4] },
  { id: 'la', name: '511 Louisiana', url: 'https://511la.org', key: 'LA_511_KEY', areas: ['Louisiana'], box: [-94.1, 28.9, -88.8, 33.1] },
  { id: 'ut', name: 'UDOT Traffic', url: 'https://udottraffic.utah.gov', key: 'UT_511_KEY', areas: ['Utah'], box: [-114.1, 36.9, -109, 42.1] },
  { id: 'pa', name: '511PA', url: 'https://www.511pa.com', key: 'PA_511_KEY', areas: ['Pennsylvania'], box: [-80.6, 39.7, -74.6, 42.3] },
];

const MAX_AGE = 3600; // seconds: an older copy is no longer a report of now
const SITE_ORIGIN = /^https:\/\/(tools\.michaelwarkentin\.com|pr-\d+-tools-preview\.mwarkentin\.workers\.dev)$/;

const overlaps = (a, b) => a[0] <= b[2] && b[0] <= a[2] && a[1] <= b[3] && b[1] <= a[3];
const sentenceCase = (text) => text.charAt(0).toUpperCase() + text.slice(1).toLowerCase();
const round = (value) => Math.round(value * 1e5) / 1e5;

// Google's encoded polyline, five decimal places, as [lon, lat] pairs.
export function decodePolyline(text) {
  const points = [];
  let [i, lat, lon] = [0, 0, 0];
  const next = () => {
    let [result, shift, byte] = [0, 0, 0];
    do {
      byte = text.charCodeAt(i++) - 63;
      result |= (byte & 0x1f) << shift;
      shift += 5;
    } while (byte >= 0x20 && i < text.length);
    return result & 1 ? ~(result >> 1) : result >> 1;
  };
  while (i < text.length) {
    lat += next();
    lon += next();
    points.push([lon / 1e5, lat / 1e5]);
  }
  return points;
}

// Drop the points a line doesn't need to stay within `metres` of itself
// (Douglas-Peucker). The sites draw roads a few metres apart, which is far
// more than the page needs to match a route within 150 m, and a phone would
// download all of it.
const SIMPLIFY = 20; // metres
export function simplify(line, metres = SIMPLIFY) {
  if (line.length < 3) return line;
  const across = Math.cos((line[0][1] * Math.PI) / 180) * 111320;
  const xy = line.map(([lon, lat]) => [lon * across, lat * 110540]);
  const keep = new Uint8Array(line.length);
  keep[0] = keep[line.length - 1] = 1;
  const stack = [[0, line.length - 1]];
  while (stack.length) {
    const [a, b] = stack.pop();
    const [[ax, ay], [bx, by]] = [xy[a], xy[b]];
    const [dx, dy] = [bx - ax, by - ay];
    const length = Math.hypot(dx, dy);
    let [far, farthest] = [-1, metres];
    for (let i = a + 1; i < b; i++) {
      const [px, py] = xy[i];
      const away = length ? Math.abs(dy * (px - ax) - dx * (py - ay)) / length : Math.hypot(px - ax, py - ay);
      if (away > farthest) [far, farthest] = [i, away];
    }
    if (far > 0) {
      keep[far] = 1;
      stack.push([a, far], [far, b]);
    }
  }
  return line.filter((_, i) => keep[i]);
}

// A site's EncodedPolyline is a string, a list of them, or empty.
function lines(encoded) {
  const found = (Array.isArray(encoded) ? encoded : [encoded])
    .filter((text) => typeof text === 'string' && text)
    .map((text) => simplify(decodePolyline(text)))
    .filter((line) => line.length > 1);
  if (!found.length) return null;
  return found.length === 1 ? { type: 'LineString', coordinates: found[0] } : { type: 'MultiLineString', coordinates: found };
}

const point = (lat, lon) => (Number.isFinite(lat) && Number.isFinite(lon) && (lat || lon) ? { type: 'Point', coordinates: [round(lon), round(lat)] } : null);
const unix = (value) => (Number.isFinite(value) && value > 0 ? value : null);

// How bad a surface is, from the TAC terms the sites use: 0 bare, 1 partly
// covered or patches, 2 covered, packed or icy, 3 closed.
function surfaceLevel(text) {
  if (/closed|impassable/i.test(text)) return 3;
  if (/travel not recommended/i.test(text)) return 2;
  if (/partly|partial|patch|spotty|trace|isolated/i.test(text)) return 1;
  if (/covered|packed|ice|icy|slush|snow|drift|frost|freez/i.test(text)) return 2;
  return 0; // bare, dry, wet, or a term not known
}

// One stretch of road conditions, in the shape the page's parsers use: a
// level 0 to 3, text, since (Unix seconds) and a line.
export function conditionReport(item) {
  const primary = item['Primary Condition'] ?? item['Primary-Condition'] ?? item.PrimaryCondition;
  const secondary = item['Secondary Conditions'] ?? item['Secondary-Conditions'] ?? item.SecondaryConditions ?? [];
  const listed = (texts) => [texts].flat()
    .filter((text) => typeof text === 'string' && text.trim() && !/^(no data|none|unknown|n\/a)$/i.test(text.trim()))
    .map((text) => text.trim().replace(/^bare - /i, 'bare and '));
  const coverage = listed(primary);
  const details = listed(secondary);
  // Ontario lists conditions with no main one: worst first, as the page shows the start.
  const surfaces = [...coverage, ...details, ...listed(item.Condition).sort((a, b) => surfaceLevel(b) - surfaceLevel(a))];
  const geometry = lines(item.EncodedPolyline);
  if (!surfaces.length || !geometry) return null;
  // A primary condition says how much of the road is covered, and the
  // secondary ones with what: "Partly Covered" with "Snow Packed" is partly
  // covered. So they only raise a bare road to patches, unless they close it.
  const detailLevel = (text) => (/closed|impassable|travel not recommended/i.test(text) ? surfaceLevel(text) : Math.min(1, surfaceLevel(text)));
  let level = Math.max(...surfaces.map((text) => (coverage.length && !coverage.includes(text) ? detailLevel(text) : surfaceLevel(text))));
  const visibility = { fair: 'reduced visibility', reduced: 'reduced visibility', poor: 'poor visibility' }[String(item.Visibility ?? '').trim().toLowerCase()];
  if (visibility) level = Math.max(level, visibility === 'poor visibility' ? 2 : 1);
  if (/^yes$/i.test(item.Drifting ?? '')) level = Math.max(level, 1);
  const text = [...new Set(surfaces.map((surface) => surface.toLowerCase()))].map((surface, i) => (i ? surface : sentenceCase(surface)));
  if (visibility) text.push(visibility);
  if (/^yes$/i.test(item.Drifting ?? '')) text.push('drifting snow');
  return { level, closed: level === 3, text: text.join(', '), since: unix(item.LastUpdated), geometry };
}

// One event: a closure, incident or construction, in force now.
export function eventReport(item, time) {
  const start = unix(item.StartDate);
  const end = unix(item.PlannedEndDate);
  if ((start && start > time) || (end && end < time)) return null;
  const geometry = lines(item.EncodedPolyline) ?? point(item.Latitude, item.Longitude);
  // The first sentence, not stopping at "St. Adolphe" or "Hwy. 75".
  const [first] = String(item.Description ?? '').trim().replace(/\s+/g, ' ').split(/(?<=\.)(?<!\b(?:St|Ste|Mt|Ft|Jct|Hwy|Rte|No)\.)\s/i);
  if (!geometry || !first) return null;
  // Work on a schedule ("Nightly Construction ...") is marked a full closure
  // for the whole project, day and night, so it's only ever a minor report.
  // A ramp's or an HOV lane's closure isn't the highway's, though it runs beside it.
  // A schedule that says "Active all day" is no schedule: it's in force.
  const schedule = [item.Recurrence, item.RecurrenceSchedules].flat().filter(Boolean).map((part) => (typeof part === 'string' ? part : JSON.stringify(part))).join(' ').trim();
  const recurring = Boolean(schedule) && !/^none$/i.test(schedule) && !/active all day/i.test(schedule);
  const scheduled = recurring || /^(nightly|daily|overnight|weekend|weekday|weekly)\b/i.test(first);
  const partOfRoad = /\b(on|off)?ramp\b|\bHOV\b/i.test(first);
  const closed = item.IsFullClosure === true && !scheduled && !partOfRoad;
  const major = !scheduled && (item.IsFullClosure === true || /major|high|severe/i.test(item.Severity ?? '') || item.EventType === 'closures');
  // Traffic still gets past a closure with a local detour, so say there's one.
  const detour = closed && /\blocal detour\b/i.test(item.Description) && !/detour/i.test(first) ? ', with a local detour' : '';
  return { level: closed ? 3 : major ? 2 : 1, closed, text: first.replace(/\.$/, '') + detour, since: unix(item.LastUpdated) ?? start, geometry };
}

// ---- Fetching, on a schedule ----

async function fetchFeed(site, endpoint, key) {
  const url = `${site.url}/api/v2/get/${endpoint}?${new URLSearchParams({ key, format: 'json', lang: 'en' })}`;
  const response = await fetch(url, { signal: AbortSignal.timeout(20000), headers: { accept: 'application/json' } });
  if (!response.ok) throw new Error(`${site.id} ${endpoint}: ${response.status}`);
  const body = await response.json();
  if (!Array.isArray(body)) throw new Error(`${site.id} ${endpoint}: not a list`);
  return body;
}

const boxOf = (geometry) => {
  const points = geometry.type === 'Point' ? [geometry.coordinates] : geometry.type === 'LineString' ? geometry.coordinates : geometry.coordinates.flat();
  return points.reduce(([w, s, e, n], [lon, lat]) => [Math.min(w, lon), Math.min(s, lat), Math.max(e, lon), Math.max(n, lat)], [180, 90, -180, -90]);
};

// Fetch every site that has a key, and keep what each feed returned. A feed
// that fails keeps its last copy, which ages out after MAX_AGE.
export async function refresh(env, time = Date.now() / 1000) {
  const status = (await env.REPORTS.get('status', 'json')) ?? {};
  const jobs = SITES.filter((site) => env[site.key]).flatMap((site) => [
    [site, 'conditions', site.conditions ?? 'winterroads', (item) => conditionReport(item)],
    [site, 'events', 'event', (item) => eventReport(item, time)],
  ]);
  const results = await Promise.allSettled(jobs.map(async ([site, feed, endpoint, read]) => {
    const reports = (await fetchFeed(site, endpoint, env[site.key])).map(read).filter(Boolean).map((report) => ({ ...report, box: boxOf(report.geometry) }));
    await env.REPORTS.put(`${site.id}:${feed}`, JSON.stringify({ fetched: time, reports }));
    return reports.length;
  }));
  results.forEach((result, i) => {
    const [site, feed] = jobs[i];
    status[site.id] ??= {};
    if (result.status === 'fulfilled') status[site.id][feed] = time;
    else console.error(result.reason?.message ?? result.reason);
  });
  await env.REPORTS.put('status', JSON.stringify(status));
  return status;
}

// ---- Answering the page ----

function corsHeaders(request) {
  const origin = request.headers.get('origin') ?? '';
  return SITE_ORIGIN.test(origin) ? { 'access-control-allow-origin': origin, vary: 'origin' } : { vary: 'origin' };
}

const fresh = (status, id, time) => Object.values(status[id] ?? {}).some((fetched) => time - fetched < MAX_AGE);

// GET /reports?bbox=west,south,east,north: the reports in that box, which
// sites the box touches and how each is doing, and every site with reports.
export async function answer(url, env, time = Date.now() / 1000) {
  const box = (url.searchParams.get('bbox') ?? '').split(',').map(Number);
  if (box.length !== 4 || box.some((value) => !Number.isFinite(value)) || box[0] > box[2] || box[1] > box[3]) {
    return { status: 400, body: { error: 'Give bbox=west,south,east,north.' } };
  }
  const status = (await env.REPORTS?.get('status', { type: 'json', cacheTtl: 60 })) ?? {};
  const keyed = SITES.filter((site) => env[site.key]);
  const sources = keyed.filter((site) => overlaps(site.box, box)).map((site) => ({ id: site.id, name: site.name, ok: fresh(status, site.id, time) }));
  const covered = keyed.filter((site) => fresh(status, site.id, time)).map(({ name, url: link, areas }) => ({ name, url: link, areas }));
  const copies = await Promise.all(sources.filter(({ ok }) => ok).flatMap(({ id }) => ['conditions', 'events'].map((feed) => env.REPORTS.get(`${id}:${feed}`, { type: 'json', cacheTtl: 60 }))));
  const reports = copies
    .filter((copy) => copy && time - copy.fetched < MAX_AGE)
    .flatMap(({ reports: found }) => found.filter((report) => overlaps(report.box, box)))
    .map(({ box: _, ...report }) => report);
  return { status: 200, body: { sources, covered, reports } };
}

export default {
  async fetch(request, env, context) {
    const url = new URL(request.url);
    const cors = corsHeaders(request);
    if (request.method === 'OPTIONS') return new Response(null, { status: 204, headers: { ...cors, 'access-control-allow-methods': 'GET' } });
    if (request.method !== 'GET' || url.pathname !== '/reports') return new Response('Not found', { status: 404, headers: cors });
    // Many visitors on one route ask for the same box: answer them from the edge.
    const cache = globalThis.caches?.default;
    const cacheKey = new Request(url.toString());
    let response = await cache?.match(cacheKey);
    if (!response) {
      const { status, body } = await answer(url, env);
      response = new Response(JSON.stringify(body), {
        status,
        headers: { 'content-type': 'application/json; charset=utf-8', 'cache-control': 'public, max-age=120' },
      });
      if (status === 200 && cache) context.waitUntil(cache.put(cacheKey, response.clone()));
    }
    const headers = new Headers(response.headers);
    for (const [name, value] of Object.entries(cors)) headers.set(name, value);
    return new Response(response.body, { status: response.status, headers });
  },

  async scheduled(controller, env, context) {
    context.waitUntil(refresh(env));
  },
};
