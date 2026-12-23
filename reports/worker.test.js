// Unit tests for the road reports Worker, with faked 511 sites and KV.
// Run with `node --test reports/`; tests/test_road_reports_worker.py runs them under pytest.
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { afterEach, test } from 'node:test';

import worker, { SITES, answer, conditionReport, decodePolyline, eventReport, refresh, simplify } from './worker.js';

const NOW = 1797775200; // 2026-12-20T14:00:00Z

// Google's example polyline: (38.5, -120.2), (40.7, -120.95), (43.252, -126.453).
const EXAMPLE = '_p~iF~ps|U_ulLnnqC_mqNvxq`@';

function encode(points) {
  const number = (value) => {
    let v = value < 0 ? ~(value << 1) : value << 1;
    let out = '';
    while (v >= 0x20) {
      out += String.fromCharCode((0x20 | (v & 0x1f)) + 63);
      v >>= 5;
    }
    return out + String.fromCharCode(v + 63);
  };
  let [lat, lon] = [0, 0];
  return points.map(([x, y]) => {
    const [a, b] = [Math.round(y * 1e5), Math.round(x * 1e5)];
    const text = number(a - lat) + number(b - lon);
    [lat, lon] = [a, b];
    return text;
  }).join('');
}

// Near Fredericton, New Brunswick, and near Kingston, Ontario.
const FREDERICTON = [[-66.70, 45.95], [-66.65, 45.97], [-66.60, 45.96]];
const KINGSTON = [[-76.55, 44.25], [-76.50, 44.26], [-76.45, 44.27]];

function kv(initial = {}) {
  const store = new Map(Object.entries(initial).map(([key, value]) => [key, JSON.stringify(value)]));
  return {
    store,
    writes: 0,
    async get(key, options) {
      const text = store.get(key);
      const type = typeof options === 'string' ? options : options?.type;
      return text === undefined ? null : type === 'json' ? JSON.parse(text) : text;
    },
    async put(key, value) {
      this.writes++;
      store.set(key, value);
    },
  };
}

// Answers the 511 sites' API, and lists the URLs asked.
function fakeSites(replies) {
  const asked = [];
  globalThis.fetch = async (input) => {
    const url = new URL(input);
    asked.push(url);
    const reply = replies[`${url.host}${url.pathname}`];
    if (reply === undefined) return new Response('<Error><Message>Invalid Key</Message></Error>', { status: 400 });
    if (typeof reply === 'number') return new Response('', { status: reply });
    return Response.json(reply);
  };
  return asked;
}

const realFetch = globalThis.fetch;
afterEach(() => { globalThis.fetch = realFetch; });

test('decodes Google encoded polylines as lon, lat pairs', () => {
  assert.deepEqual(decodePolyline(EXAMPLE), [[-120.2, 38.5], [-120.95, 40.7], [-126.453, 43.252]]);
  assert.deepEqual(decodePolyline(encode(FREDERICTON)), FREDERICTON);
});

test('drops the points a road does not need, keeping its bends', () => {
  // A straight kilometre drawn every 10 m, then a bend.
  const straight = Array.from({ length: 101 }, (_, i) => [-76.5 + i * 0.000125, 44.26]);
  const line = [...straight, [-76.4875, 44.27]];
  assert.deepEqual(simplify(line), [straight[0], straight[100], [-76.4875, 44.27]]);
  // Points within 20 m of the line are dropped, ones further off kept.
  assert.equal(simplify([[-76.5, 44.26], [-76.495, 44.26015], [-76.49, 44.26]]).length, 2, '17 m off');
  assert.equal(simplify([[-76.5, 44.26], [-76.495, 44.2603], [-76.49, 44.26]]).length, 3, '33 m off');
  const report = conditionReport({ Condition: ['Snow packed'], EncodedPolyline: [encode(line)], LastUpdated: NOW });
  assert.equal(report.geometry.coordinates.length, 3);
});

test('reads New Brunswick style winter roads', () => {
  const report = conditionReport({
    Id: 16, LocationDescription: 'From Regent Street to Fredericton City Limit',
    'Primary Condition': 'Partly Covered', 'Secondary Conditions': ['Icy Patches'], Visibility: 'Fair',
    RoadwayName: 'HWY-7', EncodedPolyline: [encode(FREDERICTON)], LastUpdated: NOW - 600,
  });
  assert.deepEqual(report, {
    level: 1, closed: false, text: 'Partly covered, icy patches, reduced visibility', since: NOW - 600,
    geometry: { type: 'LineString', coordinates: FREDERICTON },
  });
  const closed = conditionReport({ 'Primary Condition': 'Impassable/Closed', 'Secondary Conditions': [], Visibility: 'Good', EncodedPolyline: encode(FREDERICTON) });
  assert.equal(closed.level, 3);
  assert.equal(closed.closed, true);
  assert.equal(conditionReport({ 'Primary-Condition': 'Bare Dry', EncodedPolyline: encode(FREDERICTON) }).level, 0);
});

test('a primary condition sets the level, and secondary ones say with what', () => {
  const read = (primary, secondary, visibility = 'Good') => {
    const { level, text } = conditionReport({ 'Primary Condition': primary, 'Secondary Conditions': secondary, Visibility: visibility, EncodedPolyline: [encode(FREDERICTON)] });
    return [level, text];
  };
  assert.deepEqual(read('Bare - Dry', []), [0, 'Bare and dry']);
  assert.deepEqual(read('Bare', null, null), [0, 'Bare']);
  assert.deepEqual(read('Bare - Wet', ['Drifting Snow']), [1, 'Bare and wet, drifting snow']);
  assert.deepEqual(read('Partly Covered', ['Snow Packed', 'Ice']), [1, 'Partly covered, snow packed, ice']);
  assert.deepEqual(read('Covered', ['Loose Snow']), [2, 'Covered, loose snow']);
  assert.deepEqual(read('Closed', 'None'), [3, 'Closed']);
  assert.deepEqual(read('Partly Covered', ['Travel Not Recommended']), [2, 'Partly covered, travel not recommended']);
  assert.deepEqual(read('Bare - Dry', [], 'Reduced'), [1, 'Bare and dry, reduced visibility']);
});

test("reads Ontario's road conditions, and several lines as one", () => {
  const report = conditionReport({
    LocationDescription: 'From Kenora to Ontario/Manitoba border', Condition: ['Snow packed', 'Ice covered'],
    Visibility: 'Poor', Drifting: 'Yes', RoadwayName: '17', EncodedPolyline: [encode(KINGSTON), encode(FREDERICTON)], LastUpdated: NOW,
  });
  assert.equal(report.level, 2);
  assert.equal(report.text, 'Snow packed, ice covered, poor visibility, drifting snow');
  const mixed = conditionReport({ Condition: ['Bare and wet road', 'Partly snow covered', 'Snow covered'], EncodedPolyline: [encode(KINGSTON)] });
  assert.equal(mixed.text, 'Snow covered, partly snow covered, bare and wet road', 'worst first');
  assert.equal(report.geometry.type, 'MultiLineString');
  assert.equal(conditionReport({ Condition: ['Bare and dry road'], EncodedPolyline: '' }), null, 'no line, nothing to match');
  assert.equal(conditionReport({ Condition: ['No Data'], EncodedPolyline: encode(KINGSTON) }), null);
});

test('reads events in force now, closures worst', () => {
  const base = { Description: 'Closed on HWY 401 Eastbound between A and B. Detour available.', LastUpdated: NOW - 60, Latitude: 44.26, Longitude: -76.5, StartDate: NOW - 3600, PlannedEndDate: null };
  assert.deepEqual(eventReport({ ...base, EventType: 'closures', IsFullClosure: true, Severity: 'Major' }, NOW), {
    level: 3, closed: true, text: 'Closed on HWY 401 Eastbound between A and B', since: NOW - 60,
    geometry: { type: 'Point', coordinates: [-76.5, 44.26] },
  });
  assert.equal(eventReport({ ...base, EventType: 'roadwork', IsFullClosure: false, Severity: 'Unknown' }, NOW).level, 1);
  assert.equal(eventReport({ ...base, EventType: 'accidentsAndIncidents', IsFullClosure: false, Severity: 'Major' }, NOW).level, 2);
  assert.equal(eventReport({ ...base, EncodedPolyline: encode(KINGSTON) }, NOW).geometry.type, 'LineString');
  assert.equal(eventReport({ ...base, StartDate: NOW + 3600 }, NOW), null, 'planned for later');

  // Ontario marks scheduled ramp work a full closure for the whole project.
  const nightly = eventReport({ ...base, Description: 'Nightly Construction on HWY 400 Southbound On-ramp at DUNLOP STREET, Barrie. All lanes closed.', EventType: 'roadwork', IsFullClosure: true }, NOW);
  assert.deepEqual([nightly.level, nightly.closed], [1, false]);
  const ramp = eventReport({ ...base, Description: 'Closure on HWY 401 Eastbound Off-ramp at Exit 615.', EventType: 'closures', IsFullClosure: true }, NOW);
  assert.deepEqual([ramp.level, ramp.closed], [2, false]);
  const read = (Description) => eventReport({ ...base, Description }, NOW).text;
  assert.equal(read('Bridge closed, 2 km east of Highway 75 at Red River in St. Adolphe. Use Highway 210.'), 'Bridge closed, 2 km east of Highway 75 at Red River in St. Adolphe');
  assert.equal(read('Caution on  HWY-3A Both Directions Near Cypress Creek. All lanes closed.'), 'Caution on HWY-3A Both Directions Near Cypress Creek');
  assert.equal(read('Bridge Inspection/Maintenance on HWY-2 Westbound Near Rte. 940. Reduce speed.'), 'Bridge Inspection/Maintenance on HWY-2 Westbound Near Rte. 940');
  const bridge = 'Under Construction on HWY-10 Both Directions At Salmon River #1 (Closed Lane) (Chipman) S081. All lanes closed. Activities: Local detour, Traffic lights present.';
  const detour = eventReport({ ...base, Description: bridge, EventType: 'closures', IsFullClosure: true }, NOW);
  assert.deepEqual([detour.level, detour.text], [3, 'Under Construction on HWY-10 Both Directions At Salmon River #1 (Closed Lane) (Chipman) S081, with a local detour']);
  const hov = eventReport({ ...base, Description: 'Collision on QEW Toronto bound HOV at BRONTE ROAD, Oakville.', EventType: 'accidentsAndIncidents', IsFullClosure: true }, NOW);
  assert.deepEqual([hov.level, hov.closed], [2, false], 'one lane, not the highway');
  const recurring = eventReport({ ...base, EventType: 'closures', IsFullClosure: true, RecurrenceSchedules: 'Mon-Fri 22:00-05:00' }, NOW);
  assert.deepEqual([recurring.level, recurring.closed], [1, false]);
  const allDay = eventReport({ ...base, EventType: 'closures', IsFullClosure: true, Recurrence: '<b>Mon, Tue, Wed, Thu, Fri, Sat, Sun:</b><br/>Active all day<br/><br/>' }, NOW);
  assert.deepEqual([allDay.level, allDay.closed], [3, true], 'a schedule of all day, every day is a closure now');
  const road = eventReport({ ...base, Description: 'Closure on Barnes St Both Directions from HWY 661 to the end of the road, Gogama.', EventType: 'closures', IsFullClosure: true }, NOW);
  assert.deepEqual([road.level, road.closed], [3, true]);
  assert.equal(eventReport({ ...base, PlannedEndDate: NOW - 60 }, NOW), null, 'over');
  assert.equal(eventReport({ ...base, Latitude: null, Longitude: null }, NOW), null, 'nowhere');
});

test('fetches only the sites with keys, each feed once, with the key', async () => {
  const asked = fakeSites({
    '511.gnb.ca/api/v2/get/winterroads': [{ 'Primary Condition': 'Covered', EncodedPolyline: [encode(FREDERICTON)], LastUpdated: NOW }],
    '511.gnb.ca/api/v2/get/event': [{ Description: 'Collision.', EventType: 'accidentsAndIncidents', Latitude: 45.96, Longitude: -66.65, LastUpdated: NOW }],
    '511on.ca/api/v2/get/roadconditions': [{ Condition: ['Snow covered'], EncodedPolyline: [encode(KINGSTON)], LastUpdated: NOW }],
    '511on.ca/api/v2/get/event': [],
  });
  const env = { REPORTS: kv(), NB_511_KEY: 'nb-key', ON_511_KEY: 'on-key' };
  const status = await refresh(env, NOW);

  assert.deepEqual(asked.map((url) => `${url.host}${url.pathname}`).sort(), [
    '511.gnb.ca/api/v2/get/event', '511.gnb.ca/api/v2/get/winterroads', '511on.ca/api/v2/get/event', '511on.ca/api/v2/get/roadconditions',
  ]);
  assert.deepEqual(asked.filter((url) => url.host === '511.gnb.ca').map((url) => url.searchParams.get('key')), ['nb-key', 'nb-key']);
  assert.ok(asked.every((url) => url.searchParams.get('format') === 'json'));
  assert.deepEqual(status, { nb: { conditions: NOW, events: NOW }, on: { conditions: NOW, events: NOW } });
  const { reports } = JSON.parse(env.REPORTS.store.get('nb:conditions'));
  assert.equal(reports[0].level, 2);
  assert.deepEqual(reports[0].box, [-66.7, 45.95, -66.6, 45.97]);
});

test('two calls a site every five minutes stays inside ten a minute', async () => {
  const config = await readFile(new URL('./wrangler.toml', import.meta.url), 'utf8');
  assert.match(config, /crons = \["\*\/5 \* \* \* \*"\]/);
  const asked = fakeSites({});
  await refresh({ REPORTS: kv(), ...Object.fromEntries(SITES.map(({ key }) => [key, 'k'])) }, NOW);
  for (const site of SITES) assert.equal(asked.filter((url) => url.origin === site.url).length, 2, site.id);
  assert.ok(SITES.every((site) => site.url.startsWith('https://') && site.box.length === 4 && site.areas.length));
  assert.equal(new Set(SITES.map(({ id }) => id)).size, SITES.length);
  assert.equal(new Set(SITES.map(({ key }) => key)).size, SITES.length);
});

test('a failing feed keeps its last copy, which ages out', async () => {
  const old = { fetched: NOW - 300, reports: [{ level: 1, text: 'Old', since: NOW - 300, geometry: { type: 'Point', coordinates: [-66.65, 45.96] }, box: [-66.65, 45.96, -66.65, 45.96] }] };
  const env = { REPORTS: kv({ 'nb:events': old, status: { nb: { conditions: NOW - 300, events: NOW - 300 } } }), NB_511_KEY: 'nb-key' };
  fakeSites({ '511.gnb.ca/api/v2/get/winterroads': [], '511.gnb.ca/api/v2/get/event': 503 });
  const status = await refresh(env, NOW);
  assert.deepEqual(status.nb, { conditions: NOW, events: NOW - 300 });
  assert.deepEqual(JSON.parse(env.REPORTS.store.get('nb:events')), old);

  const box = new URL('https://roads.example/reports?bbox=-67,45.5,-66,46.5');
  assert.deepEqual((await answer(box, env, NOW)).body.reports.map(({ text }) => text), ['Old']);
  const later = await answer(box, env, NOW + 3600);
  assert.deepEqual(later.body.reports, []);
  assert.deepEqual(later.body.sources, [{ id: 'nb', name: '511 New Brunswick', ok: false }]);
  assert.deepEqual(later.body.covered, []);
});

test('answers by bounding box, saying which sites it touched', async () => {
  const report = (text, coordinates) => ({ level: 2, closed: false, text, since: NOW, geometry: { type: 'LineString', coordinates }, box: [coordinates[0][0], coordinates[0][1], coordinates.at(-1)[0], coordinates.at(-1)[1]] });
  const env = {
    NB_511_KEY: 'nb-key', ON_511_KEY: 'on-key', NS_511_KEY: 'ns-key',
    REPORTS: kv({
      status: { nb: { conditions: NOW, events: NOW }, on: { conditions: NOW, events: NOW } },
      'nb:conditions': { fetched: NOW, reports: [report('Fredericton', FREDERICTON)] },
      'nb:events': { fetched: NOW, reports: [] },
      'on:conditions': { fetched: NOW, reports: [report('Kingston', KINGSTON)] },
      'on:events': { fetched: NOW, reports: [] },
    }),
  };
  const { status, body } = await answer(new URL('https://roads.example/reports?bbox=-77,44,-76,45'), env, NOW);
  assert.equal(status, 200);
  assert.deepEqual(body.reports, [{ level: 2, closed: false, text: 'Kingston', since: NOW, geometry: { type: 'LineString', coordinates: KINGSTON } }]);
  assert.deepEqual(body.sources, [{ id: 'on', name: 'Ontario 511', ok: true }]);
  assert.deepEqual(body.covered.map(({ areas }) => areas).flat(), ['New Brunswick', 'Ontario']);

  // Nova Scotia has a key but no copy yet: it's touched, and not ok.
  const east = await answer(new URL('https://roads.example/reports?bbox=-66,44,-63,46'), env, NOW);
  assert.deepEqual(east.body.sources.map(({ id, ok }) => [id, ok]), [['nb', true], ['ns', false]]);

  assert.equal((await answer(new URL('https://roads.example/reports?bbox=1,2,3'), env, NOW)).status, 400);
});

test('without keys it answers with no reports', async () => {
  const { body } = await answer(new URL('https://roads.example/reports?bbox=-80,43,-60,48'), { REPORTS: kv() }, NOW);
  assert.deepEqual(body, { sources: [], covered: [], reports: [] });
});

test('allows the tools site and its previews, and nothing else', async () => {
  const env = { REPORTS: kv() };
  const context = { waitUntil() {} };
  const ask = (origin, path = '/reports?bbox=-80,43,-60,48') => worker.fetch(new Request(`https://roads.example${path}`, { headers: origin ? { origin } : {} }), env, context);

  const site = await ask('https://tools.michaelwarkentin.com');
  assert.equal(site.status, 200);
  assert.equal(site.headers.get('access-control-allow-origin'), 'https://tools.michaelwarkentin.com');
  assert.match(site.headers.get('cache-control'), /max-age=/);
  assert.deepEqual(await site.json(), { sources: [], covered: [], reports: [] });
  assert.equal((await ask('https://pr-16-tools-preview.mwarkentin.workers.dev')).headers.get('access-control-allow-origin'), 'https://pr-16-tools-preview.mwarkentin.workers.dev');
  assert.equal((await ask('https://example.com')).headers.get('access-control-allow-origin'), null);
  assert.equal((await ask('https://tools.michaelwarkentin.com.example.com')).headers.get('access-control-allow-origin'), null);
  assert.equal((await ask('https://tools.michaelwarkentin.com', '/')).status, 404);
});

test('the schedule refreshes every site with a key', async () => {
  const asked = fakeSites({ '511.gnb.ca/api/v2/get/winterroads': [], '511.gnb.ca/api/v2/get/event': [] });
  const env = { REPORTS: kv(), NB_511_KEY: 'nb-key' };
  const waiting = [];
  await worker.scheduled({}, env, { waitUntil: (promise) => waiting.push(promise) });
  await Promise.all(waiting);
  assert.equal(asked.length, 2);
  assert.ok(env.REPORTS.store.has('status'));
});
