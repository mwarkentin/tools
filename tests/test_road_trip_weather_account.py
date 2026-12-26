"""Drives Road trip weather's account with its real Worker (trips/), run by Node,
and Chromium's stand-in for a phone's passkeys."""

from __future__ import annotations

import json
import re
import shutil
import socket
import subprocess
import urllib.request

import pytest
from playwright.sync_api import Browser, Page, expect

from common import ROOT
from test_road_trip_weather import CORS, KINGSTON, MONTREAL, NOW, TORONTO, forecast_reply, route_reply, trip

TRIPS = ROOT / "trips"
NEWS = "#account-news"
SAVED = "#trips .trip"
CODE = "#account output"


class Server:
    def __init__(self, port: int):
        self.url = f"http://127.0.0.1:{port}"
        self.on = True

    def dump(self) -> dict:
        return json.load(urllib.request.urlopen(f"{self.url}/dump"))


@pytest.fixture
def server(site_url):
    node, npm = shutil.which("node"), shutil.which("npm")
    if not node or not npm:
        pytest.skip("Node isn't installed")
    if not (TRIPS / "node_modules").is_dir():
        subprocess.run([npm, "ci", "--ignore-scripts", "--no-audit", "--no-fund"], cwd=TRIPS, check=True, capture_output=True)
    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        port = free.getsockname()[1]
    origin = site_url.replace("127.0.0.1", "localhost")
    process = subprocess.Popen(
        [node, "--disable-warning=ExperimentalWarning", TRIPS / "test/serve.js", str(port), origin, "localhost"], stdout=subprocess.PIPE, text=True,
    )
    assert process.stdout.readline() == "ready\n"
    yield Server(port)
    process.kill()
    process.wait()


@pytest.fixture
def phone(browser: Browser, site_url, server):
    """Makes phones, each with storage and passkeys of its own."""
    contexts = []
    origin = site_url.replace("127.0.0.1", "localhost")

    def make(prf: bool = True) -> Page:
        context = browser.new_context(viewport={"width": 375, "height": 740}, permissions=["clipboard-read", "clipboard-write"])
        contexts.append(context)

        def handle(route):
            url = route.request.url
            if url.startswith("https://trips.michaelwarkentin.com/"):
                if not server.on:
                    return route.abort()
                headers = {**route.request.headers, "origin": origin}
                return route.fulfill(response=route.fetch(url=url.replace("https://trips.michaelwarkentin.com", server.url), headers=headers))
            if "router.project-osrm.org" in url:
                return route.fulfill(json=route_reply(url), headers=CORS)
            if "api.open-meteo.com" in url:
                return route.fulfill(json=forecast_reply(url), headers=CORS)
            return route.continue_() if "//localhost:" in url else route.abort()

        context.route("**/*", handle)
        page = context.new_page()
        page.clock.install(time=NOW)
        session = context.new_cdp_session(page)
        session.send("WebAuthn.enable")
        session.send("WebAuthn.addVirtualAuthenticator", {"options": {
            "protocol": "ctap2", "ctap2Version": "ctap2_1", "transport": "internal", "hasResidentKey": True,
            "hasUserVerification": True, "hasPrf": prf, "isUserVerified": True, "automaticPresenceSimulation": True,
        }})
        page.home = origin
        page.goto(f"{page.home}/road-trip-weather")
        return page

    yield make
    for context in contexts:
        context.close()


def save(page: Page, *stops: str, **more) -> None:
    page.goto("about:blank")
    page.goto(page.home + trip(*stops, **more))
    page.click("#save")
    expect(page.locator("#save")).to_have_text("Saved")


def act(page: Page, name: str) -> None:
    page.locator("#account").get_by_role("button", name=name, exact=True).click()


def sign_up(page: Page) -> None:
    page.click("#account-open")
    act(page, "Create an account")
    expect(page.locator("#account-body")).to_contain_text("Your trips are saved to your account")
    if page.locator('[data-act="finish"]').count():  # not every passkey gives its secret as it's made
        act(page, "Finish setting up")
        expect(page.locator('[data-act="finish"]')).to_have_count(0)


def code_from(page: Page, button: str) -> str:
    act(page, button)
    expect(page.locator(CODE)).to_be_visible()
    code = page.locator(CODE).inner_text()
    act(page, "Copy code")
    expect(page.locator(NEWS)).to_have_text("Copied.")
    assert page.evaluate("navigator.clipboard.readText()") == code
    act(page, "Done")
    return code


def enter(page: Page, code: str) -> None:
    page.click("#account-open")
    page.fill("#code", code)
    page.press("#code", "Enter")


def catch_up(page: Page) -> None:
    """As a minute of the page being open would."""
    with page.expect_response(lambda response: response.url.endswith("/v1/sync")):
        page.evaluate("dispatchEvent(new Event('online'))")


def test_trips_come_back_with_a_passkey(phone, server):
    page = phone()
    expect(page.locator("#trips")).to_be_hidden()
    save(page, TORONTO, MONTREAL)
    expect(page.locator("#kept")).to_have_text("Kept in this browser only.")
    sign_up(page)
    page.click("#account-close")
    expect(page.locator("#kept")).to_have_text("Saved to your account too.")

    # As if on a new phone, whose keychain has the passkey.
    page.evaluate("localStorage.clear()")
    page.goto("about:blank")
    page.goto(f"{page.home}/road-trip-weather")
    expect(page.locator("#trips")).to_be_hidden()
    page.click("#account-open")
    act(page, "Sign in")
    expect(page.locator("#account-body")).to_contain_text("Your trips are saved to your account")
    page.click("#account-close")
    expect(page.locator(SAVED)).to_contain_text("Toronto to Montréal")
    page.click(SAVED)
    expect(page.locator("#facts")).to_contain_text("168 mi, 3 h")


def test_the_server_is_sent_nothing_it_can_read(phone, server):
    page = phone()
    sent = []
    page.on("request", lambda request: sent.append(request.post_data or "") if "/v1/" in request.url else None)
    save(page, TORONTO, MONTREAL)
    sign_up(page)
    recovery = code_from(page, "Get a recovery code")
    joining = code_from(page, "Add another phone")
    mine = json.loads(page.evaluate("localStorage.getItem('road-trip-weather:account')"))
    kept = json.dumps(server.dump())
    assert len(server.dump()["trips"]) == 1
    for secret in ("Toronto", "Montr", "43.7", mine["key"], recovery, recovery.replace("-", ""), joining, joining.replace("-", "")):
        assert secret not in kept
        assert not [body for body in sent if secret in body]
    assert mine["token"] not in kept  # only its hash is


def test_two_phones_keep_in_step(phone, server):
    first, second = phone(), phone()
    save(first, TORONTO, MONTREAL)
    sign_up(first)
    code = code_from(first, "Add another phone")
    assert re.fullmatch(r"([A-HJKMNP-Z2-9]{4}-){2}[A-HJKMNP-Z2-9]{4}", code)
    first.click("#account-close")

    save(second, KINGSTON.replace(",60,", ",0,"), MONTREAL)  # which joins the list
    enter(second, code.lower().replace("-", " "))
    expect(second.locator("#account-body")).to_contain_text("Your trips are saved to your account")
    expect(second.locator(SAVED)).to_have_count(2)
    act(second, "Make a passkey")
    expect(second.locator('[data-act="add-passkey"]')).to_have_count(0)
    second.click("#account-close")
    catch_up(first)
    expect(first.locator(SAVED)).to_have_count(2)
    assert len(server.dump()["passkeys"]) == 2

    # A change on one shows on the other, and so do removing a trip and undoing that.
    second.locator(SAVED, has_text="Toronto").click()
    expect(second.locator("#facts")).to_contain_text("270 km, 3 h")
    second.select_option("#pace", "1.5")
    second.click("#save")
    second.clock.run_for(1500)
    expect(second.locator("#kept")).to_have_text("Saved to your account too.")
    catch_up(second)
    catch_up(first)
    expect(first.locator(SAVED, has_text="Toronto")).to_contain_text("4 h 30 min")

    first.get_by_role("button", name=re.compile("^Remove Kingston")).click()
    catch_up(first)
    catch_up(second)
    expect(second.locator(SAVED)).to_have_count(1)
    first.get_by_role("button", name="Undo").click()
    catch_up(first)
    catch_up(second)
    expect(second.locator(SAVED)).to_have_count(2)


def test_changes_made_with_no_signal_go_up_later_and_the_newest_wins(phone, server):
    first, second = phone(), phone()
    save(first, TORONTO, MONTREAL)
    sign_up(first)
    code = code_from(first, "Add another phone")
    first.click("#account-close")
    enter(second, code)
    expect(second.locator(SAVED)).to_have_count(1)
    second.click("#account-close")

    server.on = False
    first.select_option("#pace", "1.25")
    first.click("#save")
    first.clock.run_for(1500)
    expect(first.locator("#kept")).to_have_text("Not all saved to your account yet.")
    expect(first.locator(SAVED)).to_contain_text("3 h 45 min")  # but it's saved here

    second.clock.run_for(60000)  # a minute later, on the other
    second.click(SAVED)
    expect(second.locator("#facts")).to_contain_text("168 mi, 3 h")
    second.select_option("#pace", "1.5")
    second.click("#save")
    server.on = True
    catch_up(second)
    catch_up(first)
    catch_up(second)
    for page in (first, second):
        expect(page.locator(SAVED)).to_contain_text("4 h 30 min")
        expect(page.locator("#kept")).to_have_text("Saved to your account too.")


def test_a_recovery_code_brings_trips_back(phone, server):
    page = phone()
    save(page, TORONTO, MONTREAL)
    sign_up(page)
    expect(page.locator("#account-body")).to_contain_text("Save a recovery code.")
    code = code_from(page, "Get a recovery code")
    assert len(code.replace("-", "")) == 20
    expect(page.locator("#account-body")).not_to_contain_text("Save a recovery code.")

    new = phone()
    enter(new, "ABCD-EFGH")
    expect(new.locator(NEWS)).to_contain_text("A code has 12 letters and numbers, or 20 for a recovery code. That's 8.")
    new.fill("#code", "ABCD-EFGH-JKMN")
    act(new, "Use code")
    expect(new.locator(NEWS)).to_contain_text("That code isn't right, or it has run out.")
    new.fill("#code", code)
    act(new, "Use code")
    expect(new.locator(SAVED)).to_contain_text("Toronto to Montréal")
    expect(new.locator("#account-body")).to_contain_text("Make a passkey here")


def test_signs_out_and_deletes_the_account(phone, server):
    first, second = phone(), phone()
    save(first, TORONTO, MONTREAL)
    sign_up(first)
    enter(second, code_from(first, "Add another phone"))
    expect(second.locator(SAVED)).to_have_count(1)

    act(first, "Sign out on this phone")
    expect(first.locator(NEWS)).to_have_text("Signed out. Trips saved on this phone are still here.")
    expect(first.locator(SAVED)).to_have_count(1)
    act(first, "Sign in")
    expect(first.locator("#account-body")).to_contain_text("Your trips are saved to your account")

    act(first, "Delete account")
    assert server.dump()["accounts"]
    act(first, "Yes, delete it for every phone")
    expect(first.locator(NEWS)).to_have_text("Your account is deleted. Trips saved on this phone are still here.")
    assert not any(server.dump()[table] for table in ("accounts", "passkeys", "sessions", "codes", "trips"))
    catch_up(second)
    expect(second.locator(NEWS)).to_have_text("You've been signed out on this phone. Trips saved here are still here.")
    expect(second.locator(SAVED)).to_have_count(1)


def test_says_what_to_do_when_a_passkey_will_not_work(phone, server):
    page = phone()
    page.evaluate("() => { navigator.credentials.get = () => Promise.reject(new DOMException('', 'NotAllowedError')); }")
    page.click("#account-open")
    act(page, "Sign in")
    expect(page.locator(NEWS)).to_have_text("The passkey wasn't used. If you didn't cancel it, wait half a minute and try again, or use a code.")
    server.on = False
    act(page, "Sign in")
    expect(page.locator(NEWS)).to_contain_text("Couldn't reach your account.")
    assert page.evaluate("document.documentElement.scrollWidth") <= 375


def test_a_passkey_without_a_secret_still_saves_trips_here(phone, server):
    page = phone(prf=False)
    save(page, TORONTO, MONTREAL)
    page.click("#account-open")
    act(page, "Create an account")
    act(page, "Finish setting up")
    expect(page.locator(NEWS)).to_contain_text("This passkey can't open your trips on another phone.")
    expect(page.locator("#account-body")).to_contain_text("Your trips are saved to your account")
    enter_on = phone()
    enter(enter_on, code_from(page, "Get a recovery code"))
    expect(enter_on.locator(SAVED)).to_have_count(1)
