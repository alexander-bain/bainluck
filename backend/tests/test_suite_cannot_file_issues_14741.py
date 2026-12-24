"""#14741: running the tests can never file a public alarm.

One calibration test runs the real publishing code on made-up numbers, and that code
files a GitHub issue when it refuses a result. On a machine that holds a GitHub token
it did just that, again and again: the alarm looked like production and was a test run.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from app.tasks import bug_report_github

BACKEND = Path(__file__).resolve().parents[1]

#: What a test run does on such a machine: pytest loads `conftest.py`, then a test
#: reaches the filing code. Every request is refused and written down.
_A_TEST_RUN_ON_A_MACHINE_WITH_A_TOKEN = """
import json
import httpx

asked = []

def refuse(self, request, **_kwargs):
    asked.append(f"{request.method} {request.url.host}")
    raise httpx.ConnectError("no network here", request=request)

httpx.Client.send = refuse

import tests.conftest
from app.tasks import bug_report_github, sentinel_filing

outcome = sentinel_filing.reconcile_issue(
    red=True, fingerprint="made-up", marker_key="made-up",
    labels=[], title="Made up", body="Made up",
)
print(json.dumps([bug_report_github.GITHUB_TOKEN, outcome["action"], asked]))
"""


def test_a_test_run_on_a_machine_with_a_token_asks_github_for_nothing():
    run = subprocess.run(
        [sys.executable, "-c", _A_TEST_RUN_ON_A_MACHINE_WITH_A_TOKEN],
        cwd=BACKEND,
        env={**os.environ, "GITHUB_TOKEN": "planted-not-a-real-token"},
        capture_output=True,
        text=True,
        timeout=240,
        check=False,
    )
    assert run.returncode == 0, run.stderr[-2000:]
    token, action, asked = json.loads(run.stdout.strip().splitlines()[-1])
    assert (token, action, asked) == ("", "skipped_no_token", [])


def test_every_test_starts_without_a_token():
    assert os.environ["GITHUB_TOKEN"] == ""
    assert bug_report_github.GITHUB_TOKEN == ""
