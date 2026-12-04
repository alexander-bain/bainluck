"""Tests for keeping range-bucket thin-bar cards out of Discover seats 1..10 (#14555)."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

import app.utils.discover_opening_mix as dom
import app.utils.discover_opening_seating as dos
import app.utils.roundup_containers as rc
from app.utils.discover_opening_mix import (
    apply_discover_opening_mix,
    is_opening_range_bucket_card,
)


class _FrozenDateTime(datetime):
    @classmethod
    def now(cls, tz=None):
        fixed = datetime(2026, 12, 4, 4, 51, tzinfo=timezone.utc)
        return fixed.astimezone(tz) if tz is not None else fixed.replace(tzinfo=None)


@pytest.fixture(autouse=True)
def _freeze_wall_clock(monkeypatch):
    monkeypatch.setattr(dom, "datetime", _FrozenDateTime)
    monkeypatch.setattr(dos, "datetime", _FrozenDateTime)
    monkeypatch.setattr(rc, "datetime", _FrozenDateTime)


def _roundup_card(
    slug_or_id: str,
    title: str,
    *,
    tag: str,
    kicker: str,
    rows: list[dict],
    score: float = 82.0,
    form_id: str | None = None,
    producer: str | None = None,
    rule_producer: str | None = None,
    member_ids: list[int] | None = None,
) -> dict:
    item_id = slug_or_id if slug_or_id.startswith("roundup:") else f"roundup:{slug_or_id}"
    roundup: dict = {
        "kicker": kicker,
        "tag": tag,
        "footer": "Test footer",
        "rows": rows,
    }
    if producer is not None:
        roundup["producer"] = producer
    if form_id is not None:
        roundup["machinery_card"] = {
            "slug": item_id.removeprefix("roundup:"),
            "form_id": form_id,
            "rows": rows,
        }
    data: dict = {
        "id": item_id,
        "story_key": item_id,
        "title": title,
        "kind": "roundup",
        "items": [],
        "member_ids": member_ids or [],
        "roundup": roundup,
    }
    if rule_producer is not None:
        data["rule"] = {"producer": rule_producer}
    return {
        "type": "bundle",
        "score": score,
        "headline": title,
        "reason": title,
        "data": data,
    }


def _futures_card(
    fid: int,
    name: str,
    *,
    category: str,
    outcomes: list[str],
    market_type_label: str | None = None,
    score: float = 80.0,
) -> dict:
    return {
        "type": "futures",
        "score": score,
        "headline": name,
        "reason": name,
        "data": {
            "id": fid,
            "name": name,
            "category": category,
            "llm_sport_category": category,
            "market_type_label": market_type_label,
            "top_outcomes": [{"name": label, "probability": 0.35} for label in outcomes],
        },
    }


def _card_id(item: dict) -> str | int | None:
    data = item.get("data") or {}
    return data.get("id")


def _sample_deck_with_opening_weekend() -> list[dict]:
    """Mirror live machinery=1 composition where standing roundup sits ahead of machinery."""
    return [
        _roundup_card(
            "opening-weekend",
            "This weekend's openings",
            tag="ENTERTAINMENT",
            kicker="OPENING WEEKEND",
            rows=[
                {"label": '"The Hunger Games: Sunrise on the Reaping" 3rd Weekend · 22.5m-25m', "rendered_percent": 36},
                {"label": '"Violent Night 2" · 8m-10m', "rendered_percent": 59},
                {"label": '"Behemoth!" · 3m-4m', "rendered_percent": 41},
            ],
            score=84.0,
        ),
        _roundup_card(
            "tomorrows-highs",
            "Where tomorrow's high is least certain",
            tag="WEATHER",
            kicker="TOMORROW'S HIGHS",
            rows=[
                {"label": "Atlanta · 68-69°F", "rendered_percent": 34},
                {"label": "Denver · 50-51°F", "rendered_percent": 33},
                {"label": "Milan · 10°C", "rendered_percent": 30},
            ],
            score=95.0,
        ),
        _roundup_card(
            "machinery-nhl-this-week",
            "NHL Close Matchups",
            tag="NHL",
            kicker="SPORTS · NHL SLATE",
            form_id="matchup_slate",
            rows=[{"label": "Sharks at Islanders", "rendered_percent": 61}],
            score=67.0,
        ),
        _roundup_card(
            "machinery-oscars-best-picture",
            "Oscars Best Picture",
            tag="ENTERTAINMENT",
            kicker="THE OSCARS · BEST PICTURE",
            form_id="paired_stage_bars",
            rows=[{"label": "The Odyssey", "rendered_percent": 44}],
            score=83.0,
        ),
        _roundup_card(
            "machinery-critics-choice-and-oscars-2027",
            "Critics Choice & 2027 Oscars",
            tag="ENTERTAINMENT",
            kicker="ENTERTAINMENT · AWARDS",
            form_id="sibling_fields_grid",
            rows=[{"label": "Critics Choice Director · Christopher Nolan", "rendered_percent": 71}],
            score=92.0,
        ),
        _roundup_card(
            "machinery-next-james-bond",
            "Next James Bond Film",
            tag="ENTERTAINMENT",
            kicker="ENTERTAINMENT · JAMES BOND",
            form_id="sibling_fields_grid",
            rows=[{"label": "M · Olivia Colman", "rendered_percent": 42}],
            score=81.0,
        ),
        _roundup_card(
            "machinery-big-championships-2027",
            "2026–27 Championship Races",
            tag="SPORTS",
            kicker="SPORTS · CHAMPIONSHIPS",
            form_id="benchmark_strip",
            rows=[{"label": "Heisman Trophy: Jeremiah Smith", "rendered_percent": 96}],
            score=95.0,
        ),
        _roundup_card(
            "machinery-ai-math-and-data-centers",
            "AI Math & Data Centers",
            tag="TECH",
            kicker="TECH · AI & COMPUTE",
            form_id="benchmark_strip",
            rows=[{"label": "Riemann Hypothesis", "rendered_percent": 51}],
            score=77.0,
        ),
        _roundup_card(
            "machinery-unsolved-big-problems",
            "Science, Math & AGI Breakthroughs",
            tag="TECH",
            kicker="TECH · SCIENCE",
            form_id="benchmark_strip",
            rows=[{"label": "Riemann hypothesis before 2035", "rendered_percent": 84}],
            score=76.0,
        ),
        _roundup_card(
            "machinery-long-shots",
            "Pop-Culture & Sci-Fi Long Shots",
            tag="ODD",
            kicker="ODD · LONG SHOTS",
            form_id="benchmark_strip",
            rows=[{"label": "U.S. confirming aliens before Jan 20, 2029", "rendered_percent": 20}],
            score=54.0,
        ),
        _roundup_card(
            "machinery-the-big-one-and-cosmic-risks",
            "Meteor Strikes & Cosmic Risks",
            tag="ODD",
            kicker="ODD · SPACE ROCKS",
            form_id="benchmark_strip",
            rows=[{"label": "Yes", "rendered_percent": 10}],
            score=53.0,
        ),
        _roundup_card(
            "machinery-fed-and-macro",
            "Fed Rates & U.S. Economy",
            tag="ECONOMICS",
            kicker="ECONOMICS · FEDERAL RESERVE",
            form_id="contender_spotlight",
            rows=[{"label": "Quarter-point increase", "rendered_percent": 60}],
            score=88.0,
        ),
        _futures_card(
            63695720,
            "What will the median home value in the Denver Metro area be on December 31?",
            category="economics",
            outcomes=["<$458K", "$463K - $468K", "$458K - $463K"],
            score=99.0,
        ),
        _futures_card(
            60527872,
            "Peak Severe Drought in Minas Gerais during the Coffee Growing Season?",
            category="weather",
            outcomes=["Under 5%", "40% to 59.99%", "5% to 19.99%"],
            score=98.0,
        ),
        _futures_card(
            60607659,
            "FIFA Women's World Cup 2027 Winner",
            category="soccer",
            outcomes=["Spain", "United States", "Germany"],
            score=83.0,
        ),
    ]


class TestOpeningRangeBucketGuard14555:
    def test_opening_weekend_never_leads_or_enters_first_ten_for_new_or_returning_reader(self):
        now = datetime(2026, 12, 4, 4, 51, tzinfo=timezone.utc)
        for defer_odd in (True, False):
            deck = _sample_deck_with_opening_weekend()
            composed = apply_discover_opening_mix(deck, now=now, defer_odd_from_first_three=defer_odd)
            top10_ids = [_card_id(it) for it in composed[:10]]
            all_ids = [_card_id(it) for it in composed]

            assert "roundup:opening-weekend" not in top10_ids
            assert "roundup:tomorrows-highs" not in top10_ids
            assert 63695720 not in top10_ids
            assert 60527872 not in top10_ids
            # Cards remain in the feed tail (never dropped)
            assert "roundup:opening-weekend" in all_ids
            assert "roundup:tomorrows-highs" in all_ids
            assert 63695720 in all_ids
            assert 60527872 in all_ids

        # Specifically verify signed-out newcomer Seat 1 is readable non-sports entertainment
        newcomer = apply_discover_opening_mix(
            _sample_deck_with_opening_weekend(),
            now=now,
            defer_odd_from_first_three=True,
        )
        assert _card_id(newcomer[0]) == "roundup:machinery-oscars-best-picture"

    def test_detects_field_leaders_producer_and_range_rows(self):
        synthetic_by_meta = _roundup_card(
            "custom-macro-brackets",
            "Macro brackets",
            tag="ECONOMICS",
            kicker="ECONOMICS",
            rule_producer="field_leaders",
            rows=[{"label": "Core CPI", "rendered_percent": 40}],
        )
        synthetic_by_rows = _roundup_card(
            "custom-box-office-ranges",
            "Holiday grosses",
            tag="ENTERTAINMENT",
            kicker="BOX OFFICE",
            rows=[
                {"label": '"Movie A" · 12m-15m', "rendered_percent": 38},
                {"label": '"Movie B" · $8M-$10M', "rendered_percent": 44},
            ],
        )
        range_single = _futures_card(
            999001,
            "Denver home price range",
            category="entertainment",
            market_type_label="Range distribution",
            outcomes=["Below $450K", "$450K - $475K"],
        )

        assert is_opening_range_bucket_card(synthetic_by_meta) is True
        assert is_opening_range_bucket_card(synthetic_by_rows) is True
        assert is_opening_range_bucket_card(range_single) is True

    def test_does_not_flag_ordinary_non_range_cards(self):
        non_range_cards = [
            _roundup_card(
                "machinery-big-championships-2027",
                "2026–27 Championship Races",
                tag="SPORTS",
                kicker="SPORTS · CHAMPIONSHIPS",
                form_id="benchmark_strip",
                rows=[
                    {"label": "Heisman Trophy: Jeremiah Smith", "rendered_percent": 96},
                    {"label": "2026-27 NBA MVP: Victor Wembanyama", "rendered_percent": 61},
                ],
            ),
            _roundup_card(
                "nhl-playoffs-2026-27",
                "Which team will make the 2026-27 NHL Playoffs?",
                tag="HOCKEY",
                kicker="HOCKEY",
                rows=[
                    {"label": "Edmonton Oilers", "rendered_percent": 99},
                    {"label": "Minnesota Wild", "rendered_percent": 99},
                ],
            ),
            _roundup_card(
                "machinery-ai-math-and-data-centers",
                "AI Math & Data Centers",
                tag="TECH",
                kicker="TECH · AI & COMPUTE",
                form_id="benchmark_strip",
                rows=[
                    {"label": "Next Claude Opus (5.6+) released", "rendered_percent": 69},
                    {"label": "Reach a Chatbot Arena score of at least 1550", "rendered_percent": 21},
                ],
            ),
            _futures_card(
                52755659,
                "2026-27 Stanley Cup Final Winner",
                category="hockey",
                outcomes=["Carolina Hurricanes", "Minnesota Wild", "Colorado Avalanche"],
            ),
            _futures_card(
                53049401,
                "When will the Riemann hypothesis win the Millennium Prize?",
                category="tech",
                outcomes=["Before 2035", "Before 2032", "Before 2030"],
            ),
        ]
        for card in non_range_cards:
            assert is_opening_range_bucket_card(card) is False, f"False positive on {_card_id(card)}"

    def test_sparse_fallback_also_keeps_range_bucket_out_of_opening_ten(self):
        now = datetime(2026, 12, 4, 4, 51, tzinfo=timezone.utc)
        # Put range-bucket cards ahead of 10 non-range cards even when grouped variety is thin.
        deck = [
            _roundup_card(
                "opening-weekend",
                "This weekend's openings",
                tag="ENTERTAINMENT",
                kicker="OPENING WEEKEND",
                rows=[
                    {"label": '"Movie A" · 20m-25m', "rendered_percent": 40},
                    {"label": '"Movie B" · 10m-12m', "rendered_percent": 45},
                ],
                score=90.0,
            ),
            _futures_card(
                63695720,
                "Median home value in Denver?",
                category="economics",
                outcomes=["<$458K", "$463K - $468K", "$458K - $463K"],
                score=89.0,
            ),
            *[
                _futures_card(
                    700000 + i,
                    f"Entertainment future {i}",
                    category="entertainment",
                    outcomes=["Film A", "Film B"],
                    score=70.0 - i,
                )
                for i in range(10)
            ],
            _roundup_card(
                "machinery-oscars-best-picture",
                "Oscars Best Picture",
                tag="ENTERTAINMENT",
                kicker="THE OSCARS · BEST PICTURE",
                form_id="paired_stage_bars",
                rows=[{"label": "The Odyssey", "rendered_percent": 44}],
                score=83.0,
            ),
        ]
        composed = apply_discover_opening_mix(deck, now=now, defer_odd_from_first_three=True)
        top10_ids = [_card_id(it) for it in composed[:10]]
        assert "roundup:opening-weekend" not in top10_ids
        assert 63695720 not in top10_ids
