"""Synthetic Daily bank rotation and opener checks, with no price or feedback reads."""

import hashlib
import json
from datetime import timedelta
from itertools import pairwise

import pytest

from app.utils import guess_daily as daily
from app.utils.behavioral_taste_signals import (
    GameCardRatingCounts,
    build_behavioral_taste_profile,
)
from app.utils.live_taste_model import LIVE_TASTE_SCORING_ENABLED_ENV
from tests.test_guess_daily_stock_rules_16797 import _NOW, _synthetic_day


def _stock():
    entry, details, card = _synthetic_day()
    easy = entry["step_cards"]["easy"]
    easy[-1] = card(16, "versus")
    # One cross-market pair and one comparison on a single board.
    easy[0]["options"][1]["market_id"] = 17
    details[17] = {**details[1], "outcomes": details[1]["outcomes"][1:]}
    entry["spares"]["easy"] = [card(i, "side") for i in (18, 19, 20)]
    day = _NOW.date()
    schedule = {
        "days": {
            (day - timedelta(days=8)).isoformat(): entry,
            (day - timedelta(days=1)).isoformat(): {},
        }
    }
    return day, schedule, details


def _feedback(fp, reason):
    return build_behavioral_taste_profile(
        fp, "daily", card_ratings=GameCardRatingCounts(down=40, **{reason: 40})
    )


def test_flag_off_matches_master_including_spares_without_scoring(monkeypatch):
    day, schedule, details = _stock()
    monkeypatch.setenv(LIVE_TASTE_SCORING_ENABLED_ENV, "0")
    monkeypatch.setattr(
        daily, "score_daily_card_taste", lambda _: pytest.fail("scored")
    )
    bank = daily.synthesize_daily_schedule_day(
        day,
        schedule,
        market_details=details,
        behavioral_profiles={
            "91671fa5af79": _feedback("91671fa5af79", "unknown_subject")
        },
    )
    # Full synthetic rotation serialized on master 49d4658993, scoring off.
    assert hashlib.sha256(json.dumps(bank).encode()).hexdigest() == (
        "5f6df5ac4cb41d72bd6b7a945bd0c0964c4f44e01ebca95e28dd8878d73c75af"
    )


def test_profiles_follow_fingerprint_through_synthesis_and_keep_pack_valid(monkeypatch):
    day, schedule, details = _stock()
    monkeypatch.delenv(LIVE_TASTE_SCORING_ENABLED_ENV, raising=False)
    monkeypatch.setattr(daily, "_draw_random_games_curve", lambda *_: {})
    # Keep costs independent of the number of positions and simulated days.
    calls = []

    def score(card):
        calls.append(card["id"])
        return 0.6

    monkeypatch.setattr(daily, "score_daily_card_taste", score)
    bank = daily.synthesize_daily_schedule_day(day, schedule, market_details=details)
    assert len(calls) == len(set(calls)) == 18
    first = bank["step_cards"]["easy"][0]["id"]
    fp = first.removeprefix("b_e_")
    ranked = daily.synthesize_daily_schedule_day(
        day,
        schedule,
        market_details=details,
        behavioral_profiles={fp: _feedback(fp, "not_interesting")},
    )
    assert ranked["step_cards"]["easy"][0]["id"] != first
    assert ranked["spares"]["easy"][-1]["id"] == first
    pack, sources = daily.build_daily_pack(day, ranked, details, _NOW)
    easy = pack["cards"][:5]
    assert tuple(c["kind"] for c in easy) == daily._SYNTH_STEP_KINDS["easy"]
    assert {c["answer"] > 50 for c in easy if c["kind"] == "side"} == {True, False}
    assert not any(a["ours"] and b["ours"] for a, b in pairwise(easy))
    markets = [
        {s["market_id"] for s in sources if s["card_id"] == c["id"]} for c in easy
    ]
    assert sorted(map(len, markets)) == [1, 1, 1, 1, 2]


def test_continuous_scores_break_tier_ties_before_hash_without_overriding_rules(
    monkeypatch,
):
    monkeypatch.setenv(LIVE_TASTE_SCORING_ENABLED_ENV, "1")
    monkeypatch.setattr(daily, "_deterministic_rank", lambda day, fp: fp)
    scores = {"a": 0.1, "b": 0.4, "c": 0.55, "d": 0.56, "e": 0.57, "f": 0.58, "g": 0.9}
    monkeypatch.setattr(
        daily, "score_daily_card_taste", lambda card: scores[card["id"]]
    )
    pool = [
        (
            fp,
            {
                "id": fp,
                "kind": "chance",
                "topic": "T",
                "prompt": "Fictional trial",
                "source": {"market_id": i},
            },
        )
        for i, fp in enumerate(scores, 1)
    ]
    # A second subject mention is forbidden even if the market IDs differ.
    for fp, card in pool:
        if fp in ("e", "f"):
            card["prompt"] = "Will Apple win the synthetic trial?"
    assert [daily.card_taste_rank_key(c)[0] for _, c in pool[:3]] == [2, 1, 0]
    chosen = daily._pick_step_primaries(
        "fixture",
        "hard",
        pool,
        desired_kinds=("chance",) * 5,
        recent_fps={"g"},
        topic_counts={"T": 0},
        topics=("T",),
    )
    assert [fp for fp, _ in chosen] == ["f", "d", "c", "b", "a"]


@pytest.mark.parametrize(
    ("reason", "opener"),
    [("not_interesting", "a"), ("unknown_subject", "a"), ("confusing", "c")],
)
def test_opener_uses_interest_and_skips_an_illegal_swap(monkeypatch, reason, opener):
    monkeypatch.setenv(LIVE_TASTE_SCORING_ENABLED_ENV, "1")
    scores = {"a": 0.6, "b": 0.8, "c": 0.61, "d": 0.7, "e": 0.9}
    monkeypatch.setattr(
        daily, "score_daily_card_taste", lambda card: scores[card["id"]]
    )
    chosen = [
        (fp, {"id": fp, "kind": kind, "ours": fp in ("b", "e")})
        for fp, kind in zip(scores, daily._SYNTH_STEP_KINDS["easy"])
    ]
    out = daily._promote_best_easy_opener(
        chosen, behavioral_profiles={"c": _feedback("c", reason)}
    )
    assert out[0][0] == opener
    assert [fp for fp, _ in out[1::2]] == ["b", "d"]
    assert out[-1][0] == "e"
    assert chosen[0][0] == "a"


@pytest.mark.parametrize("order", [("a", "b"), ("b", "a")])
def test_confusing_votes_cannot_lift_a_two_vote_opener_above_three(monkeypatch, order):
    monkeypatch.setenv(LIVE_TASTE_SCORING_ENABLED_ENV, "1")
    sides = {fp: {"kind": "side", "prompt": f"Trial {fp}"} for fp in order}
    first, last = order
    chosen = [(first, sides[first]), ("v", {"kind": "versus"}), (last, sides[last])]
    assert daily.card_taste_rank_key(sides["a"]) == daily.card_taste_rank_key(
        sides["b"]
    )

    def profile(fp, up, confusing=0):
        counts = GameCardRatingCounts(up=up, down=confusing, confusing=confusing)
        return build_behavioral_taste_profile(fp, "daily", card_ratings=counts)

    before, after = profile("a", 2), profile("a", 2, confusing=3)
    assert before.interest_score == after.interest_score
    assert before.interest_n_eff == after.interest_n_eff == 2
    assert after.craft_score < before.craft_score
    for candidate in (before, after):
        ranked = daily._promote_best_easy_opener(
            chosen, behavioral_profiles={"a": candidate, "b": profile("b", 3)}
        )
        assert ranked[0][0] == "b"
    assert daily.card_taste_rank_key(sides["a"], before) == daily.card_taste_rank_key(
        sides["a"], after
    )


def test_equal_scores_prefer_familiarity_then_tension_and_keep_exact_ties(monkeypatch):
    monkeypatch.setenv(LIVE_TASTE_SCORING_ENABLED_ENV, "1")
    monkeypatch.setattr(daily, "score_daily_card_taste", lambda _: 0.6)
    plain = {"kind": "side", "prompt": "A fictional event", "answer": 40}
    known = dict(plain, prompt="Apple wins a fictional contest", answer=90)
    close = dict(known, answer=38)
    key = daily.card_taste_rank_key
    assert key(close) < key(known) < key(plain)
    chosen = [("a", known), ("b", {"kind": "versus"}), ("c", close)]
    assert daily._promote_best_easy_opener(chosen)[0][0] == "c"
    chosen[0] = ("a", close)
    assert daily._promote_best_easy_opener(chosen) == chosen
