// How the pages encrypt what an account keeps. The Worker never runs this: it
// only holds what comes out. Each site's page has its own copy, since tools are
// single files and games are another repo, and test/keys.test.js holds answers
// that every copy must give. Changing anything here locks people out.
//
// An account has one key, which opens nothing by itself but gives each site a key
// of its own. A page keeps only its site's. It has the account's key for as long
// as it takes to use a passkey or the recovery code, then lets it go. So what one
// site keeps on a phone can't open what another has saved.

const bytes = (text) => new TextEncoder().encode(text);
const CONTEXT = bytes('michaelwarkentin.com account');

// What to ask a passkey for, by WebAuthn's PRF extension:
// { prf: { eval: { first: PRF_INPUT } } }.
export const PRF_INPUT = CONTEXT;

async function derived(secret, info) {
  const base = await crypto.subtle.importKey('raw', secret, 'HKDF', false, ['deriveBits']);
  return new Uint8Array(await crypto.subtle.deriveBits({ name: 'HKDF', hash: 'SHA-256', salt: CONTEXT, info: bytes(info) }, base, 256));
}

// The key a passkey wraps the account's with, from what it gave.
export const passkeyKey = (secret) => derived(secret, 'passkey');

// A site's own key: tools or games, as the Worker's SITES names them.
export const siteKey = (accountKey, site) => derived(accountKey, `site ${site}`);

// A code's name, to find it by, and its key, which stays on the page. It's slow
// on purpose, so that trying every code would take far too long.
export async function codeKeys(code) {
  const base = await crypto.subtle.importKey('raw', bytes(code), 'PBKDF2', false, ['deriveBits']);
  const bits = await crypto.subtle.deriveBits({ name: 'PBKDF2', hash: 'SHA-256', salt: CONTEXT, iterations: 600000 }, base, 384);
  return { id: toBase64url(bits.slice(0, 16)), key: new Uint8Array(bits.slice(16)) };
}

// What each box holds is sealed in with it, so that one can't be passed off as
// another: the account's key, for a passkey or the recovery code; a site's key,
// for a code that adds a phone to that site; and what a site has saved.
export const WRAP = 'account key for passkey';
export const RECOVERY = 'account key for recovery';
export const joinFor = (site) => `site key for ${site}`;
export const itemFor = (site, id) => `item ${site} ${id}`;

const aesKey = (key) => crypto.subtle.importKey('raw', key, 'AES-GCM', false, ['encrypt', 'decrypt']);

export async function seal(key, plain, purpose, iv = crypto.getRandomValues(new Uint8Array(12))) {
  const sealed = await crypto.subtle.encrypt({ name: 'AES-GCM', iv, additionalData: bytes(purpose) }, await aesKey(key), plain);
  return toBase64url([...iv, ...new Uint8Array(sealed)]);
}

export async function unseal(key, box, purpose) {
  const all = fromBase64url(box);
  return new Uint8Array(await crypto.subtle.decrypt({ name: 'AES-GCM', iv: all.slice(0, 12), additionalData: bytes(purpose) }, await aesKey(key), all.slice(12)));
}

export const toBase64url = (value) => btoa(Array.from(new Uint8Array(value), (byte) => String.fromCharCode(byte)).join('')).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
export const fromBase64url = (text) => Uint8Array.from(atob(text.replace(/-/g, '+').replace(/_/g, '/')), (character) => character.charCodeAt(0));
