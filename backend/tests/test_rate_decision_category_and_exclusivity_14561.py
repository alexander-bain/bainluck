"""#14561 — Rate-decision Politics tag override, Discover exclusivity, and <=100% guard tests."""

from datetime import datetime, timezone
from types import SimpleNamespace

from app.routes.feed import (
    _annotate_distribution_allocations,
    _apply_card_percents,
    _normalize_feed_probabilities,
)
from app.routes.futures import _format_market_detail
from app.tasks.polymarket import resolve_event_category
from app.utils.event_taxonomy import compute_market_tags
from app.utils.futures_categorization import (
    categorize_by_rules,
    correct_rate_decision_category,
    generate_category_tags,
    is_rate_decision_market,
)


def test_rate_decision_markets_classify_as_economics_and_never_politics():
    titles = [
        "Reserve Bank of New Zealand decision?",
        "Reserve Bank of Australia cash rate decision?",
        "European Central Bank interest rate decision?",
        "Bank of England bank rate decision?",
        "Bank of Japan policy rate decision?",
        "FOMC rate decision — 25 bps cut or hold?",
    ]
    for title in titles:
        assert is_rate_decision_market(title) is True, title
        assert categorize_by_rules(title) == "economics", title
        assert correct_rate_decision_category(title, "politics") == "economics", title
        assert correct_rate_decision_category(title, "geopolitics") == "economics", title
        assert correct_rate_decision_category(title, "other") == "economics", title
        assert correct_rate_decision_category(title, None) == "economics", title

        category, llm_cat, arm = resolve_event_category(
            "politics", "politics", title, [title]
        )
        assert llm_cat == "economics", title
        assert category == "economics", title
        assert arm == "rate_decision", title

        tags = compute_market_tags(
            llm_sport_category=llm_cat,
            category=category,
            status="open",
            source="polymarket",
        )
        assert "sport:politics" not in tags
        assert "category:politics" not in tags
        cat_tags = generate_category_tags(title, llm_cat, category=category)
        assert "economics" in cat_tags
        assert "politics" not in cat_tags


def test_central_bank_leadership_nominations_remain_politics():
    political_titles = [
        "Who will Trump nominate as Federal Reserve Chair?",
        "Will the Senate confirm the next Federal Reserve chair?",
        "Will Jerome Powell resign as Fed governor?",
    ]
    for title in political_titles:
        assert is_rate_decision_market(title) is False, title
        assert correct_rate_decision_category(title, "politics") == "politics", title


def test_futures_detail_and_feed_serializer_never_expose_politics_for_rate_decision():
    class _Stub(SimpleNamespace):
        def __getattr__(self, _name: str):
            return None

    outcomes = [
        _Stub(
            id=1,
            external_id="rbnz-1",
            name="Hold rates",
            current_probability=0.82,
            opening_probability=0.80,
            probability_change_24h=0.02,
            rank=1,
            team_id=None,
            is_winner=None,
            resolution_source=None,
            volume=1000.0,
            current_yes_bid=0.81,
            current_yes_ask=0.83,
            last_updated=datetime(2025, 6, 1, 12, 0, tzinfo=timezone.utc),
        ),
        _Stub(
            id=2,
            external_id="rbnz-2",
            name="Cut 25 bps",
            current_probability=0.15,
            opening_probability=0.17,
            probability_change_24h=-0.02,
            rank=2,
            team_id=None,
            is_winner=None,
            resolution_source=None,
            volume=500.0,
            current_yes_bid=0.14,
            current_yes_ask=0.16,
            last_updated=datetime(2025, 6, 1, 12, 0, tzinfo=timezone.utc),
        ),
        _Stub(
            id=3,
            external_id="rbnz-3",
            name="Hike 25 bps",
            current_probability=0.03,
            opening_probability=0.03,
            probability_change_24h=0.0,
            rank=3,
            team_id=None,
            is_winner=None,
            resolution_source=None,
            volume=100.0,
            current_yes_bid=0.02,
            current_yes_ask=0.04,
            last_updated=datetime(2025, 6, 1, 12, 0, tzinfo=timezone.utc),
        ),
    ]
    market = _Stub(
        id=60542248,
        name="Reserve Bank of New Zealand decision?",
        description="Official RBNZ Official Cash Rate decision.",
        sport=None,
        category="politics",
        llm_sport_category="politics",
        status="open",
        source="polymarket",
        external_id="rbnz-dec",
        market_type=None,
        mutually_exclusive=True,
        commence_time=None,
        resolution_date=datetime(2025, 7, 1, 0, 0, tzinfo=timezone.utc),
        outcomes=outcomes,
        market_tier=2,
        category_tags=["politics"],
        market_metadata=None,
        canonical_market_key="rbnz-decision",
        group_id=None,
        group_type=None,
        volume_24h=1600.0,
        hook_description=None,
        image_url=None,
        updated_at=datetime(2025, 6, 1, 12, 0, tzinfo=timezone.utc),
    )

    detail = _format_market_detail(market)
    assert detail["llm_sport_category"] == "economics"
    assert detail["category"] == "economics"


def test_feed_card_mutually_exclusive_outcomes_never_sum_past_100():
    """Rounding-only <=100% cap fixes 101% overflow while >100% unscaled fields stay untouched."""
    # Case A: incomplete field whose top-3 raw sum is <= 100% (0.919 + 0.075 + 0.005 = 0.999)
    # where independent half-up rounding produces 92 + 8 + 1 = 101 -> capped to 100.
    rounding_only_outcomes = [
        SimpleNamespace(id=1, external_id="ro-1", name="Leader", current_probability=0.919, is_winner=None, resolution_source=None),
        SimpleNamespace(id=2, external_id="ro-2", name="Runner-up", current_probability=0.075, is_winner=None, resolution_source=None),
        SimpleNamespace(id=3, external_id="ro-3", name="Third", current_probability=0.005, is_winner=None, resolution_source=None),
        SimpleNamespace(id=4, external_id="ro-4", name="Unpriced sibling", current_probability=None, is_winner=None, resolution_source=None),
    ]
    top_a = [
        {"id": o.id, "name": o.name, "probability": o.current_probability, "rank": idx + 1}
        for idx, o in enumerate(rounding_only_outcomes[:3])
    ]
    top_a = _normalize_feed_probabilities(
        top_a,
        rounding_only_outcomes,
        "Which movie has biggest opening weekend?",
        mutually_exclusive=True,
        field_complete=False,
    )
    reason_a = _apply_card_percents(
        top_a,
        mutually_exclusive=True,
        question="Which movie has biggest opening weekend?",
    )
    percents_a = [row["rendered_percent"] for row in top_a]
    assert sum(percents_a) == 100
    assert reason_a is None

    # Case B: top-3 raw sum <= 100% (0.925 + 0.065 + 0.009 = 0.999) where half-up gives 93+7+1=101
    half_rounding_outcomes = [
        SimpleNamespace(id=11, external_id="hr-11", name="Leader", current_probability=0.925, is_winner=None, resolution_source=None),
        SimpleNamespace(id=12, external_id="hr-12", name="Second", current_probability=0.065, is_winner=None, resolution_source=None),
        SimpleNamespace(id=13, external_id="hr-13", name="Third", current_probability=0.009, is_winner=None, resolution_source=None),
    ]
    top_b = [
        {"id": o.id, "name": o.name, "probability": o.current_probability, "rank": idx + 1}
        for idx, o in enumerate(half_rounding_outcomes)
    ]
    top_b = _normalize_feed_probabilities(
        top_b,
        half_rounding_outcomes,
        "Country leader end of term?",
        mutually_exclusive=True,
        field_complete=False,
    )
    _apply_card_percents(
        top_b,
        mutually_exclusive=True,
        question="Country leader end of term?",
    )
    assert [row["rendered_percent"] for row in top_b] == [93, 6, 1]
    assert sum(row["rendered_percent"] for row in top_b) == 100

    # Also verify distribution allocations follow the same <= 100 rounding cap
    dist_card = {
        "distribution_outcomes": [
            {"label": o.name, "probability": o.current_probability}
            for o in half_rounding_outcomes
        ]
    }
    _annotate_distribution_allocations(
        dist_card,
        half_rounding_outcomes,
        "Country leader end of term?",
        mutually_exclusive=True,
        field_complete=False,
    )
    assert [row["rendered_percent"] for row in dist_card["distribution_outcomes"]] == [93, 6, 1]

    # Case C (Fable guard): an unscaled incomplete field whose top-3 raw probabilities
    # exceed 100% (0.60 + 0.35 + 0.20 = 1.15) MUST be left untouched so card == page.
    unscaled_over_100 = [
        SimpleNamespace(id=21, external_id="uo-1", name="Alice", current_probability=0.60, is_winner=None, resolution_source=None),
        SimpleNamespace(id=22, external_id="uo-2", name="Bob", current_probability=0.35, is_winner=None, resolution_source=None),
        SimpleNamespace(id=23, external_id="uo-3", name="Carol", current_probability=0.20, is_winner=None, resolution_source=None),
        SimpleNamespace(id=24, external_id="uo-4", name="Unpriced fourth", current_probability=None, is_winner=None, resolution_source=None),
    ]
    top_c = [
        {"id": o.id, "name": o.name, "probability": o.current_probability, "rank": idx + 1}
        for idx, o in enumerate(unscaled_over_100[:3])
    ]
    top_c = _normalize_feed_probabilities(
        top_c,
        unscaled_over_100,
        "Next award winner?",
        mutually_exclusive=True,
        field_complete=False,
    )
    _apply_card_percents(
        top_c,
        mutually_exclusive=True,
        question="Next award winner?",
    )
    assert [row["rendered_percent"] for row in top_c] == [60, 35, 20]


def test_non_exclusive_market_is_never_normalized_down_and_feed_serializer_emits_flag():
    """#108306 (Beyonce genres): mutually_exclusive=False stays unscaled and emits its flag."""
    non_excl_outcomes = [
        SimpleNamespace(id=1, name="Rock", current_probability=0.68, is_winner=None, resolution_source=None),
        SimpleNamespace(id=2, name="R&B/Hip-Hop", current_probability=0.48, is_winner=None, resolution_source=None),
        SimpleNamespace(id=3, name="Country", current_probability=0.21, is_winner=None, resolution_source=None),
    ]
    top = [
        {"id": o.id, "name": o.name, "probability": o.current_probability, "rank": idx + 1}
        for idx, o in enumerate(non_excl_outcomes)
    ]
    top = _normalize_feed_probabilities(
        top,
        non_excl_outcomes,
        "What genre will Beyonce's next album be?",
        mutually_exclusive=False,
        field_complete=True,
    )
    _apply_card_percents(
        top,
        mutually_exclusive=False,
        question="What genre will Beyonce's next album be?",
    )
    assert [row["rendered_percent"] for row in top] == [68, 48, 21]

    # Guard that BOTH futures serializers in routes/feed.py expose mutually_exclusive
    # and apply correct_rate_decision_category to llm_sport_category.
    import pathlib

    feed_src = (
        pathlib.Path(__file__).resolve().parents[1] / "app" / "routes" / "feed.py"
    ).read_text(encoding="utf-8")
    assert feed_src.count('"mutually_exclusive": _market_exclusivity(market)') == 2
    assert "correct_rate_decision_category" in feed_src
