"""Drives road-trip-weather.html against stand-ins for the services it calls."""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlencode, urlsplit

import pytest
from playwright.sync_api import Page, expect

NOW = "2026-12-20T14:00:00Z"  # Sunday, 9 AM in Toronto
SNOW_ENDS = datetime(2026, 12, 20, 20, tzinfo=timezone.utc).timestamp()  # 3 PM
CORS = {"access-control-allow-origin": "*"}

TORONTO = "43.7064,-79.3986,America/Toronto,0,Toronto"
KINGSTON = "44.2298,-76.4810,America/Toronto,60,Kingston"
MONTREAL = "45.5088,-73.5878,America/Toronto,0,Montréal"

# What the place search finds, in its own order: the biggest places first.
PLACES = {
    "Bradford, ON": [("Bradford", 44.1168, -79.5663, "Ontario", "CA")],
    "Saint Hyacinthe, QC": [("Saint-Hyacinthe", 45.6308, -72.957, "Quebec", "CA")],
    "Saint John": [
        ("Saint John", 41.4500, -87.4703, "Indiana", "US"),
        ("Saint John", 37.9986, -98.7606, "Kansas", "US"),
        ("Saint John", 45.2733, -66.0633, "New Brunswick", "CA"),
        ("Saint John", 18.3358, -64.7281, None, "VI"),
    ],
}
COUNTRIES = {"CA": "Canada", "US": "United States", "VI": "U.S. Virgin Islands"}


def route_reply(url: str) -> dict:
    """A straight line through the stops, taking three hours between each pair.

    The routers take 80% of the speed limit, so they say 3 h 45 min, at 72 km/h, and the page corrects it.
    """
    stops = [[float(n) for n in point.split(",")] for point in urlsplit(url).path.split("/")[-1].split(";")]
    line, legs = [stops[0]], []
    for (lon1, lat1), (lon2, lat2) in zip(stops, stops[1:]):
        line += [[lon1 + (lon2 - lon1) * i / 60, lat1 + (lat2 - lat1) * i / 60] for i in range(1, 61)]
        annotation = {"duration": [225] * 60, "distance": [4500] * 60}
        legs.append({"duration": 13500, "distance": 270000, "annotation": annotation})
    total = {"duration": 13500 * len(legs), "distance": 270000 * len(legs)}
    geometry = {"type": "LineString", "coordinates": line}
    return {"code": "Ok", "routes": [{**total, "legs": legs, "geometry": geometry}]}


def forecast_reply(url: str) -> list[dict]:
    """Snow everywhere until 3 PM Toronto time, then clear."""
    query = parse_qs(urlsplit(url).query)
    first, last = (datetime.fromisoformat(query[key][0]).replace(tzinfo=timezone.utc) for key in ("start_date", "end_date"))
    hours = int((last - first) / timedelta(hours=1)) + 24
    times = [int(first.timestamp()) + 5 * 3600 + 3600 * i for i in range(hours)]
    snowing = [time <= SNOW_ENDS for time in times]
    hourly = {
        "time": times,
        "temperature_2m": [-4] * hours,
        "apparent_temperature": [-10] * hours,
        "precipitation_probability": [80 if snow else 0 for snow in snowing],
        "precipitation": [0.5 if snow else 0 for snow in snowing],
        "snowfall": [0.4 if snow else 0 for snow in snowing],
        "weather_code": [73 if snow else 0 for snow in snowing],
        "wind_gusts_10m": [20] * hours,
        "visibility": [20000] * hours,
        "is_day": [1] * hours,
    }
    return [{"timezone": "America/Toronto", "hourly": hourly} for _ in query["latitude"][0].split(",")]


def search_reply(url: str) -> dict:
    places = PLACES.get(parse_qs(urlsplit(url).query)["name"][0])
    if not places:
        return {}
    results = [
        {"name": name, "latitude": lat, "longitude": lon, "country_code": code, "country": COUNTRIES[code], "timezone": "America/Toronto"}
        | ({"admin1": region} if region else {})
        for name, lat, lon, region, code in places
    ]
    return {"results": results}


@pytest.fixture
def requests(page: Page, site_url) -> list[str]:
    """Answers the page's calls and lists the hosts it asked. Nothing leaves the machine."""
    asked: list[str] = []
    replies = {
        "router.project-osrm.org": route_reply,
        "routing.openstreetmap.de": route_reply,
        "api.open-meteo.com": forecast_reply,
        "geocoding-api.open-meteo.com": search_reply,
        # Road reports and warnings: none, unless a test says otherwise.
        "ws.mapserver.transports.gouv.qc.ca": lambda url: {"type": "FeatureCollection", "features": []},
        "api.open511.gov.bc.ca": lambda url: {"events": []},
        "api.weather.gc.ca": lambda url: {"type": "FeatureCollection", "features": []},
        "api.weather.gov": lambda url: {"type": "FeatureCollection", "features": []},
        "roads.michaelwarkentin.com": lambda url: {"sources": [], "covered": [], "reports": []},
    }

    def handle(route):
        url = route.request.url
        if url.startswith(site_url):
            return route.continue_()
        host = urlsplit(url).hostname
        asked.append(host)
        if host not in replies:
            return route.abort()  # the map, which the rest of the page works without
        return route.fulfill(json=replies[host](url), headers=CORS)

    page.route("**/*", handle)
    page.clock.set_fixed_time(NOW)
    return asked


def trip(*stops: str, units: str = "metric", pace: str = "1", breaks: str = "0,30") -> str:
    """The page's path for a saved trip, with no breaks unless asked."""
    params = [("s", stop) for stop in stops] + [("pace", pace), ("units", units), ("breaks", breaks)]
    return "/road-trip-weather#" + urlencode(params)


def test_opening_the_page_calls_nothing(page: Page, site_url, requests):
    page.goto(f"{site_url}/road-trip-weather", wait_until="networkidle")
    expect(page.locator("#stop-0")).to_have_value("Toronto")
    expect(page.locator("#results")).to_be_hidden()
    assert requests == []


def test_drives_highways_at_the_limit_and_towns_slower(page: Page, site_url, requests):
    # The routers' speeds are 80% of the limit: 40 in town, 52 where it's 65, and 88 on a highway where it's 110.
    pieces = [(3600, 40), (3600, 52), (4 * 3600, 88)]
    annotation = {"duration": [seconds for seconds, _ in pieces], "distance": [seconds / 3.6 * speed for seconds, speed in pieces]}
    total = {"duration": 6 * 3600 + 300, "distance": sum(annotation["distance"])}  # five minutes at turns
    line = {"type": "LineString", "coordinates": [[-79.4, 43.7], [-78.4, 44.0], [-77.4, 44.3], [-73.6, 45.5]]}
    reply = {"code": "Ok", "routes": [{**total, "legs": [{**total, "annotation": annotation}], "geometry": line}]}
    page.route("**/route/v1/driving/**", lambda route: route.fulfill(json=reply, headers=CORS))
    page.goto(site_url + trip(TORONTO, MONTREAL))
    # An hour in town, 53 min at 58 km/h, 3 h 12 min at 110, and the turns.
    expect(page.locator("#facts")).to_contain_text("Arrive 2:10 PM Driving 444 km, 5 h 10 min Temperature")


def test_compares_when_you_would_leave_and_arrive(page: Page, site_url, requests):
    page.set_viewport_size({"width": 375, "height": 740})
    page.goto(site_url + trip(TORONTO, MONTREAL))
    chosen = page.locator("#grid .col[aria-pressed=true]")
    expect(chosen).to_have_accessible_name("Leave Sun, Dec 20, 9 AM: Light snow, arriving 12:00 PM")
    expect(chosen.locator(".hour").nth(0)).to_have_text("9a")
    expect(chosen.locator(".hour").nth(1)).to_have_text("12:00p")
    box = lambda selector: page.locator(selector).first.bounding_box()
    leave, bar, arrive = (box(f"#grid .col[aria-pressed=true] {part}") for part in (".hour", "i", ".arrive"))
    assert leave["y"] + leave["height"] <= bar["y"] and bar["y"] + bar["height"] <= arrive["y"]
    assert abs(box("#arrive-label")["y"] - arrive["y"]) < 2  # beside the times it's for

    # No two times touch, whichever column is chosen, even in a wide font.
    page.add_style_tag(content="#grid .hour { font-family: 'DejaVu Sans', Verdana, sans-serif; letter-spacing: 0.05em }")
    for i in range(6):
        page.locator("#grid .col").nth(i).click()
        spans = page.locator("#grid .arrive").evaluate_all("all => all.filter((e) => e.textContent).map((e) => e.getBoundingClientRect()).map(({ left, right }) => [left, right])")
        assert all(right + 3 <= left for (_, right), (left, _) in zip(spans, spans[1:]))

    # Over a day's drive, an hour wouldn't say which day.
    reopen(page, site_url + trip(TORONTO, KINGSTON.replace(",60,", ",720,"), MONTREAL, TORONTO))
    expect(page.locator("#facts")).to_contain_text("9 h With 1 stop 21 h")
    expect(page.locator("#arrive-label")).to_be_hidden()


def test_the_buttons_line_up_on_a_phone(page: Page, site_url, requests):
    def rows() -> list[list[str]]:
        """The buttons in each row, checking that every row is as wide as the page."""
        found = {}
        for button in page.locator("#actions button:visible").all():
            box = button.bounding_box()
            assert box["height"] >= 44
            found.setdefault(box["y"], []).append((box["x"], box["x"] + box["width"], button.inner_text()))
        assert all(round(row[0][0]) == 16 and round(row[-1][1]) == 359 for row in found.values())
        return [[text for _, _, text in row] for row in found.values()]

    page.set_viewport_size({"width": 375, "height": 740})
    page.goto(site_url + trip(TORONTO, MONTREAL))
    expect(page.locator("#headline")).to_be_visible()
    assert rows() == [["I've left", "Save this trip"], ["Copy link", "Plan next leg"]]
    page.click("#save")
    page.select_option("#pace", "1.5")
    expect(page.locator("#save-new")).to_be_visible()
    assert rows() == [["I've left"], ["Save changes", "Save as new"], ["Copy link", "Plan next leg"]]
    be_at(page, START)
    page.click("#leave")
    expect(page.locator("#refresh")).to_have_text("Update")
    assert rows() == [["Find next stop"], ["Update", "End trip"], ["Copy link", "Plan next leg"]]

    # Not until nearer the time.
    reopen(page, site_url + leaving(trip(TORONTO, MONTREAL), "2026-12-23T14:00:00Z"))
    expect(page.locator("#headline")).to_be_visible()  # or nothing's drawn yet, and every button is hidden
    expect(page.locator("#leave")).to_be_hidden()
    assert rows() == [["Save this trip"], ["Copy link", "Plan next leg"]]


def test_a_trip_kept_with_the_routers_own_times_is_looked_up_again(page: Page, site_url, requests):
    page.goto(site_url + trip(TORONTO, MONTREAL))
    expect(page.locator("#facts")).to_contain_text("270 km, 3 h Temperature")
    page.wait_for_function("""async () => {
      const open = indexedDB.open('road-trip-weather');
      const db = await new Promise((resolve) => { open.onsuccess = () => resolve(open.result); });
      const trips = db.transaction('trips', 'readwrite').objectStore('trips');
      const all = await new Promise((resolve) => { const ask = trips.getAll(); ask.onsuccess = () => resolve(ask.result); });
      for (const kept of all) {
        for (const option of [kept.route, ...kept.routes]) delete option.mapped;
        trips.put(kept);
      }
      db.close();
      return all.length;
    }""")
    before = requests.count("router.project-osrm.org")
    page.reload()
    expect(page.locator("#facts")).to_contain_text("270 km, 3 h Temperature")
    assert requests.count("router.project-osrm.org") == before + 1
    page.wait_for_timeout(300)  # to be kept
    page.reload()
    expect(page.locator("#facts")).to_contain_text("270 km, 3 h Temperature")
    assert requests.count("router.project-osrm.org") == before + 1  # and then it's kept


def test_typed_places_are_looked_up_when_checking(page: Page, site_url, requests):
    page.goto(f"{site_url}/road-trip-weather")
    page.select_option("#units", "metric")
    page.fill("#stop-0", "Bradford, ON")
    page.fill("#stop-1", "St Hyacinthe, QC")  # only found as "Saint"
    page.click("#check")

    expect(page.locator("#headline")).to_have_text("Light snow the whole way")
    expect(page.locator("#stop-0")).to_have_value("Bradford")
    expect(page.locator("#stop-1")).to_have_value("Saint-Hyacinthe")
    expect(page.locator("#facts")).to_have_text(
        "Leave Sun, Dec 20 at 9:00 AM Arrive 12:00 PM Driving 270 km, 3 h Temperature −4°"
    )
    expect(page.locator("#itinerary li").first).to_contain_text("Light snow, 0.4 cm/h, 80% chance")


def test_picking_a_suggestion(page: Page, site_url, requests):
    page.goto(f"{site_url}/road-trip-weather")
    page.fill("#stop-0", "Bradford, ON")
    expect(page.locator("#list-0 .country")).to_have_text("🇨🇦 Canada")
    expect(page.locator("#list-0 [role=option]")).to_have_text("BradfordOntario")
    page.press("#stop-0", "Enter")
    expect(page.locator("#stop-0")).to_have_value("Bradford")
    expect(page.locator("#list-0")).to_be_hidden()


def suggested(page: Page, stop: int) -> list[str]:
    """The countries the list shows, in order, each with its places' regions."""
    return page.locator(f"#list-{stop} [role=group]").evaluate_all(
        """groups => groups.map((group) => [group.querySelector('.country').textContent.trim(),
          ...[...group.querySelectorAll('[role=option]')].map((option) => option.querySelector('small')?.textContent ?? '')].join(': '))"""
    )


def test_lists_the_trips_country_first_and_nearest_first(page: Page, site_url, requests):
    page.goto(site_url + trip(SAINT_HYACINTHE, MONTREAL))
    page.fill("#stop-1", "Saint John")
    expect(page.locator("#list-1 [role=group]")).to_have_count(3)
    assert suggested(page, 1) == [
        "🇨🇦 Canada: New Brunswick",
        "🇺🇸 United States: Indiana: Kansas",
        "🇻🇮 U.S. Virgin Islands: ",
    ]
    expect(page.locator("#list-1 [role=group]").first).to_have_accessible_name("Canada")
    page.press("#stop-1", "Enter")
    expect(page.locator("#stop-1")).to_have_value("Saint John")
    page.click("#check")
    expect(page).to_have_url(re.compile(r"s=45\.2733%2C-66\.0633"))  # New Brunswick's


def test_a_picked_places_country_comes_first_even_when_another_is_nearer(page: Page, site_url, requests):
    page.goto(f"{site_url}/road-trip-weather")
    page.fill("#stop-0", "Bradford, ON")
    page.press("#stop-0", "Enter")
    page.fill("#stop-1", "Saint John")  # Indiana is nearer Bradford than New Brunswick is
    expect(page.locator("#list-1 [role=group]")).to_have_count(3)
    assert suggested(page, 1)[:2] == ["🇨🇦 Canada: New Brunswick", "🇺🇸 United States: Indiana: Kansas"]


def test_a_place_typed_but_not_picked_is_the_nearest_in_the_trips_country(page: Page, site_url, requests):
    page.goto(site_url + trip(SAINT_HYACINTHE, MONTREAL))
    page.fill("#stop-1", "Saint John")
    page.click("#check")
    expect(page).to_have_url(re.compile(r"s=45\.2733%2C-66\.0633"))  # New Brunswick's


@pytest.mark.parametrize(("languages", "first"), [(["en-US"], "🇺🇸 United States"), (["fr-CA", "en"], "🇨🇦 Canada")])
def test_before_any_place_is_picked_the_browsers_country_comes_first(page: Page, site_url, requests, languages, first):
    page.add_init_script(f"Object.defineProperty(navigator, 'languages', {{ get: () => {languages!r} }})")
    page.goto(f"{site_url}/road-trip-weather")  # the example trip says nothing of where you are
    page.fill("#stop-0", "Saint John")
    expect(page.locator("#list-0 .country").first).to_have_text(first)


def test_suggests_a_better_departure_without_fetching_again(page: Page, site_url, requests):
    page.goto(site_url + trip(TORONTO, MONTREAL))
    expect(page.locator("#headline")).to_have_text("Light snow the whole way")
    expect(page.locator("#better")).to_have_text("Leave at 3:00 PM instead for a much easier drive")
    fetched = requests.count("api.open-meteo.com")
    page.click("#better")

    expect(page.locator("#depart")).to_have_value("2026-12-20T15:00")
    expect(page.locator("#headline")).to_have_text("Light snow near Toronto around 3:00 PM")
    page.locator('#grid .col[aria-label^="Leave Sun, Dec 20, 5 PM"]').click()
    expect(page.locator("#headline")).to_have_text("Nothing in the forecast to slow you down")
    assert requests.count("api.open-meteo.com") == fetched


def test_link_restores_stops_breaks_pace_and_units(page: Page, site_url, requests):
    page.goto(site_url + trip(TORONTO, KINGSTON, MONTREAL, units="imperial", pace="1.5"))

    # Six hours of driving, half as long again, plus an hour in Kingston.
    expect(page.locator("#facts")).to_contain_text("Arrive 7:00 PM Driving 336 mi, 9 h With 1 stop 10 h Temperature 25°")
    kingston = page.locator("#itinerary li", has=page.locator(".major", has_text="Kingston"))
    expect(kingston).to_contain_text("1:30 PM")
    expect(page.locator("#itinerary li", has=page.locator(".major", has_text="Kingston")).locator("+ li")).to_contain_text(
        "Stop for 1 hBack on the road at 2:30 PM"
    )
    assert "Kingston" in page.url and "t=" in page.url


def test_second_routing_server_is_used_when_the_first_fails(page: Page, site_url, requests):
    page.route("https://router.project-osrm.org/**", lambda route: route.abort())
    page.goto(site_url + trip(TORONTO, MONTREAL))
    expect(page.locator("#headline")).to_have_text("Light snow the whole way")
    assert "routing.openstreetmap.de" in requests


def test_says_when_a_service_cannot_be_reached(page: Page, site_url, requests):
    page.route("https://api.open-meteo.com/**", lambda route: route.abort())
    page.goto(site_url + trip(TORONTO, MONTREAL))
    problem = page.locator("#problem")
    expect(problem).to_contain_text("Couldn't get the weather Couldn't reach the weather service")
    expect(page.locator("#check")).to_be_enabled()
    expect(page.locator("#status")).to_be_empty()

    page.unroute("https://api.open-meteo.com/**")
    page.get_by_role("button", name="Try again").click()
    expect(page.locator("#headline")).to_have_text("Light snow the whole way")
    expect(problem).not_to_contain_text("weather")


def test_an_old_forecast_says_so_wherever_you_are_on_the_page(page: Page, site_url, requests):
    page.set_viewport_size({"width": 375, "height": 740})
    page.goto(site_url + trip(TORONTO, MONTREAL))
    expect(page.locator("#headline")).to_be_visible()
    page.route("https://api.open-meteo.com/**", lambda route: route.abort())
    page.clock.set_fixed_time("2026-12-20T14:45:00Z")
    page.click("#check")
    problem = page.locator("#problem")
    expect(problem).to_contain_text("This forecast is out of date Couldn't get a newer forecast, so this one is from 9:00 AM.")
    page.locator("#itinerary li").last.scroll_into_view_if_needed()
    assert page.evaluate("scrollY") > 500
    assert page.evaluate("document.querySelector('#problem').getBoundingClientRect().top") == 0
    assert page.evaluate("document.documentElement.scrollWidth") <= 375

    # Its buttons are in its top right corner, big enough for a finger.
    again, close = (page.get_by_role("button", name=name).bounding_box() for name in ("Try again", "Hide this message"))
    assert again["x"] + again["width"] <= close["x"] and 360 <= close["x"] + close["width"] <= 375
    assert again["y"] == close["y"] and 0 <= close["y"] <= 10
    assert min(again["width"], again["height"], close["width"], close["height"]) >= 44

    # Once closed, it's back only for something else, or after trying again.
    page.get_by_role("button", name="Hide this message").click()
    expect(problem).to_be_hidden()
    page.select_option("#units", "imperial")
    expect(problem).to_be_hidden()
    page.unroute("https://api.open-meteo.com/**")
    page.click("#check")
    expect(page.locator("#check")).to_be_enabled()
    assert "out of date" not in problem.text_content()


def test_says_when_the_map_cannot_be_loaded(page: Page, site_url, requests):
    page.goto(site_url + trip(TORONTO, MONTREAL))
    expect(page.locator("#problem")).to_have_text(re.compile("Couldn't load the map The rest of the page still works."))
    expect(page.locator("#headline")).to_have_text("Light snow the whole way")
    expect(page.locator("#map")).to_be_hidden()


def test_retries_the_forecast_once(page: Page, site_url, requests):
    failures = iter([True])
    page.route("https://api.open-meteo.com/**", lambda route: route.abort() if next(failures, False) else route.fallback())
    page.goto(site_url + trip(TORONTO, MONTREAL))
    expect(page.locator("#headline")).to_have_text("Light snow the whole way")


def test_map_library_matches_its_integrity_hash(page: Page, site_url, requests):
    """Loads the real file from jsDelivr: a wrong hash would only hide the map."""
    page.route("https://cdn.jsdelivr.net/**", lambda route: route.continue_())
    page.goto(site_url + trip(TORONTO, MONTREAL))
    page.wait_for_function("window.maplibregl")


def test_says_when_a_place_is_unknown(page: Page, site_url, requests):
    page.goto(f"{site_url}/road-trip-weather")
    page.fill("#stop-1", "Nowhereville")
    page.click("#check")
    expect(page.locator("#status")).to_contain_text("Couldn't find “Nowhereville”")


def test_results_fit_a_phone(page: Page, site_url, requests):
    page.set_viewport_size({"width": 375, "height": 740})
    page.goto(site_url + trip(TORONTO, KINGSTON, MONTREAL))
    expect(page.locator("#itinerary li").first).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth") <= 375


def test_starts_from_the_device_location(page: Page, site_url, requests):
    page.context.grant_permissions(["geolocation"])
    page.context.set_geolocation({"latitude": 44.114, "longitude": -79.562})
    page.goto(site_url + trip(KINGSTON, MONTREAL))
    expect(page.locator("#headline")).to_contain_text("snow")
    page.click("#locate")

    # Newmarket is bigger, but Bradford is where this is.
    expect(page.locator("#stop-0")).to_have_value("Bradford")
    expect(page.locator("#itinerary li").first).to_contain_text("Bradford")
    assert "Bradford" in page.url


def test_says_when_location_is_blocked(page: Page, site_url, requests):
    page.context.clear_permissions()
    page.goto(f"{site_url}/road-trip-weather")
    page.click("#locate")
    expect(page.locator("#status")).to_contain_text("Location is blocked for this page")
    expect(page.locator("#locate")).to_be_enabled()


def test_help_opens_at_what_it_is_beside(page: Page, site_url, requests):
    page.set_viewport_size({"width": 375, "height": 740})
    page.goto(site_url + trip(TORONTO, MONTREAL))
    help_box = page.get_by_role("dialog", name="Help")
    expect(help_box).to_be_hidden()
    page.get_by_role("button", name="Help", exact=True).click()
    expect(help_box.get_by_role("heading", name="Planning a trip")).to_be_in_viewport()
    page.get_by_role("button", name="Close help").click()
    expect(help_box).to_be_hidden()

    page.get_by_role("button", name="Help with comparing departure times").click()
    expect(help_box.get_by_text("Each column is the whole drive")).to_be_in_viewport()
    expect(help_box.get_by_role("heading", name="Planning a trip")).not_to_be_in_viewport()
    page.mouse.click(5, 5)  # outside it
    expect(help_box).to_be_hidden()

    page.get_by_role("button", name="Help", exact=True).click()  # from the top again
    expect(help_box.get_by_role("heading", name="Planning a trip")).to_be_in_viewport()
    page.keyboard.press("Escape")
    expect(help_box).to_be_hidden()


SAINT_HYACINTHE = "45.6308,-72.9570,America/Toronto,0,Saint-Hyacinthe"
SAINT_JOHN = "45.2733,-66.0633,America/Moncton,0,Saint John"
THROUGH_MAINE = [(-72.957, 45.631), (-71.893, 45.400), (-70.250, 45.600), (-68.778, 44.801), (-67.277, 45.191), (-66.063, 45.273)]
THROUGH_EDMUNDSTON = [(-72.957, 45.631), (-71.177, 46.803), (-69.535, 47.836), (-68.326, 47.373), (-66.643, 45.964), (-66.063, 45.273)]


def road(corners: list[tuple[float, float]], hours: float) -> dict:
    """A route along the given corners, 20 points to each side."""
    line = [corners[0]] + [
        (lon1 + (lon2 - lon1) * i / 20, lat1 + (lat2 - lat1) * i / 20)
        for (lon1, lat1), (lon2, lat2) in zip(corners, corners[1:])
        for i in range(1, 21)
    ]
    steps = len(line) - 1
    seconds, metres = hours * 3600 / 0.8, hours * 95000  # the router's, at 80% of the limit
    annotation = {"duration": [seconds / steps] * steps, "distance": [metres / steps] * steps}
    legs = [{"duration": seconds, "distance": metres, "annotation": annotation}]
    return {"duration": seconds, "distance": metres, "legs": legs, "geometry": {"type": "LineString", "coordinates": line}}


def test_offers_other_roads_and_keeps_the_one_picked(page: Page, site_url, requests):
    asked = []

    def two_roads(route):
        asked.append(route.request.url)
        reply = {"code": "Ok", "routes": [road(THROUGH_MAINE, 8.5), road(THROUGH_EDMUNDSTON, 9.75)]}
        route.fulfill(json=reply, headers=CORS)

    page.route("https://router.project-osrm.org/**", two_roads)
    page.goto(site_url + trip(SAINT_HYACINTHE, SAINT_JOHN))
    options = page.locator("#route-options button")
    expect(options).to_have_count(2)
    assert "alternatives=3" in asked[0]
    maine, canada = options.nth(0), options.nth(1)
    expect(page.locator(".map-side #route-options")).to_be_visible()
    expect(maine).to_contain_text("Fastest, 8 h 30 min, 808 km")
    expect(canada).to_contain_text("9 h 45 min, 926 km")
    expect(canada).to_contain_text("Via Lévis and Fredericton")
    expect(maine).not_to_contain_text("Lévis")
    expect(maine).to_have_attribute("aria-pressed", "true")
    fetched = requests.count("api.open-meteo.com")

    canada.click()
    expect(canada).to_have_attribute("aria-pressed", "true")
    expect(page.locator("#facts")).to_contain_text("926 km, 9 h 45 min")
    assert requests.count("api.open-meteo.com") == fetched + 1
    assert len(asked) == 1
    assert "road=1" in page.url

    page.reload()
    expect(page.locator("#facts")).to_contain_text("926 km, 9 h 45 min")
    expect(options.nth(1)).to_have_attribute("aria-pressed", "true")


def test_one_road_offers_no_choice(page: Page, site_url, requests):
    page.goto(site_url + trip(TORONTO, KINGSTON, MONTREAL))
    expect(page.locator("#headline")).to_be_visible()
    expect(page.locator("#routes")).to_be_hidden()


def test_breaks_every_so_often_without_a_place(page: Page, site_url, requests):
    page.goto(site_url + trip(TORONTO, MONTREAL))
    expect(page.locator("#facts")).to_contain_text("Arrive 12:00 PM Driving 270 km, 3 h Temperature")
    expect(page.locator("#break-length")).to_be_disabled()
    fetched = requests.count("api.open-meteo.com")

    # Three hours of driving: a break after an hour and a half, none just before arriving.
    page.select_option("#break-every", "90")
    page.select_option("#break-length", "45")
    expect(page.locator("#facts")).to_contain_text("Arrive 12:45 PM Driving 270 km, 3 h With 1 break 3 h 45 min")
    stop = page.locator("#itinerary li.pause")
    expect(stop).to_have_count(1)
    expect(stop).to_have_text(re.compile(r"\s*10:30 AM\s*Break for 45 minBack on the road at 11:15 AM\s*"))
    expect(stop.locator("xpath=preceding-sibling::li[1]")).to_contain_text("10:30 AM")
    expect(stop.locator("+ li")).to_contain_text("11:30 AM")
    assert requests.count("api.open-meteo.com") == fetched
    assert "breaks=90%2C45" in page.url

    page.select_option("#break-every", "360")  # six hours: none in a three-hour drive
    expect(page.locator("#facts")).to_contain_text("270 km, 3 h Temperature")
    page.select_option("#break-every", "90")

    page.reload()
    expect(page.locator("#break-every")).to_have_value("90")
    expect(page.locator("#break-length")).to_have_value("45")
    expect(page.locator("#facts")).to_contain_text("With 1 break 3 h 45 min")


def test_a_stop_with_a_break_restarts_the_count(page: Page, site_url, requests):
    # Three hours to Kingston, an hour there, three more: a break in each half, not two in a row.
    page.goto(site_url + trip(TORONTO, KINGSTON, MONTREAL, breaks="120,30"))
    expect(page.locator("#facts")).to_contain_text("6 h With 1 stop and 2 breaks 8 h")
    expect(page.locator("#itinerary li.pause", has_text="Break for 30 min")).to_have_count(2)


def test_breaks_default_to_half_an_hour_every_three_and_a_half(page: Page, site_url, requests):
    page.goto(f"{site_url}/road-trip-weather")
    expect(page.locator("#break-every")).to_have_value("210")
    expect(page.locator("#break-length")).to_have_value("30")
    expect(page.locator("#break-length")).to_be_enabled()

    # A link from before breaks were kept gets them too: two legs of 4½ hours, a break in each.
    old_link = "/road-trip-weather#" + urlencode([("s", TORONTO), ("s", KINGSTON), ("s", MONTREAL), ("pace", "1.5")])
    page.goto("about:blank")
    page.goto(site_url + old_link)
    expect(page.locator("#facts")).to_contain_text("9 h With 1 stop and 2 breaks 11 h")
    expect(page.locator("#itinerary li.pause", has_text="Break for 30 min")).to_have_count(2)
    assert "breaks=210%2C30" in page.url


def along(start: str, end: str, first: int, last: int) -> list[list[float]]:
    """Points of the fake route between two stops, as route_reply draws it, from its first-th to last-th sixtieth."""
    (lat1, lon1), (lat2, lon2) = ([float(n) for n in stop.split(",")[:2]] for stop in (start, end))
    return [[lon1 + (lon2 - lon1) * i / 60, lat1 + (lat2 - lat1) * i / 60] for i in range(first, last + 1)]


def quebec_road(coordinates, surface: str, visibility: str = "Good", since: str = "2026-12-20T08:30:00") -> dict:
    properties = {"NomRoute": "autoroute 20", "DescriptionEtatChausseeEN": surface, "DescriptionVisibiliteEN": visibility, "EnVigueurDepuis": since}
    return {"type": "Feature", "properties": properties, "geometry": {"type": "LineString", "coordinates": coordinates}}


def canadian_alert(name: str, around: list[float], status: str = "issued", until: str = "2026-12-21T00:00:00Z") -> dict:
    lon, lat = around
    ring = [[lon - 0.3, lat - 0.3], [lon + 0.3, lat - 0.3], [lon + 0.3, lat + 0.3], [lon - 0.3, lat + 0.3], [lon - 0.3, lat - 0.3]]
    properties = {
        "alert_type": "warning", "alert_name_en": name, "status_en": status,
        "validity_datetime": "2026-12-20T13:00:00Z", "event_end_datetime": until,
    }
    return {"type": "Feature", "properties": properties, "geometry": {"type": "Polygon", "coordinates": [ring]}}


def fake(page: Page, host: str, reply) -> list[str]:
    """Answers one host's requests with reply(url), and lists the URLs asked."""
    asked = []

    def handle(route):
        asked.append(route.request.url)
        body = reply(route.request.url)
        if isinstance(body, int):
            return route.fulfill(status=body, json={}, headers=CORS)
        return route.fulfill(json=body, headers=CORS)

    page.route(f"https://{host}/**", handle)
    return asked


def test_shows_road_reports_along_the_route(page: Page, site_url, requests):
    near_montreal = along(TORONTO, MONTREAL, 45, 60)
    across = [[-76.6, 44.0], [-76.6, 44.6]]  # crosses the route, doesn't follow it
    roads = fake(page, "ws.mapserver.transports.gouv.qc.ca", lambda url: {"type": "FeatureCollection", "features": [
        quebec_road(near_montreal, "Snow Covered", "Fair"),
        quebec_road(across, "Ice Covered"),
    ]})
    page.goto(site_url + trip(TORONTO, MONTREAL))

    last = page.locator("#itinerary li[data-index]").last
    expect(last.locator(".report")).to_have_text("Snow covered, reduced visibility · 8:30 AM")
    expect(page.locator("#itinerary")).not_to_contain_text("Ice covered")
    expect(page.locator("#itinerary li[data-index]").first.locator(".report")).to_have_count(0)
    expect(page.locator("#reports-note")).to_be_empty()
    assert "urn:ogc:def:crs:OGC:1.3:CRS84" in roads[0] and "bbox=-79.449,43.656,-73.538,45.559" in roads[0]

    # Leaving tomorrow, a report of now has likely changed by then.
    page.fill("#depart", "2026-12-21T09:00")
    page.dispatch_event("#depart", "change")
    expect(last.locator(".report")).to_have_class(re.compile(r"\bstale\b"))


def test_the_timeline_lines_up_on_a_phone(page: Page, site_url, requests):
    fake(page, "ws.mapserver.transports.gouv.qc.ca", lambda url: {"type": "FeatureCollection", "features": [
        quebec_road(along(TORONTO, KINGSTON, 0, 60), "Bare and dry"),
        quebec_road(along(KINGSTON, MONTREAL, 0, 60), "Partly snow covered"),
    ]})
    page.set_viewport_size({"width": 375, "height": 740})
    long_name = "Saint-Louis-du-Ha! Ha! et Notre-Dame-du-Portage"
    page.goto(site_url + trip(TORONTO, KINGSTON.replace("Kingston", long_name), MONTREAL))
    expect(page.locator("#itinerary .report").first).to_have_text("Bare and dry · 8:30 AM")
    expect(page.locator("#itinerary")).not_to_contain_text(re.compile(r"\bNear\b|Reported"))

    rows = page.locator("#itinerary li[data-index]").evaluate_all("""rows => rows.map((row) => {
      const lines = (selector) => {
        const range = document.createRange();
        range.selectNodeContents(row.querySelector(selector));
        return [...range.getClientRects()].map(({ top, bottom, right }) => ({ top, bottom, right }));
      };
      return { time: lines('time')[0], name: lines('.name b')[0], temp: lines('.temp')[0], feels: lines('.sky small')[0], report: row.querySelector('.report').offsetHeight,
        sizes: ['.name b', '.temp'].map((part) => getComputedStyle(row.querySelector(part)).fontSize) };
    })""")
    assert len(rows) > 6
    for row in rows:
        middle = [(row[part]["top"] + row[part]["bottom"]) / 2 for part in ("time", "name", "temp")]
        assert max(middle) - min(middle) < 4  # one line, whatever the size of its text
        assert row["temp"]["bottom"] <= row["feels"]["top"] + 4 and abs(row["feels"]["right"] - 359) < 1.5
        assert row["sizes"][0] == row["sizes"][1]
        assert row["report"] <= 20  # the road's condition and when it was reported, on one line
        assert abs(row["temp"]["right"] - 359) < 1.5  # a long name doesn't push it off the edge
    assert page.evaluate("document.documentElement.scrollWidth") == 375


def test_says_which_day_an_older_report_is_from(page: Page, site_url, requests):
    fake(page, "ws.mapserver.transports.gouv.qc.ca", lambda url: {"type": "FeatureCollection", "features": [
        quebec_road(along(TORONTO, MONTREAL, 0, 20), "Partly snow covered", since="2026-12-19T22:37:00"),
        quebec_road(along(TORONTO, MONTREAL, 40, 60), "Bare and wet", since="2026-12-01T08:30:00"),
    ]})
    page.goto(site_url + trip(TORONTO, MONTREAL))
    expect(page.locator("#itinerary .report").first).to_have_text("Partly snow covered · Sat 10:37 PM")
    expect(page.locator("#itinerary .report").last).to_have_text("Bare and wet · Dec 1")


def test_shows_warnings_where_and_when_the_drive_meets_them(page: Page, site_url, requests):
    [halfway] = along(TORONTO, MONTREAL, 30, 30)  # reached at 10:30
    fake(page, "api.weather.gc.ca", lambda url: {"type": "FeatureCollection", "features": [
        canadian_alert("snowfall warning", halfway),
        canadian_alert("freezing rain warning", halfway, status="ended"),
        canadian_alert("blowing snow advisory", halfway, until="2026-12-20T15:00:00Z"),  # over before the drive gets there
    ]})
    page.goto(site_url + trip(TORONTO, MONTREAL))

    warned = page.locator("#itinerary li[data-index]", has=page.locator(".warn"))
    expect(warned.first).to_contain_text("⚠︎ Snowfall warning")
    expect(page.locator("#itinerary")).not_to_contain_text("Freezing rain")
    expect(page.locator("#itinerary")).not_to_contain_text("Blowing snow")
    expect(page.locator("#reports-note")).to_contain_text(re.compile(r"^Snowfall warning near \w+"))
    expect(page.locator("#itinerary li[data-index]").first.locator(".warn")).to_have_count(0)


def test_says_when_a_road_is_reported_closed(page: Page, site_url, requests):
    vancouver = "49.2827,-123.1207,America/Vancouver,0,Vancouver"
    hope = "49.3858,-121.4419,America/Vancouver,0,Hope"
    [[lon, lat]] = along(vancouver, hope, 30, 30)
    event = {
        "description": "Highway 1 closed between Agassiz and Hope for a vehicle incident. Detour available.",
        "severity": "MAJOR", "updated": "2026-12-20T05:30:00-08:00",
        "roads": [{"name": "Highway 1", "state": "CLOSED"}],
        "geography": {"type": "Point", "coordinates": [lon, lat]},
    }
    bc = fake(page, "api.open511.gov.bc.ca", lambda url: {"events": [event]})
    page.goto(site_url + trip(vancouver, hope))

    expect(page.locator("#reports-note")).to_contain_text("Reported closed: Highway 1 closed between Agassiz and Hope for a vehicle incident.")
    expect(page.locator("#itinerary .report")).to_have_text(["Highway 1 closed between Agassiz and Hope for a vehicle incident · 8:30 AM"])
    assert "status=ACTIVE" in bc[0]


def test_asks_the_us_weather_service_for_points_in_the_us(page: Page, site_url, requests):
    def american(url):
        places = forecast_reply(url)
        return [{**place, "timezone": "America/New_York"} for place in places]

    page.route("https://api.open-meteo.com/**", lambda route: route.fulfill(json=american(route.request.url), headers=CORS))
    storm = {"event": "Winter Storm Warning", "onset": "2026-12-20T08:00:00-05:00", "ends": "2026-12-20T23:00:00-05:00"}
    asked = fake(page, "api.weather.gov", lambda url: {"type": "FeatureCollection", "features": [{"properties": storm}]})
    page.goto(site_url + trip(TORONTO, MONTREAL))

    expect(page.locator("#itinerary li[data-index]").first).to_contain_text("⚠︎ Winter Storm Warning")
    expect(page.locator("#reports-note")).to_contain_text("Winter Storm Warning near Toronto.")
    assert len(asked) == page.locator("#itinerary li[data-index]").count()
    assert all("alerts/active?point=" in url for url in asked)


def test_says_when_road_reports_cannot_be_had(page: Page, site_url, requests):
    fake(page, "ws.mapserver.transports.gouv.qc.ca", lambda url: 500)
    page.goto(site_url + trip(TORONTO, MONTREAL))
    expect(page.locator("#reports-note")).to_contain_text("Couldn't get reports from Québec.")
    expect(page.locator("#headline")).to_have_text("Light snow the whole way")


WORKER = "https://roads.test"


def with_worker(path: str) -> str:
    """A trip's path with the road reports Worker pointed at a fake one."""
    page_path, fragment = path.split("#", 1)
    return f"{page_path}?reports={WORKER}#{fragment}"


def worker_reply(reports=(), sources=(), covered=()) -> dict:
    return {"reports": list(reports), "sources": list(sources), "covered": list(covered)}


ONTARIO = {"name": "Ontario 511", "url": "https://511on.ca", "areas": ["Ontario"]}


def test_shows_511_reports_from_the_worker(page: Page, site_url, requests):
    [kingston] = along(TORONTO, MONTREAL, 20, 20)  # reached at 10 AM
    closure = {
        "level": 3, "closed": True, "text": "Highway 401 eastbound closed at Kingston",
        "since": datetime(2026, 12, 20, 13, 30, tzinfo=timezone.utc).timestamp(),
        "geometry": {"type": "Point", "coordinates": kingston},
    }
    tricky = {"name": "<b>Bad</b>", "url": "javascript:alert(1)", "areas": ["Nowhere"]}
    asked = fake(page, "roads.test", lambda url: worker_reply([closure], [{"id": "on", "name": "Ontario 511", "ok": True}], [ONTARIO, tricky]))
    page.goto(site_url + with_worker(trip(TORONTO, MONTREAL)))

    note = page.locator("#reports-note")
    expect(note).to_contain_text("Reported closed: Highway 401 eastbound closed at Kingston.")
    page.get_by_role("button", name="Road reports in Help").click()
    coverage = page.get_by_role("dialog").get_by_text("Road reports cover only Québec, British Columbia and Ontario so far. Those for Ontario come from Ontario 511.")
    expect(coverage).to_be_in_viewport()
    expect(coverage.get_by_role("link", name="Ontario 511")).to_have_attribute("href", "https://511on.ca")
    page.keyboard.press("Escape")
    expect(page.locator("#itinerary .report")).to_have_text(["Highway 401 eastbound closed at Kingston · 8:30 AM"])
    assert asked == [f"{WORKER}/reports?bbox=-79.449,43.656,-73.538,45.559"]


def test_a_closure_says_so_even_when_its_text_does_not(page: Page, site_url, requests):
    [there] = along(TORONTO, MONTREAL, 20, 20)
    closure = {
        "level": 3, "closed": True, "text": "Caution on HWY-3A Both Directions Near Cypress Creek",
        "since": datetime(2026, 12, 20, 13, 30, tzinfo=timezone.utc).timestamp(),
        "geometry": {"type": "Point", "coordinates": there},
    }
    fake(page, "roads.test", lambda url: worker_reply([closure], covered=[ONTARIO]))
    page.goto(site_url + with_worker(trip(TORONTO, MONTREAL)))
    expect(page.locator("#itinerary .report")).to_have_text(["Closed: Caution on HWY-3A Both Directions Near Cypress Creek · 8:30 AM"])


def test_says_which_511_sites_could_not_be_had(page: Page, site_url, requests):
    sources = [{"id": "on", "name": "Ontario 511", "ok": False}]
    fake(page, "roads.test", lambda url: worker_reply(sources=sources))
    page.goto(site_url + with_worker(trip(TORONTO, MONTREAL)))
    expect(page.locator("#reports-note")).to_have_text("Couldn't get reports from Ontario 511.")


def test_keeps_working_when_the_worker_cannot_be_reached(page: Page, site_url, requests):
    page.route(f"{WORKER}/**", lambda route: route.abort())
    page.goto(site_url + with_worker(trip(TORONTO, MONTREAL)))
    expect(page.locator("#reports-note")).to_have_text("Couldn't get reports from the 511 services.")
    expect(page.locator("#headline")).to_have_text("Light snow the whole way")


def test_asks_the_live_worker_by_default(page: Page, site_url, requests):
    asked = fake(page, "roads.michaelwarkentin.com", lambda url: worker_reply(covered=[ONTARIO]))
    page.goto(site_url + trip(TORONTO, MONTREAL))
    expect(page.locator("#coverage")).to_have_text("Road reports cover only Québec, British Columbia and Ontario so far. Those for Ontario come from Ontario 511.")
    assert asked == ["https://roads.michaelwarkentin.com/reports?bbox=-79.449,43.656,-73.538,45.559"]
    assert "roads.test" not in requests


@pytest.fixture
def actions(page: Page):
    """Reads what the page has reported for analytics.js to count."""
    page.add_init_script("window.sawActions = []; addEventListener('tool-action', ({ detail }) => sawActions.push(detail))")
    return lambda: page.evaluate("sawActions")


def test_reports_what_was_done_but_not_with_what(page: Page, site_url, requests, actions):
    reply = {"code": "Ok", "routes": [road(THROUGH_MAINE, 8.5), road(THROUGH_EDMUNDSTON, 9.75)]}
    fake(page, "router.project-osrm.org", lambda url: reply)
    page.goto(site_url + trip(SAINT_HYACINTHE, SAINT_JOHN))
    expect(page.locator("#route-options button")).to_have_count(2)
    expect(page.locator("#check")).to_be_enabled()
    page.locator("#route-options button").nth(1).click()
    expect(page.locator("#check")).to_be_enabled()
    page.select_option("#break-every", "90")
    page.click("#check")
    expect(page.locator("#check")).to_be_enabled()
    page.wait_for_function("document.querySelector('#headline').textContent")
    assert actions() == ["trip-opened", "road-changed", "breaks-changed", "trip-checked"]


def test_reports_using_the_suggested_departure(page: Page, site_url, requests, actions):
    page.goto(site_url + trip(TORONTO, MONTREAL))
    page.click("#better")
    expect(page.locator("#depart")).to_have_value("2026-12-20T15:00")
    assert actions() == ["trip-opened", "suggested-departure-used"]


@pytest.mark.parametrize(
    ("hosts", "action"),
    [
        (["router.project-osrm.org", "routing.openstreetmap.de"], "routing-failed"),
        (["api.open-meteo.com"], "forecast-failed"),
        (["geocoding-api.open-meteo.com"], "place-search-failed"),
        (["api.weather.gc.ca"], "road-reports-failed"),
    ],
)
def test_reports_which_kind_of_service_failed(page: Page, site_url, requests, actions, hosts, action):
    for host in hosts:
        fake(page, host, lambda url: 503)
    page.goto(site_url + trip(TORONTO, MONTREAL))
    expect(page.locator("#check")).to_be_enabled()
    if action == "place-search-failed":
        page.fill("#stop-1", "Saint John")
        expect(page.locator("#problem")).to_contain_text("place search service returned an error")
    page.wait_for_function("/get the weather|find the route/.test(document.querySelector('#problem').textContent) || !document.querySelector('#reports-note').textContent.startsWith('Checking')")
    seen = actions()
    assert action in seen
    assert ("trip-opened" in seen) == (action not in ("routing-failed", "forecast-failed"))


def test_a_place_that_does_not_exist_is_not_a_failed_service(page: Page, site_url, requests, actions):
    page.goto(f"{site_url}/road-trip-weather")
    page.fill("#stop-1", "Nowhereville")
    page.click("#check")
    expect(page.locator("#status")).to_contain_text("Couldn't find “Nowhereville”")
    assert actions() == []


def leaving(path: str, when: str) -> str:
    """The same trip, leaving at a UTC time."""
    return f"{path}&t={int(datetime.fromisoformat(when).timestamp())}"


def reopen(page: Page, url: str) -> None:
    """Opens the page afresh, as a hash alone wouldn't."""
    page.goto("about:blank")
    page.goto(url)


SAVED = "#upcoming .trip"


def test_saves_a_trip_and_opens_it_again(page: Page, site_url, requests, actions):
    page.goto(site_url + leaving(trip(TORONTO, KINGSTON, MONTREAL, pace="1.5"), "2026-12-23T14:00:00Z"))
    expect(page.locator("#facts")).to_contain_text("Leave Wed, Dec 23 at 9:00 AM")
    expect(page.locator("#trips")).to_be_hidden()
    page.click("#save")
    expect(page.locator("#save")).to_have_text("Saved")
    expect(page.locator(SAVED)).to_have_text(re.compile(r"\s*Toronto to Montréal via Kingston\s*Wed, Dec 23 at 9:00 AM, 10 h\s*"))
    expect(page.locator(SAVED)).to_have_attribute("aria-current", "true")

    # Another trip altogether, then back to the saved one.
    reopen(page, site_url + trip(SAINT_HYACINTHE, SAINT_JOHN))
    expect(page.locator("#facts")).to_contain_text("270 km, 3 h Temperature")
    expect(page.locator("#save")).to_have_text("Save this trip")
    expect(page.locator(SAVED)).to_have_attribute("aria-current", "false")
    page.click(SAVED)
    expect(page.locator("#facts")).to_contain_text("Leave Wed, Dec 23 at 9:00 AM")
    expect(page.locator("#facts")).to_contain_text("540 km, 9 h With 1 stop 10 h")
    expect(page.locator("#stop-1")).to_have_value("Kingston")
    expect(page.locator("#save")).to_have_text("Saved")
    assert "saved-trip-opened" in actions()


def test_changes_are_saved_only_when_asked(page: Page, site_url, requests):
    page.goto(site_url + leaving(trip(TORONTO, MONTREAL), "2026-12-23T14:00:00Z"))
    page.click("#save")
    page.locator('#grid .col[aria-label^="Leave Wed, Dec 23, 11 AM"]').click()
    expect(page.locator("#save")).to_have_text("Save changes")
    expect(page.locator("#save-note")).to_have_text("Saved to leave Wed, Dec 23 at 9:00 AM.")
    expect(page.locator(SAVED)).to_contain_text("9:00 AM")

    page.reload()  # still that trip, with its change
    expect(page.locator("#facts")).to_contain_text("at 11:00 AM")
    expect(page.locator("#save")).to_have_text("Save changes")
    page.click("#save-new")
    expect(page.locator(SAVED)).to_have_count(2)
    expect(page.locator(SAVED).nth(1)).to_contain_text("11:00 AM")

    page.locator(SAVED).nth(0).click()
    expect(page.locator("#facts")).to_contain_text("at 9:00 AM")
    page.select_option("#pace", "1.5")
    page.click("#save")
    expect(page.locator(SAVED)).to_have_count(2)
    expect(page.locator(SAVED).nth(0)).to_contain_text("4 h 30 min")
    expect(page.locator("#save-new")).to_be_hidden()

    page.select_option("#units", "imperial")  # how it's shown, not the trip
    expect(page.locator("#facts")).to_contain_text("168 mi")
    expect(page.locator("#save")).to_have_text("Saved")


def test_saving_looks_up_stops_changed_since_the_check(page: Page, site_url, requests):
    page.goto(site_url + trip(TORONTO, MONTREAL))
    page.click("#save")
    page.click("#better")
    expect(page.locator("#save")).to_have_text("Save changes")
    page.fill("#stop-0", "Bradford, ON")
    page.click("#save")  # without checking the route first
    expect(page.locator(SAVED)).to_have_count(1)
    expect(page.locator(SAVED)).to_contain_text("Bradford to Montréal")
    expect(page.locator("#stop-0")).to_have_value("Bradford")


def test_a_removed_trip_can_be_put_back(page: Page, site_url, requests):
    page.goto(site_url + trip(TORONTO, MONTREAL))
    page.click("#save")
    page.get_by_role("button", name="Remove Toronto to Montréal").click()
    expect(page.locator(SAVED)).to_have_count(0)
    expect(page.locator("#removed")).to_contain_text("Removed Toronto to Montréal.")
    expect(page.locator("#save")).to_have_text("Save this trip")
    page.get_by_role("button", name="Undo").click()
    expect(page.locator(SAVED)).to_have_count(1)
    expect(page.locator("#save")).to_have_text("Saved")
    expect(page.locator(SAVED)).to_be_focused()

    page.get_by_role("button", name="Remove Toronto to Montréal").click()
    page.reload()
    expect(page.locator("#headline")).to_contain_text("snow")
    expect(page.locator("#trips")).to_be_hidden()


def test_a_trip_past_the_forecast_shows_the_drive_alone(page: Page, site_url, requests):
    page.goto(site_url + leaving(trip(TORONTO, MONTREAL, breaks="90,30"), "2027-01-18T14:00:00Z"))
    expect(page.locator("#headline")).to_have_text("Too far ahead for a forecast")
    expect(page.locator("#facts")).to_have_text(
        "Leave Mon, Jan 18 at 9:00 AM Arrive 12:30 PM Driving 270 km, 3 h With 1 break 3 h 30 min "
        "Forecast Due around Sun, Jan 3"
    )
    expect(page.locator("#itinerary li").first).to_have_text(re.compile(r"\s*9:00 AM\s*Toronto\s*"))
    expect(page.locator("#itinerary li.pause")).to_have_count(1)
    expect(page.locator("#compare")).to_be_hidden()
    expect(page.locator("#reports-note")).to_be_empty()
    assert "api.open-meteo.com" not in requests
    page.click("#save")
    expect(page.locator(SAVED)).to_contain_text("Forecast from around Sun, Jan 3")

    page.clock.set_fixed_time("2027-01-02T14:00:00Z")
    page.reload()
    expect(page.locator("#headline")).to_have_text("Too far ahead for a forecast")
    page.clock.set_fixed_time("2027-01-03T14:00:00Z")
    page.reload()
    expect(page.locator("#headline")).to_have_text("Nothing in the forecast to slow you down")
    expect(page.locator("#compare")).to_be_visible()
    expect(page.locator(SAVED)).not_to_contain_text("Forecast from")


def test_moving_a_trip_past_the_forecast_and_back(page: Page, site_url, requests):
    page.goto(site_url + trip(TORONTO, MONTREAL))
    expect(page.locator("#headline")).to_have_text("Light snow the whole way")
    page.fill("#depart", "2027-02-01T09:00")
    page.press("#depart", "Tab")
    expect(page.locator("#headline")).to_have_text("Too far ahead for a forecast")
    expect(page.locator("#better")).to_be_hidden()
    page.fill("#depart", "2026-12-20T10:00")
    page.press("#depart", "Tab")
    expect(page.locator("#headline")).to_contain_text("snow")
    expect(page.locator("#compare")).to_be_visible()


def test_says_when_a_saved_trips_forecast_has_changed(page: Page, site_url, requests):
    page.goto(site_url + leaving(trip(TORONTO, MONTREAL), "2026-12-23T14:00:00Z"))
    expect(page.locator("#headline")).to_have_text("Nothing in the forecast to slow you down")
    page.click("#save")
    page.clock.set_fixed_time("2026-12-21T15:00:00Z")
    page.reload()
    expect(page.locator("#headline")).to_be_visible()
    expect(page.locator("#before")).to_be_hidden()

    def windier(url):
        return [{**place, "hourly": {**place["hourly"], "wind_gusts_10m": [95] * len(place["hourly"]["time"])}} for place in forecast_reply(url)]

    fake(page, "api.open-meteo.com", windier)
    page.clock.set_fixed_time("2026-12-22T15:00:00Z")
    page.reload()
    expect(page.locator("#headline")).to_have_text("Severe wind the whole way")
    expect(page.locator("#before")).to_have_text("On Mon, Dec 21 at 10:00 AM the forecast was: Nothing in the forecast to slow you down.")
    page.select_option("#pace", "1.5")  # another drive, so nothing to compare
    expect(page.locator("#before")).to_be_hidden()


def test_past_trips_are_kept_apart_and_can_be_used_again(page: Page, site_url, requests):
    page.goto(site_url + trip(TORONTO, MONTREAL))
    page.click("#save")
    page.clock.set_fixed_time("2026-12-28T14:00:00Z")
    reopen(page, f"{site_url}/road-trip-weather")
    expect(page.locator(SAVED)).to_have_count(0)
    page.click("#past summary")
    page.click("#past-trips .trip")
    expect(page.locator("#facts")).to_contain_text("Leave Mon, Dec 28 at 9:00 AM")
    expect(page.locator("#save-note")).to_have_text("Saved to leave Sun, Dec 20 at 9:00 AM.")


def test_a_copied_link_leaves_out_the_saved_trip(page: Page, site_url, requests):
    page.context.grant_permissions(["clipboard-read", "clipboard-write"])
    page.goto(site_url + trip(TORONTO, MONTREAL))
    page.click("#save")
    expect(page).to_have_url(re.compile("&trip="))
    page.click("#copy")
    expect(page.locator("#copy")).to_have_text("Copied")
    copied = page.evaluate("navigator.clipboard.readText()")
    assert "trip=" not in copied
    reopen(page, copied)  # here, it's still known as the saved one
    expect(page.locator("#save")).to_have_text("Saved")


def test_says_when_a_trip_cannot_be_saved(page: Page, site_url, requests):
    page.add_init_script("Storage.prototype.setItem = () => { throw new Error('full'); }")
    page.goto(site_url + trip(TORONTO, MONTREAL))
    page.click("#save")
    expect(page.locator("#save-note")).to_contain_text("Copy the link to this trip instead")
    expect(page.locator("#save")).to_have_text("Save this trip")


def test_ignores_saved_trips_it_cannot_read(page: Page, site_url, requests, errors):
    page.add_init_script("""localStorage.setItem('road-trip-weather:trips', '[null, {"id": "x"}, 3]')""")
    page.goto(f"{site_url}/road-trip-weather")
    expect(page.locator("#stop-0")).to_have_value("Toronto")
    expect(page.locator("#trips")).to_be_hidden()
    assert errors == []


def test_the_map_draws_a_trip_past_the_forecast(page: Page, site_url, requests, errors):
    """With the real map library, on a blank map."""
    page.route("https://cdn.jsdelivr.net/**", lambda route: route.continue_())
    fake(page, "tiles.openfreemap.org", lambda url: {"version": 8, "sources": {}, "layers": []})
    page.goto(site_url + leaving(trip(TORONTO, MONTREAL), "2027-01-18T14:00:00Z"))
    expect(page.locator("#headline")).to_have_text("Too far ahead for a forecast")
    expect(page.locator("#map .maplibregl-ctrl-zoom-in")).to_be_visible()
    page.wait_for_load_state("networkidle")
    expect(page.locator("#map-key")).to_be_hidden()
    assert errors == []


# ---- Places to stop

HALFWAY = (44.60765, -76.4932)  # where the only break falls, at 10:30 AM on a Sunday
FIND = "#itinerary [data-find-spots]"
SPOTS = "#itinerary .spots li"
GAS, COFFEE, FOOD = 1, 2, 4


def beside(north: float, east: float = 0) -> list[float]:
    """Latitude and longitude about so many kilometres from halfway."""
    return [round(HALFWAY[0] + north / 111, 5), round(HALFWAY[1] + east / 79, 5)]


def with_places(page: Page, site_url: str, places: list, minutes: list[float] | int) -> list[str]:
    """Serves places to stop, and how far out of the way each is, in the order listed.

    The page lists the ones it asks about itself, so they're told apart by where they are.
    """
    asked = []
    page.route(f"{site_url}/stops/index.json", lambda route: route.fulfill(json={"date": "2026-12-20", "tiles": ["44_-77"]}))
    page.route(f"{site_url}/stops/44_-77.json", lambda route: route.fulfill(json=places))
    stations = [place for place in places if place[0] & GAS]

    def table(route):
        asked.append(route.request.url)
        if isinstance(minutes, int):
            return route.fulfill(status=minutes, json={}, headers=CORS)
        points = [[float(n) for n in point.split(",")] for point in urlsplit(route.request.url).path.split("/")[-1].split(";")]
        # Toronto to Montréal takes the router 3 h 45 min, evenly by longitude; add the detour.
        stretch = (points[1][0] - points[0][0]) / (79.3986 - 73.5878) * 13500
        durations = [[0.0] * len(points) for _ in points]
        for i, (lon, lat) in enumerate(points[2:], 2):
            nearest = min(range(len(stations)), key=lambda k: abs(stations[k][2] - lat) + abs(stations[k][3] - lon))
            durations[0][i] = durations[i][1] = stretch / 2 + minutes[nearest] * 30
        return route.fulfill(json={"code": "Ok", "durations": durations}, headers=CORS)

    page.route("**/table/v1/driving/**", table)
    return asked


def test_finds_places_to_stop_near_a_break(page: Page, site_url, requests):
    asked = with_places(page, site_url, [
        [GAS, "Esso", *beside(0.5)], [COFFEE | FOOD, "Tim Hortons", *beside(0.7)], [FOOD, "Subway", *beside(0.6)],
        [GAS, "Shell", *beside(-2)],  # nothing beside it
        [GAS, "Petro-Canada", *beside(0, 15)], [COFFEE, "Balzac's", *beside(0.1, 15)],  # across the river
        [FOOD, "Chez Henri", *beside(1.5)],  # a walk too far from any gas
        [GAS, "Ultramar", *beside(-60)],  # nowhere near the route
    ], [6, 1, 40, 0])
    page.goto(site_url + trip(TORONTO, MONTREAL, breaks="90,30"))
    expect(page.locator(FIND)).to_have_count(1)
    assert asked == []  # nothing's looked up until asked
    page.click(FIND)

    expect(page.locator(SPOTS)).to_have_count(2)
    first, second = page.locator(SPOTS).nth(0), page.locator(SPOTS).nth(1)
    expect(first).to_contain_text(re.compile(r"Esso near Sharbot Lake, 10:\d\d AM, 6 min out of your way\s+Tim Hortons, Subway"))
    expect(second).to_contain_text(re.compile(r"^\s*Shell near Sharbot Lake, 10:\d\d AM, on your way\s+Stop here"))
    expect(page.locator("#itinerary")).not_to_contain_text("Petro-Canada")
    expect(first.get_by_role("link", name="Open in Maps")).to_have_attribute("href", re.compile(r"^https://www\.google\.com/maps/search/\?api=1&query=44\.6"))
    assert len(asked) == 1
    page.set_viewport_size({"width": 375, "height": 740})
    assert page.evaluate("document.documentElement.scrollWidth") <= 375


def test_a_place_in_a_town_goes_by_the_towns_name(page: Page, site_url, requests):
    with_places(page, site_url, [[GAS, "Esso", 44.23, -76.48], [COFFEE | FOOD, "Tim Hortons", 44.231, -76.48]], [0])
    beyond = "44.7532,-73.5634,America/Toronto,0,Plattsburgh"  # so that Kingston is halfway
    page.goto(site_url + trip(TORONTO, beyond, breaks="90,30"))
    page.click(FIND)
    expect(page.locator(SPOTS)).to_contain_text(re.compile(r"^\s*Kingston, 10:\d\d AM, on your way\s+Esso, Tim Hortons"))
    expect(page.get_by_role("button", name="Stop here: Esso, Kingston")).to_be_visible()


def test_leaves_out_places_that_would_be_shut(page: Page, site_url, requests):
    with_places(page, site_url, [
        [GAS, "Esso", *beside(0.5), "24/7"],
        [FOOD, "Open Sunday", *beside(0.55), "Mo-Sa 07:00-22:00; Su 09:00-17:00; PH off"],
        [FOOD, "Weekdays only", *beside(0.56), "Mo-Fr 07:00-22:00"],
        [FOOD, "Evenings", *beside(0.57), "17:00-02:00"],
        [FOOD, "Hard to say", *beside(0.58), "Jun-Aug: 09:00-17:00"],
        [GAS, "Shut Sundays", *beside(-1.5), "Mo-Sa 06:00-23:00; Su off"],
    ], [3, 0])
    page.goto(site_url + trip(TORONTO, MONTREAL, breaks="90,30"))
    page.click(FIND)
    expect(page.locator(SPOTS)).to_have_count(1)
    expect(page.locator(SPOTS)).to_contain_text(re.compile(r"^\s*Esso near .*\s+Open Sunday, Hard to say"))

    page.locator('#grid .col[aria-label^="Leave Sun, Dec 20, 11 PM"]').click()  # there after midnight
    expect(page.locator(SPOTS)).to_contain_text(re.compile(r"^\s*Esso near .*\s+Evenings, Hard to say"))


def test_shows_the_nearest_gas_either_side_when_there_is_none_near_the_break(page: Page, site_url, requests):
    def along(minutes: float) -> list[float]:
        """Latitude and longitude on the fake route, so long after the break."""
        return [round(n, 5) for n in between(TORONTO, MONTREAL, (90 + minutes) / 180)]

    asked = with_places(page, site_url, [
        [GAS, "Too early", *along(-55)], [GAS, "Before", *along(-30)], [GAS, "After", *along(25)], [GAS, "Too late", *along(50)],
    ], [0, 0, 0, 0])
    tiles = ["43_-78", "43_-77", "44_-79", "44_-78", "44_-77", "44_-76", "44_-75", "45_-76", "45_-75"]
    page.route(f"{site_url}/stops/index.json", lambda route: route.fulfill(json={"date": "2026-12-20", "tiles": tiles}))
    for tile in set(tiles) - {"44_-77"}:
        page.route(f"{site_url}/stops/{tile}.json", lambda route: route.fulfill(json=[]))
    page.goto(site_url + trip(TORONTO, MONTREAL, breaks="90,30"))
    page.click(FIND)
    expect(page.locator("#itinerary .spots")).to_contain_text("No gas by the road within 20 minutes of this break. The nearest:")
    expect(page.locator(SPOTS)).to_have_count(2)
    expect(page.locator(SPOTS).nth(0)).to_contain_text(re.compile(r"9:5\d AM|10:0\d AM"))
    expect(page.locator(SPOTS).nth(0)).to_contain_text("Before")
    expect(page.locator(SPOTS).nth(1)).to_contain_text("After")
    assert len(asked) == 1


def test_leaves_out_gas_that_is_not_for_cars(page: Page, site_url, requests):
    with_places(page, site_url, [
        [GAS, "Co-op Cardlock", *beside(0.1)], [GAS, "Petro Pass", *beside(1.8)], [GAS, "Snug Harbour Marina", *beside(-1.8)],
        [GAS, "True Zero", *beside(-0.5)], [GAS, "Love's Truck Lanes", *beside(0.6)],
        [GAS, "Marine Drive Esso", *beside(0.2)],
    ], [0] * 6)
    page.goto(site_url + trip(TORONTO, MONTREAL, breaks="90,30"))
    page.click(FIND)
    expect(page.locator(SPOTS)).to_have_count(1)
    expect(page.locator(SPOTS)).to_contain_text("Marine Drive Esso")


def test_stopping_at_a_place_takes_the_breaks_place(page: Page, site_url, requests):
    with_places(page, site_url, [[GAS, "Esso", *beside(0.5)], [COFFEE | FOOD, "Tim Hortons", *beside(0.6)]], [4])
    page.goto(site_url + trip(TORONTO, MONTREAL, breaks="90,20"))
    page.click(FIND)
    page.get_by_role("button", name="Stop here: Esso near Sharbot Lake").click()
    expect(page.locator("#stops .stop")).to_have_count(3)
    expect(page.locator("#stop-1")).to_have_value("Esso near Sharbot Lake")
    expect(page.locator("#stops select")).to_have_value("20")  # as long as a break
    expect(page.locator("#itinerary li.pause", has_text="Stop for 20 min")).to_have_count(1)
    assert "Esso" in page.url


def test_places_without_the_router_go_by_distance(page: Page, site_url, requests):
    with_places(page, site_url, [[GAS, "Esso", *beside(2)]], 500)
    page.goto(site_url + trip(TORONTO, MONTREAL, breaks="90,30"))
    page.click(FIND)
    expect(page.locator(SPOTS)).to_contain_text(re.compile(r"^\s*Esso near Sharbot Lake, .*, [12] km off your route"))


def test_says_when_there_is_nowhere_to_stop_or_no_telling(page: Page, site_url, requests):
    page.route(f"{site_url}/stops/**", lambda route: route.fulfill(status=404))
    page.goto(site_url + trip(TORONTO, MONTREAL, breaks="90,30"))
    page.click(FIND)
    expect(page.locator("#itinerary .spots")).to_contain_text("Couldn't look for places to stop.")

    page.unroute(f"{site_url}/stops/**")
    with_places(page, site_url, [[GAS, "Ultramar", *beside(-60)]], [0])
    page.click(FIND)  # Try again
    expect(page.locator("#itinerary .spots")).to_contain_text("No gas found within an hour of this break.")

    page.select_option("#break-every", "120")  # another break to look around
    expect(page.locator(FIND)).to_have_text("Find places to stop")


NEXT_LEG = "#next-leg"


def test_plans_the_next_leg_from_where_this_one_ends(page: Page, site_url, requests):
    page.goto(site_url + leaving(trip(TORONTO, KINGSTON, SAINT_JOHN, pace="1.25"), "2026-12-23T14:00:00Z"))
    expect(page.locator("#facts")).to_contain_text("Leave Wed, Dec 23 at 9:00 AM")
    page.click(NEXT_LEG)
    expect(page.locator("#stops .stop")).to_have_count(2)
    expect(page.locator("#stop-0")).to_have_value("Saint John")
    expect(page.locator("#stop-1")).to_have_value("")
    expect(page.locator("#stop-1")).to_be_focused()
    expect(page.locator("#depart")).to_have_value("2026-12-24T09:00")  # the next morning, there
    expect(page.locator("#pace")).to_have_value("1.25")
    expect(page.locator("#results")).to_be_hidden()
    expect(page.locator("#save")).to_be_hidden()
    expect(page.locator("#status")).to_have_text("Toronto to Saint John via Kingston is in My trips. Where to from Saint John?")
    expect(page.locator(SAVED)).to_have_count(1)
    expect(page.locator(SAVED)).to_have_attribute("aria-current", "false")

    page.fill("#stop-1", "Saint Hyacinthe, QC")
    page.click("#check")
    expect(page.locator("#save")).to_have_text("Save this trip")
    page.click("#save")
    expect(page.locator(SAVED)).to_have_count(2)
    expect(page.locator(SAVED).nth(0)).to_contain_text("Toronto to Saint John via Kingston")
    expect(page.locator(SAVED).nth(1)).to_contain_text(re.compile(r"Saint John to Saint-Hyacinthe\s*Thu, Dec 24 at 9:00 AM"))

    # From a saved trip, nothing more is saved.
    page.click(NEXT_LEG)
    expect(page.locator("#stop-0")).to_have_value("Saint-Hyacinthe")
    expect(page.locator("#depart")).to_have_value("2026-12-25T09:00")
    expect(page.locator(SAVED)).to_have_count(2)


def test_the_next_leg_keeps_changes_to_this_one(page: Page, site_url, requests):
    page.goto(site_url + leaving(trip(TORONTO, MONTREAL), "2026-12-23T14:00:00Z"))
    page.click("#save")
    page.locator('#grid .col[aria-label^="Leave Wed, Dec 23, 11 AM"]').click()
    page.fill("#stop-0", "Bradford, ON")
    page.click(NEXT_LEG)  # without checking the route first
    expect(page.locator("#stop-0")).to_have_value("Montréal")
    expect(page.locator("#depart")).to_have_value("2026-12-24T11:00")
    expect(page.locator(SAVED)).to_have_count(1)
    expect(page.locator(SAVED)).to_contain_text("Bradford to Montréal")
    expect(page.locator(SAVED)).to_contain_text("11:00 AM")


def test_the_next_leg_leaves_a_trip_already_driven_as_it_was(page: Page, site_url, requests):
    page.goto(site_url + trip(TORONTO, MONTREAL))
    page.click("#save")
    page.clock.set_fixed_time("2026-12-21T02:00:00Z")  # that evening
    reopen(page, f"{site_url}/road-trip-weather")
    expect(page.locator("#save")).to_have_text("Save changes")  # it's moved to the next hour
    page.click(NEXT_LEG)
    expect(page.locator("#depart")).to_have_value("2026-12-21T09:00")
    page.click("#past summary")
    expect(page.locator("#past-trips .trip")).to_contain_text("Sun, Dec 20 at 9:00 AM")
    expect(page.locator(SAVED)).to_have_count(0)


def test_there_is_no_next_leg_if_this_one_cannot_be_saved(page: Page, site_url, requests):
    page.add_init_script("Storage.prototype.setItem = () => { throw new Error('full'); }")
    page.goto(site_url + trip(TORONTO, MONTREAL))
    page.click(NEXT_LEG)
    expect(page.locator("#save-note")).to_contain_text("Copy the link to this trip instead")
    expect(page.locator("#stop-0")).to_have_value("Toronto")


# ---- On the road

ROAD_NOTE = "#progress"


def between(start: str, end: str, share: float) -> tuple[float, float]:
    """Latitude and longitude part of the way along the fake route between two stops."""
    (lat1, lon1), (lat2, lon2) = ([float(n) for n in stop.split(",")[:2]] for stop in (start, end))
    return lat1 + (lat2 - lat1) * share, lon1 + (lon2 - lon1) * share


def be_at(page: Page, place: tuple[float, float], when: str | None = None) -> None:
    page.context.grant_permissions(["geolocation"])
    page.context.set_geolocation({"latitude": place[0], "longitude": place[1], "accuracy": 20})
    if when:
        page.clock.set_fixed_time(when)


def update_at(page: Page, place: tuple[float, float], when: str) -> None:
    be_at(page, place, when)
    page.click("#refresh")
    expect(page.locator("#refresh")).to_have_text("Update")
    expect(page.locator("#check")).to_be_enabled()


START = between(TORONTO, MONTREAL, 0)


def set_out(page: Page, url: str, place: tuple[float, float] = START) -> None:
    be_at(page, place)
    page.goto(url)
    page.click("#leave")
    expect(page.locator(ROAD_NOTE)).to_contain_text("Going by where you were at 9:00 AM")


def test_shows_what_is_left_from_where_you_are(page: Page, site_url, requests, actions):
    urls = []
    page.on("request", lambda request: urls.append(request.url))
    set_out(page, site_url + trip(TORONTO, MONTREAL))
    expect(page.locator("#facts")).to_have_text("Arrive 12:00 PM To go 270 km, 3 h Temperature −4°")
    expect(page.locator("#headline")).to_have_text("Light snow the rest of the way")
    for hidden in ("#compare", "#better", "#leave", "#save", "#routes"):
        expect(page.locator(hidden)).to_be_hidden()
    expect(page.locator("#itinerary li")).to_have_count(13)
    assert "trip-started" in actions()

    # A third of the way after an hour and a half: half an hour behind.
    place = between(TORONTO, MONTREAL, 1 / 3)
    update_at(page, place, "2026-12-20T15:30:00Z")
    expect(page.locator("#facts")).to_contain_text("Arrive 12:30 PM To go 180 km, 2 h")
    expect(page.locator(ROAD_NOTE)).to_contain_text("You left Sun, Dec 20 at 9:00 AM. Going by where you were at 10:30 AM.")
    first, second = page.locator("#itinerary li").nth(0), page.locator("#itinerary li").nth(1)
    expect(first.locator(".name")).to_contain_text(re.compile(r"\w \(you\)"))
    expect(first.locator("time")).to_have_text("10:30 AM")
    expect(second.locator("time")).to_have_text("10:45 AM")
    expect(page.locator("#itinerary li")).to_have_count(9)

    # The place stays on the device: not in the address, nor in any request.
    # The forecast's points are the route's own, whether or not you've left.
    asked = [url for url in urls if "open-meteo" in url]
    assert len({parse_qs(urlsplit(url).query)["latitude"][0] for url in asked}) == 1
    lat = f"{place[0]:.2f}"
    assert [url for url in [*urls, page.url] if lat in url and url not in asked] == []


def road_places(page: Page, site_url: str, *places: tuple) -> list[str]:
    """Serves places by minutes along the fake road from Toronto to Montréal, and lists what's asked for."""
    lines = {}
    for kinds, name, minutes, *more in places:
        lat, lon = between(TORONTO, MONTREAL, minutes / 180)
        north, hours = (*more, 0, "")[:2] if more else (0, "")
        row = [kinds, name, round(lat + north / 111, 5), round(lon, 5), *([hours] if hours else [])]
        lines.setdefault(f"{int(lat // 1)}_{int(lon // 1)}", []).append(row)
    asked = []

    def serve(route):
        name = route.request.url.split("/")[-1].removesuffix(".json")
        asked.append(name)
        route.fulfill(json={"date": "2026-12-20", "tiles": [*lines]} if name == "index" else lines[name])

    page.route(f"{site_url}/stops/*.json", serve)
    return asked


NEXT_STOPS = "#ahead li"
ALL = GAS | COFFEE | FOOD


def test_finds_the_next_stops_ahead_without_saying_where_you_are(page: Page, site_url, requests):
    asked = road_places(
        page, site_url,
        (GAS, "Behind", 57), (COFFEE | FOOD, "Tim Hortons", 57), (GAS, "Gas only", 70),
        (GAS, "Esso", 80), (COFFEE | FOOD, "McDonald's", 80.1), (GAS, "Shell", 90), (COFFEE, "Balzac's", 90), (FOOD, "Subway", 90.1),
        (GAS, "Shut", 95, 0, "06:00-07:00"), (COFFEE | FOOD, "A&W", 95),
        (GAS, "Irving", 100, 0.8), (COFFEE | FOOD, "Tim Hortons", 100, 0.9), (GAS, "Too far", 110), (COFFEE | FOOD, "Tim Hortons", 110),
        (GAS, "Off the road", 85, 4), (GAS, "The end", 170),
    )
    set_out(page, site_url + trip(TORONTO, MONTREAL))
    assert asked == []  # nothing's looked up until asked
    be_at(page, between(TORONTO, MONTREAL, 60 / 180), "2026-12-20T15:00:00Z")
    urls = []
    page.on("request", lambda request: urls.append(request.url))
    page.click("#next-stop")

    expect(page.locator(NEXT_STOPS)).to_have_count(3)
    expect(page.locator(NEXT_STOPS).nth(0)).to_contain_text(re.compile(r", 20 min ahead, 10:20 AM\s"))
    expect(page.locator(NEXT_STOPS).nth(0)).to_contain_text(re.compile("Esso.*McDonald's", re.S))
    expect(page.locator(NEXT_STOPS).nth(1)).to_contain_text(re.compile("Shell.*Balzac's, Subway", re.S))
    expect(page.locator(NEXT_STOPS).nth(2)).to_contain_text(re.compile("40 min ahead, 10:40 AM, about 1 km off the road", re.S))
    link = page.locator(NEXT_STOPS).nth(0).get_by_role("link", name=re.compile("^Directions to Esso"))
    expect(link).to_have_attribute("href", re.compile(r"^https://www\.google\.com/maps/dir/\?api=1&destination=44\.\d+%2C-76\.\d+&travelmode=driving$"))
    page.set_viewport_size({"width": 375, "height": 740})
    assert page.evaluate("document.documentElement.scrollWidth") <= 375

    # Every file along the road is fetched, those behind included, and no router is asked.
    assert "43_-80" not in asked and {"44_-78", "44_-77", "45_-74"} <= set(asked) and len(asked) == len(set(asked))
    assert not [url for url in urls if "/table/" in url]

    # Further on, the ones behind go and the next ones come.
    update_at(page, between(TORONTO, MONTREAL, 92 / 180), "2026-12-20T15:32:00Z")
    expect(page.locator(NEXT_STOPS).nth(0)).to_contain_text("Irving")
    expect(page.locator(NEXT_STOPS).nth(1)).to_contain_text("Too far")
    expect(page.locator(NEXT_STOPS).nth(2)).to_contain_text(re.compile("1 h 18 min ahead.*No coffee or food listed", re.S))

    page.click("#end")
    expect(page.locator("#ahead")).to_be_hidden()


def test_the_next_stop_on_a_quiet_road(page: Page, site_url, requests):
    road_places(page, site_url, (GAS, "Behind", 50), (GAS, "Only one", 170))
    set_out(page, site_url + trip(TORONTO, MONTREAL))
    be_at(page, between(TORONTO, MONTREAL, 60 / 180), "2026-12-20T15:00:00Z")
    page.click("#next-stop")
    expect(page.locator(NEXT_STOPS)).to_have_count(1)
    expect(page.locator(NEXT_STOPS)).to_contain_text(re.compile("Only one.*1 h 50 min ahead|1 h 50 min ahead.*Only one", re.S))

    update_at(page, (46.4, -75.0), "2026-12-20T15:10:00Z")
    expect(page.locator("#ahead")).to_have_text("You're off this route, so there's no telling what's ahead.")
    update_at(page, between(TORONTO, MONTREAL, 175 / 180), "2026-12-20T16:50:00Z")
    expect(page.locator("#ahead")).to_have_text("No gas found by the road in the next 4 hours of driving.")


def test_the_next_stop_needs_a_signal_the_first_time(page: Page, site_url, requests):
    page.route(f"{site_url}/stops/**", lambda route: route.abort())
    set_out(page, site_url + trip(TORONTO, MONTREAL))
    page.click("#next-stop")
    expect(page.locator("#ahead")).to_have_text("Couldn't look for places to stop. Try again when there's a signal.")
    page.unroute(f"{site_url}/stops/**")
    road_places(page, site_url, (GAS, "Esso", 20))
    page.click("#next-stop")
    expect(page.locator(NEXT_STOPS)).to_have_count(1)


def test_a_bare_address_goes_back_to_the_trip_under_way(page: Page, site_url, requests):
    set_out(page, site_url + trip(TORONTO, MONTREAL, units="imperial"))
    be_at(page, between(TORONTO, MONTREAL, 0.5), "2026-12-20T15:30:00Z")
    reopen(page, f"{site_url}/road-trip-weather")
    expect(page.locator("#facts")).to_contain_text("Arrive 12:00 PM To go 84 mi, 1 h 30 min")
    expect(page.locator("label[for=depart]")).to_have_text("Left at")
    expect(page.locator("#depart")).to_have_value("2026-12-20T09:00")
    expect(page.locator(SAVED)).to_contain_text("On the road since Sun, Dec 20 at 9:00 AM")
    page.reload()
    expect(page.locator("#facts")).to_contain_text("Arrive 12:00 PM To go 84 mi")

    # A day later it's long over.
    page.clock.set_fixed_time("2026-12-21T15:30:00Z")
    reopen(page, f"{site_url}/road-trip-weather")
    expect(page.locator("#headline")).to_be_visible()
    expect(page.locator("#driving")).to_be_hidden()


def test_goes_by_the_clock_without_a_location(page: Page, site_url, requests):
    page.context.clear_permissions()
    page.goto(site_url + trip(TORONTO, MONTREAL))
    page.click("#leave")
    expect(page.locator(ROAD_NOTE)).to_contain_text("Going by the clock since then. Location is blocked for this page.")
    page.clock.set_fixed_time("2026-12-20T16:00:00Z")
    page.click("#refresh")
    expect(page.locator("#facts")).to_contain_text("Arrive 12:00 PM To go 90 km, 1 h")
    page.clock.set_fixed_time("2026-12-20T18:00:00Z")
    page.click("#refresh")
    expect(page.locator("#headline")).to_have_text("You should be in Montréal by now")


def test_time_spent_at_a_stop_is_not_counted_twice(page: Page, site_url, requests):
    # Three hours to Kingston, an hour there, three more: 4 PM.
    set_out(page, site_url + trip(TORONTO, KINGSTON, MONTREAL), between(TORONTO, KINGSTON, 0))
    expect(page.locator("#facts")).to_contain_text("Arrive 4:00 PM")
    kingston = between(KINGSTON, MONTREAL, 0)
    for when in ("17:00", "17:40", "18:00"):  # there from noon to one
        update_at(page, kingston, f"2026-12-20T{when}:00Z")
        expect(page.locator("#facts")).to_contain_text("Arrive 4:00 PM")
    update_at(page, kingston, "2026-12-20T18:30:00Z")  # half an hour too long
    expect(page.locator("#facts")).to_contain_text("Arrive 4:30 PM")
    update_at(page, between(KINGSTON, MONTREAL, 0.5), "2026-12-20T20:00:00Z")
    expect(page.locator("#facts")).to_contain_text("Arrive 4:30 PM To go 135 km, 1 h 30 min")


def test_a_break_taken_early_or_skipped(page: Page, site_url, requests):
    # A half-hour break at 10:30.
    set_out(page, site_url + trip(TORONTO, MONTREAL, breaks="90,30"))
    expect(page.locator("#facts")).to_contain_text("Arrive 12:30 PM")
    update_at(page, between(TORONTO, MONTREAL, 80 / 180), "2026-12-20T15:50:00Z")  # stopped at 10:20, off again
    expect(page.locator("#facts")).to_contain_text("Arrive 12:30 PM")
    update_at(page, between(TORONTO, MONTREAL, 150 / 180), "2026-12-20T16:30:00Z")  # it was shorter than that
    expect(page.locator("#facts")).to_contain_text("Arrive 12:00 PM")


def test_tells_the_way_there_from_the_way_back(page: Page, site_url, requests):
    set_out(page, site_url + trip(TORONTO, MONTREAL.replace(",0,", ",60,"), TORONTO))
    place = between(TORONTO, MONTREAL, 1 / 3)
    update_at(page, place, "2026-12-20T15:00:00Z")
    expect(page.locator("#facts")).to_contain_text("Arrive 4:00 PM To go 450 km, 6 h")
    update_at(page, place, "2026-12-20T20:00:00Z")
    expect(page.locator("#facts")).to_contain_text("Arrive 4:00 PM To go 90 km, 1 h")


def test_off_the_route_it_goes_by_the_clock(page: Page, site_url, requests):
    set_out(page, site_url + trip(TORONTO, MONTREAL))
    update_at(page, (46.4, -75.0), "2026-12-20T16:00:00Z")
    expect(page.locator(ROAD_NOTE)).to_contain_text(re.compile(r"At 11:00 AM you were about \d+ km from this route, so this goes by the clock"))
    expect(page.locator("#facts")).to_contain_text("Arrive 12:00 PM To go 90 km, 1 h")


def test_keeps_the_old_forecast_when_there_is_no_signal(page: Page, site_url, requests):
    set_out(page, site_url + trip(TORONTO, MONTREAL))
    page.route("https://api.open-meteo.com/**", lambda route: route.abort())
    update_at(page, between(TORONTO, MONTREAL, 0.5), "2026-12-20T15:30:00Z")
    expect(page.locator("#facts")).to_contain_text("Arrive 12:00 PM To go 135 km, 1 h 30 min")
    expect(page.locator(ROAD_NOTE)).to_contain_text("Couldn't get a newer forecast, so this one is from 9:00 AM.")
    page.unroute("https://api.open-meteo.com/**")
    update_at(page, between(TORONTO, MONTREAL, 0.6), "2026-12-20T15:50:00Z")
    expect(page.locator(ROAD_NOTE)).to_contain_text("Forecast from 10:50 AM.")
    expect(page.locator(ROAD_NOTE)).not_to_contain_text("Couldn't")


def test_arriving_and_ending_the_trip(page: Page, site_url, requests):
    set_out(page, site_url + leaving(trip(TORONTO, MONTREAL), "2026-12-20T15:00:00Z"))
    update_at(page, between(TORONTO, MONTREAL, 1), "2026-12-20T17:10:00Z")
    expect(page.locator("#headline")).to_have_text("You've arrived in Montréal")
    expect(page.locator("#itinerary li")).to_have_count(1)
    page.click("#end")
    expect(page.locator("#driving")).to_be_hidden()
    expect(page.locator("#compare")).to_be_visible()
    expect(page.locator("#facts")).to_contain_text("Leave Sun, Dec 20 at 1:00 PM")
    expect(page.locator("#past summary")).to_have_count(1)
    assert page.evaluate("localStorage.getItem('road-trip-weather:drive')") is None
    page.reload()
    expect(page.locator("#headline")).to_be_visible()
    expect(page.locator("#driving")).to_be_hidden()


def test_leaving_on_time_but_saying_so_late(page: Page, site_url, requests):
    page.goto(site_url + leaving(trip(TORONTO, MONTREAL), "2026-12-20T15:00:00Z"))
    page.click("#save")
    be_at(page, between(TORONTO, MONTREAL, 1 / 3), "2026-12-20T16:00:00Z")
    page.reload()
    page.click("#leave")
    expect(page.locator(ROAD_NOTE)).to_contain_text("You left Sun, Dec 20 at 10:00 AM. Going by where you were at 11:00 AM.")
    expect(page.locator("#facts")).to_contain_text("Arrive 1:00 PM")

    page.fill("#depart", "2026-12-20T10:30")
    page.press("#depart", "Tab")
    expect(page.locator(ROAD_NOTE)).to_contain_text("You left Sun, Dec 20 at 10:30 AM.")
    expect(page.locator("#facts")).to_contain_text("Arrive 1:00 PM")  # it's where you are that counts
    page.fill("#depart", "2026-12-20T18:00")
    page.press("#depart", "Tab")
    expect(page.locator("#status")).to_contain_text("You've already left.")


def test_leaving_is_offered_only_near_the_time(page: Page, site_url, requests):
    page.goto(site_url + leaving(trip(TORONTO, MONTREAL), "2026-12-23T14:00:00Z"))
    expect(page.locator("#save")).to_be_visible()
    expect(page.locator("#leave")).to_be_hidden()


def test_looking_at_another_trip_on_the_way(page: Page, site_url, requests):
    page.goto(site_url + leaving(trip(SAINT_HYACINTHE, SAINT_JOHN), "2026-12-23T14:00:00Z"))
    page.click("#save")
    page.goto("about:blank")
    set_out(page, site_url + trip(TORONTO, MONTREAL))
    page.locator(SAVED, has_text="Saint John").click()
    expect(page.locator("#facts")).to_contain_text("Leave Wed, Dec 23")
    expect(page.locator("#driving")).to_be_hidden()
    page.locator(SAVED, has_text="On the road since").click()
    expect(page.locator("#facts")).to_contain_text("Arrive 12:00 PM")
    expect(page.locator("#driving")).to_be_visible()

    page.get_by_role("button", name="Remove Toronto to Montréal").click()
    expect(page.locator("#driving")).to_be_hidden()
    assert page.evaluate("localStorage.getItem('road-trip-weather:drive')") is None


def test_planning_the_next_leg_on_the_way(page: Page, site_url, requests):
    set_out(page, site_url + trip(TORONTO, MONTREAL))
    page.click("#next-leg")
    expect(page.locator("#stop-0")).to_have_value("Montréal")
    expect(page.locator("#depart")).to_have_value("2026-12-21T09:00")
    expect(page.locator("label[for=depart]")).to_have_text("Leave at")
    page.fill("#stop-1", "Saint Hyacinthe, QC")
    page.click("#check")
    expect(page.locator("#facts")).to_contain_text("Leave Mon, Dec 21 at 9:00 AM")
    expect(page.locator("#driving")).to_be_hidden()
    page.click("#save")

    page.locator(SAVED, has_text="On the road since").click()  # the drive is still under way
    expect(page.locator("#facts")).to_contain_text("Arrive 12:00 PM")
    expect(page.locator("#driving")).to_be_visible()
    expect(page.locator(SAVED)).to_have_count(2)


def test_changing_the_stops_on_the_way(page: Page, site_url, requests):
    set_out(page, site_url + trip(TORONTO, KINGSTON, MONTREAL), between(TORONTO, KINGSTON, 0))
    page.locator("#stops [data-remove]").click()  # straight there after all
    expect(page.locator("#facts")).to_contain_text("Arrive 12:00 PM To go 270 km")
    expect(page.locator("#driving")).to_be_visible()
    page.click("#reverse")  # another start is another trip
    expect(page.locator("#driving")).to_be_hidden()
    expect(page.locator("#facts")).to_contain_text("Leave Sun, Dec 20")


def test_the_map_draws_a_trip_under_way(page: Page, site_url, requests, errors):
    """With the real map library, on a blank map."""
    page.route("https://cdn.jsdelivr.net/**", lambda route: route.continue_())
    fake(page, "tiles.openfreemap.org", lambda url: {"version": 8, "sources": {}, "layers": []})
    set_out(page, site_url + trip(TORONTO, MONTREAL))
    expect(page.locator("#map .maplibregl-ctrl-zoom-in")).to_be_visible()
    update_at(page, between(TORONTO, MONTREAL, 0.5), "2026-12-20T15:30:00Z")
    expect(page.locator("#facts")).to_contain_text("135 km")
    page.locator("#itinerary li").nth(1).click()
    page.wait_for_load_state("networkidle")
    assert errors == []
