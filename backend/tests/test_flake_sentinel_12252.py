"""#12252 item 2: the flake sentinel, the quarantine it feeds, and the canary that reports it.

A test that fails and then passes on the same commit twice within 7 days gets ONE
`Flaky: <test id>` issue (reopened, never duplicated); while that issue is open the
required jobs do not fail on it and the non-required `flaky-canary` job runs it.
"""

from __future__ import annotations

import zipfile
import re
import io
import importlib.util
import sys
import urllib.request
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from app.tasks.sentinel_filing import declared_fingerprints

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location("flake_sentinel", ROOT / "backend" / "scripts" / "flake_sentinel.py")
fs = importlib.util.module_from_spec(SPEC)
sys.modules["flake_sentinel"] = fs  # dataclasses resolve the module by name
SPEC.loader.exec_module(fs)

T1 = "tests/integration/test_dnpl_reservation_relimit_10090_pg.py::test_relimit_admits_more_other_events_and_rolls_back"
T2 = "tests/test_kalshi_idle_wake_10090.py::test_owed_stamp_work_spends_the_budget_and_a_quote_waits_for_it"


def _ev(test, at, run=1, sha="a" * 40, kind="rerun"):
    return fs.Event(test, sha, run, 1, "database-integration (shared-tail)", at, kind)


# --- reading the evidence ---------------------------------------------------

def test_a_log_names_its_failed_and_errored_tests_in_both_pytest_formats():
    log = (
        "2026-11-06T03:59:33Z \x1b[31mtests/integration/test_a_pg.py::test_x[True] FAILED\x1b[0m [ 12%]\n"
        "2026-11-06T03:59:34Z FAILED tests/test_b.py::TestC::test_y - AssertionError: no\n"
        "2026-11-06T03:59:35Z ERROR tests/test_c.py::test_z - RuntimeError\n"
        "2026-11-06T03:59:36Z tests/test_d.py::test_ok PASSED\n"
    )
    assert fs.failed_test_ids(log) == {
        "tests/integration/test_a_pg.py::test_x[True]",
        "tests/test_b.py::TestC::test_y",
        "tests/test_c.py::test_z",
    }


def test_only_re_runs_and_commits_with_a_failure_and_a_pass_are_read_job_by_job():
    runs = [
        {"id": 1, "head_sha": "s1", "run_attempt": 1, "conclusion": "failure"},
        {"id": 2, "head_sha": "s1", "run_attempt": 1, "conclusion": "success"},
        {"id": 3, "head_sha": "s2", "run_attempt": 2, "conclusion": "success"},
        {"id": 4, "head_sha": "s3", "run_attempt": 1, "conclusion": "success"},
        {"id": 5, "head_sha": "s4", "run_attempt": 1, "conclusion": "failure"},
    ]
    assert fs.candidate_run_ids(runs) == {1, 2, 3}


def test_a_job_flaked_only_when_a_later_job_of_the_same_name_passed_on_that_commit():
    jobs = [
        {"name": "backend-tests (8)", "conclusion": "failure", "started_at": "2026-11-06T01:00:00Z", "id": 1},
        {"name": "backend-tests (8)", "conclusion": "success", "started_at": "2026-11-06T02:00:00Z", "id": 2},
        {"name": "backend-tests (3)", "conclusion": "success", "started_at": "2026-11-06T01:00:00Z", "id": 3},
        {"name": "backend-tests (3)", "conclusion": "failure", "started_at": "2026-11-06T02:00:00Z", "id": 4},
        {"name": "frontend-build", "conclusion": "failure", "started_at": "2026-11-06T01:00:00Z", "id": 5},
    ]
    assert [j["id"] for j in fs.failed_then_passed(jobs)] == [1]


def test_two_events_in_the_window_flag_a_test_and_one_does_not():
    events = [_ev(T1, "2026-11-05T01:00:00Z"), _ev(T1, "2026-11-06T01:00:00Z", run=2), _ev(T2, "2026-11-06T01:00:00Z")]
    assert set(fs.flaky(events)) == {T1}
    assert fs.flaky(events, since="2026-11-05T12:00:00Z") == {}


def test_the_issue_body_declares_the_fingerprint_the_rail_dedups_on():
    body = fs.issue_body(T1, [_ev(T1, "2026-11-06T01:00:00Z")])
    assert (fs.MARKER_KEY, fs.fingerprint(T1)) in declared_fingerprints(body)
    assert "flaky-canary" in body and "Close this issue when the rig is fixed" in body


def test_a_redirect_to_signed_storage_never_carries_the_token():
    handler = fs._DropAuthOnRedirect()
    req = urllib.request.Request("https://api.github.com/repos/x/actions/jobs/1/logs",
                                 headers={"Authorization": "Bearer secret"})
    new = handler.redirect_request(req, None, 302, "Found", {}, "https://example.blob.core.windows.net/logs?sig=k")
    assert not new.has_header("Authorization")
    same = handler.redirect_request(req, None, 302, "Found", {}, "https://api.github.com/other")
    assert same.has_header("Authorization")
    assert fs._where("https://example.blob.core.windows.net/logs/job.txt?sig=KEY") == "example.blob.core.windows.net/logs/job.txt"


# --- filing: file, comment only on new evidence, reopen, never duplicate ----

class FakeApi:
    def __init__(self, open_issues=(), closed_issues=()):
        self.issues = {"open": list(open_issues), "closed": list(closed_issues)}
        self.writes = []

    def get(self, path):
        state = "open" if "state=open" in path else "closed"
        return self.issues[state] if "page=1" in path else []

    def write(self, method, path, data):
        self.writes.append((method, path, data))
        return {}


def _issue(number, test, closed_at=None):
    return {"number": number, "title": f"Flaky: {test}", "body": fs.issue_body(test, []), "closed_at": closed_at}


@pytest.fixture
def filed(monkeypatch):
    calls = []

    def reconcile_issue(**kw):
        calls.append(kw)
        return {"action": "filed", "issue": 900}

    import app.tasks.sentinel_filing as rail

    monkeypatch.setattr(rail, "reconcile_issue", reconcile_issue)
    return calls


NOW = fs.dt.datetime(2026, 11, 7, 15, 40, tzinfo=fs.dt.timezone.utc)


def test_a_new_flaky_test_is_filed_once_through_the_rail(filed):
    api = FakeApi()
    lines = fs.file_flakes(api, [_ev(T1, "2026-11-05T01:00:00Z"), _ev(T1, "2026-11-07T01:00:00Z", run=2)], NOW, dry=False)
    assert len(filed) == 1 and filed[0]["title"] == f"Flaky: {T1}" and filed[0]["red"] is True
    assert filed[0]["marker_key"] == fs.MARKER_KEY and fs.QUARANTINE_LABEL in filed[0]["labels"]
    assert api.writes == [] and "file" in lines[0]


def test_an_open_issue_is_commented_only_when_there_is_new_evidence(filed):
    old = [_ev(T1, "2026-11-02T01:00:00Z"), _ev(T1, "2026-11-03T01:00:00Z", run=2)]
    api = FakeApi(open_issues=[_issue(501, T1)])
    fs.file_flakes(api, old, NOW, dry=False)
    assert filed == []
    fs.file_flakes(api, old + [_ev(T1, "2026-11-07T10:00:00Z", run=3)], NOW, dry=False)
    assert len(filed) == 1 and "run 3" in filed[0]["red_comment"]


def test_a_closed_issue_is_reopened_not_duplicated_after_two_new_flakes(filed):
    api = FakeApi(closed_issues=[_issue(502, T1, closed_at="2026-11-04T00:00:00Z")])
    before_close = [_ev(T1, "2026-11-02T01:00:00Z"), _ev(T1, "2026-11-03T01:00:00Z", run=2)]
    fs.file_flakes(api, before_close + [_ev(T1, "2026-11-06T01:00:00Z", run=3)], NOW, dry=False)
    assert filed == [] and api.writes == []  # one flake since the close is not two
    fs.file_flakes(api, before_close + [_ev(T1, "2026-11-06T01:00:00Z", run=3), _ev(T1, "2026-11-07T01:00:00Z", run=4)],
                   NOW, dry=False)
    assert api.writes == [("PATCH", f"/repos/{fs.REPO}/issues/502", {"state": "open"})]
    assert len(filed) == 1


def test_a_dry_run_writes_nothing(filed):
    api = FakeApi()
    lines = fs.file_flakes(api, [_ev(T1, "2026-11-05T01:00:00Z"), _ev(T1, "2026-11-07T01:00:00Z", run=2)], NOW, dry=True)
    assert filed == [] and api.writes == [] and "would file" in lines[0]


def test_the_report_names_tests_seen_once_and_says_partial_when_the_read_stopped():
    api = SimpleNamespace(calls=7)
    text = fs.report([_ev(T1, "2026-11-06T01:00:00Z")], [{"name": "search-recall"}], [], api, "90 GitHub calls left")
    assert "PARTIAL" in text and T1 in text and "search-recall: 1" in text


# --- one bad answer from GitHub costs one CI run, not the week (#15549) ------


class _Ci:
    """GitHub, with some answers it will not give. ``refused`` maps a piece of a path to
    the HTTP code it is answered with; every other read holds a fail-then-pass of T1."""

    def __init__(self, runs, refused):
        self.runs, self.refused = runs, refused
        self.calls, self.unread, self.runs_asked, self.runs_read = 0, [], 0, 0
        self.at = fs._iso(fs.dt.datetime.now(fs.dt.timezone.utc) - fs.dt.timedelta(days=1))

    def _answer(self, path):
        self.calls += 1
        for piece, code in self.refused.items():
            if piece in path:
                raise fs.urllib.error.HTTPError(f"https://api.github.com{path}", code, "no", {}, None)

    def _job(self, run_id, attempt):
        return {"id": run_id * 10 + attempt, "name": "backend-tests (8)", "run_id": run_id,
                "run_attempt": attempt, "started_at": f"{self.at[:-1]}.{attempt}Z",
                "conclusion": "failure" if attempt == 1 else "success"}

    def get(self, path):
        self._answer(path)
        if "/workflows/" in path:
            first, self.runs = self.runs, []  # the first day's page holds them all
            return {"workflow_runs": first}
        if "/artifacts?" in path:
            return {"artifacts": []}
        if "/issues?" in path:
            return []
        run_id = int(path.split("/runs/")[1].split("/")[0])
        attempts = [int(path.split("/attempts/")[1].split("/")[0])] if "/attempts/" in path else [1, 2]
        return {"jobs": [self._job(run_id, n) for n in attempts]}

    def raw(self, path):
        self._answer(path)
        return f"FAILED {T1} - boom".encode()


def _run_main(monkeypatch, capsys, refused, runs=(1, 2, 3)):
    ci = _Ci([{"id": n, "head_sha": str(n) * 40, "run_attempt": 2, "conclusion": "success"}
              for n in runs], refused)
    monkeypatch.setenv("GITHUB_TOKEN", "t")
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    monkeypatch.setattr(fs, "Api", lambda _token: ci)
    return fs.main([]), capsys.readouterr().out


def test_one_unreadable_run_does_not_cost_the_flaky_test_the_others_hold(filed, monkeypatch, capsys):
    code, text = _run_main(monkeypatch, capsys, {"/runs/1/": 502})
    assert code == 0
    assert [kw["title"] for kw in filed] == [f"Flaky: {T1}"]
    assert "Not read (2)" in text and "PARTIAL" not in text
    assert "run 1, attempt 1: job list (GitHub answered 502, then GitHub answered 502)" in text


def test_a_job_list_github_cannot_build_whole_is_read_attempt_by_attempt(filed, monkeypatch, capsys):
    """Run 49982884681 had eight attempts and answered 502 for six days."""
    code, text = _run_main(monkeypatch, capsys, {"jobs?filter=all": 502}, runs=(1, 2))
    assert code == 0 and "Not read" not in text
    assert [kw["title"] for kw in filed] == [f"Flaky: {T1}"]
    assert "(2 events" not in text and "2 events" in text


def test_an_expired_log_is_named_and_the_rest_is_filed(filed, monkeypatch, capsys):
    code, text = _run_main(monkeypatch, capsys, {"/jobs/11/logs": 404})
    assert code == 0 and [kw["title"] for kw in filed] == [f"Flaky: {T1}"]
    assert "run 1, attempt 1: log of backend-tests (8) (GitHub answered 404)" in text


@pytest.mark.parametrize(
    ("refused", "said"),
    [
        ({"/runs/": 502}, "only 0 of 3 CI runs could be read"),
        ({"/workflows/": 502}, "GitHub answered 502"),
        ({"/issues?": 502}, "GitHub answered 502"),  # no open list, no filing blind
    ],
)
def test_the_job_still_ends_red_when_nothing_could_be_read(filed, monkeypatch, capsys, refused, said):
    code, text = _run_main(monkeypatch, capsys, refused)
    assert code == 1 and "PARTIAL" in text and said in text
    assert filed == []


def test_a_week_mostly_unread_files_what_it_read_and_still_ends_red(filed, monkeypatch, capsys):
    """Two readable runs of five: their flaky test is filed, and the job does not end
    green on a week it did not see."""
    refused = {f"/runs/{n}/": 502 for n in (1, 2, 3)}
    code, text = _run_main(monkeypatch, capsys, refused, runs=(1, 2, 3, 4, 5))
    assert code == 1 and "only 2 of 5 CI runs could be read" in text
    assert [kw["title"] for kw in filed] == [f"Flaky: {T1}"]


# --- the quarantine (conftest) ----------------------------------------------

def _rep(when="call", failed=True, nodeid=T1):
    return SimpleNamespace(when=when, failed=failed, nodeid=nodeid)


def test_a_quarantined_failure_is_forgiven_in_a_required_job_only():
    from tests.conftest import quarantine_forgives

    q = frozenset({T1})
    assert quarantine_forgives(_rep(), q, mode="")
    assert quarantine_forgives(_rep(when="teardown"), q, mode="")
    assert not quarantine_forgives(_rep(when="setup"), q, mode="")  # no fixtures: never forgiven
    assert not quarantine_forgives(_rep(), q, mode="canary")  # the canary sees every outcome
    assert not quarantine_forgives(_rep(nodeid=T2), q, mode="")
    assert not quarantine_forgives(_rep(failed=False), q, mode="")


def test_an_unreadable_quarantine_is_empty_so_every_test_still_blocks(monkeypatch, tmp_path):
    from tests import conftest
    from tests.conftest import quarantined_tests

    # Isolate from the repo's live Ruling 241:A timing_quarantine.json so this
    # test exercises CI_QUARANTINE env parsing alone.
    monkeypatch.setattr(conftest, "TIMING_QUARANTINE_FILE", tmp_path / "missing.json")
    for bad in ("nope", '{"a": 1}', ""):
        monkeypatch.setenv("CI_QUARANTINE", bad)
        assert quarantined_tests() == frozenset()
    monkeypatch.setenv("CI_QUARANTINE", f'["{T1}", 3]')
    assert quarantined_tests() == frozenset({T1})


# --- the wiring (ci.yml + the scheduled workflow) ---------------------------

def _ci() -> dict:
    return yaml.safe_load((ROOT / ".github" / "workflows" / "ci.yml").read_text())


def test_ci_reads_the_quarantine_and_hands_it_to_every_required_test_job():
    jobs = _ci()["jobs"]
    scope = jobs["change-scope"]
    assert scope["permissions"]["issues"] == "read"
    assert scope["outputs"]["quarantine"] == "${{ steps.quarantine.outputs.ids }}"
    step = next(s for s in scope["steps"] if s.get("id") == "quarantine")
    assert "labels=flaky-quarantine" in step["run"] and "ids='[]'" in step["run"]
    for job in ("fast-gate", "backend-tests", "native-backend-readers", "database-integration"):
        assert jobs[job]["env"]["CI_QUARANTINE"] == "${{ needs.change-scope.outputs.quarantine }}", job


def test_the_canary_runs_the_quarantine_and_can_never_block():
    jobs = _ci()["jobs"]
    canary = jobs["flaky-canary"]
    assert canary["continue-on-error"] is True
    assert "quarantine != '[]'" in canary["if"]
    assert "flaky-canary.sh" in canary["steps"][-1]["run"]
    for name, job in jobs.items():
        needs = job.get("needs") or []
        assert "flaky-canary" not in ([needs] if isinstance(needs, str) else needs), name
    script = (ROOT / ".github" / "scripts" / "flaky-canary.sh").read_text()
    assert "CI_QUARANTINE_MODE=canary" in script


def test_the_shared_tail_uploads_its_retries_for_the_sentinel():
    job = _ci()["jobs"]["database-integration"]
    assert job["env"]["FLAKY_RETRIES_FILE"] == "/tmp/flaky-retries.txt"
    up = next(s for s in job["steps"] if s.get("id") == "db_flaky_retries_upload")
    assert up["with"]["name"] == "flaky-retries-${{ github.run_attempt }}"
    assert "shared-tail" in up["if"] and up["with"]["if-no-files-found"] == "ignore"
    assert fs.RETRY_ARTIFACT.format(attempt="${{ github.run_attempt }}") == up["with"]["name"]


def test_every_retrying_runner_uploads_a_name_the_sentinel_reads():
    """Fable, Nov 18: shared-tail split into two runners. Each one that retries (55-A) uploads
    its own artifact name, and the sentinel lists every one of them under its own job name."""
    job = _ci()["jobs"]["database-integration"]
    retrying = sorted(g for g in job["strategy"]["matrix"]["group"] if g.startswith("shared-tail"))
    assert retrying == ["shared-tail", "shared-tail-2", "shared-tail-3"]
    uploads = {}
    for s in job["steps"]:
        if str(s.get("uses", "")).startswith("actions/upload-artifact") and "flaky-retries" in s["with"]["name"]:
            group = re.search(r"matrix\.group == '([a-z0-9-]+)'", s["if"]).group(1)
            uploads[group] = s["with"]["name"]
    assert sorted(uploads) == retrying
    read = {a.format(attempt="${{ github.run_attempt }}"): n for a, n in fs.RETRY_ARTIFACTS}
    for group, name in uploads.items():
        assert read.get(name) == f"database-integration ({group})", (group, name)


def test_the_second_tail_runners_retries_are_read_and_labelled(monkeypatch):
    seen = []

    class FakeApi:
        def get(self, path):
            seen.append(path)
            if "name=flaky-retries-shared-tail-2-1&" in path:
                return {"artifacts": [{"created_at": "2099-01-01T00:00:00Z", "archive_download_url": "u",
                                       "workflow_run": {"id": 9, "head_sha": "abc"}}]}
            return {"artifacts": []}

        def raw(self, url):
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w") as z:
                z.writestr("flaky-retries.txt", "tests/integration/test_x_pg.py::test_y\n")
            return buf.getvalue()

    events = fs.retry_events(FakeApi(), "2000-01-01T00:00:00Z")
    assert [(e.test, e.job) for e in events] == [
        ("tests/integration/test_x_pg.py::test_y", "database-integration (shared-tail-2)")]
    assert any("name=flaky-retries-1&" in p for p in seen)


def test_the_sentinel_runs_daily_and_may_write_issues():
    wf = yaml.safe_load((ROOT / ".github" / "workflows" / "flake-sentinel.yml").read_text())
    on = wf.get("on", wf.get(True))
    assert on["schedule"] == [{"cron": "40 15 * * *"}]
    assert wf["permissions"] == {"actions": "read", "contents": "read", "issues": "write"}
    assert "scripts/flake_sentinel.py" in wf["jobs"]["sentinel"]["steps"][-1]["run"]


def test_multi_test_burst_in_one_job_counts_as_one_rig_event_not_per_test_quarantine(filed):
    burst_tests = [f"tests/integration/test_rig_burst_{idx}_pg.py::test_case" for idx in range(13)]
    events = [
        fs.Event(t, f"sha{r}", r, 1, "database-integration (shared-tail-2)", f"2026-11-06T0{r}:30:00Z", "retry")
        for r in range(1, 6)
        for t in burst_tests
    ]
    # Include one genuine isolated flake across two different runs (below burst threshold in each run)
    events += [_ev(T1, "2026-11-05T01:00:00Z", run=101), _ev(T1, "2026-11-06T01:00:00Z", run=102)]

    per_test, bursts = fs.split_rig_bursts(events)
    assert len(bursts) == 5
    assert all(b["test_count"] == 13 for b in bursts)
    assert set(fs.flaky(events)) == {T1}

    api = FakeApi()
    lines = fs.file_flakes(api, per_test, NOW, dry=False)
    assert len(filed) == 1
    assert filed[0]["title"] == f"Flaky: {T1}"
    assert len(lines) == 1
    summary = fs.report(events, [], lines, SimpleNamespace(calls=5), None, rig_bursts=bursts)
    assert "**Job-wide bursts (4+ tests in one job, counted as one rig event, never quarantined):** 5" in summary
    assert all(bt not in summary for bt in burst_tests)


def test_55a_retry_is_written_only_when_retry_passes(monkeypatch, tmp_path, capsys):
    from tests import conftest

    retries = tmp_path / "flaky-retries.txt"
    monkeypatch.setenv("FLAKY_RETRIES_FILE", str(retries))
    monkeypatch.setattr(conftest, "_RETRIED_NODEIDS", set())

    # Attempt 1 fails -> rerun; attempt 1 teardown passes; attempt 2 fails -> NOT recorded.
    bad = "tests/integration/test_a_pg.py::test_fails_twice"
    conftest.pytest_runtest_logreport(SimpleNamespace(when="call", outcome="rerun", nodeid=bad))
    conftest.pytest_runtest_logreport(SimpleNamespace(when="teardown", outcome="passed", nodeid=bad))
    assert not retries.exists()
    conftest.pytest_runtest_logreport(SimpleNamespace(when="call", outcome="failed", nodeid=bad))
    assert not retries.exists()

    # Attempt 1 fails -> rerun; attempt 1 teardown passes; attempt 2 call passes -> recorded once.
    good = "tests/integration/test_a_pg.py::test_flaked_then_passed"
    conftest.pytest_runtest_logreport(SimpleNamespace(when="call", outcome="rerun", nodeid=good))
    conftest.pytest_runtest_logreport(SimpleNamespace(when="teardown", outcome="passed", nodeid=good))
    conftest.pytest_runtest_logreport(SimpleNamespace(when="setup", outcome="passed", nodeid=good))
    assert not retries.exists()
    conftest.pytest_runtest_logreport(SimpleNamespace(when="call", outcome="passed", nodeid=good))
    conftest.pytest_runtest_logreport(SimpleNamespace(when="teardown", outcome="passed", nodeid=good))

    assert retries.read_text().splitlines() == [good]
    out = capsys.readouterr().out
    assert "::warning title=Retried once (55-A)::" in out


def test_rig_bursts_file_one_rig_issue_per_job_per_day_without_quarantine(filed):
    burst_tests = [f"tests/integration/test_rig_burst_{idx}_pg.py::test_case" for idx in range(13)]
    # Five bursts in shared-tail-2 on 2026-11-06 -> 1 Rig issue; 1 burst in shared-tail on 2026-11-06 -> 1 Rig issue;
    # 1 burst in shared-tail-2 on 2026-11-07 -> 1 distinct Rig issue; plus a burst from before the last daily run, which is not filed.
    events = [
        fs.Event(t, f"sha{r}", r, 1, "database-integration (shared-tail-2)", f"2026-11-06T1{r}:30:00Z", "retry")
        for r in range(1, 6)
        for t in burst_tests
    ] + [
        fs.Event(t, "shab1", 11, 1, "database-integration (shared-tail)", "2026-11-06T12:00:00Z", "retry")
        for t in burst_tests[:4]
    ] + [
        fs.Event(t, "shac1", 12, 1, "database-integration (shared-tail-2)", "2026-11-07T02:00:00Z", "retry")
        for t in burst_tests[:5]
    ] + [
        fs.Event(t, "shaold", 13, 1, "database-integration (shared-tail-2)", "2026-11-05T02:00:00Z", "retry")
        for t in burst_tests[:5]
    ]

    per_test, bursts = fs.split_rig_bursts(events)
    assert per_test == []
    assert len(bursts) == 8

    # Dry run writes nothing
    dry_lines = fs.file_rig_bursts(bursts, NOW, dry=True)
    assert filed == []
    assert len(dry_lines) == 3
    assert all("would file/update" in ln for ln in dry_lines)

    # Real run files 1 issue per (job, UTC day) since the last daily run = 3 issues, NEVER quarantined
    lines = fs.file_rig_bursts(bursts, NOW, dry=False)
    assert len(filed) == 3
    assert len(lines) == 3

    by_title_day = {(c["title"], c["fingerprint"]): c for c in filed}
    fp_nov6_st2 = fs.rig_fingerprint("database-integration (shared-tail-2)", "2026-11-06")
    fp_nov6_st1 = fs.rig_fingerprint("database-integration (shared-tail)", "2026-11-06")
    fp_nov7_st2 = fs.rig_fingerprint("database-integration (shared-tail-2)", "2026-11-07")
    assert len({fp_nov6_st2, fp_nov6_st1, fp_nov7_st2}) == 3

    nov6_st2 = by_title_day[("Rig: 13 tests failed together in database-integration (shared-tail-2)", fp_nov6_st2)]
    assert nov6_st2["marker_key"] == fs.RIG_MARKER_KEY
    assert "alert-intake" in nov6_st2["labels"]
    assert fs.QUARANTINE_LABEL not in nov6_st2["labels"]
    assert nov6_st2["red"] is True and nov6_st2["red_body"] == nov6_st2["body"]
    assert (fs.RIG_MARKER_KEY, fp_nov6_st2) in declared_fingerprints(nov6_st2["body"])
    assert "run 1" in nov6_st2["red_comment"] and "run 5" in nov6_st2["red_comment"]

    for call in filed:
        assert call["title"].startswith("Rig: ")
        assert fs.QUARANTINE_LABEL not in call["labels"]

    summary = fs.report(events, [], [], SimpleNamespace(calls=5), None, rig_bursts=bursts, rig_filed=lines)
    assert "**Rig burst issues (one per run that lost several jobs, else one per job per day; never quarantined):**" in summary
    assert "Rig: 13 tests failed together in database-integration (shared-tail-2)" in summary


def test_a_run_whose_database_never_started_is_one_issue_and_last_weeks_is_none_16518(filed):
    """On Dec 23, 2026 one run of a week before was filed as nine issues."""
    shards = ["isolated", "isolated-2", "shared", "shared-2", "shared-middle"]

    def lost(run, day, jobs):
        return [
            fs.Event(f"tests/integration/test_made_up_{i}_pg.py::test_case", f"sha{run}", run, 1,
                     f"database-integration ({job})", f"{day}T21:14:00Z", "rerun")
            for job in jobs for i in range(6)
        ]

    events = [
        *lost(31, "2026-11-06", shards),        # the database never started: every shard
        *lost(32, "2026-11-06", ["isolated"]),  # another run lost one job only
        *lost(33, "2026-11-01", shards),        # last week's, passed since: history
    ]
    _, bursts = fs.split_rig_bursts(events)
    assert len(bursts) == 11
    assert fs.flaky(events) == {}

    lines = fs.file_rig_bursts(bursts, NOW, dry=False)
    assert [call["title"] for call in filed] == [
        "Rig: 5 jobs lost their tests together in one run",
        "Rig: 6 tests failed together in database-integration (isolated)",
    ]
    whole = filed[0]
    assert all(f"`database-integration ({job})`: 6 tests" in whole["body"] for job in shards)
    assert "run 31, attempt 1" in whole["body"] and "run 32" not in whole["body"]
    assert (fs.RIG_MARKER_KEY, whole["fingerprint"]) in declared_fingerprints(whole["body"])
    assert fs.QUARANTINE_LABEL not in whole["labels"]
    # The same run read again tomorrow finds its own ticket, not a second one.
    assert fs.whole_run_issue(list(reversed([b for b in bursts if b["run_id"] == 31])))["fingerprint"] == whole["fingerprint"]
    # Nothing is hidden: the report still names every burst of the week.
    summary = fs.report(events, [], [], SimpleNamespace(calls=5), None, rig_bursts=bursts, rig_filed=lines)
    assert summary.count("[run 33, attempt 1]") == 5


@pytest.mark.parametrize("newest_first", [False, True])
def test_the_order_of_the_history_changes_no_ticket_16518(filed, newest_first):
    """GitHub lists runs newest first, a saved history may not. The tickets are the same."""

    def lost(run, attempt, at, jobs):
        return [
            fs.Event(f"tests/integration/test_made_up_{i}_pg.py::test_case", f"sha{run}", run, attempt,
                     f"database-integration ({job})", at, "retry")
            for job in jobs for i in range(6)
        ]

    events = [
        *lost(40, 1, "2026-10-30T09:00:00Z", ["shared", "isolated"]),  # history
        *lost(41, 1, "2026-11-06T13:00:00Z", ["shared", "isolated"]),
        *lost(41, 2, "2026-11-06T14:00:00Z", ["shared", "isolated"]),  # the retry fell over as well
        *lost(42, 1, "2026-11-06T15:00:00Z", ["shared-2"]),
        *lost(43, 1, "2026-11-06T16:00:00Z", ["shared-2"]),            # the same job, the same day
    ]
    _, bursts = fs.split_rig_bursts(events[::-1] if newest_first else events)
    fs.file_rig_bursts(bursts, NOW, dry=False)

    assert [call["title"] for call in filed] == [
        "Rig: 2 jobs lost their tests together in one run",
        "Rig: 2 jobs lost their tests together in one run",
        "Rig: 6 tests failed together in database-integration (shared-2)",
    ]
    assert ["attempt 1" in filed[0]["body"], "attempt 2" in filed[1]["body"]] == [True, True]
    assert len({call["fingerprint"] for call in filed}) == 3
    assert all(run in filed[2]["body"] for run in ("42", "43"))
    assert not any("sha40" in call["body"] for call in filed)
