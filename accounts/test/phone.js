// A phone's passkeys, near enough: makes them and signs with them as a real
// authenticator does, so the Worker's checks run for real.

import { createHash, generateKeyPairSync, randomBytes, sign } from 'node:crypto';

const sha256 = (data) => createHash('sha256').update(data).digest();

// Just enough CBOR for an attestation and a public key.
function cbor(value) {
  const head = (type, length) => (length < 24 ? Buffer.from([(type << 5) | length])
    : length < 256 ? Buffer.from([(type << 5) | 24, length]) : Buffer.from([(type << 5) | 25, length >> 8, length & 255]));
  if (typeof value === 'number') return value < 0 ? head(1, -1 - value) : head(0, value);
  if (typeof value === 'string') return Buffer.concat([head(3, Buffer.byteLength(value)), Buffer.from(value)]);
  if (Buffer.isBuffer(value)) return Buffer.concat([head(2, value.length), value]);
  const entries = value instanceof Map ? [...value] : Object.entries(value);
  return Buffer.concat([head(5, entries.length), ...entries.flatMap(([key, item]) => [cbor(key), cbor(item)])]);
}

export class Phone {
  constructor({ origin, rpId }) {
    Object.assign(this, { origin, rpId, passkeys: [] });
  }

  client(type, challenge) {
    return Buffer.from(JSON.stringify({ type, challenge, origin: this.origin, crossOrigin: false }));
  }

  create(options) {
    const { publicKey, privateKey } = generateKeyPairSync('ec', { namedCurve: 'P-256' });
    const { x, y } = publicKey.export({ format: 'jwk' });
    const id = randomBytes(20);
    const key = cbor(new Map([[1, 2], [3, -7], [-1, 1], [-2, Buffer.from(x, 'base64url')], [-3, Buffer.from(y, 'base64url')]]));
    const data = Buffer.concat([sha256(this.rpId), Buffer.from([0x5d]), Buffer.alloc(4), Buffer.from((this.app ?? '').replaceAll('-', '').padEnd(32, '0'), 'hex'), Buffer.from([0, id.length]), id, key]);
    this.passkeys.push({ id: id.toString('base64url'), user: options.user.id, privateKey });
    return {
      id: id.toString('base64url'), rawId: id.toString('base64url'), type: 'public-key', clientExtensionResults: {}, authenticatorAttachment: 'platform',
      response: {
        clientDataJSON: this.client('webauthn.create', options.challenge).toString('base64url'),
        attestationObject: cbor({ fmt: 'none', attStmt: {}, authData: data }).toString('base64url'),
        transports: ['internal', 'hybrid'],
      },
    };
  }

  get(options, passkey = this.passkeys.at(-1)) {
    const client = this.client('webauthn.get', options.challenge);
    const data = Buffer.concat([sha256(this.rpId), Buffer.from([0x1d]), Buffer.alloc(4)]);
    return {
      id: passkey.id, rawId: passkey.id, type: 'public-key', clientExtensionResults: {}, authenticatorAttachment: 'platform',
      response: {
        clientDataJSON: client.toString('base64url'),
        authenticatorData: data.toString('base64url'),
        signature: sign('sha256', Buffer.concat([data, sha256(client)]), passkey.privateKey).toString('base64url'),
        userHandle: passkey.user,
      },
    };
  }
}
