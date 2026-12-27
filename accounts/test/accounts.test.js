// Run with: npm test (in accounts/), or pytest (tests/test_accounts_worker.py).

import assert from 'node:assert/strict';
import { beforeEach, test } from 'node:test';

import { CEREMONY, JOIN, KEPT, MOST_ITEMS, MOST_ROWS, PROVED, answer, tidy } from '../accounts.js';
import { RECOVERY, WRAP, codeKeys, itemFor, joinFor, passkeyKey, seal, siteKey, unseal } from '../keys.js';
import { fakeD1 } from './d1.js';
import { Phone } from './phone.js';

const ORIGIN = 'https://tools.michaelwarkentin.com';
const GAMES = 'https://games.michaelwarkentin.com';
const PAGE = 'https://account.michaelwarkentin.com';
const RP_ID = 'michaelwarkentin.com';
let env;
let time;

beforeEach(() => {
  env = { DB: fakeD1(), SITES: `tools=${ORIGIN},games=${GAMES},account=${PAGE}`, RP_ID };
  time = Date.UTC(2026, 11, 26, 12);
});

async function post(path, body = {}, { token, origin = ORIGIN, method = 'POST' } = {}) {
  const headers = { ...(origin && { Origin: origin }), ...(token && { Authorization: `Bearer ${token}` }) };
  const response = await answer(new Request(`https://account.michaelwarkentin.com/v1/${path}`, {
    method, headers, ...(method === 'POST' && { body: typeof body === 'string' ? body : JSON.stringify(body) }),
  }), env, time);
  return { status: response.status, headers: response.headers, ...(response.status === 204 ? {} : await response.json()) };
}

const phone = (origin = ORIGIN) => new Phone({ origin, rpId: RP_ID });

// Each from the site the phone's browser is on.
async function signUp(device = phone(), { token, wrap = 'wrapped' } = {}) {
  const { origin } = device;
  const { ceremony, options } = await post('passkeys/start', {}, { token, origin });
  return post('passkeys', { ceremony, credential: device.create(options), wrap }, { token, origin });
}

async function signIn(device, { passkey, token, origin = device.origin } = {}) {
  const { ceremony, options } = await post('sign-in/start', {}, { origin });
  return post('sign-in', { ceremony, credential: device.get(options, passkey) }, { token, origin });
}

const count = (table) => env.DB.raw.prepare(`SELECT COUNT(*) AS n FROM ${table}`).get().n;

test('makes a passkey, and signs in with it on another phone', async () => {
  const device = phone();
  const made = await signUp(device);
  assert.equal(made.status, 200);
  const { options } = await post('passkeys/start');
  assert.equal(options.rp.id, RP_ID);
  // A passkey keeps the name it's made with, so it can't be this one tool's.
  assert.deepEqual([options.rp.name, options.user.name, options.user.displayName], ['michaelwarkentin.com', 'My account', 'My account']);
  assert.deepEqual([options.authenticatorSelection.residentKey, options.authenticatorSelection.userVerification], ['required', 'required']);

  const back = await signIn(device);
  assert.equal(back.status, 200);
  assert.deepEqual([back.account, back.wrap], [made.account, 'wrapped']);
  assert.notEqual(back.token, made.token);
  assert.equal((await post('sync', {}, { token: back.token })).status, 200);
  // Neither token is kept, only its hash.
  assert.ok(!JSON.stringify(env.DB.raw.prepare('SELECT * FROM sessions').all()).includes(back.token));
});

test('turns away an answer from another site, another passkey, twice or too late', async () => {
  const device = phone();
  await signUp(device);

  const elsewhere = new Phone({ origin: 'https://evil.example', rpId: RP_ID });
  elsewhere.passkeys = device.passkeys;
  assert.equal((await signIn(elsewhere, { origin: ORIGIN })).status, 403);
  const otherSite = phone(GAMES); // signed on one of our sites, sent from the other
  otherSite.passkeys = device.passkeys;
  assert.equal((await signIn(otherSite, { origin: ORIGIN })).status, 403);
  const wrongSite = new Phone({ origin: ORIGIN, rpId: 'evil.example' });
  wrongSite.passkeys = device.passkeys;
  assert.equal((await signIn(wrongSite)).status, 403);

  const forger = phone();
  forger.create({ user: { id: 'x' }, challenge: 'x' });
  assert.equal((await signIn(forger)).status, 404); // nobody's
  assert.equal((await signIn(device, { passkey: { ...device.passkeys[0], privateKey: forger.passkeys[0].privateKey } })).status, 403);

  const { ceremony, options } = await post('sign-in/start');
  const credential = device.get(options);
  assert.equal((await post('sign-in', { ceremony, credential })).status, 200);
  assert.equal((await post('sign-in', { ceremony, credential })).status, 410);

  const late = await post('sign-in/start');
  time += CEREMONY + 1;
  assert.equal((await post('sign-in', { ceremony: late.ceremony, credential: device.get(late.options) })).status, 410);
  assert.equal((await post('sign-in', { ceremony: 'made-up', credential })).status, 410);
});

test('answers only our own pages', async () => {
  assert.equal((await post('sign-in/start', {}, { origin: null })).status, 403);
  assert.equal((await post('sign-in/start', {}, { origin: 'https://pr-1-tools-preview.mwarkentin.workers.dev' })).status, 403);
  const ready = await post('sync', {}, { method: 'OPTIONS' });
  assert.equal(ready.status, 204);
  assert.equal(ready.headers.get('Access-Control-Allow-Origin'), ORIGIN);
  assert.match(ready.headers.get('Access-Control-Allow-Headers'), /authorization/);
  assert.equal((await post('sync', {}, { method: 'GET' })).status, 405);
  assert.equal((await post('constructor')).status, 404);

  env.SITES = 'tools=https://pr-*-tools-preview.mwarkentin.workers.dev';
  assert.equal((await post('sign-in/start', {}, { origin: 'https://pr-12-tools-preview.mwarkentin.workers.dev' })).status, 200);
  for (const origin of ['https://pr-1.evil.example/-tools-preview.mwarkentin.workers.dev', 'https://pr--tools-preview.mwarkentin.workers.dev', ORIGIN]) {
    assert.equal((await post('sign-in/start', {}, { origin })).status, 403);
  }
});

test('keeps what is saved in step between two phones', async () => {
  const device = phone();
  const { token: first } = await signUp(device);
  const { token: second } = await signIn(device);
  const sync = (token, since, items = []) => post('sync', { since, items }, { token });

  let one = await sync(first, 0, [{ id: 'a', at: 100, box: 'A1' }, { id: 'b', at: 100, box: 'B1' }]);
  assert.deepEqual([one.at, one.passkeys, one.recovery], [1, 1, false]);
  let two = await sync(second, 0);
  assert.deepEqual(two.items, [{ id: 'a', at: 100, box: 'A1' }, { id: 'b', at: 100, box: 'B1' }]);
  two = await sync(second, two.at, [{ id: 'a', at: 200, box: 'A2' }, { id: 'b', at: 201, box: null }]);
  assert.equal(two.at, 2);
  one = await sync(first, one.at);
  assert.deepEqual(one.items, [{ id: 'a', at: 200, box: 'A2' }, { id: 'b', at: 201, box: null }]);
  assert.deepEqual((await sync(first, one.at)).items, []);

  // An older change, made with no signal, loses; and its phone hears so.
  const late = await sync(first, 1, [{ id: 'a', at: 150, box: 'A-old' }]);
  assert.deepEqual(late.items.find(({ id }) => id === 'a'), { id: 'a', at: 200, box: 'A2' });

  // A clock years ahead doesn't win for ever.
  await sync(first, 0, [{ id: 'a', at: time * 2, box: 'A-future' }]);
  time += 5 * 60000;
  const fixed = await sync(second, 0, [{ id: 'a', at: time, box: 'A3' }]);
  assert.equal(fixed.items.find(({ id }) => id === 'a').box, 'A3');
});

test("one account can't see or change another's", async () => {
  const mine = await signUp();
  const theirs = await signUp();
  await post('sync', { items: [{ id: 'a', at: 1, box: 'mine' }] }, { token: mine.token });
  await post('sync', { items: [{ id: 'a', at: 2, box: 'theirs' }] }, { token: theirs.token });
  assert.deepEqual((await post('sync', {}, { token: mine.token })).items, [{ id: 'a', at: 1, box: 'mine' }]);

  const { ceremony, options } = await post('passkeys/start', {}, { token: mine.token });
  assert.equal((await post('passkeys', { ceremony, credential: phone().create(options) }, { token: theirs.token })).status, 403);
  const { id } = env.DB.raw.prepare('SELECT id FROM passkeys WHERE account = ?').get(mine.account);
  assert.equal((await post('passkeys/wrap', { passkey: id, wrap: 'swapped' }, { token: theirs.token })).status, 404);
});

test('a one-time code adds a phone to one site, and no further', async () => {
  const { token, account } = await signUp();
  const { expires } = await post('codes', { kind: 'join', id: 'code-1', box: 'key-in-code' }, { token });
  assert.equal(expires, time + JOIN);
  assert.equal((await post('codes/use', { id: 'code-1' }, { origin: GAMES })).status, 404); // and isn't used up
  const joined = await post('codes/use', { id: 'code-1' });
  assert.deepEqual([joined.account, joined.kind, joined.box], [account, 'join', 'key-in-code']);
  assert.equal((await post('codes/use', { id: 'code-1' })).status, 404);

  // That phone reads and changes what this site has saved, and can add another
  // to it, but the account isn't its own to sign in to elsewhere, or delete.
  const { token: theirs } = joined;
  assert.equal((await post('sync', { items: [{ id: 'a', at: 1, box: 'A' }] }, { token: theirs })).status, 200);
  assert.equal((await post('codes', { kind: 'join', id: 'code-2', box: 'x' }, { token: theirs })).status, 200);
  for (const [path, body] of [['passkeys/start'], ['codes', { kind: 'recovery', id: 'r', box: 'x' }], ['forget', { what: 'site' }], ['forget', { what: 'account' }]]) {
    assert.equal((await post(path, body, { token: theirs })).status, 428, path);
  }

  // A newer code takes the last one's place, and each runs out.
  await post('codes', { kind: 'join', id: 'code-3', box: 'x' }, { token });
  assert.equal((await post('codes/use', { id: 'code-2' })).status, 404);
  time += JOIN + 1;
  assert.equal((await post('codes/use', { id: 'code-3' })).status, 404);
});

test('one account does for both sites, which keep what they save apart', async () => {
  const device = phone();
  const tools = await signUp(device);
  device.origin = GAMES;
  const games = await signIn(device);
  assert.deepEqual([games.account, games.wrap], [tools.account, 'wrapped']);
  const save = (box, token, origin) => post('sync', { items: [{ id: 'a', at: 1, box }] }, { token, origin });
  assert.deepEqual((await save('trip', tools.token)).items, [{ id: 'a', at: 1, box: 'trip' }]);
  assert.deepEqual((await save('game', games.token, GAMES)).items, [{ id: 'a', at: 1, box: 'game' }]);
  assert.deepEqual((await post('sync', {}, { token: tools.token })).items, [{ id: 'a', at: 1, box: 'trip' }]);

  // A session is no use from the other site.
  assert.equal((await post('sync', {}, { token: games.token })).status, 401);
  assert.equal((await post('sync', {}, { token: tools.token, origin: GAMES })).status, 401);
  assert.equal((await post('forget', { what: 'site' }, { token: games.token })).status, 401);

  // Each has a code to add a phone, and all it can hold.
  await post('codes', { kind: 'join', id: 'to-tools', box: 'x' }, { token: tools.token });
  await post('codes', { kind: 'join', id: 'to-games', box: 'x' }, { token: games.token, origin: GAMES });
  const full = Array.from({ length: MOST_ITEMS }, (_, i) => ({ id: i ? `i${i}` : 'a', at: 2, box: 'x' }));
  assert.equal((await post('sync', { items: full }, { token: games.token, origin: GAMES })).status, 200);
  assert.equal((await post('sync', { items: [{ id: 'b', at: 2, box: 'x' }] }, { token: tools.token })).status, 200);

  // Forgetting one site's leaves the other's, and the account.
  assert.equal((await post('forget', { what: 'site' }, { token: games.token, origin: GAMES })).status, 200);
  assert.equal((await post('sync', {}, { token: games.token, origin: GAMES })).status, 401);
  assert.equal((await post('codes/use', { id: 'to-games' }, { origin: GAMES })).status, 404);
  assert.equal((await post('codes/use', { id: 'to-tools' })).status, 200);
  assert.equal((await post('sync', {}, { token: tools.token })).items.length, 2);
  assert.deepEqual((await post('sync', {}, { token: (await signIn(device)).token, origin: GAMES })).items, []);
});

test('what reaches the whole account needs a passkey used lately', async () => {
  const device = phone();
  const { token } = await signUp(device);
  time += PROVED + 1;
  const asks = [['passkeys/start'], ['passkeys/wrap', { passkey: device.passkeys[0].id, wrap: 'x' }], ['codes', { kind: 'recovery', id: 'r', box: 'x' }], ['forget', { what: 'account' }]];
  for (const [path, body] of asks) assert.equal((await post(path, body, { token })).status, 428, path);
  assert.equal((await post('sync', {}, { token })).status, 200);

  // Signing in again proves it, and retires the token that came along.
  const again = await signIn(device, { token });
  assert.equal((await post('sync', {}, { token })).status, 401);
  assert.equal(count('sessions'), 1);
  for (const [path, body] of asks) assert.equal((await post(path, body, { token: again.token })).status, 200, path);
});

test('a second passkey signs in to the same account', async () => {
  const { token, account } = await signUp();
  const other = phone();
  assert.equal((await signUp(other, { token, wrap: 'other-wrap' })).token, undefined);
  const back = await signIn(other);
  assert.deepEqual([back.account, back.wrap], [account, 'other-wrap']);
  assert.equal((await post('sync', {}, { token })).passkeys, 2);
  // It's told which there already are, so a phone doesn't make a second.
  assert.equal((await post('passkeys/start', {}, { token })).options.excludeCredentials.length, 2);
});

test('a recovery code opens the whole account from either site, until there is a new one', async () => {
  const { token, account } = await signUp();
  await post('codes', { kind: 'recovery', id: 'saved', box: 'key' }, { token });
  assert.equal((await post('sync', {}, { token })).recovery, true);
  time += 30 * 86400000;
  await post('codes/use', { id: 'saved' }, { origin: GAMES });
  const back = await post('codes/use', { id: 'saved' });
  assert.deepEqual([back.account, back.kind, back.box], [account, 'recovery', 'key']);
  // It proves as much as a passkey: with every one lost, this makes a new one.
  const other = phone();
  assert.equal((await signUp(other, { token: back.token })).status, 200);
  assert.equal((await signIn(other)).account, account);
  await post('codes', { kind: 'recovery', id: 'newer', box: 'key' }, { token: back.token });
  assert.equal((await post('codes/use', { id: 'saved' })).status, 404);
  assert.equal((await post('codes/use', { id: 'newer' })).status, 200);
});

test('a passkey made without its wrap can be given one later', async () => {
  const device = phone();
  const { token } = await signUp(device, { wrap: null });
  assert.equal((await signIn(device)).wrap, null);
  await post('passkeys/wrap', { passkey: device.passkeys[0].id, wrap: 'at-last' }, { token });
  assert.equal((await signIn(device)).wrap, 'at-last');
});

test('signs out one phone, and forgets a whole account', async () => {
  const device = phone();
  const { token } = await signUp(device);
  const other = await signIn(device);
  await post('sign-out', {}, { token });
  assert.equal((await post('sync', {}, { token })).status, 401);
  await post('sync', { items: [{ id: 'a', at: 1, box: 'A' }] }, { token: other.token });
  await post('codes', { kind: 'recovery', id: 'saved', box: 'key' }, { token: other.token });

  const kept = await signUp();
  assert.equal((await post('forget', {}, { token: other.token })).status, 400);
  await post('forget', { what: 'account' }, { token: other.token });
  assert.deepEqual(['accounts', 'passkeys', 'sessions', 'codes', 'items'].map(count), [1, 1, 1, 0, 0]);
  assert.equal((await signIn(device)).status, 404);
  assert.equal((await post('sync', {}, { token: kept.token })).status, 200);
});

test('an account nobody opens for a year is deleted, and one in use is not', async () => {
  const { token } = await signUp();
  const used = await signUp();
  await post('sync', { items: [{ id: 'a', at: 1, box: 'A' }] }, { token });
  await post('sign-in/start');
  time += KEPT - 86400000;
  await post('sync', {}, { token: used.token });
  time += 2 * 86400000;
  await tidy(env, time);
  assert.deepEqual(['accounts', 'passkeys', 'sessions', 'items', 'challenges'].map(count), [1, 1, 1, 0, 0]);
  assert.equal((await post('sync', {}, { token: used.token })).status, 200);
});

test('a pass tells another Worker who is asking, once, and nothing more', async () => {
  const device = phone(GAMES);
  const { token, account } = await signUp(device);
  const pass = async (thing = 'paintings', by = token, origin = GAMES) => (await post('passes', { for: thing }, { token: by, origin })).pass;
  const use = (given, thing = 'paintings', origin = GAMES) => post('passes/use', { pass: given, for: thing }, { origin });

  const first = await pass();
  const { status, who, ...rest } = await use(first);
  assert.deepEqual([status, who.length], [200, 43]);
  assert.ok(!who.includes(account) && !JSON.stringify(rest).includes(account));
  assert.equal((await use(first)).status, 410); // used
  // The same account has the same name from any phone, though not for another thing.
  const other = await signIn(device);
  assert.equal((await use(await pass('paintings', other.token))).who, who);
  assert.notEqual((await use(await pass('songs'), 'songs')).who, who);
  assert.notEqual((await use(await pass('paintings', (await signUp(phone(GAMES))).token))).who, who);

  // One for something else, from another site, too old or made up is no use.
  assert.equal((await use(await pass('songs'))).status, 410);
  const tools = await signIn(device, { origin: GAMES }).then(() => { device.origin = ORIGIN; return signIn(device); });
  assert.equal((await use(await pass('paintings', tools.token, ORIGIN))).status, 410);
  const late = await pass();
  time += CEREMONY + 1;
  for (const given of [late, 'made-up', undefined, 7]) assert.equal((await use(given)).status, 410);
  // Nor is a pass a way to sign in, or the start of a sign-in a pass.
  const { ceremony } = await post('sign-in/start', {}, { origin: GAMES });
  assert.equal((await use(ceremony)).status, 410);

  assert.equal((await post('passes', { for: 'paintings' }, { origin: GAMES })).status, 401);
  for (const thing of [undefined, '', 'Paintings', 'a b', 'x'.repeat(40)]) assert.equal((await post('passes', { for: thing }, { token, origin: GAMES })).status, 400);
});

test("an account's paintings go before it does, whichever way it goes", async (t) => {
  env.PAINTINGS_FORGET = 'https://api.games.example/v1/paintings/forget';
  let up = 200;
  const forgot = [];
  t.mock.method(globalThis, 'fetch', async (url, { method, headers, body }) => {
    assert.deepEqual([url, method, headers.Origin], [env.PAINTINGS_FORGET, 'POST', GAMES]);
    // As the games' Worker would, it asks who the pass is for while it's asked.
    const { status, who } = await post('passes/use', { pass: JSON.parse(body).pass, for: 'paintings' }, { origin: GAMES });
    assert.equal(status, 200);
    if (up === 'down') throw new TypeError('no answer');
    if (up === 200) forgot.push(who);
    return new Response('{}', { status: up });
  });
  const whoIs = async (token) => (await post('passes/use', { pass: (await post('passes', { for: 'paintings' }, { token, origin: GAMES })).pass, for: 'paintings' }, { origin: GAMES })).who;

  // Deleted from tools, though they were shared from games.
  const device = phone();
  const made = await signUp(device);
  device.origin = GAMES;
  const who = await whoIs((await signIn(device)).token);
  for (up of [500, 'down']) {
    assert.equal((await post('forget', { what: 'account' }, { token: made.token })).status, 503);
    assert.equal(count('accounts'), 1); // so it can be tried again
  }
  up = 200;
  assert.equal((await post('forget', { what: 'site' }, { token: made.token })).status, 200); // tools' things alone
  assert.deepEqual(forgot, []);
  const again = await signIn(device);
  assert.equal((await post('forget', { what: 'site' }, { token: again.token, origin: GAMES })).status, 200);
  assert.deepEqual(forgot, [who]);
  assert.equal((await post('forget', { what: 'account' }, { token: (await signIn(device)).token, origin: GAMES })).status, 200);
  assert.deepEqual([forgot, count('accounts')], [[who, who], 0]);

  // One nobody has opened for a year, too, once its paintings can go.
  const old = await whoIs((await signUp(phone(GAMES))).token);
  time += KEPT + 86400000;
  up = 500;
  await tidy(env, time);
  assert.equal(count('accounts'), 1);
  up = 200;
  await tidy(env, time);
  assert.deepEqual([forgot.at(-1), count('accounts'), count('passkeys')], [old, 0, 0]);

  // A games Worker from before there were paintings has none to delete.
  up = 404;
  const { token } = await signUp();
  assert.equal((await post('forget', { what: 'account' }, { token })).status, 200);
});

test('the account page sees what there is, and nothing in it', async () => {
  const device = phone();
  const tools = await signUp(device);
  await post('sync', { items: [{ id: 'road-trip-weather_a', at: 5, box: 'trip' }, { id: 'road-trip-weather_b', at: 9, box: 'trip' }, { id: 'road-trip-weather_c', at: 20, box: null }] }, { token: tools.token });
  const made = time;
  time += 3 * 86400000;
  device.origin = GAMES;
  const games = await signIn(device);
  await post('sync', { items: [{ id: 'war_1a', at: 7, box: 'game' }, { id: 'settings', at: 8, box: 'game' }] }, { token: games.token, origin: GAMES });
  device.origin = PAGE;
  const { token } = await signIn(device);
  const ask = () => post('account', {}, { token, origin: PAGE });

  const { status, headers, sessions, ...rest } = await ask();
  assert.equal(status, 200);
  assert.equal(headers.get('Cache-Control'), 'no-store');
  assert.deepEqual(rest, {
    made,
    passkeys: [{ id: device.passkeys[0].id, made, used: time, app: null, opens: true }],
    recovery: null,
    kept: [{ site: 'tools', what: 'road-trip-weather', items: 2, at: 9 }, { site: 'games', what: 'settings', items: 1, at: 8 }, { site: 'games', what: 'war', items: 1, at: 7 }],
  });
  assert.deepEqual(sessions.map(({ site, made: from, seen }) => [site, from, seen]), [['games', time, time], ['tools', made, made]]);
  assert.ok(!JSON.stringify(sessions).includes(games.token));
  // What names a session there is no use as its token.
  assert.equal((await post('sync', {}, { token: sessions[0].id, origin: GAMES })).status, 401);

  await post('codes', { kind: 'recovery', id: 'saved', box: 'key' }, { token, origin: PAGE });
  assert.deepEqual((await ask()).recovery, { made: time });
});

test('knows which app keeps a passkey, if it says', async () => {
  const APPLE = 'fbfc3007-154e-4ecc-8c0b-6e020557d7bd';
  const device = phone(PAGE);
  device.app = APPLE;
  const { token } = await signUp(device);
  assert.equal((await post('account', {}, { token, origin: PAGE })).passkeys[0].app, APPLE);
});

test('only the account page can look after an account, soon after a passkey', async () => {
  const device = phone();
  const tools = await signUp(device);
  const asks = [['account'], ['passkeys/remove', { passkey: device.passkeys[0].id }], ['sessions/end']];
  for (const [path, body] of asks) {
    assert.equal((await post(path, body, { token: tools.token })).status, 403, path);
    assert.equal((await post(path, body, { origin: PAGE })).status, 401, path);
    assert.equal((await post(path, body, { token: tools.token, origin: PAGE })).status, 401, path);
  }
  device.origin = PAGE;
  const { token } = await signIn(device);
  time += PROVED + 1;
  for (const [path, body] of asks) assert.equal((await post(path, body, { token, origin: PAGE })).status, 428, path);
  // And its sessions don't stay for a year, as a phone's do.
  time += 86400000;
  await tidy(env, time);
  assert.deepEqual(env.DB.raw.prepare('SELECT site FROM sessions').all().map(({ site }) => site), ['tools']);
});

test('removes a passkey, but never the last that can open the account', async () => {
  const first = phone(PAGE);
  const { token } = await signUp(first);
  const [{ id: lost }] = first.passkeys;
  const remove = (passkey, by = token) => post('passkeys/remove', { passkey }, { token: by, origin: PAGE });
  assert.equal((await remove(lost)).status, 409);
  const blank = phone(PAGE); // signs in, and opens nothing
  await signUp(blank, { token, wrap: null });
  assert.equal((await remove(lost)).status, 409);
  const second = phone(PAGE);
  await signUp(second, { token });

  const stranger = phone(PAGE);
  const { token: theirs } = await signUp(stranger);
  assert.equal((await remove(lost, theirs)).status, 404);
  assert.equal((await remove('')).status, 400);

  assert.equal((await remove(lost)).status, 200);
  assert.equal((await signIn(first)).status, 404);
  assert.equal((await remove(lost)).status, 404);
  assert.equal((await remove(blank.passkeys[0].id)).status, 200);
  assert.equal((await remove(second.passkeys[0].id)).status, 409);
  assert.equal((await signIn(second)).status, 200);
});

test('signs out one device from the account page, or all of them', async () => {
  const device = phone();
  const [one, two] = [await signUp(device), await signIn(device)];
  const stranger = await signUp();
  device.origin = GAMES;
  const three = await signIn(device);
  await post('codes', { kind: 'join', id: 'adds-one', box: 'x' }, { token: one.token });
  await post('codes', { kind: 'recovery', id: 'saved', box: 'x' }, { token: one.token });
  device.origin = PAGE;
  const { token } = await signIn(device);
  const works = async ({ token: theirs }, origin = ORIGIN) => (await post('sync', {}, { token: theirs, origin })).status === 200;

  const { sessions } = await post('account', {}, { token, origin: PAGE });
  assert.equal(sessions.length, 3);
  const { id } = sessions.find(({ site }) => site === 'games');
  assert.equal((await post('sessions/end', { session: id }, { token, origin: PAGE })).status, 200);
  assert.deepEqual([await works(one), await works(two), await works(three, GAMES)], [true, true, false]);
  assert.equal((await post('sessions/end', { session: 'a b' }, { token, origin: PAGE })).status, 400);

  assert.equal((await post('sessions/end', {}, { token, origin: PAGE })).status, 200);
  assert.deepEqual([await works(one), await works(two), await works(stranger)], [false, false, true]);
  assert.equal((await post('codes/use', { id: 'adds-one' })).status, 404); // or it could let one back in
  assert.equal((await post('account', {}, { token, origin: PAGE })).recovery.made, time);
});

test('refuses what it should', async () => {
  const { token } = await signUp();
  assert.equal((await post('sync')).status, 401);
  assert.equal((await post('codes', { kind: 'join', id: 'x', box: 'x' })).status, 401);
  assert.equal((await post('sync', 'not json', { token })).status, 400);
  assert.equal((await post('sync', '[]', { token })).status, 400);
  for (const item of [null, { id: 'a b', at: 1, box: 'x' }, { id: 'a', at: 'x', box: 'x' }, { id: 'a', at: 1, box: 'not base64!' }, { id: 'a', at: 1 }]) {
    assert.equal((await post('sync', { items: [item] }, { token })).status, 400);
  }
  const many = (from, length) => Array.from({ length }, (_, i) => ({ id: `t${from + i}`, at: 1, box: 'x' }));
  assert.equal((await post('sync', { items: many(0, MOST_ITEMS) }, { token })).status, 200);
  assert.equal((await post('sync', { items: many(0, MOST_ITEMS) }, { token })).status, 200); // the same ones
  assert.equal((await post('sync', { items: many(MOST_ITEMS, 1) }, { token })).status, 409);
  for (let from = 0; from < MOST_ROWS - MOST_ITEMS; from += MOST_ITEMS) {
    const removed = many(1000 + from, MOST_ITEMS).map((item) => ({ ...item, box: null }));
    assert.equal((await post('sync', { items: removed }, { token })).status, 200);
  }
  assert.equal((await post('sync', { items: [{ id: 'one-more', at: 1, box: null }] }, { token })).status, 409);
  assert.equal((await post('sync', { items: [{ id: 't0', at: 2, box: null }] }, { token })).status, 200); // removing one still works
  assert.equal((await post('sync', `{"x":"${'x'.repeat(600000)}"}`, { token })).status, 413);

  const asked = [];
  env.LIMIT = { limit: async ({ key }) => { asked.push(key); return { success: false }; } };
  assert.equal((await post('sign-in/start')).status, 429);
  assert.equal(asked.length, 1);
});

// The pages' side, with keys.js as they use it: what goes over is all it ever has.
test("one site's key can't open what the other has saved, and the server has neither", async () => {
  const bytes = (value) => new TextEncoder().encode(value);
  const accountKey = crypto.getRandomValues(new Uint8Array(32));
  const passkey = await passkeyKey(crypto.getRandomValues(new Uint8Array(32)));
  const device = phone();
  const tools = await signUp(device, { wrap: await seal(passkey, accountKey, WRAP) });
  const toolsKey = await siteKey(accountKey, 'tools');
  const trip = await seal(toolsKey, bytes('Toronto'), itemFor('tools', 'a'));
  await post('sync', { items: [{ id: 'a', at: 1, box: trip }] }, { token: tools.token });
  const saved = await codeKeys('ABCDEFGHJKMNPQRSTUVW');
  await post('codes', { kind: 'recovery', id: saved.id, box: await seal(saved.key, accountKey, RECOVERY) }, { token: tools.token });
  const once = await codeKeys('ABCDEFGHJKMN');
  await post('codes', { kind: 'join', id: once.id, box: await seal(once.key, toolsKey, joinFor('tools')) }, { token: tools.token });

  const kept = JSON.stringify(['accounts', 'passkeys', 'sessions', 'codes', 'items'].map((table) => env.DB.raw.prepare(`SELECT * FROM ${table}`).all()));
  for (const secret of [accountKey, toolsKey, passkey, saved.key, once.key, 'Toronto', 'ABCDEFGHJKMN', tools.token]) {
    assert.ok(!kept.includes(typeof secret === 'string' ? secret : Buffer.from(secret).toString('base64url')));
  }

  // Games, with the same passkey, comes to the same account and a key of its own.
  device.origin = GAMES;
  const games = await signIn(device);
  const gamesKey = await siteKey(await unseal(passkey, games.wrap, WRAP), 'games');
  await assert.rejects(unseal(gamesKey, trip, itemFor('tools', 'a')));
  // A phone added by code gets the trips, and no way to games.
  const { box } = await post('codes/use', { id: once.id });
  const joined = await unseal(once.key, box, joinFor('tools'));
  assert.deepEqual(await unseal(joined, trip, itemFor('tools', 'a')), bytes('Toronto'));
  // The recovery code gets everything.
  const all = await post('codes/use', { id: saved.id });
  assert.deepEqual(await unseal(saved.key, all.box, RECOVERY), accountKey);
});
