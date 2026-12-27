// The account page: a person's passkeys, their recovery code, and where they're
// signed in. It answers at the accounts Worker's own address, so that no tool or
// game, which can each read what others on their site keep, can read this.
//
// While someone is signed in it holds the key to the whole account, so it keeps
// nothing in the browser: the session and the key are in `mine`, for as long as
// the Worker takes a passkey as proof, and go when the page does.

import { PRF_INPUT, RECOVERY, WRAP, codeKeys, fromBase64url, passkeyKey, seal, toBase64url, unseal } from './keys.js';

const $ = (id) => document.getElementById(id);
const DAY = 86400000;
const LASTS = 9 * 60000; // a minute under the Worker's ten
const CODE_LETTERS = 'ABCDEFGHJKMNPQRSTUVWXYZ23456789'; // none that look like another
const CODE_LENGTH = 20;
const TOOLS = 'https://tools.michaelwarkentin.com';
const GAMES = 'https://games.michaelwarkentin.com';

// Apps that say who they are as they make a passkey, by AAGUID. Any other is
// only called a passkey.
const APPS = {
  'fbfc3007-154e-4ecc-8c0b-6e020557d7bd': 'Apple Passwords',
  'ea9b8d66-4d01-1d21-3ce4-b6b48cb575d4': 'Google Password Manager',
  'bada5566-a7aa-401f-bd96-45619a55120d': '1Password',
  'd548826e-79b4-db40-a3d8-11116f7e8349': 'Bitwarden',
  '53414d53-554e-4700-0000-000000000000': 'Samsung Pass',
  '08987058-cadc-4b81-b6e1-30de50dcbe96': 'Windows Hello',
  '6028b017-b1d4-4c02-b4b3-afcdafc96bb2': 'Windows Hello',
  '9ddd1817-af5a-4672-a2b9-3e3dd95000a9': 'Windows Hello',
};
const SITES = { tools: 'Tools', games: 'Games' };
// What an item's id starts with says whose it is.
const KEPT = { 'road-trip-weather': 'Road trip weather', games: 'Letterfield', war: 'War', fogbound: 'Fogbound' };

/* ---- What there is ---- */

let view = 'out'; // or 'code', for typing the recovery code, or 'in'
let mine = null; // { id, token, key, passkey, until }: key is null if the passkey couldn't open the account
let seen = null; // the Worker's answer to /v1/account
let asking = null; // what's about to go: 'passkey <id>', 'others' or 'account'
let shown = ''; // a recovery code, until it's put away
let unfinished = null; // a passkey made here that hasn't given its secret yet
let busy = false;

function leave(text = '') {
  mine = seen = asking = unfinished = null;
  shown = '';
  view = 'out';
  say(text);
}

/* ---- The Worker ---- */

async function ask(path, body = {}, { token = mine?.token, ...more } = {}) {
  let response;
  try {
    response = await fetch(`/v1/${path}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', ...(token && { Authorization: `Bearer ${token}` }) },
      body: JSON.stringify(body),
      signal: AbortSignal.timeout(15000),
      ...more,
    });
  } catch {
    throw new Error('Couldn’t reach your account. Check your connection and try again.');
  }
  if (response.ok) return response.json();
  const { error } = await response.json().catch(() => ({}));
  throw Object.assign(new Error(`Your account couldn’t do that (${error ?? response.status}).`), { status: response.status });
}

const look = async () => { seen = await ask('account'); };

/* ---- Passkeys ---- */

const PRF = { prf: { eval: { first: PRF_INPUT } } };
const secretFrom = async (credential) => {
  const secret = credential.getClientExtensionResults().prf?.results?.first;
  return secret ? passkeyKey(secret) : null;
};
const forServer = (credential, parts) => ({
  id: credential.id,
  rawId: credential.id,
  type: credential.type,
  clientExtensionResults: {}, // never the secret
  response: Object.fromEntries(parts.map((part) => [part, credential.response[part] && toBase64url(credential.response[part])]).filter(([, value]) => value)),
});

// Some password managers refuse a passkey for a while after it was last used.
function passkeyProblem(error) {
  if (error.name === 'NotAllowedError') return new Error('The passkey wasn’t used. If you didn’t cancel it, wait half a minute and try again.');
  if (error.name === 'InvalidStateError') return new Error('The app you chose already has a passkey for this account. To add another, choose a different app or device.');
  return error instanceof DOMException ? new Error(`The passkey didn’t work (${error.name}).`) : error;
}
const usePasskey = (options, ids = []) => navigator.credentials.get({
  publicKey: { ...options, allowCredentials: ids.map((id) => ({ type: 'public-key', id: fromBase64url(id) })), userVerification: 'required', extensions: PRF },
}).catch((error) => { throw passkeyProblem(error); });

function enter({ account: id, token }, key, passkey = null) {
  mine = { id, token, key, passkey, until: Date.now() + LASTS };
  view = 'in';
}

async function signIn() {
  const { ceremony, options } = await ask('sign-in/start');
  const credential = await usePasskey({ ...options, challenge: fromBase64url(options.challenge) });
  const secret = await secretFrom(credential);
  const found = await ask('sign-in', { ceremony, credential: forServer(credential, ['clientDataJSON', 'authenticatorData', 'signature', 'userHandle']) })
    .catch((error) => { throw error.status === 404 ? new Error('No account has that passkey. It may have been removed, or the account deleted. If you have another, try that.') : error; });
  enter(found, found.wrap && secret ? await unseal(secret, found.wrap, WRAP) : null, credential.id);
  await look();
}

// Adds one to this account. Not every passkey gives its secret as it's made, so
// some are used once more for that.
async function addPasskey() {
  const { ceremony, options } = await ask('passkeys/start');
  const credential = await navigator.credentials.create({
    publicKey: {
      ...options,
      challenge: fromBase64url(options.challenge),
      user: { ...options.user, id: fromBase64url(options.user.id) },
      excludeCredentials: (options.excludeCredentials ?? []).map((known) => ({ ...known, id: fromBase64url(known.id) })),
      extensions: PRF,
    },
  }).catch((error) => { throw passkeyProblem(error); });
  const answer = forServer(credential, ['clientDataJSON', 'attestationObject']);
  answer.response.transports = credential.response.getTransports?.() ?? [];
  unfinished = { ceremony, answer, rpId: options.rp.id };
  const secret = await secretFrom(credential);
  if (secret) await keepPasskey(secret);
  else say('One more step: use the new passkey once, so it can open your account.');
}

async function finishPasskey() {
  const { answer, rpId } = unfinished;
  const secret = await secretFrom(await usePasskey({ rpId, challenge: crypto.getRandomValues(new Uint8Array(32)) }, [answer.id]));
  if (secret) return keepPasskey(secret);
  unfinished = null;
  throw new Error('That app’s passkeys can’t open your account, so it wasn’t added. Delete it from the app, then try another, like Apple Passwords or Google Password Manager.');
}

async function keepPasskey(secret) {
  const { ceremony, answer } = unfinished;
  await ask('passkeys', { ceremony, credential: answer, wrap: await seal(secret, mine.key, WRAP) }).catch((error) => {
    if (!error.status) throw error; // not reached, so it can be tried again
    unfinished = null;
    throw error.status === 410 ? new Error('That took too long, so the passkey wasn’t added. Delete it from your passwords, then try again.') : error;
  });
  unfinished = null;
  await look();
  say('Passkey added. It signs in to this account from now on.');
}

// Tells passwords apps which passkeys still work, where the browser can, so that
// they stop offering the others.
function tellApps(ids) {
  const rpId = location.hostname === 'account.michaelwarkentin.com' ? 'michaelwarkentin.com' : location.hostname.split('.').slice(-3).join('.');
  window.PublicKeyCredential?.signalAllAcceptedCredentials?.({ rpId, userId: toBase64url(new TextEncoder().encode(mine.id)), allAcceptedCredentialIds: ids })?.catch?.(() => {});
}

/* ---- The recovery code ---- */

function newCode() {
  let code = '';
  while (code.length < CODE_LENGTH) {
    const [byte] = crypto.getRandomValues(new Uint8Array(1));
    if (byte < 248) code += CODE_LETTERS[byte % 31]; // 248 is 8 × 31, so none comes up more
  }
  return code;
}

async function makeCode() {
  const code = newCode();
  const { id, key } = await codeKeys(code);
  await ask('codes', { kind: 'recovery', id, box: await seal(key, mine.key, RECOVERY) });
  shown = code.match(/.{4}/g).join('-');
  await look();
}

async function useCode() {
  const code = $('code').value.toUpperCase().replace(/[^A-Z0-9]/g, '');
  if (code.length !== CODE_LENGTH) throw new Error(`A recovery code has ${CODE_LENGTH} letters and numbers. That’s ${code.length}.`);
  const { id, key } = await codeKeys(code);
  const found = await ask('codes/use', { id })
    .catch((error) => { throw error.status === 404 ? new Error('That isn’t a recovery code for any account here. If you’ve made a newer one, only that works.') : error; });
  enter(found, await unseal(key, found.box, RECOVERY));
  await look();
}

/* ---- What the buttons do ---- */

const acts = {
  'sign-in': signIn,
  'type-code'() { view = 'code'; },
  'use-code': useCode,
  back() { view = 'out'; },
  async done() {
    const { token } = mine;
    leave('You’re signed out of this page. Your tools and games stay as they were.');
    await ask('sign-out', {}, { token }).catch(() => {}); // it runs out by itself soon
  },
  add: addPasskey,
  finish: finishPasskey,
  recovery: makeCode,
  async copy() {
    await navigator.clipboard.writeText(shown).catch(() => { throw new Error('Couldn’t copy it. Select it and copy it yourself.'); });
    say('Copied.');
  },
  hide() { shown = ''; },
  ask(what) { asking = what; },
  keep() { asking = null; },
  async remove(id) {
    await ask('passkeys/remove', { passkey: id });
    asking = null;
    await look();
    tellApps(seen.passkeys.map((passkey) => passkey.id));
    say('Passkey removed. Anywhere it signed in stays signed in, so if you’ve lost that device, sign it out below too.');
  },
  async end(session) {
    await ask('sessions/end', { session });
    await look();
    say('Signed out there. It keeps what’s already on it, and can’t get anything new.');
  },
  async 'end-all'() {
    await ask('sessions/end');
    asking = null;
    await look();
    say('Signed out everywhere. Each device keeps what’s already on it.');
  },
  async forget() {
    await ask('forget', { what: 'account' });
    tellApps([]);
    leave('Your account is deleted. Each device keeps what’s already on it. You can delete the passkey from your passwords now.');
  },
};

async function act(name, about) {
  if (busy) return;
  busy = true;
  say('');
  draw();
  try {
    await acts[name](about);
  } catch (error) {
    if (mine && [401, 428].includes(error.status)) leave('It’s been a while, so use your passkey again to carry on.');
    else $('wrong').textContent = error.message;
  }
  busy = false;
  draw();
}

// A key in memory is only as safe as an unlocked screen, so it isn't there for
// long. A code being shown stays until it's put away, since it can't be shown again.
setInterval(() => {
  if (!mine || busy || shown || Date.now() < mine.until) return;
  leave('It’s been a while, so use your passkey again to carry on.');
  draw();
}, 5000);

addEventListener('pagehide', () => {
  if (!mine) return;
  ask('sign-out', {}, { keepalive: true, signal: undefined }).catch(() => {});
  leave();
  draw(); // or the browser could keep it to come back to
});

/* ---- Drawing ---- */

function say(text) {
  $('say').textContent = text;
  $('wrong').textContent = '';
}

// Elements, not HTML: the page's policy won't let text become markup.
function el(tag, props = {}, ...children) {
  const { data = {}, ...rest } = props;
  const element = Object.assign(document.createElement(tag), rest);
  Object.assign(element.dataset, data);
  element.append(...children.flat().filter((child) => child != null && child !== false));
  return element;
}
const p = (...children) => el('p', {}, ...children);
const note = (...children) => el('p', { className: 'note' }, ...children);
const link = (href, text) => el('a', { href }, text);
const button = (name, text, { about = '', kind = '', label = '' } = {}) => {
  const made = el('button', { type: 'button', className: kind, disabled: busy, data: { act: name, about } }, text);
  if (label) made.setAttribute('aria-label', label);
  return made;
};
const row = (...children) => el('div', { className: 'acts' }, ...children);
const section = (title, ...children) => el('section', {}, el('h2', {}, title), ...children);
const confirm = (text, yes, no) => el('div', { className: 'ask' }, p(text), row(yes, no));

const day = (time, on = '') => {
  const start = (at) => new Date(at).setHours(0, 0, 0, 0);
  const ago = Math.round((start(Date.now()) - start(time)) / DAY);
  if (ago <= 0) return 'today';
  return ago === 1 ? 'yesterday' : on + new Date(time).toLocaleDateString(undefined, { day: 'numeric', month: 'long', year: 'numeric' });
};

function signedOut() {
  const works = Boolean(window.PublicKeyCredential);
  return [el('div', { className: 'stack' },
    p('See and change your passkeys, your recovery code and where you’re signed in.'),
    works ? button('sign-in', 'Sign in with your passkey', { kind: 'go' }) : p('This browser doesn’t have passkeys, so use your recovery code, or another browser.'),
    button('type-code', 'Use your recovery code'),
    note('This page forgets you when you leave it, or after ten minutes. Signing in here doesn’t sign in your tools and games.')),
  section('No account yet?',
    p('You make one where you’ll use it, from ', link(`${TOOLS}/road-trip-weather`, 'Road trip weather'), ', ', link(`${GAMES}/letterfield`, 'Letterfield'), ', ',
      link(`${GAMES}/war`, 'War'), ' or ', link(`${GAMES}/fogbound`, 'Fogbound'), '. It then works in all of them.'))];
}

function typingCode() {
  const input = el('input', { id: 'code', autocomplete: 'off', autocapitalize: 'characters', spellcheck: false, placeholder: 'ABCD-EFGH-JKMN-PQRS-TUVW', value: $('code')?.value ?? '', disabled: busy });
  const go = button('use-code', 'Open your account', { kind: 'go' });
  go.type = 'submit';
  const form = el('form', {}, el('label', { htmlFor: 'code' }, 'Your recovery code'), input, row(go, button('back', 'Back')));
  return [form];
}

const nameOf = ({ app }) => APPS[app] ?? 'Passkey';

function passkeys() {
  const canGo = ({ id }) => seen.passkeys.some((other) => other.id !== id && other.opens);
  const rows = seen.passkeys.map((passkey) => {
    const { id, made, used, opens } = passkey;
    const about = `passkey ${id}`;
    const facts = [`Made ${day(made, 'on ')}`, used && `last used ${day(used, 'on ')}`].filter(Boolean).join(', ');
    return el('li', {},
      el('div', { className: 'what' }, el('h3', {}, nameOf(passkey)), note(facts, id === mine.passkey && '. You signed in here with this one', '.', !opens && ' It can’t open what you’ve saved on a new device.')),
      asking !== about && canGo(passkey) && button('ask', 'Remove', { about, label: `Remove ${nameOf(passkey)}, made ${day(made, 'on ')}` }),
      asking === about && confirm('Remove this passkey? It won’t sign in any more, on any device that has it.',
        button('remove', 'Remove it', { about: id, kind: 'risky' }), button('keep', 'Keep it')));
  });
  let add;
  if (unfinished) add = [p('Use the new passkey once more to finish adding it.'), row(button('finish', 'Finish adding it', { kind: 'go' }))];
  else if (!mine.key) add = [note('The passkey you used can’t open your account’s key, so it can’t add another. Sign in with a different one, or your recovery code, to do that.')];
  else if (!window.PublicKeyCredential) add = [note('This browser doesn’t have passkeys, so add one from another.')];
  else {
    add = [seen.passkeys.length === 1 && p('This is the only one. A second, in another app or on another device, means losing one doesn’t lock you out.'),
      row(button('add', 'Add a passkey', { kind: seen.passkeys.length === 1 && seen.recovery ? 'go' : '' }))];
  }
  return section('Passkeys', el('ul', { className: 'rows' }, rows), ...add);
}

function recovery() {
  if (shown) {
    return section('Recovery code', el('div', { className: 'code' },
      p('Keep this somewhere safe that isn’t only on your phone, like a password manager or on paper. It won’t be shown again.'),
      el('output', {}, shown), row(button('copy', 'Copy code', { kind: 'go' }), button('hide', 'I’ve saved it'))));
  }
  const cant = !mine.key && note('The passkey you used can’t open your account’s key, so it can’t make a code. Sign in with a different one to do that.');
  if (!seen.recovery) {
    return section('Recovery code', p('You don’t have one. If you lose your passkeys, it’s the only other way back in: nobody can reset an account here.'),
      cant || row(button('recovery', 'Get a recovery code', { kind: 'go' })));
  }
  const { made } = seen.recovery;
  return section('Recovery code', p(made ? `You made one ${day(made, 'on ')}.` : 'You have one.', ' If you can’t find it, make a new one, and the old one stops working.'),
    cant || row(button('recovery', 'Replace it')));
}

function sessions() {
  const used = (at) => (Date.now() - at < DAY ? 'used in the last day' : `last used around ${day(at)}`);
  const rows = seen.sessions.map(({ id, site, made, seen: at }) => {
    const name = SITES[site] ?? site;
    const facts = made ? `Signed in ${day(made, 'on ')}, ${used(at)}` : used(at).replace(/^./, (letter) => letter.toUpperCase());
    return el('li', {},
      el('div', { className: 'what' }, el('h3', {}, name), note(`${facts}.`)),
      button('end', 'Sign out', { about: id, label: `Sign out ${name}: ${facts}` }));
  });
  if (!rows.length) return section('Where you’re signed in', p('Nowhere but this page.'));
  return section('Where you’re signed in',
    note('One for each browser or home screen app. Which device each is on isn’t kept, so go by the dates.'),
    el('ul', { className: 'rows' }, rows),
    asking === 'others'
      ? confirm('Sign out every tool and game, on every device? Each keeps what’s already on it, and you can sign in again with your passkey.', button('end-all', 'Sign out everywhere', { kind: 'risky' }), button('keep', 'Stay signed in'))
      : row(button('ask', 'Sign out everywhere', { about: 'others' })));
}

function kept() {
  const rows = seen.kept.map(({ site, what, items, at }) => el('li', {}, el('div', { className: 'what' },
    el('h3', {}, KEPT[what] ?? `Something in ${(SITES[site] ?? site).toLowerCase()}`),
    note(`${items} ${items === 1 ? 'item' : 'items'}, last changed ${day(at, 'on ')}.`))));
  return section('What’s kept', p('It’s all locked before it leaves your device, so this is as much as the server can tell.'),
    rows.length ? el('ul', { className: 'rows' }, rows) : note('Nothing yet.'));
}

function deleting() {
  return section('Delete your account',
    asking === 'account'
      ? confirm('Delete it for good? Your passkeys and recovery code stop working, and everything it keeps for tools and games goes, along with any paintings you’ve shared from Wet Paint while signed in. Each device keeps what’s already on it.',
        button('forget', 'Delete my account', { kind: 'risky' }), button('keep', 'Keep it'))
      : [p('It goes from tools, games and every device you’re signed in on.'), row(button('ask', 'Delete account', { about: 'account', kind: 'risky' }))]);
}

function draw() {
  const had = document.activeElement;
  const held = $('page').contains(had) ? had.id || JSON.stringify(had.dataset) : null;
  // By itself, so that nothing else on the page can lose it.
  const parts = shown ? [recovery()] : view === 'in' && seen ? [row(button('done', 'Done')), passkeys(), recovery(), sessions(), kept(), deleting()]
    : view === 'code' ? typingCode() : signedOut();
  $('page').replaceChildren(...parts);
  if (held === null && !lost) return;
  // The button that was pressed has been drawn again, or has gone, and then
  // the focus goes to what there is to say, or what's being asked.
  lost ||= held;
  if (busy) return;
  const same = [...$('page').querySelectorAll('button, input')].find((one) => (one.id || JSON.stringify(one.dataset)) === lost);
  const said = [$('wrong'), $('say')].find((one) => one.textContent);
  lost = null;
  (said ?? $('page').querySelector('.code button') ?? (asking && $('page').querySelector('.ask button:last-child')) ?? $('code') ?? same ?? $('page').querySelector('button'))?.focus();
}
let lost = null; // the control that had the focus as things were being done

$('page').addEventListener('click', (event) => {
  const { act: name, about } = event.target.closest('button[data-act]')?.dataset ?? {};
  if (name && name !== 'use-code') act(name, about);
});
$('page').addEventListener('submit', (event) => {
  event.preventDefault();
  act('use-code');
});

draw();
