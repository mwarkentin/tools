"""Runs the saved trips Worker's unit tests (trips/test/) with Node."""

from __future__ import annotations

import os
import shutil
import subprocess

import pytest

from common import ROOT

TRIPS = ROOT / "trips"


def test_trips_worker():
    npm = shutil.which("npm")
    if not npm:
        if os.environ.get("CI"):
            pytest.fail("CI needs Node for the Worker's tests")
        pytest.skip("Node isn't installed")
    if not (TRIPS / "node_modules").is_dir():
        subprocess.run([npm, "ci", "--ignore-scripts", "--no-audit", "--no-fund"], cwd=TRIPS, check=True, capture_output=True)
    result = subprocess.run([npm, "test"], cwd=TRIPS, capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr
