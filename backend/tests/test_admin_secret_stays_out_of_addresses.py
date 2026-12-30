"""The admin secret goes in the request header, never in an address.

An address is kept: in shell history, in the server's log and in error reports.
The server refuses ``?secret=``, so a script that sends it leaks the secret and
gets a 403, and a note that recommends it leads somebody to do the same. The
website has the same guard in
``frontend/__tests__/lib/adminSecretStaysOutOfAddresses.test.ts``.
"""

import ast
import re
from pathlib import Path

import httpx
import pytest

from scripts import audit_feed_quality, upload_external_curator_ground_truth

REPO = Path(__file__).resolve().parents[2]
SECRET = "made-up-admin-secret"


@pytest.fixture
def requests(monkeypatch):
    """Answers as the server does: the header opens the door, the address never."""
    seen = []

    def answer(request):
        seen.append(request)
        if request.headers.get("authorization") != f"Bearer {SECRET}":
            return httpx.Response(403, json={"detail": "Admin access required"})
        return httpx.Response(200, json={"rows": [{"market_id": 7}], "imported": 1})

    client = httpx.Client(transport=httpx.MockTransport(answer))
    monkeypatch.setattr(httpx, "get", client.get)
    monkeypatch.setattr(httpx, "post", client.post)
    monkeypatch.setenv("ADMIN_TOKEN", SECRET)
    return seen


def test_the_feed_audit_reads_the_labels(requests):
    report = audit_feed_quality._load_gold_set_labels("https://a.invalid/api/feed")
    assert report["loaded"] and report["rows"] == [{"market_id": 7}]
    (request,) = requests
    assert request.url.path == "/api/admin/ranking-judgments/eval-export"
    assert dict(request.url.params) == {"days": "90", "limit": "10000"}


def test_the_curator_upload_is_accepted(requests):
    answer = upload_external_curator_ground_truth.upload_rows(
        [{"name": "a made-up market"}], api_url="https://a.invalid/", admin_token=SECRET
    )
    assert answer["imported"] == 1
    (request,) = requests
    assert not request.url.query


#: ``?secret=`` with a value after it, or offered as a choice. A sentence that says
#: the old form is gone has neither.
WRITTEN = re.compile(r"[?&](?:admin_)?secret=[\w.$]|\bor `*\?secret=")
FOLDERS = ("backend/app", "backend/scripts", "tools", "scripts", "docs", ".github")
SUFFIXES = {".py", ".sh", ".yml", ".md", ".js", ".cjs", ".mjs", ".ts"}


def _sent_as_a_parameter(source):
    """Lines where a call passes the secret in ``params=``."""
    for node in ast.walk(ast.parse(source)):
        for keyword in getattr(node, "keywords", []):
            if keyword.arg == "params" and isinstance(keyword.value, ast.Dict):
                keys = {getattr(key, "value", None) for key in keyword.value.keys}
                if keys & {"secret", "admin_secret", "admin_token"}:
                    yield node.lineno


def test_nothing_sends_or_recommends_the_secret_in_an_address():
    found, read = [], 0
    for folder in (*FOLDERS, ".claude/commands"):
        for path in (REPO / folder).rglob("*"):
            if path.suffix not in SUFFIXES or "archive" in path.parts:
                continue
            read += 1
            text = path.read_text(encoding="utf-8", errors="replace")
            if "secret" not in text:
                continue
            lines = {
                number
                for number, line in enumerate(text.splitlines(), start=1)
                if WRITTEN.search(line)
            }
            if path.suffix == ".py" and "params=" in text:
                lines.update(_sent_as_a_parameter(text))
            found += [f"{path.relative_to(REPO)}:{number}" for number in sorted(lines)]
    assert read > 1000
    assert not found, "Use `Authorization: Bearer ...`: " + ", ".join(sorted(found))


@pytest.mark.parametrize(
    "line, wrong",
    [
        ("curl 'https://a.invalid/x?secret=$ADMIN_TOKEN'", True),
        ("Pass ?dry_run=false&secret=ADMIN_TOKEN to execute.", True),
        ("`/api/feed?debug=true&secret=...`", True),
        ("Auth: Bearer $ADMIN_TOKEN (or ?secret=).", True),
        ("There is no `?secret=` form.", False),
        ("the old ?secret= query was removed", False),
    ],
)
def test_the_scan_tells_the_old_form_from_a_sentence_about_it(line, wrong):
    assert bool(WRITTEN.search(line)) is wrong


def test_the_scan_sees_a_parameter():
    assert list(_sent_as_a_parameter("get(u, params={'secret': s})")) == [1]
    assert not list(_sent_as_a_parameter("get(u, params={'days': 1})"))
