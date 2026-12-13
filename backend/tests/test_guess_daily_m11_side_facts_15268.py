"""Guard tests for #15268 Child M11: ground side facts in Guess card context and roasts."""

from __future__ import annotations

from datetime import date, datetime, timedelta

import pytest

from app.utils.guess_daily_writer import (
    _card_supplied_fact_corpus,
    _clause_states_external_fact,
    _is_factual_clause_grounded,
    ground_ancillary_copy,
    validate_written_card,
    write_guess_daily_day,
)
from tests.test_guess_daily_writer_14482 import (
    _detail_for,
    _fake_openai_client,
    _sample_written_cards,
)
from tests.test_guess_daily_writer_683a import _past_details, _past_now


def _fictional_market_detail(
    market_id: int = 990101,
    *,
    now: datetime | None = None,
    name: str = "Will Harbor Arena host the 2025 Northbay Cup?",
    description: str = "Harbor Arena opened in 2018 and seats 18,500 fans.",
    prob: float = 0.62,
) -> dict:
    ref = now or _past_now()
    stamp = (ref - timedelta(hours=1)).isoformat()
    detail = _detail_for(
        market_id,
        [("Yes", prob), ("No", round(1.0 - prob, 2))],
        stamp=stamp,
        name=name,
        resolution_date="2025-12-31T23:59:00+00:00",
    )
    detail["description"] = description
    return detail


def _side_card(context: str, *, market_id: int = 990101) -> dict:
    return {
        "kind": "side",
        "topic": "Odd stuff",
        "emoji": "🏟️",
        "extras": ["🏆", "🎫"],
        "prompt": "Harbor Arena hosts the 2025 Northbay Cup",
        "short": "Harbor Arena hosts Northbay Cup",
        "context": context,
        "source": {"market_id": market_id, "outcome_name": "Yes"},
    }


def _chance_card(*, context: str, roast_high: str, roast_low: str, market_id: int = 990101) -> dict:
    return {
        "kind": "chance",
        "topic": "Odd stuff",
        "emoji": "🏟️",
        "extras": ["🏆", "📈"],
        "prompt": "Harbor Arena hosts the 2025 Northbay Cup",
        "short": "Harbor Arena hosts Northbay Cup",
        "context": context,
        "source": {"market_id": market_id, "outcome_name": "Yes"},
        "roastHigh": roast_high,
        "roastLow": roast_low,
    }


def test_invented_claim_in_context_rejected_while_evidenced_control_passes():
    now = _past_now()
    details = {990101: _fictional_market_detail(990101, now=now)}

    invented_reasons: list[str] = []
    assert (
        validate_written_card(
            _side_card("The venue was built by a fictional astronaut."),
            expected_step="easy",
            market_details=details,
            reference_time=now,
            day_seed="2025-06-16",
            played_fps=set(),
            reasons_out=invented_reasons,
        )
        is False
    )
    assert "context_ungrounded_fact" in invented_reasons

    control_reasons: list[str] = []
    assert (
        validate_written_card(
            _side_card("Harbor Arena opened in 2018 and seats 18,500 fans."),
            expected_step="easy",
            market_details=details,
            reference_time=now,
            day_seed="2025-06-16",
            played_fps=set(),
            reasons_out=control_reasons,
        )
        is True
    ), control_reasons


def test_invented_claim_in_roast_rejected_while_evidenced_and_nonfactual_controls_pass():
    now = _past_now()
    details = {990101: _fictional_market_detail(990101, now=now)}

    high_reasons: list[str] = []
    assert (
        validate_written_card(
            _chance_card(
                context="Harbor Arena opened in 2018 and seats 18,500 fans.",
                roast_high="{n} said {g}%. Harbor Arena was built by a fictional astronaut in 1984.",
                roast_low="{n} said {g}% on Harbor Arena. Selling Harbor Arena short a bit early.",
            ),
            expected_step="hard",
            market_details=details,
            reference_time=now,
            day_seed="2025-06-16",
            played_fps=set(),
            reasons_out=high_reasons,
        )
        is False
    )
    assert "roast_ungrounded_fact" in high_reasons

    low_reasons: list[str] = []
    assert (
        validate_written_card(
            _chance_card(
                context="Harbor Arena opened in 2018 and seats 18,500 fans.",
                roast_high="{n} said {g}% on Harbor Arena. Way too confident on that call.",
                roast_low="{n} said {g}%. They won seven straight titles before 2010.",
            ),
            expected_step="hard",
            market_details=details,
            reference_time=now,
            day_seed="2025-06-16",
            played_fps=set(),
            reasons_out=low_reasons,
        )
        is False
    )
    assert "roast_ungrounded_fact" in low_reasons

    evidenced_reasons: list[str] = []
    assert (
        validate_written_card(
            _chance_card(
                context="Harbor Arena opened in 2018 and seats 18,500 fans.",
                roast_high="{n} said {g}%. Harbor Arena opened in 2018.",
                roast_low="{n} said {g}% on Harbor Arena. Way too confident on that call.",
            ),
            expected_step="hard",
            market_details=details,
            reference_time=now,
            day_seed="2025-06-16",
            played_fps=set(),
            reasons_out=evidenced_reasons,
        )
        is True
    ), evidenced_reasons


@pytest.mark.asyncio
async def test_write_guess_daily_day_replaces_ungrounded_ancillary_copy_with_neutral_fallback():
    now = _past_now()
    details = _past_details()
    details[900001]["description"] = "Boston played 82 regular season games this year."
    details[900001]["resolution_date"] = "2025-12-31T00:00:00+00:00"
    details[900031]["resolution_date"] = "2025-12-31T00:00:00+00:00"
    cards = _sample_written_cards()

    # Card 0 (easy side, Boston): inject an invented claim in context while keeping an evidenced control elsewhere.
    cards[0]["context"] = "The venue was built by a fictional astronaut in 1984."
    # First hard card (index 10, Portland): inject invented historical claim in context and roastHigh.
    cards[10]["context"] = "The venue was built by a fictional astronaut in 1984."
    cards[10]["roastHigh"] = "{n} said {g}%. Portland was built by a fictional astronaut in 1984."
    # Evidenced control (index 11, Bear): grounded context and nonfactual roast.
    details[900032]["description"] = "Current numbers lean strongly one way ahead of the deadline."

    candidates = []
    for mid, d in details.items():
        outcomes = [[o["name"], round(o["probability"] * 100)] for o in d["outcomes"]]
        candidates.append({"id": mid, "t": "Sports", "q": d["name"], "end": d.get("resolution_date"), "o": outcomes})

    client = _fake_openai_client(cards)
    day_entry, metrics = await write_guess_daily_day(
        target_day=date(2025, 6, 16),
        candidates=candidates,
        market_details=details,
        played_fps=set(),
        reference_time=now,
        client=client,
        second_look_enabled=False,
        max_calls=8,
        today=date(2025, 6, 15),
    )

    assert day_entry is not None, metrics
    all_cards = [
        c
        for bucket in (day_entry["step_cards"], day_entry["spares"])
        for step in ("easy", "medium", "hard")
        for c in bucket[step]
    ]
    serialized = repr(all_cards)
    assert "fictional astronaut" not in serialized
    assert "1984" not in serialized
    assert "listed market outcome" not in serialized

    portland_cards = [c for c in all_cards if c.get("kind") == "chance" and "Portland" in c.get("prompt", "")]
    assert portland_cards
    for card in portland_cards:
        assert card["context"].startswith("Decided by ")
        reasons: list[str] = []
        assert validate_written_card(
            card,
            expected_step="hard",
            market_details=details,
            reference_time=now,
            day_seed="2025-06-16",
            played_fps=set(),
            reasons_out=reasons,
        ), reasons

    bear_cards = [c for c in all_cards if c.get("kind") == "chance" and "Bear" in c.get("prompt", "")]
    assert bear_cards
    assert bear_cards[0]["context"] == "Current numbers lean strongly one way ahead of the deadline."
    assert "Bear" in bear_cards[0]["roastHigh"]


def test_invented_claims_using_market_names_and_present_tense_rejected_15268():
    now = _past_now()
    details = {
        990102: _fictional_market_detail(
            990102,
            now=now,
            name="Will Mara Quill sign with the Harbor Gulls?",
            description="Mara Quill may sign with the Harbor Gulls.",
        )
    }

    def _mara_card(context: str) -> dict:
        return {
            "kind": "side",
            "topic": "Sports",
            "emoji": "⚾",
            "extras": ["✍️", "🏟️"],
            "prompt": "Mara Quill signs with the Harbor Gulls",
            "short": "Mara Quill joins Harbor Gulls",
            "context": context,
            "source": {"market_id": 990102, "outcome_name": "Yes"},
        }

    corpus = _card_supplied_fact_corpus(_mara_card("Mara Quill might sign with the Harbor Gulls."), details)
    entity_tokens = corpus[4]

    invented_rows = (
        "The venue was built by a fictional astronaut.",
        "Mara Quill was drafted by the Harbor Gulls.",
        "Mara Quill previously signed with the Harbor Gulls.",
        "Mara Quill last played for the Harbor Gulls.",
        "Mara Quill is a free agent.",
    )
    for line in invented_rows:
        assert _clause_states_external_fact(line, entity_tokens=entity_tokens, is_roast=False) is True, line
        assert _is_factual_clause_grounded(line, corpus=corpus, is_roast=False) is False, line
        reasons: list[str] = []
        assert (
            validate_written_card(
                _mara_card(line),
                expected_step="easy",
                market_details=details,
                reference_time=now,
                day_seed="2025-06-16",
                played_fps=set(),
                reasons_out=reasons,
            )
            is False
        ), line
        assert "context_ungrounded_fact" in reasons, (line, reasons)

    kept_rows = (
        "Mara Quill might sign with the Harbor Gulls.",
        "Whether Mara Quill signs with the Harbor Gulls.",
        "Could go either way.",
    )
    for line in kept_rows:
        assert _is_factual_clause_grounded(line, corpus=corpus, is_roast=False) is True, line
        reasons = []
        assert (
            validate_written_card(
                _mara_card(line),
                expected_step="easy",
                market_details=details,
                reference_time=now,
                day_seed="2025-06-16",
                played_fps=set(),
                reasons_out=reasons,
            )
            is True
        ), (line, reasons)

    assert _clause_states_external_fact("Could go either way.", entity_tokens=entity_tokens, is_roast=False) is False


def test_ungrounded_context_falls_back_to_decided_by_date_or_drops_card_15268():
    now = _past_now()
    detail_with_date = _fictional_market_detail(
        990103,
        now=now,
        name="Will Mara Quill sign with the Harbor Gulls?",
        description="Mara Quill may sign with the Harbor Gulls.",
    )
    detail_with_date["resolution_date"] = "2025-12-31T00:00:00+00:00"
    card = {
        "kind": "side",
        "topic": "Sports",
        "emoji": "⚾",
        "extras": ["✍️", "🏟️"],
        "prompt": "Mara Quill signs with the Harbor Gulls",
        "short": "Mara Quill joins Harbor Gulls",
        "context": "Mara Quill is a free agent.",
        "source": {"market_id": 990103, "outcome_name": "Yes"},
    }

    grounded = ground_ancillary_copy(card, market_details={990103: detail_with_date})
    assert grounded is not None
    assert grounded["context"] == "Decided by December 31, 2025."
    reasons: list[str] = []
    assert (
        validate_written_card(
            grounded,
            expected_step="easy",
            market_details={990103: detail_with_date},
            reference_time=now,
            day_seed="2025-06-16",
            played_fps=set(),
            reasons_out=reasons,
        )
        is True
    ), reasons

    detail_without_date = dict(detail_with_date)
    detail_without_date.pop("resolution_date", None)
    detail_without_date.pop("end_date", None)
    assert ground_ancillary_copy(card, market_details={990103: detail_without_date}) is None
