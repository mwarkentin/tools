// The keys and boxes every page's copy of keys.js must make. The values were
// also worked out with Python's hashlib and hmac.

import assert from 'node:assert/strict';
import { test } from 'node:test';

import { WRAP, codeKeys, itemFor, passkeyKey, seal, siteKey, toBase64url, unseal } from '../keys.js';

const secret = (from) => Uint8Array.from({ length: 32 }, (_, i) => from + i);
const text = (value) => new TextEncoder().encode(value);

test('makes the same keys everywhere', async () => {
  assert.equal(toBase64url(await passkeyKey(secret(0))), 'FZrZY1Q-hl4_j677bH6Po03z8ogIHLW1vTgwlVJGBv8');
  assert.equal(toBase64url(await siteKey(secret(32), 'tools')), 'aCo0ckYP1n0TvXG6-vm6TOnBHpU7qIBiE21qJ8N3Y9Y');
  assert.equal(toBase64url(await siteKey(secret(32), 'games')), 'E_drFBw_M2bdbjG73dok8os2dViX0022GzDS191zJeM');
  const { id, key } = await codeKeys('ABCDEFGHJKMN');
  assert.deepEqual([id, toBase64url(key)], ['84oEdYhn9-dyVPD_nQLPNQ', 'jxz6X7cbM0Au6aNW1EhBuwf8uY7sIjsiA_-OarAoeko']);
});

test('makes the same boxes everywhere', async () => {
  const key = await siteKey(secret(32), 'tools');
  const box = 'AAAAAAAAAAAAAAAAF8-g6Nlm6TCYfCOqPq9kzLot69cr';
  assert.equal(await seal(key, text('hello'), itemFor('tools', 'a'), new Uint8Array(12)), box);
  assert.deepEqual(await unseal(key, box, itemFor('tools', 'a')), text('hello'));
});

test("opens a box only with its own site's key, and as what it was sealed as", async () => {
  const [tools, games] = await Promise.all(['tools', 'games'].map((site) => siteKey(secret(32), site)));
  const box = await seal(tools, text('hello'), itemFor('tools', 'a'));
  await assert.rejects(unseal(games, box, itemFor('tools', 'a')));
  await assert.rejects(unseal(secret(32), box, itemFor('tools', 'a')));
  for (const purpose of [itemFor('tools', 'b'), itemFor('games', 'a'), WRAP]) await assert.rejects(unseal(tools, box, purpose));
  assert.notEqual(await seal(tools, text('hello'), itemFor('tools', 'a')), box); // never the same twice
});
