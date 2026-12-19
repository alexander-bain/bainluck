"""Regression tests for Call 413 round-4 category and R18 project checks."""

from __future__ import annotations

from app.utils import guess_daily_writer as gdw
from app.utils.guess_sheet_v3_rules import SheetV3Context, _check_r18_final_value


def test_disallowed_subject_category_uses_word_boundaries() -> None:
    assert not gdw.is_disallowed_daily_subject(
        "Norr Harbor selection for main festival",
        category="Film,Selection,Culture",
    )
    assert gdw.is_disallowed_daily_subject("National ballot update", category="Politics")
    assert gdw.is_disallowed_daily_subject("Regional treaty status", category="World,Geopolitics")
    assert gdw.is_disallowed_daily_subject("Autumn ballot race", category="Elections")
    assert gdw.is_disallowed_daily_subject("Arena finals series", category="Esports")
    assert gdw.is_disallowed_daily_subject("Quiet title", category="foreign_election")
    assert gdw.is_disallowed_daily_subject("Quiet title", category="esports_lol")
    assert gdw.is_disallowed_daily_subject("Quiet title", category="Elections2026")
    assert gdw.is_disallowed_daily_subject("Quiet title", category="politics_world")
    assert gdw.is_disallowed_daily_subject("Quiet title", category="us-elections")


def test_r18_allows_singular_project_and_no_estimated_clause_while_refusing_forecasts() -> None:
    ctx_ok = SheetV3Context(
        claim="Mara Quill releases a solo project before 2025",
        evidence="A new solo project counts; no estimated or preliminary release counts.",
        market_rules="Resolves Yes if Mara Quill releases a solo project by Dec 31, 2024.",
    )
    assert _check_r18_final_value(ctx_ok) == []

    ctx_bad = SheetV3Context(
        claim="Mara Quill tops 400 tickets",
        evidence="Payout settles on a projected estimate of ticket totals.",
        market_rules="",
    )
    assert _check_r18_final_value(ctx_bad) == ["R18:final_value_estimate"]
