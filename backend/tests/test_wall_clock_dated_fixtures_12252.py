"""#12252 item 3 / #14091: a test file that writes a near or future calendar date, and never
controls the process clock, fails on the pull request that adds it — never months later
when the calendar moves and turns master red with no code change.

History (#12252 -> #14091):
  * Nov 2  — `#4079`'s "by October 31" market name aged past its own date
    (`test_card_keeps_non_exclusive_field_raw_7586.py`);
  * Nov 6  — `OBS_FRESH` aged past a 48 h bound (`test_yardstick_pair.py`, shard 7);
  * Dec 1  — Six post-Nov 7 files with "December 31" entered the old 30-day lookahead
    on Dec 1 UTC and blocked master deploys (`#14087` / `#14091`).
  * `#14091` — Fixed two holes:
    1. Lookback stays 30 days (`d >= today - 30d`), with NO future ceiling for explicit-year
       dates, and yearless month-day literals (`"March 31"`, `"February 29"`) always resolve
       against `(today.year, today.year + 1, next_leap_year)` so no file can silently enter
       the window later as the calendar advances.
    2. Removed `\\bnow\\s*=` from `_FREEZE`: passing `now=` to one helper call did not freeze
       other calls in the same test/file (the hole that missed
       `tests/test_container_proposer_12221.py::test_13696_fable_nov26_rework_six_invariants`).
    3. Master release runs (`GITHUB_EVENT_NAME == "push"` on `refs/heads/master`) that do not
       touch `backend/tests/` (and do not touch this guard or allowlist) skip scanning
       existing unlisted files, so a commit without test edits can never be blocked by
       today's calendar.

Definitions:
  dated literal  an ISO date (`2026-11-20`), a `datetime(2026, 11, 20, ...)` /
                 `date(...)` call, or a full month-name date (`November 20` or
                 `November 20, 2027`) whose next occurrence is >= `today - 30d`.
  process freeze `freezegun` / `freeze_time` / `time_machine`, or a `monkeypatch.setattr`
                 on a clock name (`now`, `utcnow`, `today`, `time`, `_now`, `datetime`,
                 `clock`).

Fix a finding by freezing the process clock in the test (or test module), or, when the date
is genuinely static fixture data that no clock reads (verified with `scripts/timebomb_confirm.py`),
add the file to `tests/wall_clock_allowlist.txt` with a one-line reason.
"""

from __future__ import annotations

import calendar
import datetime as dt
import json
import os
from pathlib import Path
import re
import subprocess
from typing import Callable, Mapping

BACKEND = Path(__file__).resolve().parents[1]
REPO_ROOT = BACKEND.parent
TESTS = BACKEND / "tests"
ALLOWLIST = TESTS / "wall_clock_allowlist.txt"
WINDOW_DAYS = 30
_ZERO_SHA = "0" * 40
_SELF_REL = "backend/tests/test_wall_clock_dated_fixtures_12252.py"
_ALLOWLIST_REL = "backend/tests/wall_clock_allowlist.txt"

MONTHS = {
    m: i
    for i, m in enumerate(
        [
            "january",
            "february",
            "march",
            "april",
            "may",
            "june",
            "july",
            "august",
            "september",
            "october",
            "november",
            "december",
        ],
        1,
    )
}
_ISO = re.compile(r"(?<!\d)(20\d\d)-(\d\d)-(\d\d)(?!\d)")
_CTOR = re.compile(r"\b(?:datetime|date)\(\s*(20\d\d)\s*,\s*(\d{1,2})\s*,\s*(\d{1,2})")
_MONTH = re.compile(
    r"\b(" + "|".join(MONTHS) + r")\s+(\d{1,2})(?:st|nd|rd|th)?\b(?:,?\s*(20\d\d))?",
    re.I,
)
_FREEZE = re.compile(
    r"freezegun|freeze_time|time_machine"
    r"|monkeypatch\.setattr\([^)\n]*\b(?:now|utcnow|today|time|_now|datetime|clock)\b"
)


def _next_leap_year(year: int) -> int:
    while not calendar.isleap(year):
        year += 1
    return year


def _extract_date_specs(source: str) -> tuple[tuple[dt.date, ...], tuple[tuple[int, int], ...]]:
    """Extract explicit-year dates and yearless `(month, day)` tuples once per file."""
    explicit: set[dt.date] = set()
    yearless: set[tuple[int, int]] = set()
    for y, m, d in _ISO.findall(source) + _CTOR.findall(source):
        try:
            explicit.add(dt.date(int(y), int(m), int(d)))
        except ValueError:
            pass
    for name, d, y in _MONTH.findall(source):
        mon = MONTHS[name.lower()]
        day_i = int(d)
        if y:
            try:
                explicit.add(dt.date(int(y), mon, day_i))
            except ValueError:
                pass
        elif 1 <= day_i <= 31:
            yearless.add((mon, day_i))
    return tuple(sorted(explicit)), tuple(sorted(yearless))


def _near_from_specs(
    explicit: tuple[dt.date, ...],
    yearless: tuple[tuple[int, int], ...],
    today: dt.date,
) -> list[dt.date]:
    """Return every explicit date >= `today - 30d` plus next occurrence of yearless month-days."""
    cutoff = today - dt.timedelta(days=WINDOW_DAYS)
    out = {d for d in explicit if d >= cutoff}
    years = (today.year, today.year + 1, _next_leap_year(today.year))
    for mon, day_i in yearless:
        for yr in years:
            try:
                cand = dt.date(yr, mon, day_i)
            except ValueError:
                continue
            if cand >= cutoff:
                out.add(cand)
                break
    return sorted(out)


def dates_in(source: str, year: int) -> list[dt.date]:
    out = []
    for y, m, d in _ISO.findall(source) + _CTOR.findall(source):
        try:
            out.append(dt.date(int(y), int(m), int(d)))
        except ValueError:
            pass
    for name, d, y in _MONTH.findall(source):
        try:
            out.append(dt.date(int(y) if y else year, MONTHS[name.lower()], int(d)))
        except ValueError:
            pass
    return out


def near_unfrozen(source: str, today: dt.date) -> list[dt.date]:
    """Dates from `today - 30d` onward in a file with no process-clock freeze; [] when safe."""
    if _FREEZE.search(source):
        return []
    explicit, yearless = _extract_date_specs(source)
    return _near_from_specs(explicit, yearless, today)


def allowlist() -> dict[str, str]:
    out = {}
    for line in ALLOWLIST.read_text().splitlines():
        if line.strip() and not line.startswith("#"):
            path, _, reason = line.partition("  ")
            out[path.strip()] = reason.strip()
    return out


_MEASURED_RUN = re.compile(r"\b(?:clock_sweep|timebomb_confirm|swept)\s+20\d\d-\d\d-\d\d\b", re.I)
_PG_TEST_PATH = re.compile(r"(?:_pg(?:_\d+)?|_real_postgres|search_recall_contract)\.py$")
_PG_SKIPPED = re.compile(
    r"\breal-Postgres\b.*\bskipped off CI\b|\bskipped off CI\b.*\breal-Postgres\b",
    re.I,
)


def allowlist_reason_is_measured(path: str, reason: str) -> bool:
    return bool(
        _MEASURED_RUN.search(reason)
        or (_PG_TEST_PATH.search(path) and _PG_SKIPPED.search(reason))
    )


def _unlisted_file_specs() -> list[tuple[str, tuple[dt.date, ...], tuple[tuple[int, int], ...]]]:
    listed = allowlist()
    self_path = Path(__file__).resolve()
    specs: list[tuple[str, tuple[dt.date, ...], tuple[tuple[int, int], ...]]] = []
    for path in sorted(TESTS.rglob("*.py")):
        rel = str(path.relative_to(BACKEND))
        if rel in listed or path.resolve() == self_path:
            continue
        src = path.read_text(errors="replace")
        if _FREEZE.search(src):
            continue
        explicit, yearless = _extract_date_specs(src)
        if explicit or yearless:
            specs.append((rel, explicit, yearless))
    return specs


def _release_run_target_files(
    env: Mapping[str, str] | None = None,
    repo_root: Path | None = None,
    diff_runner: Callable[[Path, str, str], list[str]] | None = None,
) -> set[str] | None:
    """Scope master push runs to touched test files so non-test commits never fail by calendar.

    Returns ``None`` when the full corpus must be scanned (all PRs, local runs, or master
    pushes that touch the guard or allowlist), or a set of ``backend/...``-relative paths
    (possibly empty) on a master push.
    """
    eff_env = os.environ if env is None else env
    if eff_env.get("GITHUB_EVENT_NAME") != "push" or eff_env.get("GITHUB_REF") != "refs/heads/master":
        return None

    root = REPO_ROOT if repo_root is None else repo_root
    before = ""
    after = ""
    event_path = eff_env.get("GITHUB_EVENT_PATH")
    if event_path:
        try:
            payload = json.loads(Path(event_path).read_text(encoding="utf-8"))
            before = str(payload.get("before") or "").strip()
            after = str(payload.get("after") or "").strip()
        except (OSError, ValueError, TypeError):
            pass

    head = (eff_env.get("GITHUB_SHA") or after or "HEAD").strip()
    base = before if before and before != _ZERO_SHA else f"{head}~1"

    def _default_diff(r: Path, b: str, h: str) -> list[str]:
        out = subprocess.check_output(
            ["git", "-C", str(r), "diff", "--name-only", b, h],
            text=True,
            stderr=subprocess.DEVNULL,
        )
        return [ln.strip() for ln in out.splitlines() if ln.strip()]

    runner = _default_diff if diff_runner is None else diff_runner
    try:
        changed = runner(root, base, head)
    except (OSError, subprocess.SubprocessError):
        return None

    if _SELF_REL in changed or _ALLOWLIST_REL in changed:
        return None
    return {
        p[len("backend/"):]
        for p in changed
        if p.startswith("backend/tests/") and p.endswith(".py")
    }


def test_no_unlisted_file_writes_a_near_date_without_a_freeze():
    today = dt.datetime.now(dt.timezone.utc).date()
    targets = _release_run_target_files()
    if targets is not None and not targets:
        return
    found = {}
    for rel, explicit, yearless in _unlisted_file_specs():
        if targets is not None and rel not in targets:
            continue
        near = _near_from_specs(explicit, yearless, today)
        if near:
            found[rel] = [str(d) for d in near[:3]]
    assert not found, (
        "These test files write a near or future date and never freeze the process clock, so "
        "they can fail when the calendar moves (#12252 item 3 / #14091). Freeze the clock in "
        "the file (freezegun / time_machine / monkeypatch the clock), or, if no clock ever "
        "reads the date (verified via scripts/timebomb_confirm.py --whole-clock), add the file "
        f"to tests/wall_clock_allowlist.txt with a measured sweep tag (timebomb_confirm YYYY-MM-DD or clock_sweep YYYY-MM-DD):\n{found}"
    )


def test_every_allowlist_entry_exists_and_gives_a_reason():
    for path, reason in allowlist().items():
        assert (BACKEND / path).is_file(), f"{path} is listed but gone — remove its line"
        assert reason, f"{path} has no reason"
        assert allowlist_reason_is_measured(path, reason), (
            f"{path} allowlist reason must cite a measured clock sweep "
            "(timebomb_confirm / clock_sweep / swept YYYY-MM-DD) or be a real-Postgres test "
            f"explicitly skipped off CI, not unmeasured prose: {reason!r}"
        )


# --- the guard's own control: red on an unpinned fixture, green once pinned ----------

TODAY = dt.date(2026, 11, 7)


def test_an_unpinned_near_dated_fixture_is_refused_in_every_spelling():
    for spelling in (
        'OBS_AT = "2026-11-05T12:00:00Z"',
        "NOW = datetime(2026, 11, 20, 12, 0, tzinfo=timezone.utc)",
        'name = "Will it happen by November 30?"',
        'name = "by October 31, 2026"',
    ):
        assert near_unfrozen(spelling, TODAY), spelling


def test_the_same_fixture_passes_once_the_clock_is_frozen():
    fixture = 'OBS_AT = "2026-11-05T12:00:00Z"\n'
    for freeze in (
        "from freezegun import freeze_time\n",
        'monkeypatch.setattr(module, "utcnow", lambda: OBS_AT)\n',
        'monkeypatch.setattr(kcpb, "datetime", _FrozenDateTime)\n',
        "import time_machine\n",
    ):
        assert near_unfrozen(fixture + freeze, TODAY) == [], freeze


def test_dates_outside_the_window_or_not_dates_are_left_alone():
    for source in (
        'KICKOFF = "2026-08-01T00:00:00Z"',
        'HISTORICAL = "on July 4, 2026"',
        'version = "2026-11-99"',
        'sha = 1202611070',
    ):
        assert near_unfrozen(source, TODAY) == [], source


def test_far_future_and_yearless_dates_are_refused_immediately_and_monotonically_14091():
    dec1 = dt.date(2026, 12, 1)
    for spelling in (
        'KICKOFF = "2027-06-15T00:00:00Z"',
        "EXPIRES = date(2028, 2, 15)",
        'name = "Resolved by March 31?"',
        'name = "Happens by May 2?"',
        'name = "Bonus by February 29?"',
    ):
        assert near_unfrozen(spelling, dec1), f"must refuse immediately: {spelling}"

    # Monotonicity: a date that is >30d in the past on t1 can never newly enter on t2 > t1.
    past_src = 'KICKOFF = "2026-08-01T00:00:00Z"\nHISTORICAL = "July 4, 2026"\n'
    assert near_unfrozen(past_src, dec1) == []
    for offset in range(1, 401):
        assert near_unfrozen(past_src, dec1 + dt.timedelta(days=offset)) == []


def test_partial_now_kwarg_does_not_exempt_unfrozen_calls_14091():
    # Exact failure shape from test_container_proposer_12221.py::test_13696_fable_nov26_rework_six_invariants:
    # one helper receives `now=REF_NOW` while another call uses a date literal without freezing `datetime`.
    sample = (
        "res = _build_countdown_section('x', 'POLITICS', mkts, set(), now=REF_NOW)\n"
        "hl = _derive_section_headline('dated_tiles', ['A'], rows_meta=[{'deadline_dt': datetime(2027, 12, 31)}])\n"
    )
    assert near_unfrozen(sample, dt.date(2026, 12, 1)), "partial now= must not exempt the file"
    assert near_unfrozen(sample, dt.date(2027, 1, 1)), "must stay refused on Jan 1, 2027"
    frozen = sample + 'monkeypatch.setattr(kcpb, "datetime", _FrozenDateTime)\n'
    assert near_unfrozen(frozen, dt.date(2026, 12, 1)) == []


def test_release_run_without_test_changes_cannot_fail_calendar_check_14091(tmp_path):
    ev = tmp_path / "event.json"
    ev.write_text(json.dumps({"before": "a" * 40, "after": "b" * 40}))

    master_env = {
        "GITHUB_EVENT_NAME": "push",
        "GITHUB_REF": "refs/heads/master",
        "GITHUB_SHA": "b" * 40,
        "GITHUB_EVENT_PATH": str(ev),
    }

    # 1. Master push touching only app code -> empty set (calendar check cannot fail release).
    assert _release_run_target_files(
        env=master_env,
        repo_root=tmp_path,
        diff_runner=lambda _r, _b, _h: ["backend/app/routes/events.py", "backend/app/services/example.py"],
    ) == set()

    # 2. Master push touching a test file -> only that test file.
    assert _release_run_target_files(
        env=master_env,
        repo_root=tmp_path,
        diff_runner=lambda _r, _b, _h: ["backend/tests/test_new_example.py"],
    ) == {"tests/test_new_example.py"}

    # 3. Master push touching the guard or allowlist -> full scan (None).
    assert _release_run_target_files(
        env=master_env,
        repo_root=tmp_path,
        diff_runner=lambda _r, _b, _h: [_ALLOWLIST_REL],
    ) is None
    assert _release_run_target_files(
        env=master_env,
        repo_root=tmp_path,
        diff_runner=lambda _r, _b, _h: [_SELF_REL],
    ) is None

    # 4. PR runs always scan the full corpus (None).
    assert _release_run_target_files(
        env={**master_env, "GITHUB_EVENT_NAME": "pull_request", "GITHUB_REF": "refs/pull/14091/merge"},
        repo_root=tmp_path,
        diff_runner=lambda _r, _b, _h: ["backend/app/routes/events.py"],
    ) is None

    # 5. Local runs always scan the full corpus (None).
    assert _release_run_target_files(env={}, repo_root=tmp_path) is None


def test_master_stays_green_for_400_days_forward_14091():
    start = dt.datetime.now(dt.timezone.utc).date()
    specs = _unlisted_file_specs()
    tripped: dict[str, tuple[str, list[str]]] = {}
    for offset in range(401):
        day = start + dt.timedelta(days=offset)
        for rel, explicit, yearless in specs:
            if rel in tripped:
                continue
            near = _near_from_specs(explicit, yearless, day)
            if near:
                tripped[rel] = (str(day), [str(d) for d in near[:3]])
    assert not tripped, (
        "Files that would trip within +400d with no code change (freeze the clock or record a "
        "measured sweep tag timebomb_confirm / clock_sweep YYYY-MM-DD on the allowlist): "
        f"{tripped}"
    )


def test_allowlist_refuses_unmeasured_prose_reason_14091():
    # #14160 regression guard: prose reasons without a measured clock sweep cannot pass.
    assert not allowlist_reason_is_measured(
        "tests/test_no_blank_market_titles_13387.py",
        "static title strings never read by a clock",
    )
    assert not allowlist_reason_is_measured(
        "tests/test_some_unit.py",
        "real-Postgres/Redis test, skipped off CI",
    )
    assert allowlist_reason_is_measured(
        "tests/test_some_unit.py",
        "fixture dates only (timebomb_confirm 2026-12-01)",
    )
    assert allowlist_reason_is_measured(
        "tests/test_some_unit.py",
        "fixture dates only (clock_sweep 2026-12-01)",
    )
    assert allowlist_reason_is_measured(
        "tests/integration/test_foo_pg.py",
        "real-Postgres/Redis test, skipped off CI so not clock-measured here",
    )
    assert allowlist_reason_is_measured(
        "tests/integration/test_search_recall_contract.py",
        "real-Postgres/Redis test, skipped off CI so not clock-measured here",
    )


def test_freeze_week_dec_7_8_9_2026_clean_14091():
    specs = _unlisted_file_specs()
    for day in (dt.date(2026, 12, 7), dt.date(2026, 12, 8), dt.date(2026, 12, 9)):
        hits = {}
        for rel, explicit, yearless in specs:
            near = _near_from_specs(explicit, yearless, day)
            if near:
                hits[rel] = [str(d) for d in near[:3]]
        assert not hits, f"Freeze-week regression on {day}: {hits}"


def test_the_guard_against_new_fixed_waits_holds():
    """Not about dates. This file runs in every pull request's short check (412: D); a guard
    that only reads the other tests is not picked there for a new test, so it starts here."""
    from tests import test_no_new_fixed_waits_14722 as waits

    waits.test_no_file_sleeps_and_then_asserts_more_often_than_it_did()
