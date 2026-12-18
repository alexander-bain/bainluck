"""Regression tests for Call 413 round-5 partial-option and weekly period-unit checks."""

from __future__ import annotations

from app.utils import guess_daily_writer as gdw


def test_partial_options_treats_prize_as_generic_and_matches_nominalizations_and_rule_aliases() -> None:
    prize_card = {
        "kind": "versus",
        "options": [
            {"label": "Harbor Guild earns a screenplay nomination at the 2024 Gala", "outcome_name": "Harbor Guild"},
            {"label": "Harbor Guild wins the screenplay prize outright at the 2024 Gala", "outcome_name": "Harbor Guild"},
        ],
    }
    assert not gdw._context_names_partial_options(
        prize_card,
        "The prize covers the writing staff. Individual honorees can place without moving either category.",
    )

    nominal_card = {
        "kind": "versus",
        "options": [
            {"label": "Orbital Alpha lands a probe on Europa before 2026", "outcome_name": "Yes"},
            {"label": "Orbital Alpha launches a vessel with crew aboard before 2026", "outcome_name": "Yes"},
        ],
    }
    assert not gdw._context_names_partial_options(
        nominal_card,
        "An uncrewed craft can make the landing. The flight with crew counts at liftoff.",
    )
    assert gdw._context_names_partial_options(
        nominal_card,
        "Only the flight with crew needs an airlock check before liftoff.",
    )

    retire_card = {
        "kind": "versus",
        "options": [
            {"label": "Devon Marsh announces his retirement from tennis before 2026", "outcome_name": "Yes"},
            {"label": "Devon Marsh wins a 15th major title before 2026", "outcome_name": "Yes"},
        ],
    }
    assert not gdw._context_names_partial_options(
        retire_card,
        "He holds 14 major crowns today. He has to plan to retire before the new year.",
    )

    van_card = {
        "kind": "versus",
        "options": [
            {"label": "Northstar builds a two-legged robot for public sale before 2026", "outcome_name": "Yes"},
            {"label": "Northstar opens orders for a self-driving electric van before 2026", "outcome_name": "Yes"},
        ],
    }
    assert not gdw._context_names_partial_options(
        van_card,
        "A paid robot deposit counts. The van can open orders in one region.",
    )

    gender_card = {
        "kind": "versus",
        "options": [
            {"label": "A women division runner breaks the 200m track mark in 2024", "outcome_name": "Yes"},
            {"label": "A men division runner breaks the 200m track mark in 2024", "outcome_name": "Yes"},
        ],
    }
    assert gdw._context_names_partial_options(
        gender_card,
        "The marks stood at 21.34 for women and 19.19 for men.",
    )

    alias_card = {
        "kind": "versus",
        "options": [
            {"market_id": 8801, "label": "Samir Patel is named Tour Player of the Year for 2024", "outcome_name": "Samir Patel"},
            {"market_id": 8802, "label": "Samir Patel ends 2024 at number one in the world ranking", "outcome_name": "Samir Patel"},
        ],
    }
    details = {
        8801: {"rules": "Resolves to the Tour Player of the Year award (Corbin Trophy) winner."},
        8802: {"rules": "Resolves to the player ranked first in the final December world ranking."},
    }
    assert not gdw._context_names_partial_options(
        alias_card,
        "Sharing the Corbin Trophy would miss. Use the last world ranking in December.",
        market_details=details,
    )
    assert gdw._context_names_partial_options(
        alias_card,
        "Sharing the Corbin Trophy would miss both entries.",
        market_details=details,
    )


def test_weekly_market_grounds_quantified_weeks_claim_only_when_weekly_supplied() -> None:
    tmpl = {
        "kind": "four",
        "prompt": "Nora Vale holds the top three spots on the weekly music list in 2024",
        "short": "Nora Vale sweeps weekly list",
        "source": {"market_id": 8803, "outcome_name": "Yes"},
    }
    md_weekly = {
        8803: {
            "name": "Nora Vale holds top 3 on the weekly chart in 2024",
            "rules": "Resolves Yes if Nora Vale holds spots 1, 2, and 3 on the same weekly chart in 2024.",
        }
    }
    corpus_weekly = gdw._card_supplied_fact_corpus(tmpl, md_weekly)
    assert gdw._clause_grounding_gaps("Three separate weeks at the summit won't do.", corpus=corpus_weekly) == []

    md_no_weekly = {
        8803: {
            "name": "Nora Vale holds top 3 on the chart in 2024",
            "rules": "Resolves Yes if Nora Vale holds spots 1, 2, and 3 on the same chart in 2024.",
        }
    }
    corpus_no_weekly = gdw._card_supplied_fact_corpus(tmpl, md_no_weekly)
    assert "weeks" in gdw._clause_grounding_gaps("Three separate weeks at the summit won't do.", corpus=corpus_no_weekly)
