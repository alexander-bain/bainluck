"""Guard tests for #15962: a calendar claim under a Daily card must come from the market itself.

A month, year, weekday, season or relative date ("next month") in `context` or `sub` is a
fact. It is refused unless the market's own words or dates support it, also when the
sentence names no team or person. Every market and team here is made up.
"""

from __future__ import annotations

from datetime import timedelta

import pytest

from app.utils import guess_daily_writer as gdw
from tests.test_guess_daily_writer_683a import _past_now
from tests.test_guess_daily_writer_14482 import _detail_for

MARKET_ID = 990201


def _details(
    description: str, *, resolution_date: str | None = "2025-10-31T23:59:00+00:00"
) -> dict:
    detail = _detail_for(
        MARKET_ID,
        [("Yes", 0.62), ("No", 0.38)],
        stamp=(_past_now() - timedelta(hours=1)).isoformat(),
        name="Will the Velmont Kites win the Tavora Cup final?",
        resolution_date=resolution_date,
    )
    detail["description"] = description
    return {MARKET_ID: detail}


def _card(line: str, *, field: str = "context") -> dict:
    card = {
        "kind": "side",
        "topic": "Sports",
        "emoji": "🏆",
        "extras": ["🏟️", "🎫"],
        "prompt": "The Velmont Kites win the Tavora Cup final",
        "short": "Velmont Kites win Tavora Cup",
        "context": "Could go either way.",
        "source": {"market_id": MARKET_ID, "outcome_name": "Yes"},
    }
    card[field] = line
    return card


def _refusals(card: dict, details: dict) -> list[str]:
    reasons: list[str] = []
    passed = gdw.validate_written_card(
        card,
        expected_step="easy",
        market_details=details,
        reference_time=_past_now(),
        day_seed="2025-06-16",
        played_fps=set(),
        reasons_out=reasons,
    )
    assert passed is (not reasons), reasons
    return reasons


OCTOBER_FINAL = "The Tavora Cup final is scheduled for October."


@pytest.mark.parametrize(
    "line",
    [
        "The final is scheduled for April.",
        "The final is in 2031.",
        "The final is on Saturday.",
        "The final is this spring.",
        "The final is set for spring.",
        "The final is a summer affair.",
        "The final is in the winter.",
        "The final is next month.",
        "The final is later this month.",
        "The final is next year.",
        "The final is tomorrow.",
        "The final is tonight.",
        "The final kicks off this weekend.",
        "The final kicks off next week.",
    ],
)
def test_calendar_claim_the_market_does_not_support_is_refused(line: str) -> None:
    details = _details(OCTOBER_FINAL)
    assert _refusals(_card(line), details) == ["context_ungrounded_fact"]
    # The same rule covers the second line under a card, which names no team either.
    assert _refusals(_card(line, field="sub"), details) == ["context_ungrounded_fact"]


@pytest.mark.parametrize(
    "line",
    [
        # No calendar claim at all.
        "Could go either way.",
        "Tough one to call.",
        "The whole league is watching this one.",
        "It all comes down to the final.",
        # "Fall" and "spring" as verbs are not seasons, and "may" is not a month.
        "A draw after extra time would fall short.",
        "The Kites could spring a surprise in the final.",
        "The Kites may need extra time.",
        # Claims the market's own words or dates support.
        "The final is scheduled for October.",
        "The final is this fall.",
        "The final is in the autumn.",
        "The final is on Friday.",
    ],
)
def test_plain_remark_or_supported_date_still_passes(line: str) -> None:
    # October 31, 2025 was a Friday.
    assert _refusals(_card(line), _details(OCTOBER_FINAL)) == []


def test_market_words_support_the_same_claim_and_no_other() -> None:
    details = _details(
        "The Tavora Cup final is played on a Saturday in the spring. Tickets go on sale next month.",
        resolution_date=None,
    )
    for line in (
        "The final is on Saturday.",
        "Saturdays are for finals.",
        "The final is this spring.",
        "Tickets go on sale next month.",
    ):
        assert _refusals(_card(line), details) == [], line
    for line in (
        "The final is on Sunday.",
        "The final is this summer.",
        "Tickets go on sale next year.",
        "Tickets go on sale this month.",
    ):
        assert _refusals(_card(line), details) == ["context_ungrounded_fact"], line


def test_loose_words_in_the_rules_do_not_support_a_claim() -> None:
    # "next" and "month" apart, and the verb "falls", are not the claims "next month" or "in the fall".
    details = _details(
        "The next holder keeps the cup for one month. If the score falls level, extra time is played.",
        resolution_date=None,
    )
    for line in ("The final is next month.", "The final is in the fall."):
        assert _refusals(_card(line), details) == ["context_ungrounded_fact"], line


def test_weekday_needs_an_exact_date_not_a_mix_of_years() -> None:
    # October 4, 2025 was a Saturday. October 4, 2024 was a Friday, and no date here says that.
    details = _details(
        "The 2024 holder defends the cup in the final on October 4, 2025.",
        resolution_date="2025-10-05T03:00:00+00:00",
    )
    for line in ("The final is on Saturday.", "The final is on Sunday."):
        assert _refusals(_card(line), details) == [], line
    assert _refusals(_card("The final is on Friday."), details) == [
        "context_ungrounded_fact"
    ]


def test_refusal_names_the_claim_for_the_writer() -> None:
    details = _details(OCTOBER_FINAL)
    corpus = gdw._card_supplied_fact_corpus(_card("Could go either way."), details)
    for line, claim in (
        ("The final is scheduled for April.", "April"),
        ("The final is on Saturday.", "Saturday"),
        ("The final is next month.", "next month"),
    ):
        assert (
            gdw._clause_states_external_fact(line, entity_tokens=corpus[4]) is True
        ), line
        assert gdw._clause_grounding_gaps(line, corpus=corpus) == [claim], line
    assert (
        gdw._clause_states_external_fact(
            "Could go either way.", entity_tokens=corpus[4]
        )
        is False
    )


def test_roast_lines_keep_their_own_looser_rule() -> None:
    details = _details(OCTOBER_FINAL)
    corpus = gdw._card_supplied_fact_corpus(_card("Could go either way."), details)
    roast = "{n} said {g}%. That is a Saturday sort of guess."
    assert gdw._clause_grounding_gaps(roast, corpus=corpus, is_roast=True) == []
