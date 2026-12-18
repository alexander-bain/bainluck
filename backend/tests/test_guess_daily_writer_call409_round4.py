"""Regression tests for Call 413 round-4 category, target, and R18 project checks."""

from __future__ import annotations

from datetime import datetime, timezone
from unittest.mock import patch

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


def test_yes_no_outcome_grounding_uses_subject_entities_not_generic_description_words() -> None:
    ref = datetime(2024, 6, 1, 12, 0, tzinfo=timezone.utc)
    detail = {
        "id": 9101,
        "name": "Solo release",
        "description": "Will Arden Vale release its new solo studio album before January 1, 2025?",
        "group_title": "Arden Vale next studio album",
        "rules": "Resolves Yes if Arden Vale releases a new studio album before Jan 1, 2025.",
        "end_date": "2024-12-31T23:59:00+00:00",
        "resolution_date": "2024-12-31T23:59:00+00:00",
        "outcomes": [{"name": "Yes"}, {"name": "No"}],
    }
    good_card = {
        "kind": "side",
        "topic": "Stars",
        "emoji": "◆",
        "prompt": "Arden Vale drops a studio album in time",
        "short": "Arden Vale studio album",
        "context": "Arden Vale has until December 31, 2024 to release the studio album.",
        "roastHigh": "{n} picked {g}%.",
        "roastLow": "{n} picked {g}%.",
        "source": {"market_id": 9101, "outcome_name": "Yes"},
    }
    reasons: list[str] = []
    with patch.object(gdw, "resolve_card_from_markets", return_value=object()):
        ok = gdw.validate_written_card(
            good_card,
            expected_step="easy",
            market_details={9101: detail},
            reference_time=ref,
            day_seed="2024-06-02",
            played_fps=set(),
            reasons_out=reasons,
        )
    assert ok, reasons

    bad_card = dict(
        good_card,
        prompt="Kestrel Bay puts out a new studio album",
        short="Kestrel Bay studio album",
        context="Kestrel Bay has until December 31, 2024 to finish it.",
    )
    bad_reasons: list[str] = []
    with patch.object(gdw, "resolve_card_from_markets", return_value=object()):
        ok_bad = gdw.validate_written_card(
            bad_card,
            expected_step="easy",
            market_details={9101: detail},
            reference_time=ref,
            day_seed="2024-06-02",
            played_fps=set(),
            reasons_out=bad_reasons,
        )
    assert not ok_bad
    assert "outcome_not_grounded" in bad_reasons

    # Generic description words (official, weekly, singles, chart, Tuesday) must not ground another artist.
    detail_chart = {
        "id": 9102,
        "name": "Will Mireya Sol hit No. 1?",
        "description": "Will Mireya Sol top the official weekly singles chart published Tuesday in 2025?",
        "group_title": "Official Weekly Singles Chart",
        "rules": "Resolves Yes if Mireya Sol reaches No. 1 on the official weekly singles chart published Tuesday.",
        "end_date": "2024-12-31T23:59:00+00:00",
        "resolution_date": "2024-12-31T23:59:00+00:00",
        "outcomes": [{"name": "Yes"}, {"name": "No"}],
    }
    for line in (
        "Caleb Vance stays on the weekly list published Tuesday",
        "Caleb Vance leads the official singles race",
        "Caleb Vance will top the week",
        "Caleb Vale tops a separate tour",
    ):
        assert not gdw._text_grounds_target(
            line,
            outcome_name="Yes",
            market_name=detail_chart["name"],
            extra_entity_phrases=gdw._market_target_entity_phrases(detail_chart),
        )

    # Counterparty club/place names in description and partial multi-word names must not ground another player.
    detail_transfer = {
        "id": 9103,
        "name": "Next destination",
        "description": "Will Mireya Sol sign with Redcrest Athletic in Bilbao before 2025?",
        "group_title": "Mireya Sol next transfer",
        "rules": "Resolves Yes if Mireya Sol signs with Redcrest Athletic.",
        "end_date": "2024-12-31T23:59:00+00:00",
        "resolution_date": "2024-12-31T23:59:00+00:00",
        "outcomes": [{"name": "Yes"}, {"name": "No"}],
    }
    for line in (
        "Caleb Vance signs with Redcrest Athletic",
        "Caleb Vance joins a club in Bilbao",
        "Tomas Sol switches teams",
    ):
        assert not gdw._text_grounds_target(
            line,
            outcome_name="Yes",
            market_name=detail_transfer["name"],
            extra_entity_phrases=gdw._market_target_entity_phrases(detail_transfer),
        )
    assert gdw._text_grounds_target(
        "Mireya Sol makes a move",
        outcome_name="Yes",
        market_name=detail_transfer["name"],
        extra_entity_phrases=gdw._market_target_entity_phrases(detail_transfer),
    )

    # Attribution sources and chamber names must not ground an unrelated bill.
    detail_source = {
        "id": 9104,
        "name": "Budget Act vote",
        "description": "Resolves Yes according to the Official Ledger after the Upper Chamber passes the measure.",
        "group_title": "Budget Act vote according to the Official Ledger",
        "rules": "Resolves according to the Official Ledger.",
        "end_date": "2024-12-31T23:59:00+00:00",
        "resolution_date": "2024-12-31T23:59:00+00:00",
        "outcomes": [{"name": "Yes"}, {"name": "No"}],
    }
    for line in (
        "Official Ledger prints a different tariff rule",
        "Upper Chamber rejects a housing amendment",
    ):
        assert not gdw._text_grounds_target(
            line,
            outcome_name="Yes",
            market_name=detail_source["name"],
            extra_entity_phrases=gdw._market_target_entity_phrases(detail_source),
        )

    # Matchup event titles ("A vs B", "A @ B", "A at B", "A v B") must not ground the opponent side.
    for sep in ("vs", "v", "@", "at"):
        detail_matchup = {
            "id": 9105,
            "name": "Will they win?",
            "description": "Resolves Yes if Tarn Rovers win the Holm Cup.",
            "group_title": f"Tarn Rovers {sep} Pike Albion",
            "market_metadata": {"event_title": f"Tarn Rovers {sep} Pike Albion"},
            "rules": "Resolves Yes if Tarn Rovers win the Holm Cup.",
            "end_date": "2024-12-31T23:59:00+00:00",
            "resolution_date": "2024-12-31T23:59:00+00:00",
            "outcomes": [{"name": "Yes"}, {"name": "No"}],
        }
        assert not gdw._text_grounds_target(
            "Will Pike Albion lift the Holm Cup?",
            outcome_name="Yes",
            market_name=detail_matchup["name"],
            extra_entity_phrases=gdw._market_target_entity_phrases(detail_matchup),
        )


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
