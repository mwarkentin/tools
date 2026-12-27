// The Worker on this machine, over a database in memory, to try the page with:
//   node accounts/test/serve.js <port> <the page's origin> <its hostname>
// The account page is there too, at that hostname and port, with its headers.
// /dump, which the real one doesn't have, shows all that's kept.

import { readFileSync, readdirSync } from 'node:fs';
import { createServer } from 'node:http';

import { answer } from '../accounts.js';
import { fakeD1 } from './d1.js';

const [port, origin, RP_ID] = process.argv.slice(2);
const env = { DB: fakeD1(), SITES: `tools=${origin},account=http://${RP_ID}:${port}`, RP_ID };
const TABLES = ['accounts', 'passkeys', 'sessions', 'codes', 'challenges', 'items'];

const PAGE = new URL('../page/', import.meta.url);
const TYPES = { html: 'text/html; charset=utf-8', js: 'text/javascript; charset=utf-8', css: 'text/css; charset=utf-8', ico: 'image/x-icon' };
const files = new Map(readdirSync(PAGE).filter((name) => name !== '_headers').map((name) => [`/${name.replace(/^index\.html$/, '')}`, name]));
const pageHeaders = Object.fromEntries(readFileSync(new URL('_headers', PAGE), 'utf8').split('\n').filter((line) => line.startsWith('  ')).map((line) => line.trim().split(/: (.*)/s)));

createServer(async (request, response) => {
  if (request.url === '/dump') {
    response.end(JSON.stringify(Object.fromEntries(TABLES.map((table) => [table, env.DB.raw.prepare(`SELECT * FROM ${table}`).all()]))));
    return;
  }
  if (files.has(request.url)) {
    const name = files.get(request.url);
    response.writeHead(200, { ...pageHeaders, 'Content-Type': TYPES[name.split('.').pop()] });
    response.end(readFileSync(new URL(name, PAGE)));
    return;
  }
  const chunks = [];
  for await (const chunk of request) chunks.push(chunk);
  const reply = await answer(new Request(`http://localhost${request.url}`, {
    method: request.method, headers: request.headers, ...(request.method === 'POST' && { body: Buffer.concat(chunks) }),
  }), env);
  response.writeHead(reply.status, Object.fromEntries(reply.headers));
  response.end(Buffer.from(await reply.arrayBuffer()));
}).listen(Number(port), '127.0.0.1', () => console.log('ready'));
