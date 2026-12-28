"""Paired controls for the Daily and Rodeo writer checks. Invented copy only."""

from datetime import timedelta
from unittest.mock import Mock

import pytest

from app.utils import guess_daily_writer as daily
from app.utils import guess_rodeo_rules as rodeo
from app.utils.guess_card_quality import Answer, JudgeRubric, score_day
from tests.test_guess_daily_writer_683a import _past_now
from tests.test_guess_daily_writer_14482 import (
    _market_details_for_sample,
    _sample_written_cards,
)


def _check(card, details):
    now = _past_now()
    reasons = []
    ok = daily.validate_written_card(
        card,
        expected_step="easy",
        market_details=details,
        reference_time=now,
        day_seed=(now.date() + timedelta(days=1)).isoformat(),
        played_fps=set(),
        reasons_out=reasons,
    )
    return ok, reasons


@pytest.mark.parametrize(
    ("hint", "neutral"),
    [
        ("Luma is the clear favourite.", "Luma is the first act on stage."),
        ("Luma is odds‑on to win.", "Luma won the opening round."),
        ("The final is too close to call.", "The final is too close to the holidays."),
        ("Luma is all but certain to advance.", "All but one team advance."),
        ("Only an outside chance remains.", "Only an outside lane remains."),
        ("Luma has little chance of advancing.", "Luma had little chance to rehearse."),
        ("Luma is the underdog.", "Luma entered the second round."),
        ("Luma is projected to win.", "Luma won the opening prize last year."),
        ("The odds are in Luma’s favour.", "The final vote was in favour of a change."),
        ("Luma is a shoo-in.", "Luma is a late entry."),
        ("Luma is widely tipped to win.", "The final is open to all entrants."),
        ("Luma has a one-in-three chance.", "One in three entries came by mail."),
        ("Luma faces 3-to-1 odds.", "Luma won the first vote 3 to 1."),
        ("Forecasters put Luma at 65%.", "The hall was at 65% capacity."),
        ("The market gives Luma 65%.", "The market grew by 12%."),
        ("Traders put Luma at 52 percent.", "Market share was 52 percent."),
        ("Forecasters peg Luma at 65%.", "The market grew by 12%."),
        ("The market places Luma at 52 percent.", "The market expanded by 52 percent."),
        ("Traders predict 60% for Luma.", "Traders recorded 60% growth last year."),
        ("Bettors now peg Luma at 42.5%.", "Attendance rose by 42.5%."),
        ("Luma trades at 21%.", "Trading volume rose 21%."),
        ("Luma trades at 42¢.", "The last reading was 42 degrees."),
        ("The final is a 50–50 call.", "The final has a 50-point limit."),
    ],
)
def test_context_rejects_a_prediction_without_banning_related_facts(hint, neutral):
    assert rodeo.has_context_lean_language(hint)
    assert not rodeo.has_context_lean_language(neutral)
    prompt = "Luma wins the festival ribbon"
    assert "context_gives_away_lean" in rodeo.statement_faults(prompt, hint)
    assert "context_gives_away_lean" not in rodeo.statement_faults(prompt, neutral)
    details = _market_details_for_sample(_past_now())
    card = _sample_written_cards()[0]
    details[card["source"]["market_id"]]["description"] += " " + neutral
    for field in ("context", "sub"):
        assert _check({**card, field: hint}, details) == (
            False,
            ["context_gives_away_lean"],
        )
        assert _check({**card, field: neutral}, details) == (True, [])


@pytest.mark.parametrize(
    ("banned", "neutral", "code"),
    [
        ("The field was repriced.", "The field was repainted.", "copy-price-family"),
        ("A mispriced entry", "A prize entry", "copy-price-family"),
        ("The bookies agree.", "The bookcase is full.", "copy-bookmaker"),
        ("Two money-lines moved.", "Two finish lines moved.", "copy-moneyline"),
        ("The money  line moved.", "The ticket line moved.", "copy-moneyline"),
        ("The sports‑book opened.", "The sports hall opened.", "copy-sportsbook"),
        ("A prediction market opened.", "A farmers market opened.", "copy-market"),
        ("Implied probability rose.", "Attendance rose.", "copy-odds"),
        ("The over/under moved.", "The sign moved under the roof.", "copy-over-under"),
        ("A two-leg parlay", "A two-leg final", "copy-parlay"),
        ("The sports books agree.", "The sports desk agrees.", "copy-sportsbook"),
    ],
)
def test_same_market_vocabulary_is_refused_in_both_games(banned, neutral, code):
    assert daily.has_banned_reader_language(banned)
    assert not daily.has_banned_reader_language(neutral)
    assert code in rodeo.statement_faults(banned)
    assert code in rodeo.statement_faults("Luma wins the final", banned)
    assert not rodeo.statement_faults(neutral)


@pytest.mark.parametrize(
    "field",
    ["prompt", "short", "sub", "context", "roastHigh", "roastLow", "emoji", "extras"],
)
def test_banned_word_guard_covers_display_copy_only(field):
    card = _sample_written_cards()[0]
    details = _market_details_for_sample(_past_now())
    details[card["source"]["market_id"]]["description"] += (
        " The bookmaker sets the opening line."
    )
    assert _check(card, details) == (True, [])
    line = "The bookmaker sets the opening line."
    card[field] = ["*", line] if field == "extras" else line
    assert _check(card, details) == (False, ["banned_reader_language"])


@pytest.mark.parametrize("field", ["label", "short", "emoji"])
def test_banned_word_guard_checks_each_option(field):
    card = _sample_written_cards()[1]
    details = _market_details_for_sample(_past_now())
    assert _check(card, details) == (True, [])
    card["options"][1][field] = "Repriced"
    assert _check(card, details) == (False, ["banned_reader_language"])


@pytest.mark.parametrize("kind", ["leader", "versus"])
def test_mention_of_one_option_survives_typography_changes(kind):
    template = {"kind": kind, "options": [{"label": "O'Kay"}, {"label": "Pia Lu"}]}
    check = daily._context_names_partial_options
    assert check(template, "O’Kay performed on Saturday.")
    assert check(template, "Pia\u00a0 Lu performed on Saturday.")
    assert not check(template, "O’Kay and Pia\u00a0 Lu performed on Saturday.")
    assert not check(template, "The festival opened on Saturday.")


def test_signed_odds_do_not_include_year_ranges():
    assert daily.has_banned_reader_language("Luma at −150")
    assert not daily.has_banned_reader_language("The 2018-2019 season")


@pytest.mark.parametrize(
    ("blocked", "allowed"),
    [
        ("The mayor seeks re-election.", "The festival seeks a new director."),
        ("Mail ballots arrive tomorrow.", "The jury returns its award ballots."),
        ("Both sides agree to a cease fire.", "Both sides agree to a rematch."),
        ("The report confirms air-strikes.", "The report confirms a rail strike."),
        ("The report counts civilian casualties.", "The report counts spectators."),
        ("The court hears felony charges.", "The station charges a fee."),
        ("The criminal trial opens in spring.", "The time trial opens in spring."),
        (
            "Wildfires spread near the arena.",
            "The tournament spreads to a second arena.",
        ),
    ],
)
def test_subject_checks_on_both_paths_and_source_title(blocked, allowed):
    for check in (daily.is_disallowed_daily_subject, rodeo.is_disallowed_rodeo_subject):
        assert check(blocked)
        assert not check(allowed)
    card = _sample_written_cards()[0]
    details = _market_details_for_sample(_past_now())
    detail = details[card["source"]["market_id"]]
    source = detail["name"]
    detail.update(name=f"{source} {allowed}", owner_great=True)
    assert _check(card, details) == (True, [])
    detail.update(name=f"{source} {blocked}")
    assert _check(card, details) == (False, ["disallowed_subject"])


@pytest.mark.parametrize(
    "category",
    [
        "ncaa",
        "ncaaf",
        "ncaab",
        "NCAAF",
        "wncaab",
        "ncaam",
        "ncaaw",
        "ncaamb",
        "wncaa",
        "wncaaf",
    ],
)
@pytest.mark.parametrize(
    "check", [daily.is_disallowed_daily_subject, rodeo.is_disallowed_rodeo_subject]
)
def test_college_sports_categories_allow_mascots(check, category):
    assert not check("Hurricanes vs Duke", category=category)
    assert check("Hurricanes vs Duke", "Wildfires spread.", category=category)


@pytest.mark.parametrize("category", ["weather", "esports", "noncollege", "sportsbook"])
def test_non_sports_categories_do_not_exempt_hurricanes(category):
    for check in (daily.is_disallowed_daily_subject, rodeo.is_disallowed_rodeo_subject):
        assert check("Hurricanes make landfall.", category=category)


def test_a_sports_exception_cannot_hide_a_second_subject():
    for check in (daily.is_disallowed_daily_subject, rodeo.is_disallowed_rodeo_subject):
        assert not check("The Hurricanes play tonight.", category="hockey")
        assert check(
            "The Hurricanes play tonight.",
            "A tsunami warning was issued.",
            category="hockey",
        )
    assert rodeo.is_disallowed_rodeo_subject(
        "The senators vote tomorrow.", category="esports"
    )


def test_quality_report_records_writer_refusals_separately_from_judging():
    cards = [dict(c, id=f"invented-{i}") for i, c in enumerate(_sample_written_cards())]
    cards[0]["context"] = "A spot in the final is all but certain."
    cards[2]["sub"] = "The field was repriced."
    cards[4]["context"] = "The criminal trial opens in spring."
    steps = {"easy": cards[:5], "medium": cards[5:10], "hard": cards[10:]}
    now = _past_now()
    client = Mock()
    result = score_day(
        {"step_cards": steps},
        client,
        day=now.date() + timedelta(days=1),
        reference_time=now,
        market_details=_market_details_for_sample(now),
        rubric=JudgeRubric("test", {"neutral": {}}, {}, ""),
        prejudged={c["id"]: {"neutral": Answer(True, "Stand-in")} for c in cards},
    )
    client.judge.assert_not_called()
    assert [result.cards[i].fixed_failure for i in (0, 2, 4)] == [
        "context_gives_away_lean",
        "banned_reader_language",
        "disallowed_subject",
    ]
    assert result.pass_rates["writer_door"]["yes"] == 12
    assert result.pass_rates["neutral"]["yes"] == 15
