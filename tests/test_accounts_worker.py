"""Runs the accounts Worker's unit tests (accounts/test/) with Node, and checks
its settings against its key code."""

from __future__ import annotations

import os
import shutil
import subprocess
import tomllib

import pytest

from common import ROOT

ACCOUNTS = ROOT / "accounts"


def test_accounts_worker():
    npm = shutil.which("npm")
    if not npm:
        if os.environ.get("CI"):
            pytest.fail("CI needs Node for the Worker's tests")
        pytest.skip("Node isn't installed")
    if not (ACCOUNTS / "node_modules").is_dir():
        subprocess.run([npm, "ci", "--ignore-scripts", "--no-audit", "--no-fund"], cwd=ACCOUNTS, check=True, capture_output=True)
    result = subprocess.run([npm, "test"], cwd=ACCOUNTS, capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr


def test_previews_never_share_with_the_real_one():
    real = tomllib.loads((ACCOUNTS / "wrangler.toml").read_text())
    preview = tomllib.loads((ACCOUNTS / "wrangler.preview.toml").read_text())
    previews = preview["previews"]
    assert preview["d1_databases"] == previews["d1_databases"]
    assert previews["d1_databases"][0]["database_name"] != real["d1_databases"][0]["database_name"]
    assert previews["ratelimits"][0]["namespace_id"] != real["ratelimits"][0]["namespace_id"]
    assert "routes" not in real and real["observability"]["logs"]["invocation_logs"] is False
    assert preview["observability"]["logs"]["invocation_logs"] is False

    # A site's name is part of its key, so these are for good, and the same in both.
    def sites(settings):
        return [tuple(entry.split("=")) for entry in settings["SITES"].split(",")]

    names = ["tools", "games", "account"]
    assert sites(real["vars"]) == [(name, f"https://{name}.michaelwarkentin.com") for name in names]
    assert {name for name, _ in sites(previews["vars"])} == set(names)
    assert all(origin.endswith("-preview.mwarkentin.workers.dev") for _, origin in sites(previews["vars"]))
    assert real["assets"] == preview["assets"]
    assert (real["vars"]["RP_ID"], previews["vars"]["RP_ID"]) == ("michaelwarkentin.com", "mwarkentin.workers.dev")


def test_the_account_page_has_the_same_keys():
    # Its folder is all that's served, so it can't import the one outside.
    assert (ACCOUNTS / "page/keys.js").read_text() == (ACCOUNTS / "keys.js").read_text()


@pytest.mark.parametrize("filename", ["road-trip-weather.html", "passkeys.html"])
def test_pages_make_the_same_keys(filename):
    """A page's copy that differed would lock people out, or, in the explainer, explain something else."""
    keys = (ACCOUNTS / "keys.js").read_text()
    page = (ROOT / filename).read_text()
    copied = page.split("// BEGIN KEYS")[1].split("\n", 1)[1].split("// END KEYS")[0]
    assert copied.strip() == keys[keys.index("const bytes =") :].replace("export ", "").strip()
