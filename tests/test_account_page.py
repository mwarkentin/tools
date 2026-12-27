"""Drives the account page (accounts/page/) with its real Worker, run by Node, and
Chromium's stand-in for a phone's passkeys. Accounts are made in Road trip weather,
as people would."""

from __future__ import annotations

import json
import re

import pytest
from playwright.sync_api import Page, expect

from test_road_trip_weather import MONTREAL, TORONTO
from test_road_trip_weather_account import catch_up, code_from, phone, save, server, sign_up  # noqa: F401 (two are fixtures)

ONCE_MORE = "It’s been a while, so use your passkey again to carry on."


def press(page: Page, name: str, **more) -> None:
    page.get_by_role("button", name=name, exact=True, **more).click()


def section(page: Page, title: str):
    return page.locator("section", has=page.get_by_role("heading", name=title, exact=True))


@pytest.fixture
def center(phone, server):  # noqa: F811
    """A phone with an account and a trip in it, signed in on the account page."""
    page = phone()
    save(page, TORONTO, MONTREAL)
    sign_up(page)
    page.weather = page.url
    page.center = server.url.replace("127.0.0.1", "localhost") + "/"
    page.goto("about:blank")
    page.wrong = []
    page.on("console", lambda message: page.wrong.append(message.text) if message.type == "error" else None)
    page.on("pageerror", lambda error: page.wrong.append(str(error)))
    page.goto(page.center)
    press(page, "Sign in with your passkey")
    expect(section(page, "Passkeys")).to_be_visible()
    return page


def add_passkey(page: Page) -> None:
    """In another app: Chromium's stand-in is one app, which won't hold two for an account."""
    session = page.context.new_cdp_session(page)
    session.send("WebAuthn.enable")
    session.send("WebAuthn.addVirtualAuthenticator", {"options": {
        "protocol": "ctap2", "ctap2Version": "ctap2_1", "transport": "usb", "hasResidentKey": True,
        "hasUserVerification": True, "hasPrf": True, "isUserVerified": True, "automaticPresenceSimulation": True,
    }})
    press(page, "Add a passkey")
    done = page.locator("#say").get_by_text(re.compile("One more step|Passkey added"))
    expect(done).to_be_visible()
    if page.get_by_role("button", name="Finish adding it").count():
        press(page, "Finish adding it")
    expect(page.locator("#say")).to_have_text("Passkey added. It signs in to this account from now on.")


def test_shows_what_the_account_has(center):
    page = center
    expect(section(page, "Passkeys").locator("li")).to_have_count(1)
    expect(section(page, "Passkeys")).to_contain_text("You signed in here with this one.")
    expect(section(page, "Passkeys").get_by_role("button", name=re.compile("^Remove"))).to_have_count(0)  # the only one
    expect(section(page, "Recovery code")).to_contain_text("You don’t have one.")
    expect(section(page, "Where you’re signed in").locator("li")).to_contain_text(["Tools"])
    expect(section(page, "What’s kept").locator("li")).to_contain_text(["Road trip weather1 item, last changed"])
    assert page.evaluate("document.documentElement.scrollWidth") <= 375
    assert page.evaluate("[...document.querySelectorAll('button')].every((one) => one.offsetHeight >= 44)")
    assert page.wrong == []


def test_keeps_nothing_in_the_browser(center, server):  # noqa: F811
    page = center
    press(page, "Get a recovery code")
    code = page.locator("output").inner_text()
    kept = page.evaluate("async () => JSON.stringify([{ ...localStorage }, { ...sessionStorage }, document.cookie, await indexedDB.databases(), await caches.keys()])")
    assert json.loads(kept) == [{}, {}, "", [], []]
    # Leaving ends its session, and coming back asks for the passkey again.
    assert [row["site"] for row in server.dump()["sessions"]].count("account") == 1
    page.goto(page.weather)
    for _ in range(50):
        if "account" not in [row["site"] for row in server.dump()["sessions"]]:
            break
        page.wait_for_timeout(50)
    assert [row["site"] for row in server.dump()["sessions"]] == ["tools"]
    page.go_back()
    expect(page.get_by_role("button", name="Sign in with your passkey")).to_be_visible()
    expect(page.locator("output")).to_have_count(0)
    assert code.replace("-", "") not in json.dumps(server.dump())


def test_sends_nothing_that_opens_the_account(center, server):  # noqa: F811
    page = center
    press(page, "Done")
    page.evaluate("""() => {
      window.opened = [];
      const decrypt = crypto.subtle.decrypt.bind(crypto.subtle);
      crypto.subtle.decrypt = async (...asked) => {
        const plain = await decrypt(...asked);
        window.opened.push(btoa(String.fromCharCode(...new Uint8Array(plain))).replace(/\\+/g, '-').replace(/\\//g, '_').replace(/=+$/, ''));
        return plain;
      };
    }""")
    sent = []
    page.on("request", lambda request: sent.append(request.post_data or "") if "/v1/" in request.url else None)
    press(page, "Sign in with your passkey")
    press(page, "Get a recovery code")
    code = page.locator("output").inner_text()
    press(page, "I’ve saved it")
    add_passkey(page)
    [key] = page.evaluate("window.opened")  # the account's own
    assert len(key) == 43 and len(sent) >= 6
    for secret in (key, code, code.replace("-", ""), "prf"):
        assert not [body for body in sent if secret in body]


def test_only_its_own_files_can_run(center):
    page = center
    page.evaluate("""() => {
      window.stopped = [];
      addEventListener('securitypolicyviolation', (event) => stopped.push(event.effectiveDirective));
      const inline = document.createElement('div');
      try { inline.innerHTML = '<b>x</b>'; } catch { stopped.push('markup'); }
      const script = document.createElement('script');
      try { script.src = 'https://cdn.jsdelivr.net/npm/x.js'; document.head.append(script); } catch { stopped.push('script'); }
      return fetch('https://example.com/').catch(() => stopped.push('fetch'));
    }""")
    stopped = page.evaluate("stopped")
    assert {"markup", "script", "fetch"} <= set(stopped)


def test_a_recovery_code_gets_back_in_without_a_passkey(center, phone):  # noqa: F811
    page = center
    press(page, "Get a recovery code")
    first = page.locator("output").inner_text()
    assert re.fullmatch(r"([A-HJKMNP-Z2-9]{4}-){4}[A-HJKMNP-Z2-9]{4}", first)
    expect(section(page, "Passkeys")).to_have_count(0)  # nothing else to press that could lose it
    press(page, "Copy code")
    expect(page.locator("#say")).to_have_text("Copied.")
    assert page.evaluate("navigator.clipboard.readText()") == first
    press(page, "I’ve saved it")
    expect(section(page, "Recovery code")).to_contain_text("You made one today.")
    press(page, "Replace it")
    code = page.locator("output").inner_text()
    press(page, "I’ve saved it")

    new = phone()
    new.goto(page.center)
    press(new, "Use your recovery code")
    expect(new.get_by_label("Your recovery code")).to_be_focused()
    new.keyboard.type("ABCD-EFGH")
    new.keyboard.press("Enter")
    expect(new.locator("#wrong")).to_have_text("A recovery code has 20 letters and numbers. That’s 8.")
    expect(new.get_by_label("Your recovery code")).to_have_value("ABCD-EFGH")
    new.get_by_label("Your recovery code").fill(first)
    press(new, "Open your account")
    expect(new.locator("#wrong")).to_contain_text("That isn’t a recovery code for any account here.")
    new.get_by_label("Your recovery code").fill(code.lower().replace("-", " "))
    press(new, "Open your account")
    expect(section(new, "Passkeys").locator("li")).to_have_count(1)
    # With the old passkey lost, a new one takes its place.
    add_passkey(new)
    section(new, "Passkeys").get_by_role("button", name=re.compile("^Remove")).first.click()
    press(new, "Remove it")
    expect(section(new, "Passkeys").locator("li")).to_have_count(1)
    press(new, "Done")
    press(new, "Sign in with your passkey")
    expect(section(new, "Passkeys")).to_contain_text("You signed in here with this one.")

    press(page, "Done")
    press(page, "Sign in with your passkey")
    expect(page.locator("#wrong")).to_contain_text("No account has that passkey.")


def test_a_passkey_added_here_opens_the_trips(center):
    page = center
    add_passkey(page)
    expect(section(page, "Passkeys").locator("li")).to_have_count(2)
    expect(section(page, "Passkeys").get_by_role("button", name=re.compile("^Remove"))).to_have_count(2)
    # The first is removed, so it's the new one that signs in, here and in the tool.
    section(page, "Passkeys").locator("li", has_text="You signed in here").get_by_role("button").click()
    expect(page.get_by_role("button", name="Keep it")).to_be_focused()
    press(page, "Remove it")
    expect(page.locator("#say")).to_contain_text("Passkey removed.")
    expect(page.locator("#say")).to_be_focused()
    page.goto(page.weather)
    page.evaluate("localStorage.clear()")
    page.goto("about:blank")
    page.goto(f"{page.home}/road-trip-weather")
    page.click("#account-open")
    page.locator("#account").get_by_role("button", name="Sign in", exact=True).click()
    expect(page.locator("#account-body")).to_contain_text("Your trips are saved to your account")
    expect(page.locator("#trips .trip")).to_have_count(1)


def test_signs_out_a_lost_phone(center, phone):  # noqa: F811
    page, lost = center, phone()
    weather = page.context.new_page()
    weather.goto(page.weather)
    weather.click("#account-open")
    code = code_from(weather, "Add another phone")
    weather.close()
    lost.click("#account-open")
    lost.fill("#code", code)
    lost.press("#code", "Enter")
    expect(lost.locator("#trips .trip")).to_have_count(1)

    press(page, "Done")
    press(page, "Sign in with your passkey")
    where = section(page, "Where you’re signed in")
    expect(where.locator("li")).to_have_count(2)
    press(page, "Sign out everywhere")
    press(page, "Stay signed in")
    expect(where.locator("li")).to_have_count(2)
    press(page, "Sign out everywhere")
    page.locator(".ask").get_by_role("button", name="Sign out everywhere").click()
    expect(where).to_contain_text("Nowhere but this page.")
    catch_up(lost)
    expect(lost.locator("#account-news")).to_have_text("You've been signed out on this phone. Trips saved here are still here.")
    expect(lost.locator("#trips .trip")).to_have_count(1)


def test_signs_out_one_device(center, server):  # noqa: F811
    page = center
    section(page, "Where you’re signed in").get_by_role("button", name=re.compile("^Sign out Tools")).click()
    expect(section(page, "Where you’re signed in")).to_contain_text("Nowhere but this page.")
    assert [row["site"] for row in server.dump()["sessions"]] == ["account"]


def test_forgets_you_after_ten_minutes_but_not_a_code_being_shown(center):
    page = center
    press(page, "Get a recovery code")
    page.clock.run_for(11 * 60000)
    expect(page.locator("output")).to_be_visible()
    press(page, "I’ve saved it")
    page.clock.run_for(6000)
    expect(page.locator("#say")).to_have_text(ONCE_MORE)
    expect(page.locator("section li")).to_have_count(0)
    press(page, "Sign in with your passkey")
    expect(section(page, "Recovery code")).to_contain_text("You made one today.")


def test_deletes_the_account(center, server):  # noqa: F811
    page = center
    press(page, "Delete account")
    press(page, "Keep it")
    assert server.dump()["accounts"]
    press(page, "Delete account")
    press(page, "Delete my account")
    expect(page.locator("#say")).to_contain_text("Your account is deleted.")
    assert not any(server.dump()[table] for table in ("accounts", "passkeys", "sessions", "codes", "items"))
    expect(page.get_by_role("button", name="Sign in with your passkey")).to_be_visible()


def test_says_what_went_wrong(center, server):  # noqa: F811
    page = center
    page.evaluate("() => { navigator.credentials.create = () => Promise.reject(new DOMException('', 'NotAllowedError')); }")
    press(page, "Add a passkey")
    expect(page.locator("#wrong")).to_contain_text("The passkey wasn’t used.")
    expect(page.locator("#wrong")).to_be_focused()
    page.context.route("**/v1/**", lambda route: route.abort())
    press(page, "Get a recovery code")
    expect(page.locator("#wrong")).to_contain_text("Couldn’t reach your account.")
    expect(page.locator("output")).to_have_count(0)


def test_road_trip_weather_links_here(center):
    page = center
    page.goto(page.weather)
    page.click("#account-open")
    expect(page.locator("#account").get_by_role("link", name="Manage your account")).to_have_attribute("href", "https://account.michaelwarkentin.com/")


def test_works_in_the_dark_and_without_passkeys(center, phone):  # noqa: F811
    page = phone()
    page.add_init_script("delete window.PublicKeyCredential")
    page.goto(center.center)
    expect(page.get_by_role("button", name="Sign in with your passkey")).to_have_count(0)
    expect(page.get_by_role("button", name="Use your recovery code")).to_be_visible()
    center.emulate_media(color_scheme="dark")
    assert center.evaluate("getComputedStyle(document.body).backgroundColor") == "rgb(15, 20, 32)"
