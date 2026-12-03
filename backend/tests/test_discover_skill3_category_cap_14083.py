"""Tests for #14083 Skill 3 (Discover's mix): `top20_max_category <= 5`."""

from __future__ import annotations

import pytest

from app.routes.feed import PersonalizationContext, apply_discover_display_chain
from app.utils.feed_market_quality import (
    cap_futures_supply_category_window,
    diversify_discover_first_page,
)
from app.utils.feed_quality_debug import build_feed_quality_debug, why_now_coverage


def _clean_futures(
    idx: int,
    *,
    category: str,
    score: float,
    name: str | None = None,
    group_id: str | None = None,
    archetype_hook: str | None = None,
) -> dict:
    tag = chr(ord("A") + (idx % 26)) + chr(ord("A") + ((idx // 26) % 26))
    title = name or f"Will {category.title()} Outcome {tag} Happen?"
    reason = archetype_hook or f"Odds shifted +5 points today on {title}"
    outcomes = [
        {"id": idx * 10 + 1, "name": "Alpha", "probability": 0.42},
        {"id": idx * 10 + 2, "name": "Beta", "probability": 0.31},
    ]
    return {
        "type": "futures",
        "score": score,
        "_rank_score": score,
        "_sort_time": 1_796_000_000 - idx,
        "headline": "Odds shifted today",
        "reason": reason,
        "context_summary": reason,
        "data": {
            "id": 90000 + idx,
            "name": title,
            "llm_sport_category": category,
            "source": "polymarket",
            "group_id": group_id or f"grp_{category}_{tag}",
            "hook_description": reason,
            "image_url": f"https://img.example.com/{tag}.jpg",
            "outcomes": outcomes,
            "top_outcomes": outcomes,
            "history_summary": {"change_24h": 0.05},
        },
    }


def _bundle(idx: int, score: float) -> dict:
    return {
        "type": "bundle",
        "score": score,
        "_rank_score": score,
        "_sort_time": 1_796_000_500 - idx,
        "headline": f"Story Bundle {idx}",
        "reason": f"Odds shifted +5 points today in cluster {idx}",
        "context_summary": f"Odds shifted +5 points today in cluster {idx}",
        "data": {
            "id": 80000 + idx,
            "name": f"Bundle cluster {idx}",
            "llm_sport_category": "politics",
            "source": "polymarket",
            "items": [
                {
                    "headline": "Odds shifted today",
                    "context_summary": f"Cluster {idx} shifted +5 points today",
                }
            ],
            "outcomes": [{"id": 1, "name": "Yes", "probability": 0.52}],
        },
    }


def _marquee_lead(idx: int, score: float) -> dict:
    return {
        "type": "concept",
        "score": score,
        "_rank_score": score,
        "_sort_time": 1_796_001_000 - idx,
        "_marquee_pin": True,
        "headline": "Live",
        "reason": "Tournament is live today",
        "context_summary": "Tournament is live today",
        "data": {
            "id": 70000 + idx,
            "name": f"World Cup Tournament Hub {idx}",
            "slug": f"world-cup-{idx}",
            "is_marquee": True,
        },
    }


class TestSkill3CategoryCap:
    def test_cap_futures_supply_category_window_clears_dec3_live_bundle_leak(self):
        # Faithful Dec 3 live Discover shape:
        # 9 bundles + 1 marquee card + 10 futures fill served slots 0..19
        # (only 3 entertainment in served 0..19), while futures #11..#20 sit in
        # served slots 20..29 and carry 3 more entertainment cards (total 6 in top20 futures).
        served: list[dict] = [_bundle(i, 100.0 - i * 0.1) for i in range(9)]
        served.append(_marquee_lead(1, 99.5))

        served.extend(
            [
                _clean_futures(
                    1,
                    category="entertainment",
                    score=99.0,
                    name="Will Katy Perry win Person of the Year?",
                    archetype_hook="Celebrity race: new favorite up +6 points today",
                ),
                _clean_futures(2, category="entertainment", score=98.8, name="Oscars Animated Winner?"),
                _clean_futures(3, category="entertainment", score=98.6, name="Oscars Makeup Winner?"),
                _clean_futures(4, category="politics", score=98.4),
                _clean_futures(5, category="politics", score=98.2),
                _clean_futures(6, category="politics", score=98.0),
                _clean_futures(7, category="politics", score=97.8),
                _clean_futures(8, category="economics", score=97.6),
                _clean_futures(9, category="weather", score=97.4),
                _clean_futures(10, category="tech", score=97.2),
            ]
        )
        # Slots 20..29: 3 more entertainment -> 6 entertainment in top-20 futures supply.
        served.extend(
            [
                _clean_futures(11, category="entertainment", score=97.0, name="TIME Person of the Year?"),
                _clean_futures(12, category="politics", score=96.8),
                _clean_futures(13, category="entertainment", score=96.6, name="Joe Rogan top podcast?"),
                _clean_futures(14, category="tech", score=96.4),
                _clean_futures(15, category="economics", score=96.2),
                _clean_futures(16, category="weather", score=96.0),
                _clean_futures(17, category="baseball", score=95.8),
                _clean_futures(18, category="golf", score=95.6),
                _clean_futures(19, category="soccer", score=95.4),
                _clean_futures(20, category="entertainment", score=95.2, name="Highest grossing movie?"),
            ]
        )
        # Tail slots 30..31: clean non-entertainment candidates
        served.extend(
            [
                _clean_futures(21, category="tech", score=94.9, name="OpenAI release date?"),
                _clean_futures(22, category="economics", score=94.7, name="Fed rate cut next meeting?"),
            ]
        )

        futures_before = [it for it in served if it["type"] == "futures"]
        before_debug = build_feed_quality_debug(futures_before, top_n=20)["summary"]
        assert before_debug["category_distribution"]["entertainment"] == 6
        assert before_debug["strict_targets"]["top20_max_category<=5"] is False

        fixed, meta = cap_futures_supply_category_window(served, window_size=20, max_per_category=5)
        assert meta["swapped"] == 1
        assert meta["unswapped"] == 0
        assert meta["max_category_before"] == 6
        assert meta["max_category_after"] == 5
        # Excess sat in slot 29 (>= 20), so served page 1 stayed 100% unchanged.
        assert [it.get("data", {}).get("id") for it in fixed[:20]] == [
            it.get("data", {}).get("id") for it in served[:20]
        ]

        futures_after = [it for it in fixed if it["type"] == "futures"]
        after_debug = build_feed_quality_debug(futures_after, top_n=20)["summary"]
        assert after_debug["category_distribution"]["entertainment"] == 5
        assert after_debug["max_category_count"] <= 5
        assert after_debug["strict_targets"]["top20_max_category<=5"] is True
        assert after_debug["strict_variety_hits"] == before_debug["strict_variety_hits"] + 1
        assert after_debug["boring_count"] == 0
        assert after_debug["ladder_count"] == 0

    def test_diversify_discover_first_page_caps_any_single_category_at_five(self):
        pool: list[dict] = []
        for i in range(8):
            pool.append(
                _clean_futures(
                    i + 1,
                    category="tech",
                    score=99.0 - i * 0.1,
                    name=f"AI Benchmark Model {chr(ord('A') + i)} Winner?",
                    archetype_hook=f"Tech upset: odds shifted +7 points today ({i})",
                )
            )
        pool.append(
            _clean_futures(
                9,
                category="entertainment",
                score=96.0,
                name="Best Picture Oscar Frontrunner?",
                archetype_hook="Celebrity favorite: odds shifted +8 points today",
            )
        )
        other_cats = ["economics", "weather", "politics", "baseball", "golf", "soccer", "hockey"]
        for i in range(18):
            cat = other_cats[i % len(other_cats)]
            pool.append(
                _clean_futures(
                    20 + i,
                    category=cat,
                    score=95.0 - i * 0.2,
                    name=f"Diverse {cat.title()} Championship {chr(ord('A') + i)}?",
                )
            )

        selected = diversify_discover_first_page(pool, first_page_size=20, cold_start=True)
        debug = build_feed_quality_debug(selected[:20], top_n=20)["summary"]
        assert debug["max_category_count"] <= 5
        assert debug["strict_targets"]["top20_max_category<=5"] is True

    @pytest.mark.parametrize("skew_cat", ["politics", "tech", "economics"])
    def test_out_of_sample_skewed_slates_pass_through_full_display_chain(self, skew_cat: str):
        items: list[dict] = [_marquee_lead(1, 99.9)]
        for i in range(9):
            tag = chr(ord("A") + i)
            items.append(
                _clean_futures(
                    100 + i,
                    category=skew_cat,
                    score=98.5 - i * 0.1,
                    name=f"Unique {skew_cat.title()} Forecast {tag}?",
                    group_id=f"skew_{skew_cat}_{i}",
                )
            )

        items.append(
            _clean_futures(
                200,
                category="entertainment",
                score=97.0,
                name="Celebrity Award Show Best Comedy?",
                group_id="fun_award",
                archetype_hook="Taylor Swift rumor: odds shifted +9 points today",
            )
        )

        filler_cats = [
            c
            for c in ("weather", "entertainment", "politics", "tech", "economics", "baseball", "golf", "soccer", "hockey")
            if c != skew_cat
        ]
        for i in range(24):
            cat = filler_cats[i % len(filler_cats)]
            tag = chr(ord("A") + (i % 26)) + str(i // 26)
            items.append(
                _clean_futures(
                    300 + i,
                    category=cat,
                    score=94.0 - i * 0.2,
                    name=f"Out-of-sample {cat.title()} Story {tag}?",
                    group_id=f"fill_{cat}_{i}",
                )
            )

        out, meta = apply_discover_display_chain(
            items,
            limit=30,
            ctx=PersonalizationContext(),
            event_pct=0.15,
            cold_start=True,
        )
        assert meta["futures_category_cap"] is not None
        assert meta["futures_category_cap"]["unswapped"] == 0
        # Pinned marquee lead stays at slot 0.
        assert out[0]["type"] == "concept" and out[0]["data"]["id"] == 70001

        futures_supply = [it for it in out if it["type"] == "futures"]
        supply_summary = build_feed_quality_debug(futures_supply, top_n=20)["summary"]
        assert supply_summary["max_category_count"] <= 5
        assert supply_summary["strict_targets"]["top20_max_category<=5"] is True
        assert supply_summary["boring_count"] == 0
        assert supply_summary["ladder_count"] == 0

        served_summary = build_feed_quality_debug(out, top_n=20)["summary"]
        assert served_summary["max_category_count"] <= 5
        assert served_summary["boring_count"] == 0
        assert why_now_coverage(out, top_n=10)["with_why_now"] == 10

    def test_single_category_pool_never_drops_cards_or_leaves_tab_short(self):
        """Both directions: when a slate or category tab only has one category,
        neither `diversify_discover_first_page` nor `cap_futures_supply_category_window`
        may drop items to satisfy the cap (the full page size is preserved and
        the shortfall is reported loudly)."""
        single_cat_20 = [
            _clean_futures(
                400 + i,
                category="politics",
                score=96.0 - i * 0.1,
                name=f"Unique State Ballot Proposal {chr(ord('A') + i)}?",
                group_id=f"tab_pol_{i}",
            )
            for i in range(20)
        ]

        diversified = diversify_discover_first_page(
            single_cat_20, first_page_size=20, cold_start=True
        )
        assert len(diversified) == 20
        assert len({it["data"]["id"] for it in diversified}) == 20

        capped_20, meta_20 = cap_futures_supply_category_window(
            single_cat_20, window_size=20, max_per_category=5
        )
        assert len(capped_20) == 20
        assert len({it["data"]["id"] for it in capped_20}) == 20
        assert meta_20["swapped"] == 0
        assert meta_20["unswapped"] == 15

        single_cat_25 = list(single_cat_20) + [
            _clean_futures(
                430 + i,
                category="politics",
                score=93.0 - i * 0.1,
                name=f"Tail State Ballot Proposal {chr(ord('A') + i)}?",
                group_id=f"tab_pol_tail_{i}",
            )
            for i in range(5)
        ]
        capped_25, meta_25 = cap_futures_supply_category_window(
            single_cat_25, window_size=20, max_per_category=5
        )
        assert len(capped_25) == 25
        assert meta_25["swapped"] == 0
        assert meta_25["unswapped"] == 15

        chain_out, chain_meta = apply_discover_display_chain(
            single_cat_25,
            limit=20,
            ctx=PersonalizationContext(),
            event_pct=0.0,
            cold_start=True,
        )
        assert len(chain_out) == 25
        assert chain_meta["futures_category_cap"]["unswapped"] == 15
