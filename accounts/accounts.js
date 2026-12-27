// accounts: one account for tools and games, for people who sign in with a
// passkey to have what they've saved on more than one device. See README.md.
//
// Everything is a POST with a JSON body, from our own pages alone. SITES says
// which site each page's origin is, and a session, its items and its one-time
// codes are for that site only:
//
//   /v1/passkeys/start  {}                              → {ceremony, options}
//   /v1/passkeys        {ceremony, credential, wrap}    → {token, account}
//       Makes a passkey. Without a token, for a new account; with one, for its own (*).
//   /v1/passkeys/wrap   {passkey, wrap}                 → {} (*)
//   /v1/sign-in/start   {}                              → {ceremony, options}
//   /v1/sign-in         {ceremony, credential}          → {token, account, wrap}
//   /v1/codes           {kind, id, box}                 → {expires} (* for kind recovery)
//   /v1/codes/use       {id}                            → {token, account, kind, box}
//   /v1/sync            {since, items: [{id, at, box}]} → {at, items, passkeys, recovery}
//   /v1/sign-out        {}                              → {}
//   /v1/forget          {what: 'site' or 'account'}     → {} (*)
//       All this site has saved, or the account and everything in it.
//   /v1/passes          {for}                           → {pass}
//   /v1/passes/use      {pass, for}                     → {who}
//       Tells another Worker of ours who's asking, without a token leaving this one:
//       a page gets a pass for one thing, like 'paintings', and that Worker trades
//       it in, once, for a name that's the same every time for this account and
//       that thing, and that nobody can work back to the account from.
//
// And for the account page alone (page/), whose site is called account:
//
//   /v1/account         {}        → {made, passkeys, recovery, sessions, kept} (*)
//   /v1/passkeys/remove {passkey} → {} (*)
//       Any but the last that can open the account.
//   /v1/sessions/end    {session} → {} (*)
//       Signs out one device from one site, or without a session, all of them.
//
// Those that act on an account take its token as `Authorization: Bearer <token>`.
// Those marked (*) reach past one site, so they need a passkey or the recovery
// code to have been used in the last few minutes, and answer 428 if not: sign in
// again and ask once more. Signing in with a token sent along retires it.
//
// Items, and the keys that open them (wrap and box), arrive encrypted (keys.js).

import { generateAuthenticationOptions, generateRegistrationOptions, verifyAuthenticationResponse, verifyRegistrationResponse } from '@simplewebauthn/server';

const MINUTE = 60000;
const DAY = 86400000;
export const CEREMONY = 5 * MINUTE;
export const PROVED = 10 * MINUTE; // how long using a passkey counts for (*)
export const JOIN = 10 * MINUTE; // a code to add a phone
export const KEPT = 365 * DAY; // an account nobody has opened for this long is deleted
export const MOST_ITEMS = 300; // for each site
export const MOST_ROWS = 3000; // with those removed
const MOST_PASSKEYS = 20;
const PAGE = 'account'; // the account page's name in SITES
const NO_APP = '00000000-0000-0000-0000-000000000000'; // from one that doesn't say
const MOST_BODY = 512 * 1024;
// What a phone lists a passkey under, for good: it's named as it's made.
const NAME = 'michaelwarkentin.com';
const USER = 'My account';

const BASE64URL = /^[A-Za-z0-9_-]+$/;
const isText = (value, most) => typeof value === 'string' && value.length > 0 && value.length <= most && BASE64URL.test(value);
const isBox = (value) => isText(value, 8192);
const isId = (value) => isText(value, 64);
const isThing = (value) => typeof value === 'string' && /^[a-z][a-z-]{0,30}$/.test(value); // what a pass is for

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

// The request's origin and which site that is, or null if it isn't one of ours.
// SITES is `<site>=<origin>`, with commas between. A * is for a pull request's
// number, in previews only.
const sites = (env) => env.SITES.split(',').map((entry) => entry.split('='));
export function siteOf(request, env) {
  const origin = request.headers.get('Origin') ?? '';
  const matches = (pattern) => {
    const [before, after] = pattern.split('*');
    if (after === undefined) return origin === pattern;
    return origin.startsWith(before) && origin.endsWith(after) && /^\d+$/.test(origin.slice(before.length, origin.length - after.length));
  };
  const [site] = sites(env).find(([, pattern]) => matches(pattern)) ?? [];
  return site ? { site, origin } : null;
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

async function tokenHash(request) {
  const [, token] = (request.headers.get('Authorization') ?? '').match(/^Bearer ([A-Za-z0-9_-]{43})$/) ?? [];
  return token ? hashed(token) : null;
}

// The session a request's token is for, or null without a token. One made on
// another site is no use here.
async function signedIn(hash, site, db, now) {
  if (!hash) return null;
  const session = await db.prepare('SELECT account, proved, seen FROM sessions WHERE hash = ? AND site = ?').bind(hash, site).first();
  if (!session) throw new Refused(401, 'signed out');
  if (session.seen < now - DAY) {
    await db.batch([
      db.prepare('UPDATE sessions SET seen = ? WHERE hash = ?').bind(now, hash),
      db.prepare('UPDATE accounts SET seen = ? WHERE id = ?').bind(now, session.account),
    ]);
  }
  return { account: session.account, proved: session.proved > now - PROVED };
}

function needsProof(session) {
  if (!session.proved) throw new Refused(428, 'use your passkey again first');
}

// For what no tool or game needs, so that a mistake in one can't reach it.
function needsPage(site, session) {
  if (site !== PAGE) throw new Refused(403, 'only the account page can do that');
  needsProof(session);
}

// A new session, in place of the one the request came with, if any.
async function newSession(account, { site, hash, now }, proved) {
  const token = random(32);
  return {
    token,
    rows: [
      ...(hash ? [['DELETE FROM sessions WHERE hash = ? AND site = ?', hash, site]] : []),
      ['INSERT INTO sessions (hash, account, site, proved, seen, made) VALUES (?, ?, ?, ?, ?, ?)', await hashed(token), account, site, proved ? now : 0, now, now],
    ],
  };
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

const runAll = (db, changes) => db.batch(changes.map(([sql, ...values]) => db.prepare(sql).bind(...values)));

// Whatever the library finds wrong with an answer, it throws.
async function checked(verify) {
  const result = await verify().catch(() => null);
  if (!result?.verified) throw new Refused(403, "that passkey couldn't be checked");
  return result;
}

const routes = {
  async 'passkeys/start'({ db, env, session, now }) {
    if (session) needsProof(session);
    const account = session?.account ?? random(16);
    const { results: known } = await db.prepare('SELECT id, transports FROM passkeys WHERE account = ?').bind(account).all();
    if (known.length >= MOST_PASSKEYS) throw new Refused(409, 'that account has all the passkeys it can');
    const options = await generateRegistrationOptions({
      rpName: NAME,
      rpID: env.RP_ID,
      userID: new TextEncoder().encode(account),
      userName: USER,
      userDisplayName: USER,
      excludeCredentials: known.map(({ id, transports }) => ({ id, transports: JSON.parse(transports) })),
      authenticatorSelection: { residentKey: 'required', userVerification: 'required' },
    });
    return { ceremony: await startCeremony(db, session ? 'add' : 'new', account, options.challenge, now), options };
  },

  // For an account there already, starting asked for proof.
  async passkeys({ db, env, origin, site, session, body, now }) {
    const asked = await endCeremony(db, session ? 'add' : 'new', body.ceremony, now);
    if (session && asked.account !== session.account) throw new Refused(403, 'that was for another account');
    if (body.wrap != null && !isBox(body.wrap)) throw new Refused(400, 'expected a wrap');
    const { registrationInfo: { credential, aaguid } } = await checked(() => verifyRegistrationResponse({
      response: body.credential, expectedChallenge: asked.challenge, expectedOrigin: origin, expectedRPID: env.RP_ID, requireUserVerification: true,
    }));
    const made = session ? null : await newSession(asked.account, { site, now }, true);
    await runAll(db, [
      ...(made ? [['INSERT INTO accounts (id, made, seen) VALUES (?, ?, ?)', asked.account, now, now], ...made.rows] : []),
      ['INSERT INTO passkeys (id, account, public_key, counter, transports, wrap, made, used, app) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)',
        credential.id, asked.account, toBase64url(credential.publicKey), credential.counter, JSON.stringify(credential.transports ?? []), body.wrap ?? null,
        now, now, aaguid && aaguid !== NO_APP ? aaguid : null],
    ]);
    return { account: asked.account, ...(made && { token: made.token }) };
  },

  async 'passkeys/wrap'({ db, session, body }) {
    needsProof(session);
    if (!isBox(body.wrap) || !isText(body.passkey, 1400)) throw new Refused(400, 'expected a passkey and its wrap');
    const done = await db.prepare('UPDATE passkeys SET wrap = ? WHERE id = ? AND account = ? RETURNING id').bind(body.wrap, body.passkey, session.account).first();
    if (!done) throw new Refused(404, 'no such passkey');
    return {};
  },

  async 'passkeys/remove'({ db, site, session: { account, ...session }, body }) {
    needsPage(site, session);
    if (!isText(body.passkey, 1400)) throw new Refused(400, 'expected a passkey');
    const removed = await db.prepare(`DELETE FROM passkeys WHERE id = ?1 AND account = ?2
      AND EXISTS (SELECT 1 FROM passkeys WHERE account = ?2 AND id <> ?1 AND wrap IS NOT NULL) RETURNING id`).bind(body.passkey, account).first();
    if (removed) return {};
    const known = await db.prepare('SELECT id FROM passkeys WHERE id = ? AND account = ?').bind(body.passkey, account).first();
    throw known ? new Refused(409, 'no other passkey can open the account') : new Refused(404, 'no such passkey');
  },

  async 'sign-in/start'({ db, env, now }) {
    const options = await generateAuthenticationOptions({ rpID: env.RP_ID, userVerification: 'required' });
    return { ceremony: await startCeremony(db, 'sign-in', '', options.challenge, now), options };
  },

  async 'sign-in'({ db, env, origin, site, hash, body, now }) {
    const asked = await endCeremony(db, 'sign-in', body.ceremony, now);
    const id = body.credential?.id;
    const passkey = isText(id, 1400) && await db.prepare('SELECT * FROM passkeys WHERE id = ?').bind(id).first();
    if (!passkey) throw new Refused(404, 'no account has that passkey');
    const { authenticationInfo } = await checked(() => verifyAuthenticationResponse({
      response: body.credential, expectedChallenge: asked.challenge, expectedOrigin: origin, expectedRPID: env.RP_ID, requireUserVerification: true,
      credential: { id, publicKey: fromBase64url(passkey.public_key), counter: passkey.counter, transports: JSON.parse(passkey.transports) },
    }));
    const { token, rows } = await newSession(passkey.account, { site, hash, now }, true);
    await runAll(db, [
      ...rows,
      ['UPDATE passkeys SET counter = ?, used = ? WHERE id = ?', authenticationInfo.newCounter, now, id],
      ['UPDATE accounts SET seen = ? WHERE id = ?', now, passkey.account],
    ]);
    return { token, account: passkey.account, wrap: passkey.wrap };
  },

  // A new code takes the place of the last of its kind: for this site, if it
  // adds a phone, or for the whole account, if it's for recovery.
  async codes({ db, site, session, body, now }) {
    if (!['join', 'recovery'].includes(body.kind) || !isId(body.id) || !isBox(body.box)) throw new Refused(400, 'expected a code');
    if (body.kind === 'recovery') needsProof(session);
    const [forSite, expires] = body.kind === 'join' ? [site, now + JOIN] : [null, null];
    await runAll(db, [
      ['DELETE FROM codes WHERE account = ? AND kind = ? AND site IS ?', session.account, body.kind, forSite],
      ['INSERT INTO codes (id, account, kind, site, box, expires, made) VALUES (?, ?, ?, ?, ?, ?, ?)', body.id, session.account, body.kind, forSite, body.box, expires, now],
    ]);
    return { expires };
  },

  async 'codes/use'({ db, site, hash, body, now }) {
    const code = isId(body.id) && (
      await db.prepare("DELETE FROM codes WHERE id = ? AND kind = 'join' AND site = ? AND expires > ? RETURNING account, kind, box").bind(body.id, site, now).first()
      ?? await db.prepare("SELECT account, kind, box FROM codes WHERE id = ? AND kind = 'recovery'").bind(body.id).first()
    );
    if (!code) throw new Refused(404, 'no such code, or it has run out');
    const { token, rows } = await newSession(code.account, { site, hash, now }, code.kind === 'recovery');
    await runAll(db, [...rows, ['UPDATE accounts SET seen = ? WHERE id = ?', now, code.account]]);
    return { token, ...code };
  },

  // Takes in what a device has changed, and answers with all that has changed on
  // this site since the version it last heard. It's one transaction, so no device
  // can hear of a version before the items that came with it.
  async sync({ db, site, session: { account }, body, now }) {
    const { since = 0, items = [] } = body;
    const good = ({ id, at, box } = {}) => isId(id) && Number.isSafeInteger(at) && at >= 0 && (box === null || isBox(box));
    if (!Number.isSafeInteger(since) || since < 0 || !Array.isArray(items) || items.length > MOST_ITEMS || !items.every((item) => good(item ?? {}))) {
      throw new Refused(400, 'expected since and items');
    }
    if (items.length) {
      const { results: rows } = await db.prepare('SELECT id, box IS NOT NULL AS kept FROM items WHERE account = ? AND site = ?').bind(account, site).all();
      const known = new Map(rows.map(({ id, kept }) => [id, kept]));
      for (const { id, box } of items) known.set(id, box ? 1 : known.get(id) ?? 0);
      const kept = [...known.values()].filter(Boolean).length;
      // Those removed count too, if not as much, or they could fill the database.
      if (kept > MOST_ITEMS || known.size > MOST_ROWS) throw new Refused(409, `that's more than ${MOST_ITEMS} saved`);
    }
    const results = await runAll(db, [
      ...(items.length ? [['UPDATE accounts SET v = v + 1 WHERE id = ?', account]] : []),
      // A clock that runs ahead could otherwise win for ever.
      ...items.map(({ id, at, box }) => [
        `INSERT INTO items (account, site, id, v, at, box) VALUES (?1, ?2, ?3, (SELECT v FROM accounts WHERE id = ?1), ?4, ?5)
         ON CONFLICT (account, site, id) DO UPDATE SET v = excluded.v, at = excluded.at, box = excluded.box WHERE excluded.at > items.at`,
        account, site, id, Math.min(at, now + MINUTE), box]),
      ['SELECT v FROM accounts WHERE id = ?', account],
      ['SELECT id, at, box FROM items WHERE account = ? AND site = ? AND v > ? ORDER BY v, id', account, site, since],
      ['SELECT COUNT(*) AS n FROM passkeys WHERE account = ?', account],
      ["SELECT COUNT(*) AS n FROM codes WHERE account = ? AND kind = 'recovery'", account],
    ]);
    const [version, changed, passkeys, recovery] = results.slice(-4).map(({ results: rows }) => rows);
    return { at: version[0].v, items: changed, passkeys: passkeys[0].n, recovery: recovery[0].n > 0 };
  },

  // What there is, never what's in it. A session goes by its hash, which is no
  // use as a token, and the account page's own aren't listed: they last minutes.
  async account({ db, site, session: { account, ...session } }) {
    needsPage(site, session);
    const [accounts, passkeys, codes, sessions, items] = (await runAll(db, [
      ['SELECT made FROM accounts WHERE id = ?', account],
      ['SELECT id, made, used, app, wrap IS NOT NULL AS opens FROM passkeys WHERE account = ? ORDER BY made, id', account],
      ["SELECT made FROM codes WHERE account = ? AND kind = 'recovery'", account],
      ['SELECT hash AS id, site, made, seen FROM sessions WHERE account = ? AND site <> ? ORDER BY seen DESC, hash', account, PAGE],
      // An item's id starts with whose it is.
      [`SELECT site, substr(id, 1, instr(id || '_', '_') - 1) AS what, COUNT(*) AS items, MAX(at) AS at FROM items
        WHERE account = ? AND box IS NOT NULL GROUP BY 1, 2 ORDER BY 1 DESC, 2`, account],
    ])).map(({ results: rows }) => rows);
    return {
      made: accounts[0].made,
      passkeys: passkeys.map((passkey) => ({ ...passkey, opens: Boolean(passkey.opens) })),
      recovery: codes[0] ?? null,
      sessions,
      kept: items,
    };
  },

  // All of them takes in codes that would add a phone, but not the page asking.
  async 'sessions/end'({ db, site, hash, session: { account, ...session }, body }) {
    needsPage(site, session);
    if (body.session != null && !isId(body.session)) throw new Refused(400, 'expected a session');
    if (body.session) await db.prepare('DELETE FROM sessions WHERE hash = ? AND account = ?').bind(body.session, account).run();
    else await runAll(db, [
      ['DELETE FROM sessions WHERE account = ? AND hash <> ?', account, hash],
      ["DELETE FROM codes WHERE account = ? AND kind = 'join'", account],
    ]);
    return {};
  },

  async 'sign-out'({ db, hash }) {
    await db.prepare('DELETE FROM sessions WHERE hash = ?').bind(hash).run();
    return {};
  },

  async passes({ db, site, session, body, now }) {
    if (!isThing(body.for)) throw new Refused(400, 'expected what the pass is for');
    return { pass: await newPass(db, session.account, site, body.for, now) };
  },

  async 'passes/use'({ db, site, body, now }) {
    const { challenge, account } = await endCeremony(db, 'pass', body.pass, now);
    // One for something else, or from another site, is spent all the same.
    if (challenge !== `${site} ${body.for}`) throw new Refused(410, 'that pass was for something else');
    return { who: await hashed(`${challenge} ${account}`) };
  },

  async forget({ db, env, site, session, body, now }) {
    if (!['site', 'account'].includes(body.what)) throw new Refused(400, 'expected what to forget');
    needsProof(session);
    if ((body.what === 'account' || site === 'games') && !(await forgetPaintings(env, session.account, now))) throw new Refused(503, "the paintings it shared couldn't be deleted");
    if (body.what === 'account') await forget(db, 'SELECT ?', session.account);
    else await runAll(db, ['items', 'codes', 'sessions'].map((table) => [`DELETE FROM ${table} WHERE account = ? AND site = ?`, session.account, site]));
    return {};
  },
};

// Those anyone can ask for: the rest need a token, and passkeys take either.
const OPEN = new Set(['sign-in/start', 'sign-in', 'codes/use', 'passes/use']);
const EITHER = new Set(['passkeys/start', 'passkeys']);

const newPass = (db, account, site, thing, now) => startCeremony(db, 'pass', account, `${site} ${thing}`, now);

// The paintings an account has shared from Wet Paint are with the games' Worker,
// which knows whose they are by a pass alone. So it's given one, to delete them
// all, before what it stands for goes. Answers whether they're gone.
async function forgetPaintings(env, account, now) {
  if (!env.PAINTINGS_FORGET) return true;
  const [, origin] = sites(env).find(([site]) => site === 'games');
  try {
    const { status, ok } = await fetch(env.PAINTINGS_FORGET, {
      method: 'POST',
      headers: { 'Content-Type': 'text/plain', Origin: origin },
      body: JSON.stringify({ pass: await newPass(env.DB, account, 'games', 'paintings', now) }),
      signal: AbortSignal.timeout(10000),
    });
    return ok || status === 404; // 404: that Worker has never heard of paintings
  } catch {
    return false;
  }
}

// Deletes the accounts a query picks, and everything that belongs to them.
const forget = (db, picked, value) => runAll(db, [
  ...['items', 'codes', 'sessions', 'passkeys'].map((table) => [`DELETE FROM ${table} WHERE account IN (${picked})`, value]),
  [`DELETE FROM accounts WHERE id IN (${picked})`, value],
]);

export async function answer(request, env, now = Date.now()) {
  const from = siteOf(request, env);
  const headers = {
    Vary: 'Origin',
    'Cache-Control': 'no-store',
    ...(from && { 'Access-Control-Allow-Origin': from.origin, 'Access-Control-Allow-Headers': 'authorization, content-type', 'Access-Control-Max-Age': '86400' }),
  };
  const reply = (body, status = 200) => Response.json(body, { status, headers });
  if (!from) return reply({ error: 'not for this page' }, 403);
  if (request.method === 'OPTIONS') return new Response(null, { status: 204, headers });
  const name = new URL(request.url).pathname.replace(/^\/v1\//, '');
  if (!Object.hasOwn(routes, name)) return reply({ error: 'not found' }, 404);
  if (request.method !== 'POST') return reply({ error: 'expected a POST' }, 405);
  try {
    // Counted by Cloudflare for a minute and kept nowhere here.
    const limited = env.LIMIT && !(await env.LIMIT.limit({ key: request.headers.get('CF-Connecting-IP') ?? '' })).success;
    if (limited) throw new Refused(429, 'slow down');
    const db = env.DB;
    const hash = await tokenHash(request);
    const session = OPEN.has(name) ? null : await signedIn(hash, from.site, db, now);
    if (!session && !OPEN.has(name) && !EITHER.has(name)) throw new Refused(401, 'signed out');
    return reply(await routes[name]({ db, env, ...from, hash, session, now, body: await readBody(request) }));
  } catch (error) {
    if (error instanceof Refused) return reply({ error: error.message }, error.status);
    console.error(name, error.stack ?? String(error)); // never what was sent
    return reply({ error: 'something went wrong' }, 500);
  }
}

// Once a day: what has run out, and accounts nobody has opened for a year.
export async function tidy(env, now = Date.now()) {
  await runAll(env.DB, [
    ...['challenges', 'codes'].map((table) => [`DELETE FROM ${table} WHERE expires < ?`, now]),
    ['DELETE FROM sessions WHERE seen < ?', now - KEPT],
    ['DELETE FROM sessions WHERE site = ? AND seen < ?', PAGE, now - DAY],
  ]);
  // A few each day. Any whose paintings can't be deleted now wait for tomorrow.
  const { results } = await env.DB.prepare('SELECT id FROM accounts WHERE seen < ? ORDER BY seen LIMIT 40').bind(now - KEPT).all();
  const gone = [];
  for (const { id } of results) if (await forgetPaintings(env, id, now)) gone.push(id);
  if (gone.length) await forget(env.DB, 'SELECT value FROM json_each(?)', JSON.stringify(gone));
}
