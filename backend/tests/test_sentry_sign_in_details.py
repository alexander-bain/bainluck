"""What a person signs in with never reaches the error reporter.

A sign-in hands the server Google's or Apple's tokens and the person's name,
email and account ids. The SDK attaches request bodies and every frame's local
values unless it is told not to, and an error message or a log line can quote
the account. Every value here is made up.
"""

import ast
import json
import re
import subprocess
import sys
import textwrap
import time
from collections import Counter
from pathlib import Path

import pytest

from app.utils import sentry_filter
from app.utils.sentry_filter import SentryVolumeFilter

BACKEND = Path(__file__).resolve().parents[1]


def _token(owner):
    return f"eyJhbGciOiJub25lIn0.made-up-{owner}.signature"


MADE_UP = {
    "google_id_token": _token("google"),
    "google_access_token": "made-up-google-access-token",
    "apple_id_token": _token("apple"),
    "apple_code": "made-up-apple-code",
    "apple_deletion_code": "made-up-deletion-code",
    "apple_refresh_token": "made-up-refresh-token",
    "own_token": _token("bearer"),
    "first_name": "Zebediah",
    "last_name": "Quillfeather",
    "email": "zeb.quillfeather@example.com",
    "uid": "madeUpFirebaseUid",
    "apple_sub": "001234.madeup.0099",
}

# The real app with the real settings of both processes that start the reporter,
# in a child process so that this test run's global Sentry state is left alone.
# Nothing leaves the machine: the transport is a list.
CHILD = textwrap.dedent("""
    import asyncio, json, logging, os, sys, types
    import httpx, redis.asyncio, sentry_sdk
    from cryptography.fernet import Fernet

    ME = json.load(sys.stdin)
    os.environ["SENTRY_DSN"] = "https://public@example.invalid/1"
    os.environ["REDIS_URL"] = "redis://redis.invalid:6379/0"
    os.environ["APPLE_SERVICES_ID"] = "ours"
    os.environ["APPLE_GRANT_ENCRYPTION_KEY"] = Fernet.generate_key().decode()

    sent, settings, real_init = [], {}, sentry_sdk.init

    async def one(*args, **kwargs):
        return 1

    redis.asyncio.Redis.execute_command = one  # answers, and the SDK records it

    class Keep(sentry_sdk.transport.Transport):
        def capture_envelope(self, envelope):
            kept = ("event", "transaction")
            sent.extend(i.payload.json for i in envelope.items if i.type in kept)

    def init(**options):
        settings[sys._getframe(1).f_globals["__name__"]] = options
        start(options)

    def start(options):
        real_init(**{**options, "traces_sample_rate": 1.0, "transport": Keep()})

    sentry_sdk.init = init
    import app.main, app.tasks
    from sqlalchemy.exc import IntegrityError
    from app.dependencies import auth as who
    from app.routes import auth
    from app.services import apple_account_grant, get_db, get_db_rw
    from app.utils import rate_limit, sentry_filter

    sentry_filter._SignatureThrottle.allow = lambda *a, **k: True  # repeats too
    logging.getLogger().setLevel(logging.INFO)  # as on the server
    NAME = ME["first_name"] + " " + ME["last_name"]
    CLAIMS = {"uid": ME["uid"], "email": ME["email"], "name": NAME,
              "sub": ME["apple_sub"], "email_verified": True, "aud": "ours"}

    async def refuse(*args, **kwargs):
        raise IntegrityError(
            "INSERT INTO users (firebase_uid, email, display_name) VALUES ($1, $2, $3)",
            (ME["uid"], ME["email"], NAME),
            Exception('null value in column "id" of relation "users" violates not-null'
                      f" constraint\\nDETAIL:  Failing row contains (null, {ME['uid']},"
                      f" {ME['email']}, {NAME})."),
        )

    async def refusing():
        yield types.SimpleNamespace(execute=refuse, get=refuse, scalar=refuse)

    web = app.main.app
    web.dependency_overrides.update({get_db: refusing, get_db_rw: refusing})
    auth.verify_id_token = who.verify_id_token = lambda *a, **k: dict(CLAIMS)
    auth.verify_apple_id_token = lambda *a, **k: dict(CLAIMS)
    auth._google_audience_ok = lambda *a: True
    rate_limit._resolve_trusted_uid = lambda token: ME["uid"]
    apple_account_grant._client_secret = lambda *a: "made-up"
    browser = httpx.AsyncClient(
        transport=httpx.ASGITransport(web, raise_app_exceptions=False),
        base_url="http://bainluck.invalid",
    )
    real_client = httpx.AsyncClient

    def answers(request):
        if "apple" in request.url.host:
            raise httpx.ConnectError("Apple is unreachable")
        return httpx.Response(200, json=CLAIMS)

    httpx.AsyncClient = lambda *a, **k: real_client(transport=httpx.MockTransport(answers))

    async def sign_in(path, body, uid=ME["uid"], method="POST"):
        auth.get_or_create_firebase_user = lambda *a: uid
        auth.create_custom_token = lambda *a: None if path.endswith("access-token") else "x"
        own = {"Authorization": "Bearer " + ME["own_token"]} if "/me" in path else {}
        answer = await browser.request(method, "/api/auth" + path, json=body, headers=own)
        assert answer.status_code == 500, (path, answer.status_code, answer.text)

    async def at_apple(work):
        with sentry_sdk.isolation_scope():
            try:
                await work
            except Exception as exc:
                sentry_sdk.capture_exception(exc)

    async def everything():
        await sign_in("/google", {"id_token": ME["google_id_token"]})
        await sign_in("/apple", {"id_token": ME["apple_id_token"],
                                 "authorization_code": ME["apple_code"],
                                 "first_name": ME["first_name"], "last_name": ME["last_name"]})
        google = {"access_token": ME["google_access_token"]}
        await sign_in("/google-access-token", google)
        await sign_in("/google-access-token", google, uid=None)
        await sign_in("/me", None, method="GET")
        await sign_in("/me/deletion", {"authorization_code": ME["apple_deletion_code"]})
        await at_apple(apple_account_grant.capture(
            ME["apple_code"], "ours", subject=ME["apple_sub"], email=ME["email"]))
        grant = json.dumps(["ours", ME["apple_refresh_token"]]).encode()
        await at_apple(apple_account_grant.revoke(
            apple_account_grant._cipher().encrypt(grant).decode()))

    async def each_process():
        reports = {}
        for process, options in settings.items():
            start(options)
            await everything()
            sentry_sdk.flush()
            reports[process] = sent[:]
            sent.clear()
        print(json.dumps(reports))

    asyncio.run(each_process())
    """)


@pytest.fixture(scope="module")
def reports():
    done = subprocess.run(
        [sys.executable, "-c", CHILD],
        cwd=BACKEND,
        input=json.dumps(MADE_UP),
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    )
    assert done.returncode == 0, done.stderr[-3000:]
    return json.loads(done.stdout.strip().splitlines()[-1])


def _where(node, value, path=""):
    """Every place in a report that still holds ``value``."""
    if isinstance(node, dict):
        return {p for k, v in node.items() for p in _where(v, value, f"{path}.{k}")}
    if isinstance(node, list):
        return {p for v in node for p in _where(v, value, f"{path}[]")}
    return {path} if isinstance(node, str) and value in node else set()


@pytest.mark.parametrize("detail", MADE_UP)
@pytest.mark.parametrize("process", ["app.main", "app.tasks"])
def test_no_report_keeps_what_a_person_signed_in_with(reports, process, detail):
    assert _where(reports[process], MADE_UP[detail]) == set()


@pytest.mark.parametrize("process", ["app.main", "app.tasks"])
def test_a_report_still_says_what_broke_and_where(reports, process):
    errors = [r for r in reports[process] if "exception" in r]
    google = next(r for r in errors if r["request"]["url"].endswith("/auth/google"))
    assert google["request"]["method"] == "POST"
    broke = google["exception"]["values"][-1]
    assert broke["type"] == "IntegrityError"
    assert (
        "[SQL: INSERT INTO users (firebase_uid, email, display_name)" in broke["value"]
    )
    frames = broke["stacktrace"]["frames"]
    assert any(
        f["filename"] == "app/routes/auth.py" and f["lineno"] and f["context_line"]
        for f in frames
    )

    lines = [r["logentry"]["formatted"] for r in reports[process] if "logentry" in r]
    assert "Google auth: create_custom_token returned None for uid=***" in lines
    assert (
        "Google auth: get_or_create_firebase_user returned None for email=***" in lines
    )
    kinds = Counter(r["exception"]["values"][-1]["type"] for r in errors)
    assert kinds == {"IntegrityError": 4, "HTTPException": 4}
    timed = [r for r in reports[process] if r.get("type") == "transaction"]
    assert len(timed) == 6
    counted = "INCRBY 'rl:***' [Filtered]"
    assert all(counted in {s["description"] for s in t["spans"]} for t in timed)


# PostgreSQL's and SQLAlchemy's own words, from refusing a made-up account.
ROW = (
    f"(null, {MADE_UP['uid']}, {MADE_UP['email']}, Zebediah (Zeb)\nQuillfeather, null)"
)


@pytest.mark.parametrize(
    "text, kept",
    [
        (
            (
                'duplicate key value violates unique constraint "users_firebase_uid_key"\n'
                f"DETAIL:  Key (firebase_uid)=({MADE_UP['uid']}) already exists."
            ),
            'duplicate key value violates unique constraint "users_firebase_uid_key"\n***',
        ),
        (
            (
                'null value in column "id" of relation "users" violates not-null constraint\n'
                f"DETAIL:  Failing row contains {ROW}.\n"
                "[SQL: UPDATE users SET id=$1::INTEGER WHERE users.firebase_uid = $2::VARCHAR]\n"
                f"[parameters: (None, '{MADE_UP['uid']}')]\n"
                "(Background on this error at: https://sqlalche.me/e/20/gkpj)"
            ),
            (
                'null value in column "id" of relation "users" violates not-null constraint\n'
                "***\n"
                "[SQL: UPDATE users SET id=$1::INTEGER WHERE users.firebase_uid = $2::VARCHAR]\n"
                "***"
            ),
        ),
        (
            (
                "value out of int32 range\n[SQL: SELECT 1 FROM markets WHERE id = $1]\n"
                "[parameters: (10000000000,)]"
            ),
            (
                "value out of int32 range\n[SQL: SELECT 1 FROM markets WHERE id = $1]\n"
                "[parameters: (10000000000,)]"
            ),
        ),
        (f"refused {MADE_UP['own_token']}: expired", "refused ***: expired"),
        (
            "limit=5&user_email=zeb.quillfeather%40example.com&days=7",
            "limit=5&user_email=***&days=7",
        ),
        (
            "Timeout connecting to guid=77 at 12:04",
            "Timeout connecting to guid=77 at 12:04",
        ),
    ],
)
def test_an_error_about_an_account_keeps_the_statement_and_not_the_row(text, kept):
    event = {
        "exception": {"values": [{"type": "Boom", "value": text}]},
        "breadcrumbs": {"values": [{"category": "app", "message": text}]},
    }
    out = SentryVolumeFilter()(event, None)
    assert out["exception"]["values"][0]["value"] == kept
    assert out["breadcrumbs"]["values"][0]["message"] == kept


def test_a_report_sent_because_the_filter_itself_broke_is_redacted_too(monkeypatch):
    def broken(*args):
        raise RuntimeError("the filter broke")

    monkeypatch.setattr(sentry_filter, "classify", broken)
    out = SentryVolumeFilter()({"message": f"refused {MADE_UP['email']}"}, None)
    assert out == {"message": "refused ***"}


def test_a_long_run_of_letters_does_not_hold_up_the_server():
    """This runs while a request waits. Unbounded, this text took seven seconds."""
    event = {"exception": {"values": [{"type": "Boom", "value": "eyJ" * 33_000}]}}
    started = time.perf_counter()
    SentryVolumeFilter()(event, None)
    assert time.perf_counter() - started < 2


SIGN_IN_CODE = (
    "app/routes/auth.py",
    "app/dependencies/auth.py",
    "app/services/firebase_auth.py",
    "app/services/apple_account_grant.py",
)
_NAMES_A_PERSON = re.compile(
    r"uid|email|sub\b|subject|(?<!_)name(?!_)|token|code|claims"
)


def _logged(call):
    """The line a logger call writes, with each personal value in place."""

    def value(node):
        if not _NAMES_A_PERSON.search(ast.unparse(node)):
            return "1"
        return MADE_UP["email"] if "email" in ast.unparse(node) else MADE_UP["uid"]

    first, rest = call.args[0], [value(arg) for arg in call.args[1:]]
    if isinstance(first, ast.JoinedStr):
        return "".join(
            part.value if isinstance(part, ast.Constant) else value(part.value)
            for part in first.values
        )
    return re.sub(r"%[a-z]", lambda _: rest.pop(0), first.value)


def test_every_log_line_in_the_sign_in_code_that_names_a_person_is_masked():
    """A new line has to name an account the way the filter recognises: ``uid=...``."""
    named = 0
    for path in SIGN_IN_CODE:
        for node in ast.walk(ast.parse((BACKEND / path).read_text())):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and ast.unparse(node.func.value) == "logger"
            ):
                line = _logged(node)
                out = SentryVolumeFilter()({"logentry": {"formatted": line}}, None)
                kept = out["logentry"]["formatted"]
                assert MADE_UP["uid"] not in kept, f"{path}:{node.lineno}"
                assert MADE_UP["email"] not in kept, f"{path}:{node.lineno}"
                named += kept != line
    assert named >= 10
