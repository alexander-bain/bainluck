"""#13093 — a guest page-one Discover card cannot sit on page one with no visible line.

Two failure shapes from production (`113658`, `113504`, plus the empty-door guard):
1. A card whose four Discover caption doors (`context_summary`, `headline`,
   `reason`, `hook_description`) are all empty/null must yield its page-one slot.
2. A binary hero card carrying `resolution_date` whose top three doors emit only
   `"{pct}% chance, resolves within a month"` / `"Resolving within a month"` and
   `hook_description=None` collapses to `""` on Web (`#6903` + `#7872` + `#8151`),
   and previously stayed in page one because `is_wholly_silent_card` tested only
   raw non-empty strings while `compose_binary_card_copy` let `resolving_soon_30d`
   pre-empt a dated lifetime move.
"""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from app.utils.feed_market_quality import (
    enforce_first_page_quality_floor,
    is_wholly_silent_card,
)
from app.utils.feed_reasons import compose_binary_card_copy

NOW = datetime(2025, 3, 15, 12, 0, tzinfo=timezone.utc)
FEB_19_2025 = datetime(2025, 2, 19, 12, 0, tzinfo=timezone.utc)
RES_2025 = "2025-04-01T04:59:00+00:00"


def _speaking_card(tag: str, score: int = 80) -> dict:
    return {
        "type": "futures",
        "score": score,
        "headline": f"Up 6 points since Feb 19 ({tag})",
        "reason": f"Speaking market {tag}: up 6 points since Feb 19",
        "context_summary": f"54% chance, up 6 points since Feb 19 ({tag})",
        "data": {
            "id": 900000 + hash(tag) % 10000,
            "name": f"Speaking market {tag}?",
            "resolution_date": RES_2025,
            "top_outcomes": [{"id": 1, "name": "Yes", "probability": 0.54}],
            "hook_description": None,
            "status": "open",
        },
    }


def _resolving_binary_card(
    *,
    name: str,
    probability: float,
    context_summary: str,
    headline: str,
    reason: str,
    hook_description: str | None = None,
    resolution_date: str | None = RES_2025,
    status: str = "open",
    field_price_coverage_incomplete: bool = False,
    discover_card: dict | None = None,
    rendered_percent: int | None = None,
) -> dict:
    outcome: dict = {"id": 101, "name": "Yes", "probability": probability}
    if rendered_percent is not None:
        outcome["rendered_percent"] = rendered_percent
    data: dict = {
        "id": 113658,
        "name": name,
        "resolution_date": resolution_date,
        "top_outcomes": [outcome],
        "hook_description": hook_description,
        "status": status,
        "field_price_coverage_incomplete": field_price_coverage_incomplete,
    }
    if discover_card is not None:
        data["discover_card"] = discover_card
    return {
        "type": "futures",
        "score": 92,
        "context_summary": context_summary,
        "headline": headline,
        "reason": reason,
        "data": data,
    }


class TestEmptyAndCollapsedCardsYieldPageOne:
    def test_all_four_sources_empty_never_holds_page_one_slot(self):
        """A card with all four Discover doors empty is demoted off page one, not dropped."""
        empty_card = {
            "type": "futures",
            "score": 99,
            "context_summary": "",
            "headline": None,
            "reason": "",
            "data": {
                "id": 109435,
                "name": "Will the U.S. confirm that aliens exist?",
                "hook_description": None,
                "status": "open",
            },
        }
        items = [empty_card] + [_speaking_card(f"s-{i}", score=80 - i) for i in range(21)]

        out, meta = enforce_first_page_quality_floor(items, first_page_size=20)

        assert meta["silent_in_window"] == 1
        assert meta["demoted"] == 1
        assert meta["unreplaced"] == 0
        assert len(out) == len(items)
        assert empty_card not in out[:20]
        assert empty_card in out[20:]

    @pytest.mark.parametrize(
        "name,prob,rendered,ctx,hl,rsn",
        [
            pytest.param(
                "Katy Perry and Justin Trudeau engaged by end of 2026?",
                0.07,
                None,
                "7% chance, resolves within a month",
                "Resolving within a month",
                "Katy Perry and Justin Trudeau engaged by end of 2026: 7% chance, resolves within a month",
                id="113658-30d",
            ),
            pytest.param(
                "Will Jesus Christ return before 2027?",
                0.0055,
                None,
                "1% chance, resolves within a month",
                "Resolving within a month",
                "Will Jesus Christ return before 2027: 1% chance, resolves within a month",
                id="113504-30d-half-percent",
            ),
            pytest.param(
                "Will Tatyana Ali be eliminated in week 2 of Dancing With The Stars: Season 35?",
                0.38,
                38,
                "38% chance, resolving within a day",
                "Resolving within a day",
                "Will Tatyana Ali be eliminated in week 2 of Dancing...: 38% chance, resolving within a day",
                id="truncated-title-1d",
            ),
            pytest.param(
                "Will event settle inside two days?",
                0.24,
                None,
                "24% chance, resolving within two days",
                "Resolving within two days",
                "Will event settle inside two days: 24% chance, resolving within two days",
                id="2d-window",
            ),
            pytest.param(
                "Will sub-one-percent event happen?",
                0.003,
                None,
                "<1% chance, resolving within a week",
                "Resolving within a week",
                "Will sub-one-percent event happen: <1% chance, resolving within a week",
                id="lt-1-pct-7d",
            ),
            pytest.param(
                "Will over-ninety-nine-percent event hold?",
                0.996,
                None,
                ">99% chance, resolves within a month",
                "Resolving within a month",
                "Will over-ninety-nine-percent event hold: >99% chance, resolves within a month",
                id="gt-99-pct-30d",
            ),
        ],
    )
    def test_collapsed_resolving_binary_cards_are_silent_and_yield_page_one(
        self,
        name: str,
        prob: float,
        rendered: int | None,
        ctx: str,
        hl: str,
        rsn: str,
    ):
        card = _resolving_binary_card(
            name=name,
            probability=prob,
            rendered_percent=rendered,
            context_summary=ctx,
            headline=hl,
            reason=rsn,
            hook_description=None,
        )
        assert is_wholly_silent_card(card)

        items = [_speaking_card(f"s-{i}", score=90 - i) for i in range(19)]
        items.insert(5, card)
        items.append(_speaking_card("tail-replacement", score=50))

        out, meta = enforce_first_page_quality_floor(items, first_page_size=20)

        assert meta["silent_in_window"] == 1
        assert meta["demoted"] == 1
        assert meta["unreplaced"] == 0
        assert card not in out[:20]
        assert card in out[20:]

    def test_controls_with_real_surviving_copy_stay_non_silent(self):
        """Cards carrying copy that survives Web caption stripping remain non-silent."""
        dated_move = _resolving_binary_card(
            name="Katy Perry and Justin Trudeau engaged by end of 2026?",
            probability=0.07,
            context_summary="7% chance, down 19 points since Feb 19",
            headline="Down 19 points since Feb 19",
            reason="Katy Perry and Justin Trudeau engaged by end of 2026: 7% chance, down 19 points since Feb 19",
        )
        hook_fallback = _resolving_binary_card(
            name="Katy Perry and Justin Trudeau engaged by end of 2026?",
            probability=0.07,
            context_summary="7% chance, resolves within a month",
            headline="Resolving within a month",
            reason="Katy Perry and Justin Trudeau engaged by end of 2026: 7% chance, resolves within a month",
            hook_description="Odds shifted after late-season appearances together.",
        )
        withdrawn = _resolving_binary_card(
            name="Withdrawn board market?",
            probability=0.07,
            context_summary="7% chance, resolves within a month",
            headline="Resolving within a month",
            reason="Withdrawn board market: 7% chance, resolves within a month",
            field_price_coverage_incomplete=True,
        )
        no_eyebrow = _resolving_binary_card(
            name="iBUYPOWER Masters fl0m's Mythical LAN: Winner",
            probability=0.86,
            context_summary="86% chance, resolving within a week",
            headline="Resolving within a week",
            reason="iBUYPOWER Masters fl0m's Mythical LAN: Winner: 86% chance, resolving within a week",
            resolution_date=None,
        )
        heatmap_card = _resolving_binary_card(
            name="Threshold ladder?",
            probability=0.38,
            context_summary="38% chance, resolves within a month",
            headline="Resolving within a month",
            reason="Threshold ladder: 38% chance, resolves within a month",
            discover_card={"suggested_format": "threshold_heatmap"},
        )
        deadline_level = {
            "type": "futures",
            "score": 88,
            "context_summary": "37% chance by Jun 30",
            "headline": None,
            "reason": "37% chance by Jun 30",
            "data": {
                "id": 60626093,
                "name": "Kimi (Moonshot AI) IPO?",
                "resolution_date": RES_2025,
                "top_outcomes": [
                    {"id": 1, "name": "Jun 30", "probability": 0.365},
                    {"id": 2, "name": "Mar 31", "probability": 0.185},
                ],
                "hook_description": None,
            },
        }
        multi_outcome = {
            "type": "futures",
            "score": 85,
            "context_summary": "Tulsi Gabbard leads at 13%; resolves within a month",
            "headline": "Tulsi Gabbard leads; resolves within a month",
            "reason": "The Joe Rogan Experience: Guests resolves within a month, Tulsi Gabbard leads at 13%",
            "data": {
                "id": 109287,
                "name": "The Joe Rogan Experience: Guests",
                "resolution_date": RES_2025,
                "top_outcomes": [
                    {"id": 1, "name": "Tulsi Gabbard", "probability": 0.125},
                    {"id": 2, "name": "Bill Ackman", "probability": 0.07},
                ],
                "hook_description": None,
            },
        }
        roundup_bundle = {
            "type": "bundle",
            "score": 70,
            "headline": None,
            "reason": "",
            "context_summary": "",
            "data": {"id": "roundup:by-december-31", "kind": "roundup", "hook_description": None},
        }

        for card in (
            dated_move,
            hook_fallback,
            withdrawn,
            no_eyebrow,
            heatmap_card,
            deadline_level,
            multi_outcome,
            roundup_bundle,
        ):
            assert not is_wholly_silent_card(card)

    def test_wordless_card_with_incomplete_prices_stays_silent(self):
        """Fable CHANGES on PR #14292: a card with no text at all cannot keep page one even with incomplete prices."""
        truly_silent_incomplete = {
            "type": "futures",
            "score": 92,
            "context_summary": "",
            "headline": None,
            "reason": "",
            "data": {
                "id": 113659,
                "name": "Wordless incomplete board?",
                "resolution_date": RES_2025,
                "top_outcomes": [{"id": 101, "name": "Yes", "probability": 0.07}],
                "hook_description": None,
                "status": "open",
                "field_price_coverage_incomplete": True,
            },
        }
        assert is_wholly_silent_card(truly_silent_incomplete)

        items = [_speaking_card(f"s-{i}", score=90 - i) for i in range(19)]
        items.insert(4, truly_silent_incomplete)
        items.append(_speaking_card("tail-replacement", score=50))
        out, meta = enforce_first_page_quality_floor(items, first_page_size=20)
        assert meta["silent_in_window"] == 1
        assert truly_silent_incomplete not in out[:20]


class TestBinaryResolvingMonthVsLifetimeMove:
    def test_30d_binary_keeps_dated_lifetime_move_when_present(self):
        """113658/113504 inside 30d speak their dated lifetime move instead of blanking out on Web."""
        copy_113658 = compose_binary_card_copy(
            market_name="Katy Perry and Justin Trudeau engaged by end of 2026?",
            highlight_reasons=["resolving_soon_30d", "moderate_surprise"],
            affirmative_probability=0.07,
            top_surprise_change=-0.185,
            top_surprise_opened_at=FEB_19_2025,
            now=NOW,
        )
        assert copy_113658.context_summary == "7% chance, down 19 points since Feb 19"
        assert copy_113658.headline == "Down 19 points since Feb 19"

        card_113658 = _resolving_binary_card(
            name="Katy Perry and Justin Trudeau engaged by end of 2026?",
            probability=0.07,
            context_summary=copy_113658.context_summary,
            headline=copy_113658.headline,
            reason=copy_113658.reason,
        )
        assert not is_wholly_silent_card(card_113658)

        copy_113504 = compose_binary_card_copy(
            market_name="Will Jesus Christ return before 2027?",
            highlight_reasons=["resolving_soon_30d"],
            affirmative_probability=0.0055,
            top_surprise_change=-0.029,
            top_surprise_opened_at=FEB_19_2025,
            now=NOW,
        )
        assert copy_113504.context_summary == "1% chance, down 3 points since Feb 19"
        assert copy_113504.headline == "Down 3 points since Feb 19"

    def test_30d_binary_without_dated_baseline_falls_back_to_month_and_yields_if_stripped(self):
        copy = compose_binary_card_copy(
            market_name="Katy Perry and Justin Trudeau engaged by end of 2026?",
            highlight_reasons=["resolving_soon_30d"],
            affirmative_probability=0.07,
            top_surprise_change=-0.185,
            top_surprise_opened_at=None,
            now=NOW,
        )
        assert copy.headline == "Resolving within a month"
        assert copy.context_summary == "7% chance, resolves within a month"

        card = _resolving_binary_card(
            name="Katy Perry and Justin Trudeau engaged by end of 2026?",
            probability=0.07,
            context_summary=copy.context_summary,
            headline=copy.headline,
            reason=copy.reason,
        )
        assert is_wholly_silent_card(card)

    def test_7d_and_24h_precedence_preserved(self):
        copy_7d = compose_binary_card_copy(
            market_name="Katy Perry and Justin Trudeau engaged by end of 2026?",
            highlight_reasons=["resolving_soon_7d", "major_surprise"],
            affirmative_probability=0.07,
            top_surprise_change=-0.185,
            top_surprise_opened_at=FEB_19_2025,
            now=NOW,
        )
        assert copy_7d.context_summary == "7% chance, resolving within a week"

        copy_24h = compose_binary_card_copy(
            market_name="Katy Perry and Justin Trudeau engaged by end of 2026?",
            highlight_reasons=["major_movement_24h", "resolving_soon_30d"],
            affirmative_probability=0.07,
            top_mover_change=-0.10,
            top_surprise_change=-0.185,
            top_surprise_opened_at=FEB_19_2025,
            now=NOW,
        )
        assert "today" in copy_24h.context_summary
        assert "Feb 19" not in copy_24h.context_summary
