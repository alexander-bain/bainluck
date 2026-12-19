"""Regression tests for Call 413 round-5 partial-option and weekly cadence checks."""

from __future__ import annotations

from app.utils import guess_daily_writer as gdw


def test_partial_options_treats_prize_as_generic_and_keeps_stem_and_3char_guards_strict() -> None:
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

    retire_card = {
        "kind": "versus",
        "options": [
            {"label": "Kestrel Vance wins the alpine cup before 2026", "outcome_name": "Yes"},
            {"label": "Milo Donovan announces retirement before 2026", "outcome_name": "Yes"},
        ],
    }
    assert gdw._context_names_partial_options(
        retire_card,
        "Kestrel Vance could retire happy regardless of the result.",
    )

    landing_card = {
        "kind": "versus",
        "options": [
            {"label": "Kestrel Vance drops a track before 2026", "outcome_name": "Yes"},
            {"label": "Milo Donovan lands on Titan before 2026", "outcome_name": "Yes"},
        ],
    }
    assert gdw._context_names_partial_options(
        landing_card,
        "Kestrel Vance is landing on playlists across Europe.",
    )

    tax_card = {
        "kind": "versus",
        "options": [
            {"label": "Tarn Valley passes a tax cut before 2026", "outcome_name": "Yes"},
            {"label": "Holm Ridge raises tariffs before 2026", "outcome_name": "Yes"},
        ],
    }
    assert gdw._context_names_partial_options(
        tax_card,
        "Holm Ridge moves quickly while critics argue about tax.",
    )

    agree_card = {
        "kind": "versus",
        "options": [
            {"label": "Tarn Valley signs a trade agreement before 2026", "outcome_name": "Yes"},
            {"label": "Holm Ridge wins a border vote before 2026", "outcome_name": "Yes"},
        ],
    }
    assert gdw._context_names_partial_options(
        agree_card,
        "Holm Ridge prevails even as fans agree on the deadline.",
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


def test_weekly_market_grounds_cadence_restatements_only_and_refuses_invented_durations() -> None:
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
    assert gdw._clause_grounding_gaps("Nora Vale tops this week's chart.", corpus=corpus_weekly) == []
    assert gdw._clause_grounding_gaps("Each week publishes the official ranking.", corpus=corpus_weekly) == []
    assert gdw._clause_grounding_gaps("Three separate weeks at the summit won't do.", corpus=corpus_weekly) == []

    # Invented durations must still be refused even on a weekly market.
    assert "weeks" in gdw._clause_grounding_gaps(
        "Nora Vale held the weekly chart for weeks.",
        corpus=corpus_weekly,
    )
    assert "week" in gdw._clause_grounding_gaps(
        "Nora Vale topped the chart for a week.",
        corpus=corpus_weekly,
    )
    assert "weeks" in gdw._clause_grounding_gaps(
        "Nora Vale topped this week's chart and held it for weeks.",
        corpus=corpus_weekly,
    )

    md_no_weekly = {
        8803: {
            "name": "Nora Vale holds top 3 on the chart in 2024",
            "rules": "Resolves Yes if Nora Vale holds spots 1, 2, and 3 on the same chart in 2024.",
        }
    }
    corpus_no_weekly = gdw._card_supplied_fact_corpus(tmpl, md_no_weekly)
    assert "weeks" in gdw._clause_grounding_gaps("Three separate weeks at the summit won't do.", corpus=corpus_no_weekly)
