"""Your Probability Radar: the numbers, each rule by itself (#16662).

No database and no model. Every row here is made up.

What these hold down:

* "Against 50% luck" is true: over every guess a random player can make, the calls
  counted here are right exactly half the time, whatever the card's own number is.
* A number from few picks is shown with its count and never called a strength.
* The words under the progress bar are worked out in one place, for both ways to
  earn an edition.
* A model's report is thrown away when it says a number that is not on the card.
"""

from __future__ import annotations

import itertools

import pytest

from app.utils import guess_rodeo_rules
from app.utils import probability_radar as radar
from app.utils.friends_round import PAIRS_PER_ROUND


def slider(guess: int, answer: int, topic: str = "Sports") -> dict:
    return {
        "card_kind": "chance",
        "topic": topic,
        "guess_value": guess,
        "answer_value": answer,
        "abs_error": abs(guess - answer),
        "is_correct": abs(guess - answer) <= 10,
    }


def tap(right: bool | None, topic: str = "Stars", kind: str = "side") -> dict:
    return {
        "card_kind": kind,
        "topic": topic,
        "guess_value": 0,
        "answer_value": 64,
        "abs_error": None,
        "is_correct": right,
    }


# ── A call, and why luck is exactly 50% ─────────────────────────────────────


@pytest.mark.parametrize(
    "guess, answer, credit",
    [
        (70, 80, 2),
        (51, 99, 2),
        (30, 10, 2),
        (70, 20, 0),
        (49, 51, 0),
        (50, 80, 1),
        (50, 20, 1),
        (80, 50, None),
        (50, 50, None),
    ],
)
def test_a_slider_call_is_which_side_of_50_it_landed_on(guess, answer, credit):
    assert radar.call_credit(slider(guess, answer)) == credit


@pytest.mark.parametrize("answer", [0, 1, 12, 49, 51, 77, 100])
def test_a_random_guess_is_right_exactly_half_the_time_on_a_slider(answer):
    """Pure Luck draws a whole number from 0 to 100. That is what 50% is measured on."""
    credits = [radar.call_credit(slider(guess, answer)) for guess in range(101)]
    assert None not in credits
    assert sum(credits) == len(credits)  # doubled credit: half of 2 per guess


def test_a_two_way_pick_counts_and_a_wider_one_does_not():
    assert radar.call_credit(tap(True)) == 2
    assert radar.call_credit(tap(False, kind="versus")) == 0
    assert radar.call_credit(tap(None)) is None
    # Four options, a leader board, a count: a random guess is not right half the time.
    for kind in ("four", "leader", "count", "duo", ""):
        assert radar.call_credit(tap(True, kind=kind)) is None


def test_a_slider_nobody_moved_is_not_a_call():
    untouched = slider(0, 80) | {"abs_error": None}
    assert radar.call_credit(untouched) is None
    assert radar.bucket_bias([untouched]) == []


@pytest.mark.parametrize("bad", [None, "", "abc", float("nan"), 140, -3, True])
def test_a_value_that_is_not_a_chance_is_left_out(bad):
    assert radar.call_credit(slider(60, 70) | {"guess_value": bad}) is None
    assert radar.call_credit(slider(60, 70) | {"answer_value": bad}) is None


# ── Where you beat the crowd ────────────────────────────────────────────────


def test_topic_accuracy_is_measured_against_50_and_carries_its_count():
    answers = (
        [slider(70, 80, "Stars")] * 9
        + [slider(70, 20, "Stars")] * 3
        + [slider(70, 80, "Sports")] * 12
        + [slider(30, 80, "Sports")] * 13
    )
    got = radar.topic_accuracy(answers)
    stars, sports = got["topics"]
    assert (stars["label"], stars["percent"], stars["vs_luck"], stars["picks"]) == (
        "Movies, TV and music",
        75,
        25,
        12,
    )
    assert (sports["label"], sports["percent"], sports["vs_luck"], sports["picks"]) == (
        "Sports",
        48,
        -2,
        25,
    )
    assert got["overall"] == {"picks": 37, "percent": 57, "vs_luck": 7, "enough": True}


def test_few_picks_are_counted_but_never_ranked_first():
    answers = [slider(70, 80, "Space and tech")] * (radar.MIN_TOPIC_PICKS - 1)
    answers += [slider(70, 80, "Sports")] * 3 + [slider(70, 20, "Sports")] * 3
    topics = radar.topic_accuracy(answers)["topics"]
    assert [(t["key"], t["percent"], t["enough"]) for t in topics] == [
        ("sports", 50, True),
        ("tech", 100, False),
    ]
    summary = radar.build_summary(answers, [], {})
    assert radar.headline_facts(summary)["sharpest"]["key"] == "sports"


def test_nothing_played_is_no_accuracy_not_zero():
    assert radar.topic_accuracy([]) == {"overall": None, "topics": []}
    assert radar.topic_accuracy([tap(True, kind="four")])["overall"] is None


def test_a_guess_of_50_is_half_a_call_and_rounds_up():
    got = radar.topic_accuracy([slider(50, 80), slider(70, 80), slider(70, 20)])
    assert got["overall"]["percent"] == 50  # 1.5 of 3
    assert radar.topic_accuracy([slider(50, 80)] * 3)["overall"]["percent"] == 50


@pytest.mark.parametrize(
    "stored, key",
    [
        ("Sports", "sports"),
        ("Stars", "screen"),
        ("Screen and music", "screen"),
        ("Space and tech", "tech"),
        ("World and money", "world"),
        ("Odd stuff", "odd"),
        ("general", "odd"),
        ("", "odd"),
        (None, "odd"),
    ],
)
def test_every_name_a_game_stores_has_one_radar_topic(stored, key):
    assert radar.topic_key(stored) == key


def test_the_rodeo_topics_mean_here_what_they_mean_in_the_rodeo():
    """If the Rodeo files a kind of market under another topic, this fails."""
    for filed, rodeo_topic in guess_rodeo_rules._TOPIC_MAP.items():
        assert radar.topic_key(filed) == radar.topic_key(rodeo_topic), filed


@pytest.mark.parametrize(
    "profile_topic, category, key",
    [
        ("politics", "basketball", "world"),
        ("", "entertainment", "screen"),
        (None, "weather", "world"),
        (None, "health", "odd"),
        (None, "basketball", "sports"),
        (None, "", None),
        (None, None, None),
    ],
)
def test_a_markets_topic_comes_from_its_profile_then_its_category(
    profile_topic, category, key
):
    non_sport = {"politics", "entertainment", "weather", "health", "other"}
    assert (
        radar.market_topic_key(profile_topic, category, non_sport_categories=non_sport)
        == key
    )


# ── Your probability bias ───────────────────────────────────────────────────


def test_bias_is_the_average_gap_to_the_worlds_number_by_bucket():
    answers = (
        [slider(30, 16)] * 5  # +14 on long shots
        + [slider(70, 82)] * 6  # -12 on favorites
        + [slider(41, 40)] * 5  # +1: close
        + [slider(60, 55)] * 2  # too few to say
    )
    by_key = {b["key"]: b for b in radar.bucket_bias(answers)}
    assert (by_key["long_shots"]["points"], by_key["long_shots"]["lean"]) == (14, "high")
    assert (by_key["favorites"]["points"], by_key["favorites"]["lean"]) == (-12, "low")
    assert (by_key["underdogs"]["points"], by_key["underdogs"]["lean"]) == (1, "close")
    assert by_key["likely"]["enough"] is False and by_key["likely"]["picks"] == 2
    lean = radar.headline_facts(radar.build_summary(answers, [], {}))["lean"]
    assert lean["key"] == "long_shots"


@pytest.mark.parametrize(
    "answer, key",
    [(0, "long_shots"), (24, "long_shots"), (25, "underdogs"), (49, "underdogs"),
     (50, "likely"), (74, "likely"), (75, "favorites"), (100, "favorites")],
)
def test_every_chance_falls_in_exactly_one_bucket(answer, key):
    assert [b["key"] for b in radar.bucket_bias([slider(40, answer)])] == [key]


def test_half_a_point_rounds_away_from_zero_both_ways():
    high = radar.bucket_bias([slider(13, 10), slider(14, 10)])[0]
    low = radar.bucket_bias([slider(7, 10), slider(6, 10)])[0]
    assert (high["points"], low["points"]) == (4, -4)


# ── Your Taste Radar ────────────────────────────────────────────────────────


def pick(verdict: str, a: str | None, b: str | None) -> dict:
    return {"verdict": verdict, "topic_a": a, "topic_b": b}


def test_taste_is_the_share_of_cards_called_fun_by_topic():
    picks = (
        [pick("a_better", "world", "sports")] * 9
        + [pick("both_great", "world", "sports")] * 0
        + [pick("b_better", "world", "sports")] * 2
    )
    got = radar.taste_radar(picks)
    world, sports = got["topics"]
    assert (world["key"], world["percent"], world["fun"], world["cards"]) == ("world", 82, 9, 11)
    assert (sports["key"], sports["percent"], sports["fun"], sports["cards"]) == ("sports", 18, 2, 11)
    assert (got["pairs"], got["cards"], got["percent"]) == (11, 22, 50)


def test_both_and_neither_count_for_both_cards():
    got = radar.taste_radar(
        [pick("both_great", "tech", "tech"), pick("both_dull", "tech", "tech")]
    )
    assert got["topics"][0] | {"label": ""} == {
        "key": "tech", "label": "", "cards": 4, "fun": 2, "percent": 50, "enough": True,
    }


def test_a_card_without_a_topic_counts_in_the_total_only():
    got = radar.taste_radar([pick("a_better", None, "sports"), pick("oops", "sports", "sports")])
    assert (got["pairs"], got["cards"], got["percent"]) == (1, 2, 50)
    assert [(t["key"], t["cards"], t["enough"]) for t in got["topics"]] == [("sports", 1, False)]


# ── Editions: when one is earned, and the words under the bar ───────────────


def counts(**changed: int) -> dict:
    return {"game_rounds": 0, "daily_rounds": 0, "game_picks": 0, "graded_pairs": 0} | changed


def step(counts_now: dict, last: dict | None, *, editions: int, **kw) -> dict:
    options = {"can_grade": True, "daily_played_today": False} | kw
    return radar.progress(counts_now, last, editions=editions, **options)


def test_the_first_edition_takes_one_game_round_or_six_pairs():
    assert step(counts(), None, editions=0)["earned"] is False
    assert step(counts(game_rounds=1, game_picks=5), None, editions=0)["earned"] is True
    assert step(counts(graded_pairs=PAIRS_PER_ROUND), None, editions=0)["earned"] is True
    almost = step(counts(graded_pairs=PAIRS_PER_ROUND - 1), None, editions=0)
    assert (almost["earned"], almost["percent"]) == (False, 83)
    # Game picks with no finished round are not a round.
    assert step(counts(game_picks=40), None, editions=0)["earned"] is False


@pytest.mark.parametrize(
    "more, earned",
    [
        ({"graded_pairs": 6}, True),
        ({"graded_pairs": 5}, False),
        ({"game_picks": 10}, True),
        ({"game_picks": 9}, False),
        ({"daily_rounds": 1}, True),
        ({"game_rounds": 1}, False),
        ({"graded_pairs": 5, "game_picks": 9}, False),
    ],
)
def test_each_later_edition_takes_six_pairs_ten_picks_or_one_daily(more, earned):
    last = counts(game_rounds=3, daily_rounds=2, game_picks=31, graded_pairs=14)
    now = {key: last[key] + more.get(key, 0) for key in last}
    assert step(now, last, editions=1)["earned"] is earned


def test_the_issues_own_example_reads_as_written():
    last = counts(game_rounds=1, daily_rounds=1, game_picks=10, graded_pairs=6)
    got = step(last | {"graded_pairs": 10}, last, editions=1)
    assert (got["edition"], got["percent"], got["pairs_done"]) == (2, 67, 4)
    assert got["line"] == (
        "Edition 2 is 67% unlocked. Grade 2 more pairs or finish today's Daily "
        "to refresh your scout report."
    )
    assert [(s["kind"], s["left"], s["href"]) for s in got["steps"]] == [
        ("grade", 2, "/grade"),
        ("daily", 1, "/guess"),
    ]


def test_the_line_never_sends_somebody_to_a_page_that_is_closed_to_them():
    last = counts(game_rounds=1, daily_rounds=1, game_picks=10)
    reader = step(last | {"game_picks": 13}, last, editions=1, can_grade=False)
    assert reader["line"] == (
        "Edition 2 is 30% unlocked. Finish today's Daily to refresh your scout report."
    )
    assert [s["kind"] for s in reader["steps"]] == ["daily"]
    # A reader's pairs, if any were ever saved, do not fill a bar they cannot move.
    assert step(counts(graded_pairs=5), None, editions=0, can_grade=False)["percent"] == 0


def test_when_todays_daily_is_done_the_line_names_what_can_still_be_played():
    last = counts(game_rounds=1, daily_rounds=1, game_picks=10)
    got = step(last | {"game_picks": 16}, last, editions=1, daily_played_today=True)
    assert got["line"] == (
        "Edition 2 is 60% unlocked. Grade 6 more pairs or make 4 more game picks in "
        "the Rodeo or a Showdown to refresh your scout report."
    )
    one = step(last | {"game_picks": 19, "graded_pairs": 5}, last, editions=1, daily_played_today=True)
    assert "Grade 1 more pair or make 1 more game pick in" in one["line"]
    first = step(counts(graded_pairs=2), None, editions=0, daily_played_today=True)
    assert first["line"] == (
        "Edition 1 is 33% unlocked. Grade 4 more pairs or finish a Showdown or a "
        "Rodeo run to unlock your scout report."
    )


def test_an_earned_edition_says_so_and_a_bar_is_never_full_before_that():
    last = counts(game_picks=10)
    assert step(last | {"game_picks": 20}, last, editions=3)["line"] == "Edition 4 is ready."
    assert step(last | {"game_picks": 20}, last, editions=3)["percent"] == 100
    for pairs, picks in itertools.product(range(6), range(10)):
        got = step(last | {"graded_pairs": pairs, "game_picks": 10 + picks}, last, editions=1)
        assert got["earned"] is False and 0 <= got["percent"] <= 99


def test_counts_that_went_down_are_not_negative_progress():
    last = counts(game_picks=30, graded_pairs=12)
    got = step(counts(game_picks=28, graded_pairs=9), last, editions=1)
    assert (got["percent"], got["pairs_done"], got["picks_done"]) == (0, 0, 0)


# ── What moved, and the plain report ────────────────────────────────────────

#: One made-up player: 9 of 12 film calls right, 14 points high on five long shots
#: that are too thinly spread over topics to be anybody's strength.
ANSWERS = (
    [slider(70, 80, "Stars")] * 9
    + [slider(40, 60, "Stars")] * 3
    + [slider(30, 16, "Sports")] * 3
    + [slider(30, 16, "Odd stuff")] * 2
)


def summary_of(answers, picks=()) -> dict:
    return radar.build_summary(list(answers), list(picks), {})


PICKS = [{"verdict": "a_better", "topic_a": "world", "topic_b": "sports"}] * 9 + [
    {"verdict": "b_better", "topic_a": "world", "topic_b": "sports"}
] * 2


def test_what_moved_needs_enough_picks_in_both_editions():
    before = summary_of([slider(70, 80)] * 12 + [slider(30, 80)] * 13 + [slider(70, 80, "Stars")] * 2)
    now = summary_of([slider(70, 80)] * 20 + [slider(30, 80)] * 15 + [slider(70, 80, "Stars")] * 9)
    moves = radar.edition_delta(before, now)
    assert [(m["key"], m["from"], m["to"], m["change"], m["moved"]) for m in moves] == [
        ("sports", 48, 57, 9, True)
    ]
    assert radar.delta_line(2, moves) == (
        "Since Edition 1: your Sports accuracy moved +9 points (48% to 57%)."
    )
    assert radar.edition_delta(None, now) == []
    assert radar.delta_line(2, []) is None


def test_a_topic_that_held_is_said_to_have_held():
    same = summary_of([slider(70, 80, "Stars")] * 9 + [slider(70, 20, "Stars")] * 3)
    moves = radar.edition_delta(same, same)
    assert radar.delta_line(3, moves) == (
        "Since Edition 2: your Movies, TV and music accuracy held at 75%."
    )


def test_the_plain_report_is_two_or_three_sentences_from_the_numbers_alone():
    summary = summary_of(ANSWERS, PICKS)
    report = radar.fallback_scout_report(summary, number=1)
    assert report == (
        "Your sharpest topic is Movies, TV and music: 75% of 12 calls right, +25 points "
        "against pure luck. On long shots (under 25%) you guess 14 points above the "
        "world's number. You are 82% likely to call a World and money card fun, from "
        "11 cards."
    )
    # It passes the check a model's words have to pass.
    assert radar.clean_scout_text(report, summary, number=1) == report


@pytest.mark.parametrize(
    "answers, picks, opening",
    [
        ([], [], "Edition 1 is open."),
        ([slider(70, 80)] * 2, [], "So far you have called 100% of 2 picks right"),
        ([], [pick("a_better", "sports", "sports")], "You called 50% of 2 cards fun."),
    ],
)
def test_the_plain_report_is_never_empty_and_never_claims_a_strength_from_few_picks(
    answers, picks, opening
):
    report = radar.fallback_scout_report(summary_of(answers, picks), number=1)
    assert report.startswith(opening)
    assert "sharpest" not in report and "likely to call" not in report
    assert 2 <= report.count(". ") + 1 <= 3


# ── A model's words ─────────────────────────────────────────────────────────

SUMMARY = summary_of(ANSWERS, PICKS)
GOOD = (
    "You read Movies, TV and music better than a coin, at 75% over 12 calls. "
    "Long shots pull you 14 points above the world's number."
)


def test_a_report_that_keeps_to_the_card_is_kept():
    assert radar.clean_scout_text(f'  "{GOOD}"\n', SUMMARY, number=1) == GOOD


@pytest.mark.parametrize(
    "text, why",
    [
        ("", "nothing"),
        (None, "nothing"),
        ("You are sharp on awards.", "one sentence"),
        (GOOD.replace("75%", "76%"), "a number that is not on the card"),
        (GOOD.replace("12 calls", "13 calls"), "a count that is not on the card"),
        (GOOD + " You beat 90% of players.", "a comparison nobody worked out"),
        (GOOD + " One more. And another. And a fifth.", "too many sentences"),
        (GOOD.replace("better than a coin", "like a sharp bettor"), "a betting word"),
        (GOOD.replace("12 calls.", "12 calls!"), "an exclamation mark"),
        (GOOD + " " + "Word " * 90 + "end.", "too long"),
        (GOOD[:-1], "no full stop at the end"),
    ],
)
def test_a_report_that_breaks_a_rule_is_thrown_away(text, why):
    assert radar.clean_scout_text(text, SUMMARY, number=1) is None, why


def test_the_model_is_shown_numbers_and_nothing_about_the_person():
    system, user = radar.scout_prompt(SUMMARY | {"delta": []}, number=2)
    assert system["role"] == "system" and "ONLY the numbers" in system["content"]
    sent = user["content"]
    assert '"edition": 2' in sent and '"percent": 75' in sent
    for private in ("user_id", "email", "name\"", "market_id", "title"):
        assert private not in sent


def test_the_model_is_told_the_length_it_must_keep_to():
    system, _ = radar.scout_prompt(SUMMARY | {"delta": []}, number=2)
    assert f"under {radar.SCOUT_ASK_CHARS} characters" in system["content"]
    # Asked for less than is accepted, so a slightly long answer is still kept.
    assert radar.SCOUT_ASK_CHARS < radar.SCOUT_MAX_CHARS
    sentence = "You " + "read the room and " * 8 + "keep going. "
    fits, too_long = (sentence * 2).strip(), (sentence * 3).strip()
    assert len(fits) <= radar.SCOUT_MAX_CHARS < len(too_long)
    assert radar.clean_scout_text(fits, SUMMARY, number=1) == fits
    assert radar.clean_scout_text(too_long, SUMMARY, number=1) is None


# ── Three live markets ──────────────────────────────────────────────────────


def card(market_id: int, topic: str) -> dict:
    return {
        "market_id": market_id,
        "topic": topic,
        "title": f"Made-up market {market_id}",
        "answer": None,
        "percent": 40 + market_id,
    }


def test_wheelhouse_goes_topic_by_topic_and_skips_what_was_played():
    cards = [card(1, "sports"), card(2, "sports"), card(3, "screen"), card(4, "world"), card(5, "screen")]
    got = radar.pick_wheelhouse(cards, ["screen", "sports"], seen=[3])
    assert [(c["market_id"], c["topic"], c["href"]) for c in got] == [
        (5, "screen", "/futures/5"),
        (1, "sports", "/futures/1"),
        (2, "sports", "/futures/2"),
    ]
    assert radar.pick_wheelhouse(cards, []) == []
    assert radar.pick_wheelhouse([], ["sports"]) == []


def test_a_rodeo_card_number_is_a_card_and_never_a_market():
    answers = [
        {"card_id": "srv-4501", "market_id": 4501},  # as the website saves a Rodeo card
        {"card_id": "m-77-x", "market_id": 77},
        {"card_id": "e1", "market_id": None},  # a Daily card names no market
        {"card_id": " SRV-9 ", "market_id": 9},
        {"card_id": "srv-4501", "market_id": 4501},  # played twice
        {"card_id": "srv-12", "market_id": None},
        {"card_id": "h2", "market_id": 0},
        {"card_id": None, "market_id": "31"},
    ]
    refs = radar.played_refs(answers)
    assert refs == [("card", 4501), ("market", 77), ("card", 9), ("card", 12), ("market", 31)]
    # Card 9 is about a game, and card 12 is gone from the bank: neither names a market,
    # and neither number is ever used in a market's place.
    assert radar.played_markets(refs, {4501: 80001, 9: None}) == [80001, 77, 31]
    assert radar.played_markets(refs, {}) == [77, 31]
    assert radar.played_refs([]) == [] and radar.played_markets([], {4501: 1}) == []


def test_two_cards_on_one_market_are_one_played_market():
    refs = radar.played_refs(
        [{"card_id": "srv-1", "market_id": 1}, {"card_id": "srv-2", "market_id": 2}]
    )
    assert radar.played_markets(refs, {1: 500, 2: 500}) == [500]


def test_wheelhouse_topics_put_proven_strengths_before_thin_ones():
    summary = summary_of(
        [slider(70, 80, "Space and tech")] * 2 + [slider(70, 80)] * 3 + [slider(70, 20)] * 3,
        [pick("a_better", "world", "screen")] * 5,
    )
    assert radar.wheelhouse_topics(summary) == ["sports", "world", "screen", "tech"]
