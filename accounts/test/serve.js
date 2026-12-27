// The Worker on this machine, over a database in memory, to try the page with:
//   node accounts/test/serve.js <port> <the page's origin> <its hostname>
// /dump, which the real one doesn't have, shows all that's kept.

import { createServer } from 'node:http';

import { answer } from '../accounts.js';
import { fakeD1 } from './d1.js';

const [port, origin, RP_ID] = process.argv.slice(2);
const env = { DB: fakeD1(), SITES: `tools=${origin}`, RP_ID };
const TABLES = ['accounts', 'passkeys', 'sessions', 'codes', 'challenges', 'items'];

createServer(async (request, response) => {
  if (request.url === '/dump') {
    response.end(JSON.stringify(Object.fromEntries(TABLES.map((table) => [table, env.DB.raw.prepare(`SELECT * FROM ${table}`).all()]))));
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
