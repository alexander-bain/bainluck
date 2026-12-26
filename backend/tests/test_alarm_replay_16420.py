"""The replay of the checks changed for #16420, kept as a test.

Each of those checks rang on a healthy state. The danger in quieting one is the opposite
fault: a real one that nobody hears any more. So every case here has two sides, the false
alarm that has to stay quiet and, next to it, the real fault that has to ring and say
something a person can act on. Two of the real faults below were silent in the first
version of that change while every test written for it was green.

The two sides that depend on a time limit or a stored sportsbook id (#12145, #12833) need a
real database and are in tests/integration/test_linked_unsourced_priced_10529_pg.py.
"""

import asyncio
from types import SimpleNamespace
from unittest.mock import patch

import pytest

import app.tasks.matching_reconciliation as mrec
from app.tasks import bug_report_github as github
from app.tasks import data_quality_watchdog as watchdog
from app.tasks.sentinel_filing import OpenIssuesResult
from tests import test_flow_sentinel_espn_id_split_1980 as games
from tests.test_matching_reconciliation_2706 import _ROWS_12144, _Session, _unsourced


async def _nightly_game_check(ours, stored, theirs, final) -> list[dict]:
    """One settled game of ours against the game ESPN holds under its id."""
    sport = "basketball_ncaab"
    event = SimpleNamespace(**{
        **vars(games._EVENTS[1]), "event_id": 1, "espn_id": "held", "sport_key": sport,
        "home_team_name": ours[0], "away_team_name": ours[1],
        "home_score": stored[0], "away_score": stored[1],
    })
    board = {(sport, event.game_date.strftime("%Y%m%d")):
             [games._game("held", *theirs, *final, event.commence_time)]}
    group = SimpleNamespace(sport_key=sport, game_date=event.game_date, n=1)
    with patch.multiple(games, _GROUPS=[group], _EVENTS=[event]), patch.dict(games._BOARDS, board):
        session, result = await games._run(apply=True)
    assert session.score_writes == []  # the check reports; it never writes a score here
    _, flows = await games._flows({"result": result})
    return flows["espn_id_linkage_drift"]["failures"]


@pytest.mark.parametrize(("final", "rings"), [((4, 0), False), ((2, 1), True)])
async def test_another_spelling_is_quiet_and_another_final_score_is_not(final, rings):
    failures = await _nightly_game_check(
        ("Northside and Vale", "Harbor"), (4, 0), ("Northside & Vale", "Harbor"), final,
    )
    assert len(failures) == int(rings)
    if rings:
        assert "Northside and Vale vs Harbor" in failures[0]["detail"]
        assert "The remedy is the LINKAGE repair" in failures[0]["detail"]
        assert failures[0]["stored_score"] == "4-0"


_SPREAD = ("KXNBASPREAD-20JAN05AAABBB-AAA5", "Northside wins by over 5.5 points?", None, ["Yes", "No"])
_TOTAL = ("KXNBATOTAL-20JAN05AAABBB-220", "Northside at Harbor: Total Points", None, ["Over", "Under"])
_WHO_GOES_ON = ("KXPEBBLECUPADVANCE-20JAN05AAABBB", "Northside vs Harbor", None, ["Northside", "Harbor"])
_LISTED = ("KXNBAGAME-20JAN05AAABBB", "Northside at Harbor", None, ["Northside", "Harbor"])
_UNLISTED = ("KXPEBBLEMATCH-20JAN05VALREE", "Vale vs Reed", None, ["Vale", "Reed"])


@pytest.mark.parametrize(
    ("markets", "why"),
    [
        ([_SPREAD, _TOTAL, _WHO_GOES_ON], None),
        ([_SPREAD, _TOTAL, _LISTED], "the chart writer's own rules admit it and it wrote nothing"),
        ([_UNLISTED], "Kalshi series kxpebblematch is not on the chart writer's list"),
    ],
)
def test_props_are_quiet_and_a_priced_winner_with_no_line_is_not(markets, why):
    out = _unsourced(
        [(5, "kalshi", len(markets), None)],
        [(5, "kalshi", 100 + i, *market) for i, market in enumerate(markets)],
    )
    assert out["red"] is (why is not None)
    if why:
        ticket = mrec.build_body(out, mrec.receipts_hint_for(out))
        venue_id, name, *_ = markets[-1]
        assert why in ticket and venue_id in ticket and name in ticket
        assert "says which repair it needs" in ticket


def _judged_pairs(moved=None) -> dict:
    """The golden check with the two judged pairs where they were judged, or one moved."""
    pairs, _ = mrec.load_golden_baseline()
    judged = {market: (event, outside_id) for market, event, outside_id in _ROWS_12144}
    if moved:
        judged[moved] = (judged[moved][0] + 1, None)
    rows = [
        (int(p["market_id"]),
         *judged.get(int(p["market_id"]), (p["market"].get("event_id_at_capture"), None)), False)
        for p in pairs
    ]
    return asyncio.run(mrec.check_golden_pairs(_Session([rows])))


def test_two_judged_pairs_are_quiet_until_one_of_them_moves():
    assert _judged_pairs()["red"] is False
    moved = _judged_pairs(moved=59173215)
    assert moved["red"] is True and [r["market_id"] for r in moved["rows"]] == [59173215]


@pytest.mark.parametrize(
    "check_name",
    # The four open tickets this file owns: #4057, #6564, #1132, #12833.
    ["kalshi_winner_coverage", "polymarket_winner_coverage", "espn_capture_gap", "odds_api_sparsity"],
)
def test_a_repeat_alarm_never_erases_the_notes_in_a_ticket(monkeypatch, check_name):
    check = next(c for c in watchdog.CHECKS if c["name"] == check_name)
    ticket = {
        "number": 1, "title": watchdog.build_alert_issue_title(check),
        "body": "### Status update\n\nA note somebody wrote.\n\n"
                + watchdog.build_alert_issue_body(check, 1, "d"),
    }
    comments, rewritten = [], []
    monkeypatch.setattr(github, "GITHUB_TOKEN", "t")
    monkeypatch.setattr(github, "comment_on_issue", lambda _n, text: comments.append(text))
    monkeypatch.setattr(github, "update_issue_body", lambda _n, text: rewritten.append(text))
    result = watchdog.reconcile_alert_issue(
        check, 2, "d", open_issues=OpenIssuesResult(ok=True, issues=[ticket]),
        evidence="### Evidence\n\n- **game**: `Harbor at Northside`",
    )
    assert result["action"] == "commented" and rewritten == []
    assert len(comments) == 1 and "Harbor at Northside" in comments[0]
