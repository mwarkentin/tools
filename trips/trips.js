// tools-trips: saved trips for Road trip weather, for people who sign in with a
// passkey to have them on more than one phone. See README.md.
//
// Everything is a POST with a JSON body, from the page alone (ORIGINS):
//
//   /v1/passkeys/start  {}                              → {ceremony, options}
//   /v1/passkeys        {ceremony, credential, wrap}    → {token, account}
//       Makes a passkey. Without a token, for a new list; with one, for its list.
//   /v1/passkeys/wrap   {passkey, wrap}                 → {}
//   /v1/sign-in/start   {}                              → {ceremony, options}
//   /v1/sign-in         {ceremony, credential}          → {token, account, wrap}
//   /v1/codes           {kind, id, box}                 → {expires}
//   /v1/codes/use       {id}                            → {token, account, kind, box}
//   /v1/sync            {since, trips: [{id, at, box}]} → {at, trips, passkeys, recovery}
//   /v1/sign-out        {}                              → {}
//   /v1/forget          {}                              → {}: the list and all that's with it
//
// Those that act on a list take its token as `Authorization: Bearer <token>`.
// Trips, and the key that opens them (wrap and box), arrive encrypted.

import { generateAuthenticationOptions, generateRegistrationOptions, verifyAuthenticationResponse, verifyRegistrationResponse } from '@simplewebauthn/server';

const MINUTE = 60000;
const DAY = 86400000;
export const CEREMONY = 5 * MINUTE;
export const JOIN = 10 * MINUTE; // a code to add a phone
export const KEPT = 365 * DAY; // a list nobody has opened for this long is deleted
export const MOST_TRIPS = 300;
export const MOST_ROWS = 3000; // with those removed
const MOST_PASSKEYS = 20;
const MOST_BODY = 512 * 1024;
// What a phone lists a passkey under, for good: it's named as it's made. It says
// nothing of trips, so that games could take the same passkeys (RP_ID).
const SITE = 'michaelwarkentin.com';
const USER = 'My account';

const BASE64URL = /^[A-Za-z0-9_-]+$/;
const isText = (value, most) => typeof value === 'string' && value.length > 0 && value.length <= most && BASE64URL.test(value);
const isBox = (value) => isText(value, 8192);
const isId = (value) => isText(value, 64);

class Refused extends Error {
  constructor(status, message) {
    super(message);
    this.status = status;
  }
}

const toBase64url = (bytes) => btoa(String.fromCharCode(...new Uint8Array(bytes))).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
const fromBase64url = (text) => Uint8Array.from(atob(text.replace(/-/g, '+').replace(/_/g, '/')), (character) => character.charCodeAt(0));
const random = (length) => toBase64url(crypto.getRandomValues(new Uint8Array(length)));
const hashed = async (text) => toBase64url(await crypto.subtle.digest('SHA-256', new TextEncoder().encode(text)));

// The request's origin if it's one of ours. A * in ORIGINS is for a pull
// request's number, in previews only.
export function allowedOrigin(request, env) {
  const origin = request.headers.get('Origin') ?? '';
  const matches = (pattern) => {
    const [before, after] = pattern.split('*');
    if (after === undefined) return origin === pattern;
    return origin.startsWith(before) && origin.endsWith(after) && /^\d+$/.test(origin.slice(before.length, origin.length - after.length));
  };
  return env.ORIGINS.split(',').some(matches) ? origin : null;
}

async function readBody(request) {
  if (Number(request.headers.get('Content-Length')) > MOST_BODY) throw new Refused(413, 'too much at once');
  const text = await request.text();
  if (text.length > MOST_BODY) throw new Refused(413, 'too much at once');
  try {
    const body = JSON.parse(text || '{}');
    if (body && typeof body === 'object' && !Array.isArray(body)) return body;
  } catch {
    // The same answer as for something else that isn't an object.
  }
  throw new Refused(400, 'expected a JSON object');
}

// The list a request's token is signed in to, or null without a token.
async function signedIn(request, db, now) {
  const [, token] = (request.headers.get('Authorization') ?? '').match(/^Bearer ([A-Za-z0-9_-]{43})$/) ?? [];
  if (!token) return null;
  const hash = await hashed(token);
  const session = await db.prepare('SELECT account, seen FROM sessions WHERE hash = ?').bind(hash).first();
  if (!session) throw new Refused(401, 'signed out');
  if (session.seen < now - DAY) {
    await db.batch([
      db.prepare('UPDATE sessions SET seen = ? WHERE hash = ?').bind(now, hash),
      db.prepare('UPDATE accounts SET seen = ? WHERE id = ?').bind(now, session.account),
    ]);
  }
  return { account: session.account, hash };
}

async function newSession(account, now) {
  const token = random(32);
  return { token, row: ['INSERT INTO sessions (hash, account, seen) VALUES (?, ?, ?)', await hashed(token), account, now] };
}

async function startCeremony(db, kind, account, challenge, now) {
  const id = random(16);
  await db.prepare('INSERT INTO challenges (id, challenge, account, kind, expires) VALUES (?, ?, ?, ?, ?)').bind(id, challenge, account, kind, now + CEREMONY).run();
  return id;
}

// What was asked, once: a second answer to the same question finds nothing.
async function endCeremony(db, kind, id, now) {
  const asked = isId(id) && await db.prepare('DELETE FROM challenges WHERE id = ? AND kind = ? AND expires > ? RETURNING challenge, account').bind(id, kind, now).first();
  if (!asked) throw new Refused(410, 'that took too long');
  return asked;
}

const run = (db, [sql, ...values]) => db.prepare(sql).bind(...values);

// Whatever the library finds wrong with an answer, it throws.
async function checked(verify) {
  const result = await verify().catch(() => null);
  if (!result?.verified) throw new Refused(403, "that passkey couldn't be checked");
  return result;
}

const routes = {
  async 'passkeys/start'({ db, env, session, now }) {
    const account = session?.account ?? random(16);
    const { results: known } = await db.prepare('SELECT id, transports FROM passkeys WHERE account = ?').bind(account).all();
    if (known.length >= MOST_PASSKEYS) throw new Refused(409, 'that list has all the passkeys it can');
    const options = await generateRegistrationOptions({
      rpName: SITE,
      rpID: env.RP_ID,
      userID: new TextEncoder().encode(account),
      userName: USER,
      userDisplayName: USER,
      excludeCredentials: known.map(({ id, transports }) => ({ id, transports: JSON.parse(transports) })),
      authenticatorSelection: { residentKey: 'required', userVerification: 'required' },
    });
    return { ceremony: await startCeremony(db, session ? 'add' : 'new', account, options.challenge, now), options };
  },

  async passkeys({ db, env, origin, session, body, now }) {
    const asked = await endCeremony(db, session ? 'add' : 'new', body.ceremony, now);
    if (session && asked.account !== session.account) throw new Refused(403, 'that was for another list');
    if (body.wrap != null && !isBox(body.wrap)) throw new Refused(400, 'expected a wrap');
    const { registrationInfo: { credential } } = await checked(() => verifyRegistrationResponse({
      response: body.credential, expectedChallenge: asked.challenge, expectedOrigin: origin, expectedRPID: env.RP_ID, requireUserVerification: true,
    }));
    const made = session ? null : await newSession(asked.account, now);
    await db.batch([
      ...(made ? [['INSERT INTO accounts (id, made, seen) VALUES (?, ?, ?)', asked.account, now, now], made.row] : []),
      ['INSERT INTO passkeys (id, account, public_key, counter, transports, wrap, made) VALUES (?, ?, ?, ?, ?, ?, ?)',
        credential.id, asked.account, toBase64url(credential.publicKey), credential.counter, JSON.stringify(credential.transports ?? []), body.wrap ?? null, now],
    ].map((row) => run(db, row)));
    return { account: asked.account, ...(made && { token: made.token }) };
  },

  async 'passkeys/wrap'({ db, session, body }) {
    if (!isBox(body.wrap) || !isText(body.passkey, 1400)) throw new Refused(400, 'expected a passkey and its wrap');
    const done = await db.prepare('UPDATE passkeys SET wrap = ? WHERE id = ? AND account = ? RETURNING id').bind(body.wrap, body.passkey, session.account).first();
    if (!done) throw new Refused(404, 'no such passkey');
    return {};
  },

  async 'sign-in/start'({ db, env, now }) {
    const options = await generateAuthenticationOptions({ rpID: env.RP_ID, userVerification: 'required' });
    return { ceremony: await startCeremony(db, 'sign-in', '', options.challenge, now), options };
  },

  async 'sign-in'({ db, env, origin, body, now }) {
    const asked = await endCeremony(db, 'sign-in', body.ceremony, now);
    const id = body.credential?.id;
    const passkey = isText(id, 1400) && await db.prepare('SELECT * FROM passkeys WHERE id = ?').bind(id).first();
    if (!passkey) throw new Refused(404, 'no trips are saved with that passkey');
    const { authenticationInfo } = await checked(() => verifyAuthenticationResponse({
      response: body.credential, expectedChallenge: asked.challenge, expectedOrigin: origin, expectedRPID: env.RP_ID, requireUserVerification: true,
      credential: { id, publicKey: fromBase64url(passkey.public_key), counter: passkey.counter, transports: JSON.parse(passkey.transports) },
    }));
    const { token, row } = await newSession(passkey.account, now);
    await db.batch([
      row,
      ['UPDATE passkeys SET counter = ? WHERE id = ?', authenticationInfo.newCounter, id],
      ['UPDATE accounts SET seen = ? WHERE id = ?', now, passkey.account],
    ].map((change) => run(db, change)));
    return { token, account: passkey.account, wrap: passkey.wrap };
  },

  // A new code takes the place of the last of its kind.
  async codes({ db, session, body, now }) {
    if (!['join', 'recovery'].includes(body.kind) || !isId(body.id) || !isBox(body.box)) throw new Refused(400, 'expected a code');
    const expires = body.kind === 'join' ? now + JOIN : null;
    await db.batch([
      ['DELETE FROM codes WHERE account = ? AND kind = ?', session.account, body.kind],
      ['INSERT INTO codes (id, account, kind, box, expires) VALUES (?, ?, ?, ?, ?)', body.id, session.account, body.kind, body.box, expires],
    ].map((change) => run(db, change)));
    return { expires };
  },

  async 'codes/use'({ db, body, now }) {
    const code = isId(body.id) && (
      await db.prepare("DELETE FROM codes WHERE id = ? AND kind = 'join' AND expires > ? RETURNING account, kind, box").bind(body.id, now).first()
      ?? await db.prepare("SELECT account, kind, box FROM codes WHERE id = ? AND kind = 'recovery'").bind(body.id).first()
    );
    if (!code) throw new Refused(404, 'no such code, or it has run out');
    const { token, row } = await newSession(code.account, now);
    await db.batch([row, ['UPDATE accounts SET seen = ? WHERE id = ?', now, code.account]].map((change) => run(db, change)));
    return { token, ...code };
  },

  // Takes in what a device has changed, and answers with all that has changed
  // since the version it last heard. It's one transaction, so no device can
  // hear of a version before the trips that came with it.
  async sync({ db, session: { account }, body, now }) {
    const { since = 0, trips = [] } = body;
    const good = ({ id, at, box } = {}) => isId(id) && Number.isSafeInteger(at) && at >= 0 && (box === null || isBox(box));
    if (!Number.isSafeInteger(since) || since < 0 || !Array.isArray(trips) || trips.length > MOST_TRIPS || !trips.every((trip) => good(trip ?? {}))) {
      throw new Refused(400, 'expected since and trips');
    }
    if (trips.length) {
      const { results: rows } = await db.prepare('SELECT id, box IS NOT NULL AS kept FROM trips WHERE account = ?').bind(account).all();
      const known = new Map(rows.map(({ id, kept }) => [id, kept]));
      for (const { id, box } of trips) known.set(id, box ? 1 : known.get(id) ?? 0);
      const kept = [...known.values()].filter(Boolean).length;
      // Those removed count too, if not as much, or they could fill the database.
      if (kept > MOST_TRIPS || known.size > MOST_ROWS) throw new Refused(409, `that's more than ${MOST_TRIPS} trips`);
    }
    const results = await db.batch([
      ...(trips.length ? [['UPDATE accounts SET v = v + 1 WHERE id = ?', account]] : []),
      // A clock that runs ahead could otherwise win for ever.
      ...trips.map(({ id, at, box }) => [
        `INSERT INTO trips (account, id, v, at, box) VALUES (?1, ?2, (SELECT v FROM accounts WHERE id = ?1), ?3, ?4)
         ON CONFLICT (account, id) DO UPDATE SET v = excluded.v, at = excluded.at, box = excluded.box WHERE excluded.at > trips.at`,
        account, id, Math.min(at, now + MINUTE), box]),
      ['SELECT v FROM accounts WHERE id = ?', account],
      ['SELECT id, at, box FROM trips WHERE account = ? AND v > ? ORDER BY v, id', account, since],
      ['SELECT COUNT(*) AS n FROM passkeys WHERE account = ?', account],
      ["SELECT COUNT(*) AS n FROM codes WHERE account = ? AND kind = 'recovery'", account],
    ].map((change) => run(db, change)));
    const [version, changed, passkeys, recovery] = results.slice(-4).map(({ results: rows }) => rows);
    return { at: version[0].v, trips: changed, passkeys: passkeys[0].n, recovery: recovery[0].n > 0 };
  },

  async 'sign-out'({ db, session }) {
    await db.prepare('DELETE FROM sessions WHERE hash = ?').bind(session.hash).run();
    return {};
  },

  async forget({ db, session }) {
    await forget(db, 'SELECT ?', session.account);
    return {};
  },
};

// Those anyone can ask for: the rest need a token, and passkeys take either.
const OPEN = new Set(['sign-in/start', 'sign-in', 'codes/use']);
const EITHER = new Set(['passkeys/start', 'passkeys']);

// Deletes the lists a query picks, and everything that belongs to them.
const forget = (db, picked, value) => db.batch([
  ...['trips', 'codes', 'sessions', 'passkeys'].map((table) => `DELETE FROM ${table} WHERE account IN (${picked})`),
  `DELETE FROM accounts WHERE id IN (${picked})`,
].map((sql) => db.prepare(sql).bind(value)));

export async function answer(request, env, now = Date.now()) {
  const origin = allowedOrigin(request, env);
  const headers = {
    Vary: 'Origin',
    'Cache-Control': 'no-store',
    ...(origin && { 'Access-Control-Allow-Origin': origin, 'Access-Control-Allow-Headers': 'authorization, content-type', 'Access-Control-Max-Age': '86400' }),
  };
  const reply = (body, status = 200) => Response.json(body, { status, headers });
  if (!origin) return reply({ error: 'not for this page' }, 403);
  if (request.method === 'OPTIONS') return new Response(null, { status: 204, headers });
  const name = new URL(request.url).pathname.replace(/^\/v1\//, '');
  if (!Object.hasOwn(routes, name)) return reply({ error: 'not found' }, 404);
  if (request.method !== 'POST') return reply({ error: 'expected a POST' }, 405);
  try {
    // Counted by Cloudflare for a minute and kept nowhere here.
    const limited = env.LIMIT && !(await env.LIMIT.limit({ key: request.headers.get('CF-Connecting-IP') ?? '' })).success;
    if (limited) throw new Refused(429, 'slow down');
    const db = env.DB;
    const session = OPEN.has(name) ? null : await signedIn(request, db, now);
    if (!session && !OPEN.has(name) && !EITHER.has(name)) throw new Refused(401, 'signed out');
    return reply(await routes[name]({ db, env, origin, session, now, body: await readBody(request) }));
  } catch (error) {
    if (error instanceof Refused) return reply({ error: error.message }, error.status);
    console.error(name, error.stack ?? String(error)); // never what was sent
    return reply({ error: 'something went wrong' }, 500);
  }
}

// Once a day: what has run out, and lists nobody has opened for a year.
export async function tidy(env, now = Date.now()) {
  await env.DB.batch(['challenges', 'codes'].map((table) => env.DB.prepare(`DELETE FROM ${table} WHERE expires < ?`).bind(now)));
  await env.DB.prepare('DELETE FROM sessions WHERE seen < ?').bind(now - KEPT).run();
  await forget(env.DB, 'SELECT id FROM accounts WHERE seen < ?', now - KEPT);
}
