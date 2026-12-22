// Page views through Counterscale (https://counterscale.dev), which runs on
// our own Cloudflare account. The build inlines this into every page: each
// tool, the home page and the colophon. tests/test_analytics.py covers it.
//
// Tools keep what's typed into them in the URL, so each page view sends the
// page's path and never its query string or fragment, plus the site the
// visitor came from, as its origin only. Counterscale adds the browser and
// device from the user agent and the country Cloudflare works out from the
// IP address, which it doesn't keep. It sets no cookies.
//
// It also counts a few actions, listed in ACTIONS below, that a tool reports
// with dispatchEvent(new CustomEvent('tool-action', { detail: '<name>' })).
// Only a name on the list is ever sent, so nothing typed can be, and each at
// most once per page load, so they compare with page views.
//
// A tool with <body data-no-telemetry> doesn't get this script either, and
// so records nothing at all.
(() => {
  // Counterscale's address: its custom domain, made by OpenTofu in
  // mwarkentin/infra (worker_domains.tf). While it's empty, nothing loads
  // and nothing is sent.
  const COUNTERSCALE_URL = 'https://stats.michaelwarkentin.com';
  const SITE_ID = 'tools';
  // Counterscale only knows page views, so an action is a view of a path of
  // its own, /road-trip-weather/trip-checked, on a separate site: that way
  // actions never add to the tools' page views and visitors.
  const ACTIONS_SITE_ID = 'tools-actions';
  const ACTIONS = {
    '/road-trip-weather': [
      'trip-opened', // a saved or shared trip, checked as the page opens
      'trip-checked', // with the button
      'trip-saved',
      'saved-trip-opened', // from My trips
      'trip-started', // I've left
      'road-changed',
      'breaks-changed',
      'suggested-departure-used',
      'place-search-failed',
      'routing-failed',
      'forecast-failed',
      'road-reports-failed', // any of the road report or warning services
    ],
  };
  // Counterscale's own tracker, checked against this hash before it runs.
  const TRACKER = {
    src: 'https://cdn.jsdelivr.net/npm/@counterscale/tracker@3.4.1/dist/module/index.js',
    integrity: 'sha384-TrbROGVCq2iQjt2unBGc1J1F/aWAilTeZsXPOGEeCswrzsk2oi6fkFfAJAEfLBOr',
  };

  // Local previews and the tests report nothing.
  if (!COUNTERSCALE_URL || location.hostname !== 'tools.michaelwarkentin.com') return;

  // Actions wait here until the tracker has loaded.
  const page = location.pathname.replace(/\.html$/, '');
  const uncounted = new Set(ACTIONS[page]);
  const waiting = [];
  let send = (action) => waiting.push(action);
  addEventListener('tool-action', ({ detail }) => {
    if (uncounted.delete(detail)) send(detail);
  });

  // Another site's origin, or this one's, which the tracker records as no
  // referrer. Passing one stops the tracker looking for a referrer in this
  // page's own query string (?ref=, ?source= and the like).
  const referrer = (() => {
    try {
      const { origin } = new URL(document.referrer);
      return origin === 'null' ? location.origin : origin;
    } catch {
      return location.origin;
    }
  })();

  // import() can't check an integrity hash, so fetch the module, which the
  // browser checks, and import that.
  fetch(TRACKER.src, { integrity: TRACKER.integrity })
    .then((response) => (response.ok ? response.text() : Promise.reject(new Error(response.statusText))))
    .then((code) => {
      const url = URL.createObjectURL(new Blob([code], { type: 'text/javascript' }));
      return import(url).finally(() => URL.revokeObjectURL(url));
    })
    .then((Counterscale) => {
      // The tools are separate pages, so one page view per load; the tracker
      // won't watch history.pushState.
      const options = { reporterUrl: `${COUNTERSCALE_URL}/collect`, autoTrackPageviews: false };
      Counterscale.init({ ...options, siteId: SITE_ID });
      Counterscale.trackPageview({ url: location.pathname, referrer });
      if (!ACTIONS[page]) return;
      // The tracker keeps one site at a time, and the page view has its own already.
      Counterscale.cleanup();
      Counterscale.init({ ...options, siteId: ACTIONS_SITE_ID });
      send = (action) => Counterscale.trackPageview({ url: `${page}/${action}`, referrer: location.origin });
      waiting.forEach(send);
    })
    // A blocked or failed tracker costs a page view, never the tool.
    .catch(() => {});
})();
