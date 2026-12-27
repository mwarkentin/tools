// The Worker's way in. It exports nothing but the handlers, since Cloudflare
// takes any other export for one more of them. The rest is in accounts.js.

import { answer, tidy } from './accounts.js';

export default {
  fetch: (request, env) => answer(request, env),
  scheduled: (event, env) => tidy(env),
};
