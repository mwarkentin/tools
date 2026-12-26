"""Drives passkey-test.html with Chromium's stand-in for a phone's passkeys."""

from __future__ import annotations

import re

import pytest
from playwright.sync_api import Page, expect

RESULTS = "#results li"


@pytest.fixture
def phone(page: Page, site_url):
    """A passkey store, on localhost since passkeys need a name rather than an IP address."""
    session = page.context.new_cdp_session(page)
    session.send("WebAuthn.enable")
    session.send("WebAuthn.addVirtualAuthenticator", {"options": {
        "protocol": "ctap2", "ctap2Version": "ctap2_1", "transport": "internal", "hasResidentKey": True,
        "hasUserVerification": True, "hasPrf": True, "isUserVerified": True, "automaticPresenceSimulation": True,
    }})
    page.goto(site_url.replace("127.0.0.1", "localhost") + "/passkey-test")
    return page


def test_creates_a_passkey_and_signs_in(phone: Page):
    expect(phone.locator("#where")).to_have_text("Opened in a browser.")
    phone.click("#create")
    expect(phone.locator(RESULTS)).to_have_text([re.compile(r"✓ Create: worked\s*Account \w{4}\. Browser, .* took [\d.]+ s\.")])
    account = re.search(r"Account \w{4}", phone.locator(RESULTS).inner_text())[0]

    for count in (2, 3, 4):  # the signature's numbers vary in length
        phone.click("#sign-in")
        expect(phone.locator(RESULTS)).to_have_count(count)
        expect(phone.locator(RESULTS).first).to_contain_text("Sign in: worked")
        expect(phone.locator(RESULTS).first).to_contain_text(f"{account}. Its signature is right.")


def test_signs_in_where_the_passkey_was_not_made(phone: Page):
    """As the Home Screen would, with storage of its own."""
    phone.click("#create")
    expect(phone.locator(RESULTS)).to_have_count(1)
    phone.evaluate("localStorage.clear()")
    phone.reload()
    phone.click("#sign-in")
    expect(phone.locator(RESULTS)).to_contain_text("Made somewhere else")


def test_notes_each_opening_and_try(phone: Page):
    phone.click("#create")
    expect(phone.locator(RESULTS)).to_contain_text("Browser, opening 1, try 1, ")
    phone.click("#sign-in")
    expect(phone.locator(RESULTS).first).to_contain_text(re.compile(r"opening 1, try 2, \d+ s after the last, "))
    phone.click("#reload")
    phone.wait_for_function("performance.getEntriesByType('navigation')[0].type === 'reload'")
    phone.click("#sign-in")
    expect(phone.locator(RESULTS).first).to_contain_text("opening 2 (reloaded), try 1, ")


def test_gets_the_same_encryption_key_each_time(phone: Page):
    phone.click("#create")
    for count in (2, 3):
        phone.click("#key")
        expect(phone.locator(RESULTS)).to_have_count(count)
    first, second = (re.search(r"Key ([0-9a-f]{4})\.", phone.locator(RESULTS).nth(i).inner_text())[1] for i in (0, 1))
    assert first == second


def test_says_what_went_wrong(phone: Page):
    phone.evaluate("() => { navigator.credentials.get = () => Promise.reject(new DOMException('Not allowed', 'NotAllowedError')); }")
    phone.click("#sign-in")
    expect(phone.locator(RESULTS)).to_contain_text("✗ Sign in: failedNotAllowedError: Not allowed Browser")
    expect(phone.locator("#sign-in")).to_be_enabled()
    phone.reload()
    expect(phone.locator(RESULTS)).to_have_count(1)
    phone.click("#clear")
    expect(phone.locator("#none")).to_be_visible()
