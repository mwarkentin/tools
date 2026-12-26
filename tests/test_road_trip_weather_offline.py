"""Road trip weather with no signal: the page its service worker keeps, and the trips it keeps itself.

Every other test blocks service workers (see conftest.py); these allow them.
"No signal" here is every request aborted by context.route, which sees the
service worker's requests too.
"""

from __future__ import annotations

import re
import time
from urllib.parse import urlsplit

import pytest
from playwright.sync_api import Browser, BrowserContext, Error, Page, expect

from test_road_trip_weather import (
    CORS, KINGSTON, MONTREAL, NOW, SAINT_HYACINTHE, SAINT_JOHN, SAVED, TORONTO,
    be_at, between, forecast_reply, leaving, reopen, route_reply, trip,
)

PATH = "/road-trip-weather"
KEPT_JS = "async () => (await (await caches.open('road-trip-weather-page')).keys()).map(({ url }) => url)"


class Signal:
    """The network: `on` or off, with replies of its own by the end of a URL's path."""

    def __init__(self, site_url: str):
        self.site_url, self.on, self.asked = site_url, True, []
        self.site: dict[str, object] = {}

    def handle(self, route):
        url = route.request.url
        path, host = urlsplit(url).path, urlsplit(url).hostname
        if not self.on:
            return route.abort()
        self.asked.append(url)
        if url.startswith(self.site_url):
            return self.site[path](route) if path in self.site else route.continue_()
        if host == "cdn.jsdelivr.net":
            return route.continue_()
        replies = {
            "router.project-osrm.org": route_reply,
            "api.open-meteo.com": forecast_reply,
            "api.weather.gc.ca": lambda url: {"type": "FeatureCollection", "features": []},
            "ws.mapserver.transports.gouv.qc.ca": lambda url: {"type": "FeatureCollection", "features": []},
            "roads.michaelwarkentin.com": lambda url: {"sources": [], "covered": [], "reports": []},
            "tiles.openfreemap.org": lambda url: {"version": 8, "sources": {}, "layers": []},
        }
        return route.fulfill(json=replies[host](url), headers=CORS) if host in replies else route.abort()


@pytest.fixture
def context(browser: Browser, browser_context_args) -> BrowserContext:
    context = browser.new_context(**{**browser_context_args, "service_workers": "allow"})
    yield context
    context.close()


@pytest.fixture
def signal(context: BrowserContext, site_url) -> Signal:
    signal = Signal(site_url)
    context.route("**/*", signal.handle)
    context.clock.set_fixed_time(NOW)
    return signal


@pytest.fixture
def page(context: BrowserContext, signal) -> Page:
    return context.new_page()


def eventually(page: Page, script: str) -> None:
    """Waits for an async check to hold, which wait_for_function doesn't: a promise is truthy."""
    deadline = time.monotonic() + 5
    while not page.evaluate(script):
        assert time.monotonic() < deadline, f"never held: {script}"
        page.wait_for_timeout(50)


def keep(page: Page, url: str) -> None:
    """Checks a trip with a signal, and waits until it and the page are kept."""
    page.goto(url)
    expect(page.locator("#headline")).not_to_be_empty()
    page.evaluate("navigator.serviceWorker.ready.then(() => {})")
    eventually(page, f"async () => (await ({KEPT_JS})()).length === 4")
    expect(page.locator("#reports-note")).to_contain_text("Road reports cover")
    page.wait_for_load_state("networkidle")


def test_nothing_is_kept_until_a_route_is_checked(page: Page, site_url, signal):
    page.goto(site_url + PATH, wait_until="networkidle")
    assert page.evaluate("navigator.serviceWorker.getRegistrations().then((all) => all.length)") == 0
    page.click("#check")
    eventually(page, "navigator.serviceWorker.getRegistrations().then((all) => all.length)")
    assert page.evaluate("navigator.serviceWorker.getRegistrations().then(([{ scope }]) => scope)") == site_url + PATH


def test_opens_with_no_signal(page: Page, site_url, signal):
    keep(page, site_url + leaving(trip(TORONTO, KINGSTON, MONTREAL), "2026-12-21T14:00:00Z"))
    page.click("#save")
    signal.on = False
    page.context.clock.set_fixed_time("2026-12-20T18:00:00Z")
    failures = []
    page.on("pageerror", lambda error: failures.append(str(error)))
    reopen(page, site_url + PATH)

    expect(page.locator("#facts")).to_contain_text("Leave Mon, Dec 21 at 9:00 AM and arrive at 4:00 PM. 540 km")
    expect(page.locator("#problem-text")).to_contain_text("This forecast is out of date Couldn't get a newer forecast, so this one is from 9:00 AM.")
    expect(page.locator("#reports-note")).to_contain_text("Road reports are from 9:00 AM.")
    expect(page.locator("#check")).to_be_enabled()
    expect(page.locator(SAVED)).to_contain_text("Kingston")
    expect(page.locator("#map .maplibregl-ctrl-zoom-in")).to_be_visible()  # the library is kept too
    expect(page.locator("footer")).to_be_visible()
    assert failures == []

    # No other tool goes through it.
    with pytest.raises(Error):
        page.goto(f"{site_url}/k8s-quantity")


def test_follows_a_drive_with_no_signal(page: Page, site_url, signal):
    be_at(page, between(TORONTO, MONTREAL, 0))
    keep(page, site_url + trip(TORONTO, MONTREAL))
    page.click("#leave")
    expect(page.locator("#progress")).to_contain_text("Going by where you were at 9:00 AM")
    signal.on = False
    page.context.set_geolocation({"latitude": between(TORONTO, MONTREAL, 0.5)[0], "longitude": between(TORONTO, MONTREAL, 0.5)[1]})
    page.context.clock.set_fixed_time("2026-12-20T16:00:00Z")
    reopen(page, site_url + PATH)
    expect(page.locator("#facts")).to_contain_text("Arrive at 12:30 PM. 135 km and 1 h 30 min to go.")
    expect(page.locator("#progress")).to_contain_text("Couldn't get a newer forecast, so this one is from 9:00 AM.")
    expect(page.locator("#problem")).to_contain_text("This forecast is out of date")

    signal.on = True
    page.evaluate("dispatchEvent(new Event('online'))")
    expect(page.locator("#progress")).to_contain_text("Forecast from 11:00 AM.")
    expect(page.locator("#progress")).not_to_contain_text("Couldn't")
    expect(page.locator("#problem")).not_to_contain_text("forecast")


def test_a_blank_map_when_none_was_kept(page: Page, site_url, signal):
    keep(page, site_url + trip(TORONTO, MONTREAL))
    page.evaluate("caches.delete('road-trip-weather-map')")
    signal.on = False
    reopen(page, site_url + PATH)
    expect(page.locator("#map .maplibregl-ctrl-zoom-in")).to_be_visible()
    expect(page.locator("#facts")).to_contain_text("270 km")


def altered(change):
    """Serves the real page with a change, as a deploy would."""
    def reply(route):
        response = route.fetch()
        route.fulfill(response=response, body=change(response.text()))
    return reply


def test_a_deploy_shows_at_once_and_is_what_is_kept(page: Page, site_url, signal):
    keep(page, site_url + trip(TORONTO, MONTREAL))
    signal.site[PATH] = altered(lambda text: text.replace("<h1>Road trip weather", "<h1>Newer road trip weather"))
    page.reload()
    expect(page.locator("h1")).to_have_text("Newer road trip weather")
    eventually(page, "async () => (await (await caches.match('/road-trip-weather')).text()).includes('<h1>Newer')")
    signal.on = False
    page.reload()
    expect(page.locator("h1")).to_have_text("Newer road trip weather")


def test_a_page_is_kept_only_with_its_files(page: Page, site_url, signal):
    keep(page, site_url + trip(TORONTO, MONTREAL))
    newer = "/footer.js?v=0123456789"
    signal.site[PATH] = altered(lambda text: re.sub(r"/footer\.js\?v=\w+", newer, text).replace("<h1>", "<h1>Newer "))
    signal.site["/footer.js"] = lambda route: route.fulfill(status=503)
    page.reload()
    expect(page.locator("h1")).to_contain_text("Newer")
    page.wait_for_load_state("networkidle")
    signal.on = False
    page.reload()
    expect(page.locator("h1")).to_have_text("Road trip weather")  # whole, rather than new

    signal.on = True
    del signal.site["/footer.js"]
    page.reload()
    eventually(page, f"async () => (await ({KEPT_JS})()).some((url) => url.endsWith('{newer}'))")
    assert len(page.evaluate(KEPT_JS)) == 4  # the old footer has gone


def test_a_slow_network_gets_the_kept_page(page: Page, site_url, signal):
    keep(page, site_url + trip(TORONTO, MONTREAL))
    signal.site[PATH] = lambda route: None  # never answers
    page.reload(timeout=15000)
    expect(page.locator("#facts")).to_contain_text("270 km")


def test_a_server_error_gets_the_kept_page(page: Page, site_url, signal):
    keep(page, site_url + trip(TORONTO, MONTREAL))
    signal.site[PATH] = lambda route: route.fulfill(status=503, body="Down")
    page.reload()
    expect(page.locator("h1")).to_have_text("Road trip weather")


# ---- The trips it keeps, with only the services out of reach


KEPT_TRIPS_JS = """() => new Promise((resolve) => {
  const opening = indexedDB.open('road-trip-weather', 1);
  opening.onupgradeneeded = () => opening.transaction.abort();  // not made by the page yet
  opening.onerror = () => resolve([]);
  opening.onsuccess = () => {
    const all = opening.result.transaction('trips').objectStore('trips').getAll();
    all.onsuccess = () => { opening.result.close(); resolve(all.result.map(({ places }) => places)); };
  };
})"""


def test_a_kept_trip_shows_before_the_latest_arrives(page: Page, site_url, signal):
    keep(page, site_url + trip(TORONTO, MONTREAL))
    held = []
    page.context.route("https://api.open-meteo.com/**", lambda route: held.append(route))
    routed = sum("osrm" in url for url in signal.asked)
    page.reload()
    expect(page.locator("#facts")).to_contain_text("270 km, 3 h.")
    expect(page.locator("#status")).to_have_text("Getting the forecast…")
    held[0].fulfill(json=forecast_reply(held[0].request.url), headers=CORS)
    expect(page.locator("#status")).to_be_empty()
    assert sum("osrm" in url for url in signal.asked) == routed  # roads don't change by the day

    page.context.unroute("https://api.open-meteo.com/**")
    page.context.clock.set_fixed_time("2026-12-28T15:00:00Z")
    page.reload()
    expect(page.locator("#facts")).to_contain_text("Leave Mon, Dec 28")
    assert sum("osrm" in url for url in signal.asked) == routed + 1  # but may by the week


def test_a_trip_past_the_forecast_opens_with_no_signal(page: Page, site_url, signal):
    keep(page, site_url + trip(TORONTO, MONTREAL))
    page.fill("#depart", "2027-02-01T09:00")
    page.press("#depart", "Tab")
    expect(page.locator("#headline")).to_have_text("Too far ahead for a forecast")
    signal.on = False
    page.reload()
    expect(page.locator("#headline")).to_have_text("Too far ahead for a forecast")
    expect(page.locator("#facts")).to_contain_text("270 km")


def test_new_places_need_a_signal(page: Page, site_url, signal):
    keep(page, site_url + trip(TORONTO, MONTREAL))
    signal.on = False
    reopen(page, site_url + trip(SAINT_HYACINTHE, SAINT_JOHN))
    expect(page.locator("#problem")).to_contain_text("Couldn't find the route Couldn't reach the routing service.")
    expect(page.locator("#results")).to_be_hidden()


def test_keeps_ten_trips_and_forgets_a_removed_one(page: Page, site_url, signal):
    keep(page, site_url + trip(TORONTO, MONTREAL))
    page.click("#save")
    for i in range(10):
        page.context.clock.set_fixed_time(f"2026-12-20T14:{i + 10}:00Z")
        reopen(page, site_url + trip(f"44.{i}000,-76.4810,America/Toronto,0,Place {i}", MONTREAL))
        eventually(page, f"async () => (await ({KEPT_TRIPS_JS})()).some((places) => places.startsWith('44.{i}000'))")
        expect(page.locator("#reports-note")).to_contain_text("Road reports cover")
    eventually(page, f"async () => (await ({KEPT_TRIPS_JS})()).length === 10")
    assert not any(places.startswith("43.7064") for places in page.evaluate(KEPT_TRIPS_JS))

    page.locator(SAVED).click()
    eventually(page, f"async () => (await ({KEPT_TRIPS_JS})()).some((places) => places.startsWith('43.7064'))")
    expect(page.locator("#reports-note")).to_contain_text("Road reports cover")
    page.wait_for_load_state("networkidle")
    page.get_by_role("button", name="Remove Toronto to Montréal").click()
    eventually(page, f"async () => !(await ({KEPT_TRIPS_JS})()).some((places) => places.startsWith('43.7064'))")
