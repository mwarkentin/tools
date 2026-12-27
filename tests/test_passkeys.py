"""The passkeys explainer: its demos run the real sums, so these check they come out right."""

from __future__ import annotations

import re

import pytest
from playwright.sync_api import Page, expect

PHONE = {"width": 375, "height": 740}


@pytest.fixture
def explainer(page: Page, site_url, errors):
    requests: list[str] = []
    page.on("request", lambda request: requests.append(request.url))
    page.set_viewport_size(PHONE)
    page.goto(f"{site_url}/passkeys")
    expect(page.locator("html")).to_have_attribute("data-ready", "")
    loaded = len(requests)
    yield page
    assert requests[loaded:] == [], "it says nothing is sent"
    assert errors == []


def press(page: Page, name: str) -> None:
    page.get_by_role("button", name=name, exact=True).click()


def sign_in(page: Page, start: str) -> str:
    """Goes from being asked to being checked, and gives the note that was stamped."""
    press(page, start)
    note = page.locator("#slip .words").inner_text()
    press(page, "Unlock the phone and stamp it")
    expect(page.locator("#slip .words")).to_have_text(note)
    press(page, "Send it to be checked")
    return note


def test_your_stamp_gets_in_and_a_strangers_does_not(explainer: Page):
    page = explainer
    expect(page.locator("#steps [aria-current]")).to_have_text("Make a passkey")
    press(page, "Make a passkey")
    expect(page.locator("#site-holds")).to_contain_text("A picture of your mark")

    first = sign_in(page, "Sign in")
    expect(page.locator("#site-holds")).to_contain_text("They match")
    second = sign_in(page, "Sign in again")
    expect(page.locator("#site-holds")).to_contain_text("They match")
    assert first != second, "a note is never used twice"

    sign_in(page, "Try as a stranger")
    expect(page.locator("#phone-name")).to_have_text("A stranger’s phone")
    expect(page.locator("#site-holds")).to_contain_text("No match")
    expect(page.locator("#say")).to_contain_text("they stay out")

    press(page, "Start over")
    expect(page.locator("#site-holds")).to_contain_text("Doesn’t know you")


def test_the_walkthrough_works_from_the_keyboard(explainer: Page):
    page = explainer
    page.get_by_role("button", name="Make a passkey", exact=True).focus()
    for said in ["made a stamp", "a note nobody has seen", "The website doesn’t get the stamp", "you’re in"]:
        page.keyboard.press("Enter")
        expect(page.locator("#say")).to_contain_text(said)
    page.get_by_role("button", name="Start over").focus()
    page.keyboard.press("Enter")
    # That button goes, so focus moves to the one that's there instead of being lost.
    expect(page.get_by_role("button", name="Make a passkey", exact=True)).to_be_focused()


def test_every_trick_is_answered(explainer: Page):
    page = explainer
    page.get_by_role("button", name="rnaplebank.example").click()
    expect(page.locator("#quiz-says")).to_contain_text("That’s the copy")
    page.get_by_role("button", name="maplebank.example", exact=True).click()
    expect(page.locator("#quiz-says")).to_contain_text("Right!")

    seen = set()
    for trick in page.locator("#tricks label").all():
        trick.click()
        fake = "fake website" in trick.inner_text()
        expect(page.locator("#quiz")).to_be_visible(visible=fake)
        expect(page.locator("#passkey-verdict")).to_have_text(
            "Depends on their PIN" if "Take their phone" in trick.inner_text() else "You get nothing"
        )
        seen.add((page.locator("#password-why").inner_text(), page.locator("#passkey-why").inner_text()))
    assert len(seen) == 5


def test_trips_reach_the_new_phone_and_the_server_never_sees_them(explainer: Page):
    page = explainer
    boxes = page.locator("[data-box]")
    expect(boxes).to_have_count(2)
    before = boxes.first.text_content()

    page.fill("#a-0", "Zanzibar <b>& back</b>")
    expect(boxes.first).not_to_have_text(before)
    expect(page.locator("#drawers")).not_to_contain_text("Zanzibar")
    press(page, "Try to read them")
    expect(page.locator("#peek-says")).to_contain_text("won’t open")

    press(page, "Sign in with your passkey")
    expect(page.locator("#b-0")).to_have_value("Zanzibar <b>& back</b>")
    expect(page.locator("#b-1")).to_have_value("Lunch at Grandma’s")

    page.fill("#b-1", "Lunch at the lake")
    expect(page.locator("#a-1")).to_have_value("Lunch at the lake")
    expect(page.locator("#box-tools .inside")).to_contain_text("Zanzibar <b>& back</b>: Toronto to Huntsville. Lunch at the lake")


def test_typing_fast_ends_up_the_same_everywhere(explainer: Page):
    page = explainer
    press(page, "Sign in with your passkey")
    page.locator("#a-0").fill("")
    page.locator("#a-0").press_sequentially("Algonquin in the fall")
    expect(page.locator("#b-0")).to_have_value("Algonquin in the fall")
    expect(page.locator("#a-0")).to_have_value("Algonquin in the fall")


def test_each_key_opens_only_its_own_box(explainer: Page):
    page = explainer
    trips, surveyor = page.locator("#box-tools"), page.locator("#box-games")
    expect(trips).to_contain_text("Opens")
    expect(surveyor).to_contain_text("Stays locked")

    page.get_by_label("Letterfield’s key").check()
    expect(surveyor).to_contain_text(re.compile(r"Opens\s*Your surveyor’s number: [0-9a-f]{12}…"))
    expect(trips).to_contain_text("Stays locked")
    expect(trips).not_to_contain_text("Cottage")

    page.get_by_label("No key, like the server").check()
    expect(trips).to_contain_text("Stays locked")
    expect(surveyor).to_contain_text("Stays locked")
