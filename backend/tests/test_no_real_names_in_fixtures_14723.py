"""A server test makes its people up: graders, players, admins and owners (#14723).

LEFT is how many lines each file still has to change. One line more fails; one line
fewer fails too, until the number here is lowered.

A line counts when a whole quoted value is one of the values below. A comment or a docstring that says who decided something does not count,
and neither does a player who shares the first name.

`test_import_convention_guard.py` starts this guard, because that file runs in
every pull request's short check. The check picks tests by what they import, so on
its own a guard that only reads the other tests would first go red on master (#15387).
"""

from __future__ import annotations

import re
from functools import cache
from hashlib import sha256
from pathlib import Path

TESTS = Path(__file__).resolve().parent

#: The first 16 characters of the sha256 of each value, lower-case, so that this
#: file does not print them once more.
REAL = frozenset(
    {
        "4135aa9dc1b842a6",
        "39a846ede58ae67e",
        "19e28d0da5cbf8be",
        "8e9b9bd1900422ac",
        "7f537738d63c50b2",
        "bf4aa4b6c922ee1d",
        "f92729f32943daaa",
    }
)

QUOTED = re.compile(r"""(["'])([^"'`\\\n]{3,40})\1""")
ADDRESS = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z]{2,})+")

LEFT: dict[str, int] = {
    "integration/test_container_nfl_publication_5341_pg.py": 3,
    "integration/test_container_nfl_relocation_5344_pg.py": 2,
    "test_admin_discover_label_eval_runs.py": 2,
    "test_admin_judgments.py": 16,
    "test_admin_pairwise.py": 1,
    "test_all_grades_export_861.py": 2,
    "test_blind_deck_v2_13553a.py": 1,
    "test_blind_decks_363a.py": 2,
    "test_bug_report_triage_m1_15268.py": 2,
    "test_client_timing_contract.py": 1,
    "test_converge_label_stores.py": 1,
    "test_create_plan_address_injectivity.py": 1,
    "test_cu_fact_labeling_13900.py": 6,
    "test_export_discover_labeled_dataset.py": 3,
    "test_export_grouping_grades_9937.py": 3,
    "test_funnel_campaigns_15210.py": 2,
    "test_game_nuggets_13511.py": 1,
    "test_game_nuggets_grade_save_13511.py": 5,
    "test_gold_label_store_convergence.py": 5,
    "test_google_signin_profile_fields_fit_their_columns_7047.py": 7,
    "test_grade_any_slate_11937.py": 2,
    "test_grade_deals_only_drawn_cards_11937.py": 2,
    "test_grade_deck_extra_set_11937.py": 1,
    "test_grade_side_by_side_11937.py": 2,
    "test_grouping_grade_page_12373.py": 6,
    "test_grouping_kind_proposer_9937.py": 7,
    "test_guess_daily_443a_12619.py": 7,
    "test_guess_follow_and_solo_14505.py": 4,
    "test_guess_return_counts_569a.py": 1,
    "test_guess_user_games_sync_15024.py": 4,
    "test_label_batch_mixing_11996.py": 12,
    "test_midterms_publication.py": 1,
    "test_morning_digest_labeling_nudge.py": 4,
    "test_ranking_downranks_13645.py": 1,
    "test_ranking_grade_page_12095.py": 9,
    "test_ranking_scorecard_12095.py": 3,
    "test_reviewer_tier_gate.py": 3,
    "test_rodeo_in_play_grades_act_15868.py": 1,
    "test_season_discovery_index_packet_2316.py": 1,
}


@cache
def is_real(value: str) -> bool:
    plain = re.sub(r"[^a-z0-9@.: ]", "", value.replace("%20", " ").lower()).strip()
    return sha256(plain.encode()).hexdigest()[:16] in REAL


def named_lines(text: str) -> list[int]:
    """The numbers of the lines that name a real person."""
    return [
        number
        for number, line in enumerate(text.splitlines(), 1)
        if (
            not line.lstrip().startswith("#")
            and any(is_real(match[2]) for match in QUOTED.finditer(line))
        )
        or ("@" in line and any(is_real(address) for address in ADDRESS.findall(line)))
    ]


def scan(tests: Path) -> dict[str, list[int]]:
    found = {
        path.relative_to(tests).as_posix(): named_lines(
            path.read_text(encoding="utf-8", errors="ignore")
        )
        for path in sorted(tests.rglob("*.py"))
    }
    return {path: lines for path, lines in found.items() if lines}


def differences(found: dict[str, list[int]], left: dict[str, int]) -> list[str]:
    """One sentence for every file whose number is not the one written down."""
    said = []
    for path in sorted(found.keys() | left.keys()):
        lines, allowed = found.get(path, []), left.get(path, 0)
        if len(lines) > allowed:
            said.append(
                f"{path}: {len(lines)} lines name a real person, {allowed} allowed (lines {lines}). "
                "Use Casey, Casey Sample, Test Admin or owner@example.com."
            )
        elif len(lines) < allowed:
            said.append(
                f"{path}: only {len(lines)} left. Lower its number in LEFT from {allowed}."
            )
    return said


def test_no_test_gains_a_real_name():
    assert differences(scan(TESTS), LEFT) == []


def test_the_guard_sees_one_more_and_one_fewer(monkeypatch, tmp_path):
    """With an invented person in place of the real one."""
    invented = {
        sha256(v.encode()).hexdigest()[:16]
        for v in ("robin", "robin example", "robin@example.org")
    }
    monkeypatch.setattr(f"{__name__}.REAL", invented)
    is_real.cache_clear()
    (tmp_path / "test_x.py").write_text(
        "# Robin decided this, and robin's rule stays\n"
        'grader = "Robin"\n'
        "name = ' Robin Example! '\n"
        'header = "Robin%20Example"\n'
        'to = "Reply to ROBIN@example.org today"\n'
        'player = "Robin Exampleson"\n'
        'club = "Robins"\n'
        '"""Robin: "leave this rule as it is"."""\n'
        "text = `Robin`\n"
    )
    found = scan(tmp_path)
    is_real.cache_clear()
    assert found == {"test_x.py": [2, 3, 4, 5]}
    assert differences(found, {"test_x.py": 4}) == []
    assert (
        "4 lines name a real person, 3 allowed"
        in differences(found, {"test_x.py": 3})[0]
    )
    assert "Lower its number" in differences(found, {"test_x.py": 5})[0]
    assert "only 0 left" in differences({}, {"gone.py": 1})[0]


def test_the_short_check_starts_this_guard():
    always = (TESTS / "test_import_convention_guard.py").read_text(
        encoding="utf-8"
    )
    assert "test_no_real_names_in_fixtures_14723" in always
