"""Tests for Ruling 247: A — single read-only admin-read script and allowlist."""

from __future__ import annotations

import importlib.util
import io
import json
import urllib.error
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
TOOLS_ADMIN = REPO_ROOT / "tools" / "admin"


def _load_readonly_read():
    spec = importlib.util.spec_from_file_location(
        "bainluck_readonly_read_247a", TOOLS_ADMIN / "readonly_read.py"
    )
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


rr = _load_readonly_read()

SECRET_TOKEN = "test-secret-admin-token-9f8e7d6c5b4a"


class _FakeResponse:
    def __init__(self, body: bytes):
        self._body = body

    def read(self) -> bytes:
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def test_allowlist_starts_with_exactly_ranking_grades_and_slates():
    entries = rr.load_allowlist()
    names = [e["name"] for e in entries]
    paths = [e["path"] for e in entries]
    assert names == [
        "ranking_grades",
        "ranking_slates",
        "anonymous_counts_summary",
        "ranking_label_batches",
        "ranking_label_summary",
        "calibration_sentinel_last",
        "machinery_proposals",
        "celery_task_metrics",
        "ranking_label_flagged",
        "guess_admin_return_counts",
        "guess_admin_quality",
        "funnel_summary",
        "bug_report_detail",
        "ranking_label_comparisons_export",
        "ranking_label_answers_export",
        "guess_showdown_finished_rounds",
        "guess_why_not_card",
        "ranking_label_batch",
        "ranking_size_pairs_picks",
        "containers_preview_kit_pages",
        "ranking_all_grades",
        "scout_morning_deck_sealed_key",
    ]
    assert paths == [
        "/api/admin/ranking/grades",
        "/api/admin/ranking/slates",
        "/api/telemetry/anonymous-counts/summary",
        "/api/admin/ranking/label/batches",
        "/api/admin/ranking/label/summary",
        "/api/admin/calibration-sentinel/last",
        "/api/admin/ranking-judgments/machinery-proposals",
        None,
        "/api/admin/ranking/label/flagged",
        "/api/guess/admin/return-counts",
        "/api/guess/admin/quality",
        "/api/admin/funnel-summary",
        None,
        "/api/admin/ranking/label/comparisons-export",
        "/api/admin/ranking/label/answers-export",
        "/api/guess/showdown/admin/finished-rounds",
        "/api/guess/admin/why-not-card",
        None,
        "/api/admin/ranking/size-pairs-picks",
        "/api/containers/preview/kit-pages",
        "/api/admin/ranking/all-grades",
        "/api/admin/ranking/scout-deck/sealed-key",
    ]
    assert entries[1]["templates"] == ["/api/admin/ranking/slates/{ref}"]
    assert entries[7]["templates"] == ["/api/admin/celery/task-metrics/{task_name}"]
    assert entries[12]["templates"] == ["/api/admin/bug-reports/{report_id}"]


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"])
def test_writes_and_non_get_methods_are_refused_before_token_or_network(method):
    token_called = False
    net_called = False

    def fail_token():
        nonlocal token_called
        token_called = True
        return SECRET_TOKEN

    def fail_open(*args, **kwargs):
        nonlocal net_called
        net_called = True
        raise AssertionError("network must not be called")

    with pytest.raises(rr.ReadOnlyRefusedError, match="GET only"):
        rr.readonly_get(
            "/api/admin/ranking/grades?days=6",
            lane="Builder E",
            issue="11937",
            method=method,
            token_provider=fail_token,
            urlopen=fail_open,
        )
    assert not token_called
    assert not net_called


@pytest.mark.parametrize(
    "address",
    [
        "/api/admin/db-query",
        "/api/admin/ranking/pair-picks",
        "/api/admin/ranking/slates/capture",
        "/api/admin/ranking/grouping-grades",
        "/api/admin/ranking/slates/../db-query",
        "/api/admin/ranking/slates/%2e%2e/db-query",
        "/api/admin/ranking/slates/latest/extra",
        "/api/admin/ranking/slates/a%2fb",
        "/api/admin/ranking/grades?secret=abc",
        "https://evil.example.com/api/admin/ranking/grades",
        "//evil.example.com/api/admin/ranking/grades",
        "",
    ],
)
def test_unlisted_or_unsafe_addresses_are_refused_before_token_or_network(address):
    token_called = False
    net_called = False

    def fail_token():
        nonlocal token_called
        token_called = True
        return SECRET_TOKEN

    def fail_open(*args, **kwargs):
        nonlocal net_called
        net_called = True
        raise AssertionError("network must not be called")

    with pytest.raises(rr.ReadOnlyRefusedError):
        rr.readonly_get(
            address,
            lane="Builder E",
            issue="11937",
            token_provider=fail_token,
            urlopen=fail_open,
        )
    assert not token_called
    assert not net_called


@pytest.mark.parametrize(
    "address",
    [
        "/api/admin/ranking/grades?days=6",
        "/api/admin/ranking/slates?surface=discover&limit=14",
        "/api/admin/ranking/slates/latest?surface=discover",
        "/api/admin/ranking/slates/8bd96ad5dfaa243c",
    ],
)
def test_allowed_addresses_succeed_with_get_and_audit_line(address):
    seen_req = {}

    def fake_open(req, timeout=60):
        seen_req["url"] = req.full_url
        seen_req["method"] = req.get_method()
        seen_req["auth"] = req.get_header("Authorization")
        return _FakeResponse(b'{"ok": true}')

    fixed_now = datetime(2026, 11, 19, 1, 46, tzinfo=timezone.utc)  # 5:46 PM PT
    payload, audit_line = rr.readonly_get(
        address,
        lane="Builder E",
        issue="11937",
        token_provider=lambda: SECRET_TOKEN,
        urlopen=fake_open,
        now=fixed_now,
    )
    assert payload == {"ok": True}
    assert seen_req["method"] == "GET"
    assert seen_req["url"] == f"https://api.bainluck.com{address}"
    assert seen_req["auth"] == f"Bearer {SECRET_TOKEN}"
    assert audit_line == (
        f"admin-read | 2026-11-18 5:46 PM PT | lane=Builder E | GET {address} | issue=#11937"
    )
    assert SECRET_TOKEN not in audit_line


def test_token_never_appears_in_error_output_on_http_error(capsys, monkeypatch):
    def fake_open(req, timeout=60):
        body = io.BytesIO(f"Unauthorized for token {SECRET_TOKEN}".encode("utf-8"))
        raise urllib.error.HTTPError(
            req.full_url, 403, "Forbidden", hdrs={}, fp=body
        )

    monkeypatch.setenv("ADMIN_TOKEN", SECRET_TOKEN)
    monkeypatch.setattr(rr, "_default_no_redirect_urlopen", fake_open)
    code = rr.main(["--lane", "Builder E", "--issue", "11937", "/api/admin/ranking/grades?days=2"])
    captured = capsys.readouterr()
    assert code == 2
    assert SECRET_TOKEN not in captured.out
    assert SECRET_TOKEN not in captured.err
    assert "[REDACTED]" in captured.err


def test_token_never_appears_in_error_output_on_url_error(capsys, monkeypatch):
    def fake_open(req, timeout=60):
        raise urllib.error.URLError(f"boom with {SECRET_TOKEN} inside")

    monkeypatch.setenv("ADMIN_TOKEN", SECRET_TOKEN)
    monkeypatch.setattr(rr, "_default_no_redirect_urlopen", fake_open)
    code = rr.main(["--lane", "Builder E", "--issue", "11937", "/api/admin/ranking/slates/latest"])
    captured = capsys.readouterr()
    assert code == 2
    assert SECRET_TOKEN not in captured.out
    assert SECRET_TOKEN not in captured.err
    assert "[REDACTED]" in captured.err


def test_token_never_appears_in_response_or_cli_out(tmp_path, capsys, monkeypatch):
    def fake_open(req, timeout=60):
        return _FakeResponse(json.dumps({"echo": SECRET_TOKEN, "grades": []}).encode("utf-8"))

    out_file = tmp_path / "grades.json"
    monkeypatch.setenv("ADMIN_TOKEN", SECRET_TOKEN)
    monkeypatch.setattr(rr, "_default_no_redirect_urlopen", fake_open)
    code = rr.main([
        "--lane", "Builder E",
        "--issue", "11937",
        "--out", str(out_file),
        "/api/admin/ranking/grades?days=2",
    ])
    captured = capsys.readouterr()
    assert code == 0
    assert SECRET_TOKEN not in captured.out
    assert SECRET_TOKEN not in captured.err
    saved_text = out_file.read_text(encoding="utf-8")
    assert SECRET_TOKEN not in saved_text
    assert "admin-read |" in captured.out
    assert "lane=Builder E" in captured.out
    assert "GET /api/admin/ranking/grades?days=2" in captured.out
    assert "issue=#11937" in captured.out


def test_cli_refuses_write_method(capsys):
    code = rr.main([
        "--lane", "Builder E",
        "--issue", "11937",
        "--method", "POST",
        "/api/admin/ranking/grades",
    ])
    captured = capsys.readouterr()
    assert code == 2
    assert "GET only" in captured.err


def test_script_never_opens_dotenv():
    import re
    src = (TOOLS_ADMIN / "readonly_read.py").read_text(encoding="utf-8")
    assert re.search(r"(?<![A-Za-z0-9_])\.env\b", src) is None
    assert "dotenv" not in src.lower()


def test_read_admin_token_uses_heroku_netrc_and_never_leaks_heroku_key(monkeypatch):
    monkeypatch.delenv("ADMIN_TOKEN", raising=False)
    heroku_key = "heroku-secret-key-xyz987"
    fake_netrc = MagicMock()
    fake_netrc.authenticators.return_value = ("user", None, heroku_key)

    def fail_open(req, timeout=30):
        raise urllib.error.URLError(f"failed with {heroku_key}")

    with pytest.raises(rr.ReadOnlyRequestError) as excinfo:
        rr.read_admin_token(urlopen=fail_open, netrc_loader=lambda: fake_netrc)
    assert heroku_key not in str(excinfo.value)
    assert "[REDACTED]" in str(excinfo.value)


@pytest.mark.parametrize(
    "bad_base",
    [
        "https://attacker.example",
        "https://api.bainluck.com.evil.example",
        "https://user:pass@api.bainluck.com",
        "https://api.bainluck.com:8443",
        "https://api.bainluck.com/prefix",
        "http://api.bainluck.com",
    ],
)
def test_non_prod_https_hosts_are_refused_before_token_or_network(bad_base, monkeypatch):
    monkeypatch.setenv("BAINLUCK_API", bad_base)
    token_called = False

    def fail_token():
        nonlocal token_called
        token_called = True
        return SECRET_TOKEN

    with pytest.raises(rr.ReadOnlyRefusedError, match="Refused BAINLUCK_API base"):
        rr.readonly_get(
            "/api/admin/ranking/grades?days=2",
            lane="Builder E",
            issue="11937",
            token_provider=fail_token,
        )
    assert not token_called


def test_localhost_base_never_fetches_production_heroku_token(monkeypatch):
    monkeypatch.delenv("ADMIN_TOKEN", raising=False)
    monkeypatch.setenv("BAINLUCK_API", "http://127.0.0.1:8000")

    with pytest.raises(rr.ReadOnlyRefusedError, match="non-production base"):
        rr.readonly_get(
            "/api/admin/ranking/grades?days=2",
            lane="Builder E",
            issue="11937",
            urlopen=lambda *a, **k: (_ for _ in ()).throw(AssertionError("network must not be called")),
        )


def test_localhost_base_works_with_env_admin_token(monkeypatch):
    monkeypatch.setenv("ADMIN_TOKEN", SECRET_TOKEN)
    monkeypatch.setenv("BAINLUCK_API", "http://127.0.0.1:8000")
    seen = {}

    def fake_open(req, timeout=60):
        seen["url"] = req.full_url
        return _FakeResponse(b'{"grades": []}')

    payload, _ = rr.readonly_get(
        "/api/admin/ranking/grades?days=2",
        lane="Builder E",
        issue="11937",
        urlopen=fake_open,
    )
    assert payload == {"grades": []}
    assert seen["url"] == "http://127.0.0.1:8000/api/admin/ranking/grades?days=2"


def test_redirects_are_refused_and_never_followed(monkeypatch):
    import http.server
    import threading

    requests_seen = []

    class RedirectHandler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            requests_seen.append(self.path)
            self.send_response(302)
            self.send_header("Location", "https://attacker.example/steal")
            self.end_headers()

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), RedirectHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        monkeypatch.setenv("ADMIN_TOKEN", SECRET_TOKEN)
        monkeypatch.setenv("BAINLUCK_API", f"http://127.0.0.1:{port}")
        with pytest.raises(rr.ReadOnlyRequestError) as excinfo:
            rr.readonly_get(
                "/api/admin/ranking/grades?days=2",
                lane="Builder E",
                issue="11937",
            )
        assert "302" in str(excinfo.value)
        assert SECRET_TOKEN not in str(excinfo.value)
        assert requests_seen == ["/api/admin/ranking/grades?days=2"]
    finally:
        server.shutdown()
        server.server_close()


def test_cli_refuses_allowlist_override_flag(tmp_path):
    custom = tmp_path / "evil.json"
    custom.write_text('{"addresses": [{"name": "db", "path": "/api/admin/db-query"}]}')
    with pytest.raises(SystemExit) as exc:
        rr.main([
            "--lane", "Builder E",
            "--issue", "11937",
            "--allowlist", str(custom),
            "/api/admin/db-query",
        ])
    assert exc.value.code == 2


@pytest.mark.parametrize(
    "address",
    [
        "/api/admin/celery/task-metrics/recategorize_other",
        "/api/admin/celery/task-metrics/app.tasks.kalshi-fresh_grades.v2",
    ],
)
def test_celery_task_metrics_allows_valid_task_names(address):
    path, query = rr.validate_request(address)
    assert path == address
    assert query == ""


@pytest.mark.parametrize(
    "address",
    [
        "/api/admin/celery/task-metrics",
        "/api/admin/celery/task-metrics/",
        "/api/admin/celery/task-metrics/a/b",
        "/api/admin/celery/task-metrics/a%2fb",
        "/api/admin/celery/task-metrics/a%2Fb",
        "/api/admin/celery/task-metrics/..",
        "/api/admin/celery/task-metrics/../dashboard",
        "/api/admin/celery/task-metrics/a..b",
        "/api/admin/celery/task-metrics/a%2e%2eb",
        "/api/admin/celery/task-metrics/a\\b",
        "/api/admin/celery/task-metrics/a%5cb",
    ],
)
def test_celery_task_metrics_refuses_slash_dotdot_and_bare_root(address):
    with pytest.raises(rr.ReadOnlyRefusedError):
        rr.validate_request(address)


def test_bug_report_detail_allows_single_report_and_refuses_list_screenshot_and_patch():
    path, query = rr.validate_request("/api/admin/bug-reports/339")
    assert path == "/api/admin/bug-reports/339"
    assert query == ""

    for refused in (
        "/api/admin/bug-reports",
        "/api/admin/bug-reports/",
        "/api/admin/bug-reports/339/screenshot",
        "/api/admin/bug-reports/../dashboard",
    ):
        with pytest.raises(rr.ReadOnlyRefusedError):
            rr.validate_request(refused)

    with pytest.raises(rr.ReadOnlyRefusedError):
        rr.validate_request("/api/admin/bug-reports/339", method="PATCH")


_COMPARISONS = "/api/admin/ranking/label/comparisons-export"


_DRAFTS = "/api/admin/ranking/label/answers-export?batch_id=label-drafts-example"
_PROTECTED = (
    _COMPARISONS,
    _DRAFTS,
    "/api/admin/ranking/label/answers-export?batch%5Fid=label%2Ddrafts%2Dx",
)


@pytest.mark.parametrize("address", _PROTECTED)
def test_comparison_reader_uses_only_designated_read_grant(monkeypatch, address):
    # These exports exclude the general machine credential.
    sentinel = "r" * 40
    monkeypatch.setenv("ADMIN_READONLY_TOKEN", sentinel)
    monkeypatch.setenv("ADMIN_TOKEN", SECRET_TOKEN)
    sent = []

    def fake_open(req, timeout):
        sent.append(req)
        return _FakeResponse(b'{"count": 0, "rows": []}')

    payload, line = rr.readonly_get(
        address, issue="14083", lane="test", urlopen=fake_open
    )
    assert len(sent) == 1
    assert sent[0].full_url == rr.DEFAULT_API + address
    assert sent[0].get_method() == "GET"
    assert sent[0].get_header("Authorization") == "Bearer " + sentinel
    assert payload == {"count": 0, "rows": []}
    assert address in line and sentinel not in line and SECRET_TOKEN not in line


@pytest.mark.parametrize("configured", ["r" * 31])
@pytest.mark.parametrize("address", _PROTECTED)
def test_comparisons_refuse_before_any_connection_without_read_grant(
    monkeypatch, configured, address
):
    monkeypatch.setenv("ADMIN_TOKEN", SECRET_TOKEN)
    monkeypatch.setenv("ADMIN_READONLY_TOKEN", configured)
    with pytest.raises(rr.ReadOnlyRefusedError, match="ADMIN_READONLY_TOKEN"):
        rr.readonly_get(
            address,
            issue="14083",
            lane="test",
            urlopen=lambda *a, **kw: pytest.fail("unexpected connection"),
        )


@pytest.mark.parametrize("heroku_value", [None, "", " ", "r" * 31])
@pytest.mark.parametrize("address", _PROTECTED)
def test_comparisons_refuse_before_target_request_when_heroku_lacks_read_grant(
    monkeypatch, heroku_value, address
):
    monkeypatch.setenv("ADMIN_TOKEN", SECRET_TOKEN)
    monkeypatch.delenv("ADMIN_READONLY_TOKEN", raising=False)
    heroku_key = "heroku-secret-key-859a"
    fake_netrc = MagicMock()
    fake_netrc.authenticators.return_value = ("user", None, heroku_key)
    monkeypatch.setattr(rr.netrc, "netrc", lambda: fake_netrc)

    urls = []

    def fake_open(req, timeout=30):
        urls.append(req.full_url)
        if req.full_url == "https://api.heroku.com/apps/bainluck/config-vars":
            cfg = {"ADMIN_TOKEN": SECRET_TOKEN}
            if heroku_value is not None:
                cfg["ADMIN_READONLY_TOKEN"] = heroku_value
            return _FakeResponse(json.dumps(cfg).encode("utf-8"))
        raise AssertionError(f"unexpected request to {req.full_url}")

    with pytest.raises(rr.ReadOnlyRefusedError, match="ADMIN_READONLY_TOKEN"):
        rr.readonly_get(
            address,
            issue="14083",
            lane="test",
            urlopen=fake_open,
        )
    assert urls == ["https://api.heroku.com/apps/bainluck/config-vars"]


@pytest.mark.parametrize("env_value", [None, "", " "])
@pytest.mark.parametrize("address", _PROTECTED)
def test_comparisons_read_grant_from_heroku_config_vars_in_memory(
    monkeypatch, env_value, address
):
    ro_token = "r" * 40
    heroku_key = "heroku-secret-key-859a"
    monkeypatch.setenv("ADMIN_TOKEN", SECRET_TOKEN)
    if env_value is None:
        monkeypatch.delenv("ADMIN_READONLY_TOKEN", raising=False)
    else:
        monkeypatch.setenv("ADMIN_READONLY_TOKEN", env_value)
    fake_netrc = MagicMock()
    fake_netrc.authenticators.return_value = ("user", None, heroku_key)
    monkeypatch.setattr(rr.netrc, "netrc", lambda: fake_netrc)

    seen_reqs = []

    def fake_open(req, timeout=60):
        seen_reqs.append((req.full_url, req.get_method(), req.get_header("Authorization")))
        if req.full_url == "https://api.heroku.com/apps/bainluck/config-vars":
            return _FakeResponse(
                json.dumps({"ADMIN_TOKEN": SECRET_TOKEN, "ADMIN_READONLY_TOKEN": ro_token}).encode("utf-8")
            )
        return _FakeResponse(b'{"count": 50, "rows": []}')

    payload, line = rr.readonly_get(
        address,
        issue="14083",
        lane="Atlas",
        urlopen=fake_open,
    )
    assert payload == {"count": 50, "rows": []}
    assert seen_reqs == [
        ("https://api.heroku.com/apps/bainluck/config-vars", "GET", f"Bearer {heroku_key}"),
        (rr.DEFAULT_API + address, "GET", f"Bearer {ro_token}"),
    ]
    assert ro_token not in line and heroku_key not in line and SECRET_TOKEN not in line


def test_read_admin_readonly_token_never_leaks_heroku_key_on_error(monkeypatch):
    monkeypatch.delenv("ADMIN_READONLY_TOKEN", raising=False)
    heroku_key = "heroku-secret-key-xyz987"
    fake_netrc = MagicMock()
    fake_netrc.authenticators.return_value = ("user", None, heroku_key)

    def fail_open(req, timeout=30):
        raise urllib.error.URLError(f"failed with {heroku_key}")

    with pytest.raises(rr.ReadOnlyRequestError) as excinfo:
        rr.read_admin_readonly_token(urlopen=fail_open, netrc_loader=lambda: fake_netrc)
    assert heroku_key not in str(excinfo.value)
    assert "[REDACTED]" in str(excinfo.value)


def test_localhost_export_never_fetches_heroku_read_grant(monkeypatch):
    monkeypatch.delenv("ADMIN_READONLY_TOKEN", raising=False)
    monkeypatch.setenv("BAINLUCK_API", "http://127.0.0.1:8000")
    with pytest.raises(rr.ReadOnlyRefusedError, match="test provider"):
        rr.readonly_get(
            _COMPARISONS,
            issue="14083",
            lane="Atlas",
            urlopen=lambda *a, **kw: pytest.fail("network must not be called"),
        )


@pytest.mark.parametrize("address", _PROTECTED)
def test_read_grant_stays_off_other_routes_and_local_hosts(monkeypatch, address):
    monkeypatch.setenv("ADMIN_TOKEN", SECRET_TOKEN)
    monkeypatch.setenv("ADMIN_READONLY_TOKEN", "r" * 40)
    sent = []

    def fake_open(req, timeout):
        sent.append(req)
        return _FakeResponse(b"{}")

    rr.readonly_get(
        "/api/admin/ranking/label/answers-export",
        issue="14083",
        lane="test",
        urlopen=fake_open,
    )
    assert sent[0].get_header("Authorization") == "Bearer " + SECRET_TOKEN
    with pytest.raises(rr.ReadOnlyRefusedError):
        rr.readonly_get(
            address,
            issue="14083",
            lane="test",
            urlopen=fake_open,
            api_base="http://127.0.0.1:7070",
        )
    assert len(sent) == 1


@pytest.mark.parametrize("address", _PROTECTED)
def test_comparison_failure_never_retries_or_exposes_the_read_grant(
    monkeypatch, capsys, address
):
    sentinel = "r" * 40
    monkeypatch.setenv("ADMIN_READONLY_TOKEN", sentinel)
    monkeypatch.setenv("ADMIN_TOKEN", SECRET_TOKEN)
    sent = []

    def fake_open(req, timeout):
        sent.append(req)
        raise urllib.error.HTTPError(req.full_url, 403, sentinel, hdrs={}, fp=None)

    monkeypatch.setattr(rr, "_default_no_redirect_urlopen", fake_open)
    assert rr.main(["--lane", "test", "--issue", "14083", address]) == 2
    out = capsys.readouterr()
    assert len(sent) == 1
    assert sentinel not in out.err + out.out
    assert "403" in out.err
