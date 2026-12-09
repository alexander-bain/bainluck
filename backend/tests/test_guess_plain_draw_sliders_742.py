"""Tests for Decision 742: plain draw for Pure Luck's slider guesses.

Covers:
1. Same day seed and cards always return the exact same draws (None on tap cards,
   single-pass deterministic integer draws in ``0..max_guess(card)`` on slider cards).
2. Changing any slider card's answer (or omitting ``answer`` completely) never
   changes Pure Luck's slider numbers in ``_draw_coin_sliders`` or ``build_daily_pack``.
3. Different day seeds yield different slider draws, and ``pure_luck_answers_for_pack``
   returns the plain-drawn slider values unchanged.
"""

from __future__ import annotations

import copy
from datetime import date, datetime, time, timezone

from app.utils.guess_daily import (
    DUO_BASE,
    _draw_coin_sliders,
    _seeded_rng,
    build_daily_pack,
    max_guess,
    pure_luck_answers_for_pack,
)


def _sample_cards(*, answer_offset: int = 0, omit_slider_answer: bool = False) -> list[dict]:
    cards: list[dict] = [
        {
            "id": "e1",
            "kind": "side",
            "answer": 62,
            "options": [{"label": "Over 50%", "percent": 62}, {"label": "Under 50%", "percent": 38}],
        },
        {
            "id": "m1",
            "kind": "four",
            "options": [20, 40, 62, 80],
            "answerSlot": 2,
        },
        {
            "id": "h1",
            "kind": "chance",
            "answer": (18 + answer_offset) % 101,
        },
        {
            "id": "h2",
            "kind": "chance",
            "answer": (77 + answer_offset) % 101,
        },
        {
            "id": "h3",
            "kind": "count",
            "min": 0,
            "max": 40,
            "unit": "pts",
            "answer": (14 + answer_offset) % 41,
        },
        {
            "id": "h4",
            "kind": "duo",
            "answer": ((25 + answer_offset) % 101) * DUO_BASE + ((65 + answer_offset) % 101),
        },
    ]
    if omit_slider_answer:
        for c in cards[2:]:
            c.pop("answer", None)
    return cards


def test_draw_coin_sliders_is_deterministic_single_pass_without_reading_answers():
    cards = _sample_cards()
    first = _draw_coin_sliders(cards, "plain-draw-day-a")
    repeat = _draw_coin_sliders(cards, "plain-draw-day-a")
    assert first == repeat

    # Tap slots remain None; slider slots match one single draw per slider from seeded RNG.
    assert first[:2] == [None, None]
    rng = _seeded_rng("coin_sliders:plain-draw-day-a")
    expected_sliders = [
        min(max_guess(card), int(rng() * (max_guess(card) + 1)))
        for card in cards[2:]
    ]
    assert first[2:] == expected_sliders
    for card, val in zip(cards[2:], first[2:], strict=True):
        assert isinstance(val, int) and not isinstance(val, bool)
        assert 0 <= val <= max_guess(card)

    # Different day seed produces different slider draws.
    other_day = _draw_coin_sliders(cards, "plain-draw-day-b")
    assert other_day[:2] == [None, None]
    assert other_day[2:] != first[2:]


def test_changing_or_omitting_slider_answers_never_changes_pure_luck_sliders():
    baseline_cards = _sample_cards(answer_offset=0)
    shifted_cards = _sample_cards(answer_offset=41)
    no_answer_cards = _sample_cards(omit_slider_answer=True)

    drawn_base = _draw_coin_sliders(baseline_cards, "plain-draw-day-a")
    drawn_shifted = _draw_coin_sliders(shifted_cards, "plain-draw-day-a")
    drawn_no_answer = _draw_coin_sliders(no_answer_cards, "plain-draw-day-a")

    assert drawn_shifted == drawn_base
    assert drawn_no_answer == drawn_base


def test_build_daily_pack_pure_luck_sliders_unchanged_when_slider_answers_change():
    from tests.test_guess_daily_443a_12619 import _baseline_details, _fixture_schedule

    sched = _fixture_schedule()
    day_key, day_spec = next(iter(sched["days"].items()))
    target_day = date.fromisoformat(day_key)
    now = datetime.combine(target_day, time(16, 0), tzinfo=timezone.utc)

    details_a = _baseline_details()
    details_b = copy.deepcopy(details_a)
    for card in day_spec["step_cards"]["hard"]:
        mid = int(card["source"]["market_id"])
        oname = card["source"]["outcome_name"]
        for out in details_b[mid]["outcomes"]:
            if out["name"] == oname:
                out["probability"] = 0.08 if float(out["probability"]) > 0.5 else 0.92

    pack_a, _ = build_daily_pack(target_day, day_spec, details_a, now)
    pack_b, _ = build_daily_pack(target_day, day_spec, details_b, now)

    assert [c["answer"] for c in pack_a["cards"][10:]] != [c["answer"] for c in pack_b["cards"][10:]]
    assert pack_a["coinSliders"] == pack_b["coinSliders"]
    assert pure_luck_answers_for_pack(pack_a)[10:] == pack_a["coinSliders"][10:]
    assert pure_luck_answers_for_pack(pack_b)[10:] == pack_b["coinSliders"][10:]
