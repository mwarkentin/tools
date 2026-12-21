"""Runs the road reports Worker's unit tests (reports/worker.test.js) with Node."""

from __future__ import annotations

import os
import shutil
import subprocess

import pytest

from common import ROOT


def test_road_reports_worker():
    node = shutil.which("node")
    if not node:
        if os.environ.get("CI"):
            pytest.fail("CI needs Node for the Worker's tests")
        pytest.skip("Node isn't installed")
    result = subprocess.run([node, "--test", "reports/worker.test.js"], cwd=ROOT, capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr
