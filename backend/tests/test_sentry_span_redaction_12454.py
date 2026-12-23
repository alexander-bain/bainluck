"""#12454: a credential in a URL's query string never reaches Sentry's traces.

The SDK's HTTP integrations store the whole query string on the request's span
and breadcrumb. StatPal (``access_key``), The Odds API (``apiKey``) and
DataGolf (``key``) all authenticate there. Every value here is made up.
"""

import json
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1]

# A real SDK and a real httpx request, in a child process so that this test
# run's global Sentry state is left alone. Nothing leaves the machine: the
# transport is a list and httpx answers from a mock.
CHILD = textwrap.dedent("""
    import json, httpx, sentry_sdk
    from app.utils.sentry_filter import redact_breadcrumb, redact_transaction

    sent = []

    class Keep(sentry_sdk.transport.Transport):
        def capture_envelope(self, envelope):
            kept = ("event", "transaction")
            sent.extend(i.payload.json for i in envelope.items if i.type in kept)

    sentry_sdk.init(
        dsn="https://public@example.invalid/1",
        transport=Keep(),
        traces_sample_rate=1.0,
        before_send_transaction=redact_transaction,
        before_breadcrumb=redact_breadcrumb,
    )
    client = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200)))
    with sentry_sdk.start_transaction(name="poll"):
        client.get("https://statpal.io/s?access_key=fakestatpal&season=2026")
        client.get("https://api.the-odds-api.com/o?regions=us&apiKey=fakeodds")
        client.get("https://feeds.datagolf.com/p?key=fakegolf")
        sentry_sdk.capture_message("boom")
    print(json.dumps(sent))
    """)


def test_no_credential_leaves_on_a_span_or_a_breadcrumb():
    done = subprocess.run(
        [sys.executable, "-c", CHILD],
        cwd=BACKEND,
        capture_output=True,
        text=True,
        timeout=60,
        check=True,
    )
    sent = json.loads(done.stdout.strip().splitlines()[-1])
    assert sorted(e.get("type", "error") for e in sent) == ["error", "transaction"]

    text = json.dumps(sent)
    for value in ("fakestatpal", "fakeodds", "fakegolf"):
        assert value not in text

    transaction = next(e for e in sent if e.get("type") == "transaction")
    queries = [s["data"]["http.query"] for s in transaction["spans"]]
    assert queries == ["access_key=***&season=2026", "regions=us&apiKey=***", "key=***"]


def test_descriptions_and_full_urls_are_redacted():
    from app.utils.sentry_filter import redact_transaction

    url = "https://example.invalid/p?key=fakegolf"
    event = {
        "spans": [{"description": f"GET {url}", "data": {"url": url}}, {"data": None}]
    }
    spans = redact_transaction(event, {})["spans"]
    assert "fakegolf" not in json.dumps(spans)
    assert spans[0]["description"] == "GET https://example.invalid/p?key=***"


@pytest.mark.parametrize("path", ["app/main.py", "app/tasks/__init__.py"])
def test_both_inits_wire_the_hooks(path):
    source = (BACKEND / path).read_text()
    assert "before_send_transaction=redact_transaction," in source
    assert "before_breadcrumb=redact_breadcrumb," in source
