"""Drives Road trip weather's account with its real Worker (accounts/), run by Node,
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

ACCOUNTS = ROOT / "accounts"
ADDRESS = "https://account.michaelwarkentin.com"
MINE = "road-trip-weather:site-account"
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
    if not (ACCOUNTS / "node_modules").is_dir():
        subprocess.run([npm, "ci", "--ignore-scripts", "--no-audit", "--no-fund"], cwd=ACCOUNTS, check=True, capture_output=True)
    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        port = free.getsockname()[1]
    origin = site_url.replace("127.0.0.1", "localhost")
    process = subprocess.Popen(
        [node, "--disable-warning=ExperimentalWarning", ACCOUNTS / "test/serve.js", str(port), origin, "localhost"], stdout=subprocess.PIPE, text=True,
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
            if url.startswith(f"{ADDRESS}/"):
                if not server.on:
                    return route.abort()
                headers = {**route.request.headers, "origin": origin}
                return route.fulfill(response=route.fetch(url=url.replace(ADDRESS, server.url), headers=headers))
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
        # A page can still be syncing as its test ends, and a reply to one that's
        # closed would fail whichever test comes next.
        context.unroute_all(behavior="ignoreErrors")
        context.close()


def save(page: Page, *stops: str, **more) -> None:
    page.goto("about:blank")
    page.goto(page.home + trip(*stops, **more))
    page.click("#save")
    expect(page.locator("#save")).to_have_text("Saved")


def act(page: Page, name: str) -> None:
    page.locator("#account").get_by_role("button", name=name, exact=True).click()


def finish_passkey(page: Page) -> None:
    expect(page.locator('[data-act="sign-up"], [data-act="add-passkey"]')).to_have_count(0)
    if page.locator('[data-act="finish"]').count():  # not every passkey gives its secret as it's made
        act(page, "Finish setting up")
        expect(page.locator('[data-act="finish"]')).to_have_count(0)


def later(page: Page) -> None:
    """Past the ten minutes that using a passkey counts for."""
    page.clock.run_for(11 * 60000)


def stored(page: Page) -> str:
    return page.evaluate("JSON.stringify({ ...localStorage })")


def sign_up(page: Page) -> None:
    page.click("#account-open")
    act(page, "Create an account")
    finish_passkey(page)
    expect(page.locator("#account-body")).to_contain_text("Your trips are saved to your account")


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


def test_links_to_how_passkeys_work_signed_out_and_in(phone, server):
    page = phone()
    save(page, TORONTO, MONTREAL)
    page.click("#account-open")
    link = page.locator("#account").get_by_role("link", name="How passkeys work")
    with page.context.expect_page() as opened:
        link.click()
    expect(opened.value.get_by_role("heading", level=1)).to_have_text("How passkeys work")
    opened.value.close()
    page.click("#account-close")
    sign_up(page)
    expect(link).to_be_visible()


def test_the_server_is_sent_nothing_it_can_read(phone, server):
    page = phone()
    sent = []
    page.on("request", lambda request: sent.append(request.post_data or "") if "/v1/" in request.url else None)
    save(page, TORONTO, MONTREAL)
    sign_up(page)
    recovery = code_from(page, "Get a recovery code")
    joining = code_from(page, "Add another phone")
    mine = json.loads(page.evaluate("localStorage.getItem('road-trip-weather:site-account')"))
    kept = json.dumps(server.dump())
    assert len(server.dump()["items"]) == 1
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
    second.click("#account-close")
    catch_up(first)
    expect(first.locator(SAVED)).to_have_count(2)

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
    act(new, "Make a passkey")
    finish_passkey(new)
    expect(new.locator(NEWS)).to_be_empty()
    assert len(server.dump()["passkeys"]) == 2
    # Which signs in by itself, now.
    act(new, "Sign out on this phone")
    act(new, "Sign in")
    expect(new.locator("#account-body")).to_contain_text("Your trips are saved to your account")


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
    assert not any(server.dump()[table] for table in ("accounts", "passkeys", "sessions", "codes", "items"))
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
    act(page, "Sign out on this phone")
    act(page, "Sign in")
    expect(page.locator(NEWS)).to_contain_text("That passkey can't open your trips.")
    assert MINE not in stored(page)


def test_the_accounts_own_key_is_never_kept(phone, server):
    """Any tool can read what this one keeps, so it keeps only tools' key."""
    page = phone()
    page.evaluate("""() => {
      window.made = [];
      const random = crypto.getRandomValues.bind(crypto);
      crypto.getRandomValues = (array) => { random(array); if (array.length === 32) window.made.push(btoa(String.fromCharCode(...array)).replace(/\\+/g, '-').replace(/\\//g, '_').replace(/=+$/, '')); return array; };
    }""")
    sign_up(page)
    [key, *_] = page.evaluate("window.made")
    code_from(page, "Get a recovery code")
    assert key not in stored(page) and key not in json.dumps(server.dump())
    assert json.loads(page.evaluate(f"localStorage.getItem('{MINE}')"))["key"] != key


def test_an_account_isnt_made_until_its_passkey_is_finished(phone, server):
    page = phone(prf=False)
    page.click("#account-open")
    act(page, "Create an account")
    expect(page.get_by_role("button", name="Finish setting up")).to_be_visible()
    assert not server.dump()["accounts"]
    assert MINE not in stored(page)
    server.on = False  # and with no signal it can be tried again
    act(page, "Finish setting up")
    expect(page.locator(NEWS)).to_contain_text("Couldn't reach your account.")
    server.on = True
    act(page, "Finish setting up")
    expect(page.locator("#account-body")).to_contain_text("Your trips are saved to your account")


def test_a_phone_added_with_a_code_gets_the_trips_and_not_the_account(phone, server):
    first, second = phone(), phone()
    save(first, TORONTO, MONTREAL)
    sign_up(first)
    recovery = code_from(first, "Get a recovery code")
    enter(second, code_from(first, "Add another phone"))
    body = second.locator("#account-body")
    expect(body).to_contain_text("This phone was added with a code.")
    expect(second.get_by_label("Recovery code")).to_be_visible()
    assert second.locator("#account .job").evaluate("(job) => job.scrollWidth <= job.clientWidth && job.querySelector('#code').offsetWidth > 120")
    for act_name in ("forget", "recovery", "add-passkey"):
        expect(second.locator(f'[data-act="{act_name}"]')).to_have_count(0)
    later(second)
    expect(second.locator(SAVED)).to_have_count(1)

    # The recovery code, on a phone that's signed in already, opens the rest. The
    # page checking in, as it does each minute, leaves what's been typed alone.
    checked = body.locator("p").first.inner_text()
    second.fill("#code", recovery)
    second.clock.run_for(2 * 60000)
    expect(body.locator("p").first).not_to_have_text(checked)
    expect(second.locator("#code")).to_have_value(recovery)
    expect(second.locator("#code")).to_be_focused()
    act(second, "Use code")
    act(second, "Make a passkey")
    finish_passkey(second)
    expect(second.locator('[data-act="forget"]')).to_have_count(1)
    expect(body).not_to_contain_text("This phone was added with a code.")
    dump = server.dump()
    assert (len(dump["accounts"]), len(dump["passkeys"]), len(dump["sessions"])) == (1, 2, 2)


def test_asks_for_the_passkey_again_after_a_while(phone, server):
    page = phone()
    save(page, TORONTO, MONTREAL)
    sign_up(page)
    first = code_from(page, "Get a recovery code")
    later(page)
    page.evaluate("""() => {
      window.used = 0;
      const get = navigator.credentials.get.bind(navigator.credentials);
      navigator.credentials.get = (options) => { window.used += 1; return get(options); };
    }""")
    second = code_from(page, "Replace your recovery code")
    assert page.evaluate("window.used") == 1
    assert first != second
    third = code_from(page, "Replace your recovery code")  # not again so soon
    assert page.evaluate("window.used") == 1
    assert len(server.dump()["sessions"]) == 1
    new = phone()
    enter(new, second)
    expect(new.locator(NEWS)).to_contain_text("That code isn't right")
    new.fill("#code", third)
    act(new, "Use code")
    expect(new.locator(SAVED)).to_have_count(1)

    later(page)
    act(page, "Delete account")
    act(page, "Yes, delete it for every phone")
    expect(page.locator(NEWS)).to_contain_text("Your account is deleted.")
    assert page.evaluate("window.used") == 2
    assert not server.dump()["accounts"]


def test_wont_mix_up_two_accounts(phone, server):
    first, second = phone(), phone()
    save(first, TORONTO, MONTREAL)
    sign_up(first)
    sign_up(second)
    theirs = code_from(second, "Get a recovery code")
    third = phone()
    enter(third, code_from(first, "Add another phone"))
    expect(third.locator(SAVED)).to_have_count(1)
    third.fill("#code", theirs)
    act(third, "Use code")
    expect(third.locator(NEWS)).to_have_text("That's for another account. Sign out on this phone first to use it.")
    catch_up(third)
    expect(third.locator("#account-body")).to_contain_text("Your trips are saved to your account")
    assert len(server.dump()["items"]) == 1


def test_an_account_of_the_old_kind_says_to_make_a_new_one(phone, server):
    page = phone()
    save(page, TORONTO, MONTREAL)
    page.evaluate("""localStorage.setItem('road-trip-weather:account', '{"token":"old","key":"old","since":3,"sent":{},"gone":{}}')""")
    page.reload()
    expect(page.locator("#kept")).to_have_text("Kept in this browser only.")
    page.click("#account-open")
    expect(page.locator("#account-body")).to_contain_text("Accounts have moved, so yours needs making again.")
    page.click("#account-close")
    sign_up(page)
    assert len(server.dump()["items"]) == 1
    assert '"road-trip-weather:account"' not in stored(page)
