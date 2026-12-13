"""Tests for Discover futures market quality classification."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from app.routes.feed import (
    _apply_external_curator_recall_score,
    _dedupe_futures_by_canonical,
    _filter_discover_event_noise,
    _market_base_trace,
    _market_runtime_filter_trace,
    _outcomes_overlap,
    _trace_search_tokens,
)
from app.utils.feed_market_quality import (
    _discover_category_group,
    apply_explanation_quality_score,
    apply_quality_score,
    backfill_discover_editorial_tail,
    balance_discover_event_category_mix,
    cap_low_quality_families,
    classify_market_quality,
    diversify_discover_first_page,
    diversify_quality_families,
    editorial_archetype,
    national_presidential_election_story_key,
    book_has_a_buyer,
    classify_fabricated_book,
    has_no_real_price,
    is_fabricated_midpoint,
    is_locked_near_certain,
    phantom_book_leaves_nothing_real,
    has_specific_explanation,
    has_strong_hook,
    quality_score_adjustment,
    compute_confidence_score,
    confidence_signal,
    confidence_tier,
    cross_source_agreement,
    CONFIDENCE_TIER_BARS,
)
from app.utils.feed_quality_debug import apply_db_trace_missing_ground_truth_triage
from app.utils.feed_quality_debug import build_feed_quality_debug
from app.utils.feed_quality_debug import diagnose_stale_card_root_cause
from app.utils.feed_quality_debug import stale_root_cause_for_reason
from app.utils.feed_quality_debug import summarize_missing_ground_truth_db_trace
from app.utils.futures_highlights import compute_futures_highlight


class TestMarketQualityClassification:
    def test_narrow_oil_bucket_is_low_quality(self):
        quality = classify_market_quality(
            "Will next month's oil price be between $70.20 and $70.80?",
            sport_category="economics",
        )

        assert quality.quality_class == "low_quality"
        assert quality.is_ladder_or_bucket is True
        assert quality.is_narrow_range is True
        assert "ladder_or_bucket" in quality.reasons
        assert "narrow_range" in quality.reasons
        assert quality_score_adjustment(quality) <= -50

    def test_weather_bucket_is_low_quality(self):
        quality = classify_market_quality(
            "NYC temperature on May 12 above 72 degrees?",
            sport_category="weather",
        )

        assert quality.quality_class == "low_quality"
        assert quality.is_ladder_or_bucket is True

    def test_weather_category_alone_is_not_low_quality(self):
        quality = classify_market_quality(
            "Will a hurricane make landfall in Florida before September?",
            sport_category="weather",
        )

        assert quality.quality_class == "compelling"
        assert quality.is_ladder_or_bucket is False

    def test_crypto_price_level_milestone_is_low_quality(self):
        # Policy reversal (Alex interview 2026-06-15, R2): asset price-LEVEL
        # markets — including crypto "$150k" milestones — are never interesting.
        # Supersedes the prior "broad crypto milestone is compelling" carve-out.
        quality = classify_market_quality(
            "Will Bitcoin hit $150k before the end of 2026?",
            sport_category="crypto",
        )

        assert quality.quality_class == "low_quality"
        assert "asset_price_level" in quality.reasons

    def test_dated_oil_price_market_is_low_quality(self):
        quality = classify_market_quality(
            "Oil Price (WTI) on May 1, 2026?",
            sport_category="economics",
        )

        assert quality.quality_class == "low_quality"
        assert quality.is_ladder_or_bucket is True

    def test_dated_finance_and_commodity_markets_are_low_quality(self):
        examples = [
            "Live cattle price on May 01, 2026 at 1:05 PM EDT?",
            "Treasury 10-year yield on May 8, 2026?",
            "USD/JPY price on May 4, 2026 at 10am EDT?",
            "EUR/USD price range on May 4, 2026 at 10am EDT?",
            "PPI YoY in April",
        ]

        for name in examples:
            quality = classify_market_quality(name, sport_category="economics")
            assert quality.quality_class == "low_quality", name
            assert quality.is_ladder_or_bucket is True, name

    def test_finance_price_threshold_variants_stay_low_quality(self):
        examples = [
            "S&P 500 price between 5,200 and 5,225 on May 17?",
            "Will natural gas close above $3.10 on May 20?",
            "Gold price below $2,350 next week?",
        ]

        for name in examples:
            quality = classify_market_quality(name, sport_category="economics")
            assert quality.quality_class == "low_quality", name
            assert quality.is_ladder_or_bucket is True, name
            assert "ladder_or_bucket" in quality.reasons, name
            assert quality.explanation_required is False, name
            assert apply_quality_score(100, quality) <= 70, name

    def test_daily_equity_direction_markets_are_low_quality(self):
        examples = [
            "SPY (SPY) Up or Down on May 18?",
            "Google (GOOGL) closes above ___ on May 18?",
            "Rocket Lab (RKLB) Up or Down on May 18?",
        ]

        for name in examples:
            quality = classify_market_quality(name, sport_category="economics")
            assert quality.quality_class == "low_quality", name
            assert "daily_equity_direction" in quality.reasons, name
            assert quality.story_key == "story:daily_equity_direction", name
            assert apply_quality_score(100, quality) <= 70, name

    def test_social_filler_is_suppressed(self):
        quality = classify_market_quality(
            'Will Trump post "tariffs" this week on Truth?',
            sport_category="politics",
        )

        assert quality.quality_class == "suppress"
        assert "social_filler" in quality.reasons

    def test_social_engagement_count_filler_is_suppressed_even_with_big_names(self):
        examples = [
            "Trump # likes on Truth this week",
            "Elon Musk # views on X this week",
            "What will Trump say during the debate?",
        ]

        for name in examples:
            quality = classify_market_quality(name, sport_category="politics")
            assert quality.quality_class == "suppress", name
            assert "social_filler" in quality.reasons, name
            assert apply_quality_score(100, quality) == 0, name

    def test_conversation_and_endorsement_filler_is_suppressed(self):
        examples = [
            "Who will Donald Trump talk to in Apr 2026?",
            "How many people will Trump endorse on Truth Social this week? (5/3-5/9)",
        ]

        for name in examples:
            quality = classify_market_quality(name, sport_category="politics")
            assert quality.quality_class == "suppress", name
            assert "social_filler" in quality.reasons

    def test_music_metric_markets_are_low_quality_and_family_capped(self):
        # Raw metric markets remain low_quality/suppressed
        boring_examples = [
            "GREENGREEN: Album Equivalent Units (May 01-May 07, 2026)",
            "Friday Night Lights streams up this week?",
            "Where will 'Ordinary' by Alex Warren rank on the Billboard Hot 100 chart dated May 9?",
        ]

        boring_qualities = [
            classify_market_quality(name, sport_category="entertainment")
            for name in boring_examples
        ]

        assert all(q.quality_class == "low_quality" for q in boring_qualities)
        assert all("entertainment_metric" in q.reasons for q in boring_qualities)

    def test_number_one_chart_markets_eligible_runner_up_downranked(self):
        # "#1 / Top Artist" stay eligible (BR56: user wanted Spotify content).
        # R8 (Alex 2026-06-15, "#1 yes, #2 no"): runner-up / #2 are downranked.
        eligible = [
            "Top USA Artist on Spotify on Apr 29, 2026?",
            "#1 on the Billboard Hot 100 chart for the Week of May 9, 2026?",
        ]
        for name in eligible:
            q = classify_market_quality(name, sport_category="entertainment")
            assert q.quality_class == "normal", name
            assert "runner_up_rank" not in q.reasons

        runner_up = classify_market_quality(
            "#2 on the Billboard Hot 100 chart for the Week of May 9, 2026?",
            sport_category="entertainment",
        )
        assert runner_up.quality_class == "low_quality"
        assert "runner_up_rank" in runner_up.reasons

    def test_netflix_rank_one_and_two_get_distinct_family_keys(self):
        # BR56: #1 and #2 Netflix Show markets must not be deduped into the same
        # family. R8: #1 eligible, #2 downranked — but family keys stay distinct.
        q1 = classify_market_quality("#1 US Netflix Show: May 12-18", "entertainment")
        q2 = classify_market_quality("#2 US Netflix Show: May 12-18", "entertainment")

        assert q1.family_key != q2.family_key
        assert "rankone" in q1.family_key
        assert "ranktwo" in q2.family_key
        assert q1.quality_class == "normal"
        assert q2.quality_class == "low_quality"  # R8: runner-up downranked

    def test_spotify_song_rank_markets_get_distinct_family_keys(self):
        q1 = classify_market_quality(
            "#1 Global Spotify Song: May 12-18", "entertainment"
        )
        q2 = classify_market_quality(
            "#2 Global Spotify Song: May 12-18", "entertainment"
        )

        assert q1.family_key != q2.family_key
        assert q1.quality_class == "normal"
        assert q2.quality_class == "low_quality"  # R8: runner-up downranked

    def test_regional_us_elections_are_low_quality_and_story_capped(self):
        examples = [
            "KY-04 Republican nominee?",
            "South Carolina Republican Governor nominee?",
            "NY-11 Democratic nominee?",
            "Texas Attorney General winner?",
            "LA Mayoral Election: Who will advance to the 2nd round?",
            "Los Angeles Mayor winner?",
        ]

        qualities = [
            classify_market_quality(name, sport_category="politics")
            for name in examples
        ]

        assert all(q.quality_class in {"low_quality", "suppress"} for q in qualities)
        assert all("regional_us_election" in q.reasons for q in qualities)
        assert all(q.story_key == "story:regional_us_elections" for q in qualities)

    def test_federal_appointment_markets_are_not_regional_election_noise(self):
        quality = classify_market_quality(
            "Who will be Trump's next Attorney General?",
            sport_category="politics",
        )

        assert "regional_us_election" not in quality.reasons
        assert quality.story_key != "story:regional_us_elections"

    def test_regional_public_interest_items_are_not_election_noise(self):
        examples = [
            ("Will California declare a wildfire emergency before October?", "weather"),
            ("Will New York City have a subway strike before July?", "politics"),
        ]

        qualities = [
            classify_market_quality(name, sport_category=category)
            for name, category in examples
        ]

        assert all(q.quality_class == "compelling" for q in qualities)
        assert all("regional_us_election" not in q.reasons for q in qualities)
        assert all("social_filler" not in q.reasons for q in qualities)
        assert all(q.explanation_required for q in qualities)

    def test_public_interest_markets_are_preserved_above_noise_filters(self):
        examples = [
            (
                "Will China invade Taiwan before 2027?",
                "geopolitics",
                "world_event",
            ),
            (
                "Will Nvidia earnings beat expectations in Q2?",
                "economics",
                "tech_frontier",
            ),
            (
                "Will a Category 4 hurricane make landfall in Florida before September?",
                "weather",
                "health_weather_risk",
            ),
        ]

        for name, category, expected_archetype in examples:
            quality = classify_market_quality(name, sport_category=category)
            assert quality.quality_class == "compelling", name
            assert "compelling_topic" in quality.reasons, name
            assert "ladder_or_bucket" not in quality.reasons, name
            assert "social_filler" not in quality.reasons, name
            assert quality.explanation_required is True, name
            assert apply_quality_score(100, quality) == 95, name
            assert editorial_archetype(name, category) == expected_archetype, name

    def test_niche_low_signal_sports_are_low_quality(self):
        quality = classify_market_quality(
            "Women's Table Tennis World Championship winner?",
            sport_category="sports",
        )

        assert quality.quality_class == "low_quality"
        assert "low_signal_sport" in quality.reasons
        assert quality.story_key == "story:niche_low_signal_sports"

    def test_more_low_signal_sports_share_single_story_family(self):
        examples = [
            "World Snooker Championship winner?",
            "All England Badminton Championship winner?",
            "Premier League Darts champion?",
        ]

        qualities = [
            classify_market_quality(name, sport_category="sports") for name in examples
        ]

        assert all(q.quality_class == "low_quality" for q in qualities)
        assert all("low_signal_sport" in q.reasons for q in qualities)
        assert {q.story_key for q in qualities} == {"story:niche_low_signal_sports"}
        assert all(not q.explanation_required for q in qualities)

    def test_sports_personnel_story_is_compelling(self):
        quality = classify_market_quality(
            "Will Mike Vrabel be fired before the Patriots' next game?",
            sport_category="football",
        )

        assert quality.quality_class == "compelling"
        assert "sports_personnel_story" in quality.reasons
        assert quality.has_named_salient_entity is True
        assert quality_score_adjustment(quality) > 0

    def test_health_outbreak_story_is_compelling(self):
        quality = classify_market_quality(
            "Will Hantavirus be declared a public health emergency in 2026?",
            sport_category="health",
        )

        assert quality.quality_class == "compelling"
        assert "health_outbreak" in quality.reasons
        assert quality_score_adjustment(quality) >= 24

    def test_compelling_non_sports_stories_get_explanation_path(self):
        examples = [
            ("Will OpenAI release GPT-5 before 2027?", "tech", "story:ai"),
            ("Will SpaceX IPO in 2026?", "tech", "story:spacex_ipo"),
            (
                "Which companies will officially announce an IPO this year?",
                "companies",
                "story:ipo_markets",
            ),
            ("Will Taylor Swift be pregnant in 2026?", "entertainment", None),
        ]

        for name, category, expected_story_key in examples:
            quality = classify_market_quality(name, sport_category=category)

            assert quality.quality_class == "compelling", name
            assert "compelling_topic" in quality.reasons, name
            assert quality.explanation_required is True, name
            assert quality_score_adjustment(quality) > 0, name
            if expected_story_key is not None:
                assert quality.story_key == expected_story_key, name

    def test_absurd_public_interest_markets_are_compelling(self):
        quality = classify_market_quality(
            "Will the U.S. confirm that aliens exist before 2027?",
            sport_category="culture",
        )

        assert quality.quality_class == "compelling"
        assert "absurd_but_real" in quality.reasons
        assert quality.story_key == "story:aliens_disclosure"
        assert apply_quality_score(88, quality) == 95

    def test_shareable_celebrity_life_markets_are_serendipity_candidates(self):
        examples = [
            "Who will be Taylor Swift's bridesmaids?",
            "Will Taylor Swift and Travis Kelce get married in 2026?",
            "Will Trump attend his son's wedding?",
        ]

        for name in examples:
            category = "politics" if "Trump" in name else "entertainment"
            quality = classify_market_quality(name, sport_category=category)
            assert quality.quality_class == "compelling", name
            assert "absurd_but_real" in quality.reasons, name
            assert quality_score_adjustment(quality) >= 20, name
            assert editorial_archetype(name, category) == "absurd_but_real"

    def test_sports_personnel_story_gets_extra_boost(self):
        quality = classify_market_quality(
            "Will Mike Vrabel be fired before the Patriots' next game?",
            sport_category="football",
        )

        assert quality.quality_class == "compelling"
        assert "sports_personnel_story" in quality.reasons
        assert quality_score_adjustment(quality) >= 22

    def test_trade_deal_is_not_sports_personnel_story(self):
        quality = classify_market_quality(
            "Will Trump announce a new trade deal in Apr 2026?",
            sport_category="politics",
        )

        assert "sports_personnel_story" not in quality.reasons

    def test_non_sports_release_market_is_not_sports_personnel_story(self):
        quality = classify_market_quality(
            "When will The Last of Us Season 3 be released?",
            sport_category="entertainment",
        )

        assert "sports_personnel_story" not in quality.reasons
        assert (
            editorial_archetype(
                "When will The Last of Us Season 3 be released?",
                "entertainment",
            )
            == "culture_moment"
        )

    def test_major_geopolitics_not_suppressed(self):
        quality = classify_market_quality(
            "Will Israel and Iran agree to a ceasefire before July?",
            sport_category="geopolitics",
        )

        assert quality.quality_class == "compelling"
        assert "compelling_topic" in quality.reasons
        assert quality.story_key == "story:middle_east_conflict"

    def test_story_key_groups_related_variants(self):
        examples = [
            "Iran closes its airspace by...?",
            "Israel x Iran permanent peace deal by...?",
            "Iran agrees to surrender enriched uranium stockpile by...?",
            "Will the Iranian regime fall by May 31?",
            "US-Iran nuclear deal?",
        ]

        story_keys = {
            classify_market_quality(name, sport_category="geopolitics").story_key
            for name in examples
        }

        assert story_keys == {"story:middle_east_conflict"}

    def test_story_key_groups_russia_war_territory_variants_without_ukraine(self):
        examples = [
            "Will Russia capture Kharkiv before July?",
            "Will Russia advance toward Sumy before July?",
            "Will Russia launch an offensive near Pokrovsk?",
            "Will Russian forces seize more territory before July?",
        ]

        qualities = [
            classify_market_quality(name, sport_category="geopolitics")
            for name in examples
        ]

        assert {quality.story_key for quality in qualities} == {"story:russia_ukraine"}
        assert all(quality.quality_class != "suppress" for quality in qualities)

    def test_story_key_groups_minor_soccer_leagues(self):
        minor = classify_market_quality(
            "Who will win the Chilean Primera Division?",
            sport_category="soccer",
        )
        major = classify_market_quality(
            "Who will win the Premier League?",
            sport_category="soccer",
        )

        assert minor.story_key == "story:minor_soccer_leagues"
        assert major.story_key != "story:minor_soccer_leagues"

    def test_story_key_groups_fifa_world_cup_futures(self):
        germany = classify_market_quality(
            "Will Germany win the 2026 FIFA World Cup?",
            sport_category="soccer",
        )
        france = classify_market_quality(
            "Will France win the 2026 FIFA World Cup?",
            sport_category="soccer",
        )
        mislabeled = classify_market_quality(
            "Will Germany win the 2026 FIFA World Cup?",
            sport_category="trending",
        )

        assert germany.story_key == "story:fifa_world_cup"
        assert france.story_key == "story:fifa_world_cup"
        assert mislabeled.story_key == "story:fifa_world_cup"
        assert germany.quality_class == "compelling"

    def test_story_key_groups_repeated_company_stake_and_tournament_props(self):
        stake = classify_market_quality(
            "Will the US federal government take a stake in Lockheed Martin Corporation?",
            sport_category="politics",
        )
        golf = classify_market_quality(
            "Will Harry Hall finish in the Top 5 at the 2026 Truist Championship?",
            sport_category="golf",
        )

        assert stake.story_key == "story:us_government_stakes"
        assert golf.story_key == "story:golf_truist_championship"

    def test_story_key_groups_music_chart_variants(self):
        spotify = classify_market_quality(
            "Who will have a #1 song on Spotify USA in May?",
            sport_category="entertainment",
        )
        billboard_200 = classify_market_quality(
            "Where will BULLY by Ye rank on the Billboard 200?",
            sport_category="entertainment",
        )
        billboard_hot100 = classify_market_quality(
            "Who will be #1 on the Billboard Hot 100 chart?",
            sport_category="entertainment",
        )
        billboard_generic = classify_market_quality(
            "How many spots will Drake have in the Billboard top 10?",
            sport_category="entertainment",
        )

        assert spotify.story_key == "story:spotify_charts"
        assert billboard_200.story_key == "story:billboard_200"
        assert billboard_hot100.story_key == "story:billboard_hot100"
        assert billboard_generic.story_key == "story:music_charts"

    def test_story_key_groups_remaining_editorial_recall_variants(self):
        examples = [
            ("Best AI at the end of 2026?", "tech", "story:ai"),
            (
                "How many launches will SpaceX have in May?",
                "tech",
                "story:spacex_launches",
            ),
            ("SpaceX Starship 12th launch?", "tech", "story:spacex_launches"),
            ("Which bank will take SpaceX public?", "companies", "story:spacex_ipo"),
            (
                "Who will attend The Met Gala?",
                "entertainment",
                "story:met_gala",
            ),
            (
                "Who will be Trump's next Attorney General?",
                "politics",
                "story:us_federal_power",
            ),
            ("Kash Patel out as FBI Director?", "politics", "story:us_federal_power"),
            ("Will the SAVE Act become law?", "politics", "story:us_federal_power"),
        ]

        for name, category, expected_story_key in examples:
            quality = classify_market_quality(name, sport_category=category)
            assert quality.story_key == expected_story_key, name

    def test_story_key_groups_oil_ladder_variants(self):
        monthly_high = classify_market_quality(
            "What will WTI Crude Oil (WTI) hit in May 2026?",
            sport_category="economics",
        )
        daily_direction = classify_market_quality(
            "WTI Crude Oil (WTI) Up or Down on May 8?",
            sport_category="economics",
        )

        assert monthly_high.story_key == "story:oil"
        assert daily_direction.story_key == "story:oil"

    def test_oil_production_market_is_not_assigned_price_story_oil_15605(self):
        """#15605: output/production oil questions must not enter story:oil (oil price bundle)."""
        prod = classify_market_quality(
            "Will North Dakota crude oil production rise YoY?",
            sport_category="economics",
        )
        assert prod.story_key is None

    def test_story_key_groups_basketball_finals_path_variants(self):
        win = classify_market_quality(
            "Will the Boston Celtics win the 2026 NBA Finals?",
            sport_category="basketball",
        )
        advance = classify_market_quality(
            "Will Boston Celtics advance to the 2026 NBA Finals?",
            sport_category="basketball",
        )

        assert win.story_key == "story:basketball_finals_path"
        assert advance.story_key == "story:basketball_finals_path"

    def test_numeric_outcome_ladder_detected(self):
        quality = classify_market_quality(
            "What will CPI be in June?",
            sport_category="economics",
            outcome_names=["2.0%-2.1%", "2.1%-2.2%", "2.2%-2.3%", "2.3%-2.4%"],
        )

        assert quality.is_ladder_or_bucket is True
        assert "numeric_outcome_ladder" in quality.reasons

    def test_kpi_ticker_prefix_is_low_quality(self):
        for ticker in ["KXTSLA-26JULPROD", "KXMCD-26AUGCOMP", "KXFDX-26JUNADV"]:
            quality = classify_market_quality(
                f"Some KPI market",
                external_id=ticker,
            )
            assert quality.quality_class == "low_quality", f"{ticker} should be low_quality"
            assert "ticker_suppress" in quality.reasons

    def test_index_range_ticker_is_low_quality(self):
        quality = classify_market_quality(
            "S&P 500 yearly range",
            external_id="KXINXY-26DEC31H1600",
        )
        assert quality.quality_class == "low_quality"
        assert "ticker_suppress" in quality.reasons

    def test_narrative_ticker_is_compelling(self):
        for ticker in ["KXCOSTCOHOTDOG", "KXAPPLEFOLD", "KXTESLACEOCHANGE"]:
            quality = classify_market_quality(
                "Some narrative market",
                external_id=ticker,
            )
            assert quality.quality_class == "compelling", f"{ticker} should be compelling"
            assert "ticker_boost" in quality.reasons

    def test_ipo_ticker_is_compelling(self):
        quality = classify_market_quality(
            "When will Anthropic IPO?",
            external_id="KXIPOANTHROPIC-DATE",
        )
        assert quality.quality_class == "compelling"
        assert "ticker_boost" in quality.reasons

    def test_ticker_does_not_override_suppress(self):
        quality = classify_market_quality(
            "Will Trump post on Truth Social?",
            external_id="KXCOSTCOHOTDOG",
        )
        assert quality.quality_class != "suppress"

    def test_no_ticker_still_works(self):
        quality = classify_market_quality("NBA Finals winner?")
        assert quality.quality_class in ("compelling", "normal")

    def test_quality_adjustment_demotes_high_volume_narrow_bucket(self):
        oil_highlight = compute_futures_highlight(
            market_tier=5,
            sport_category="economics",
            market_name="Will next month's oil price be between $70.20 and $70.80?",
            volume_24h=100_000,
        )
        oil_quality = classify_market_quality(
            "Will next month's oil price be between $70.20 and $70.80?",
            sport_category="economics",
        )
        hantavirus_highlight = compute_futures_highlight(
            market_tier=5,
            sport_category="health",
            market_name="Will Hantavirus be declared a public health emergency in 2026?",
            volume_24h=1_000,
        )
        hantavirus_quality = classify_market_quality(
            "Will Hantavirus be declared a public health emergency in 2026?",
            sport_category="health",
        )

        oil_score = max(0, oil_highlight.score + quality_score_adjustment(oil_quality))
        hantavirus_score = max(
            0,
            hantavirus_highlight.score + quality_score_adjustment(hantavirus_quality),
        )

        assert oil_highlight.score > hantavirus_highlight.score
        assert oil_score < hantavirus_score

    def test_quality_score_ceiling_prevents_normal_market_saturation(self):
        normal = classify_market_quality(
            "PGA Tour: Truist Championship Top 20",
            sport_category="golf",
        )
        compelling = classify_market_quality(
            "Will Israel and Iran agree to a ceasefire before July?",
            sport_category="geopolitics",
        )

        assert normal.quality_class == "normal"
        assert apply_quality_score(100, normal) <= 88
        assert apply_quality_score(100, compelling) == 95

    def test_low_quality_score_ceiling_prevents_bucket_saturation(self):
        quality = classify_market_quality(
            "Treasury 10-year yield on May 8, 2026?",
            sport_category="economics",
        )

        assert quality.quality_class == "low_quality"
        assert apply_quality_score(100, quality) <= 65

    def test_repetitive_oil_ranges_collapse_to_one_boring_family(self):
        qualities = [
            classify_market_quality(
                "Will next month's oil price be between $70.20 and $70.80?",
                sport_category="economics",
            ),
            classify_market_quality(
                "Will next month's oil price be between $70.80 and $71.40?",
                sport_category="economics",
            ),
        ]

        assert all(q.quality_class == "low_quality" for q in qualities)
        assert all(q.is_ladder_or_bucket for q in qualities)
        assert all(q.is_narrow_range for q in qualities)
        assert {q.family_key for q in qualities} == {
            "will next month s oil price be between <range>"
        }


class TestMarginTurnoutSuppression:
    """Alex 2026-06-24: margin-of-victory + voter-turnout markets flooded
    Discover (~1,100 open variants). Hard-exclude both families; carve out only
    US presidential turnout. Names below are real prod rows."""

    # Representative real names pulled from prod (status='open'), incl. variants
    # the old `voter turnout` literal missed ("turnout" without "voter").
    MARGIN_TURNOUT_NAMES = [
        # margin of victory (the bulk — KXMIDTERMMOV-*, KXPRIMARYMOV-*)
        ("Alabama's 1st District margin of victory", "KXMIDTERMMOV-AL01R"),
        ("Alabama Governor margin of victory", "KXMIDTERMMOV-ALGOVR"),
        ("Alabama Republican Senate primary: margin of victory", "KXPRIMARYMOV-SENATEALR26"),
        ("2028 Electoral College margin of victory?", "ECMOV-28NOV07"),
        ("2028 popular vote margin of victory?", "POPVOTEMOV-28NOV07"),
        ("2026 NJ-11 special election margin of victory?", "KXMOVNJ11SPECIAL-26APR16"),
        ("Alaska Senate election margin of victory", "KXAKMOV-AKSENATE26NOV03"),
        # voter turnout (KXMIDTERMVOTETURN-*)
        ("Alabama 01 House General Election: voter turnout", "KXMIDTERMVOTETURN-AL01"),
        ("Alaska Senate General Election: voter turnout", "KXMIDTERMVOTETURN-AKSEN"),
        # turnout WITHOUT "voter" — old regex missed these
        ("2026 2026 Midterms: U.S. House turnout?", "KXHOUSETURNOUT-26NOV03"),
        ("2026 Midterms: House Turnout", "217635"),
        ("New Zealand Election: Turnout", "431672"),
        ("Russia Parliamentary Election: Turnout", "403985"),
        ("Zambia Presidential Election 1st Round: Turnout", "563179"),
        ("Texas Senate primary: Democrats have higher turnout than Republicans?",
         "KXTXSENATETURNOUTGOPMINUSDEM-26NOV03"),
        ("Los Angeles mayoral primary: Spencer Pratt vs Nithya Raman margin",
         "KXRAMANPRATTDIFF-26JUN05"),
    ]

    def test_margin_and_turnout_markets_are_hard_suppressed(self):
        for name, ticker in self.MARGIN_TURNOUT_NAMES:
            quality = classify_market_quality(
                name, sport_category="politics", external_id=ticker
            )
            assert quality.quality_class == "suppress", f"not suppressed: {name}"
            assert "margin_turnout_excluded" in quality.reasons, name
            assert quality_score_adjustment(quality) <= -100, name

    def test_us_presidential_turnout_is_carved_out(self):
        # Forward-looking carve-out: US presidential turnout may surface.
        for name in [
            "2028 U.S. Presidential Election: National Turnout",
            "US presidential turnout in 2028?",
            "United States presidential election turnout",
        ]:
            quality = classify_market_quality(name, sport_category="politics")
            assert quality.quality_class != "suppress", name
            assert "margin_turnout_excluded" not in quality.reasons, name

    def test_foreign_presidential_turnout_stays_suppressed(self):
        # The carve-out is US-specific — foreign presidential/parliamentary
        # turnout must still be excluded.
        for name in [
            "Zambia Presidential Election 1st Round: Turnout",
            "Russia Parliamentary Election: Turnout",
            "New Zealand Election: Turnout",
        ]:
            quality = classify_market_quality(name, sport_category="politics")
            assert quality.quality_class == "suppress", name
            assert "margin_turnout_excluded" in quality.reasons, name

    def test_finance_margins_are_not_caught(self):
        # "margin" in a finance/business sense must NOT trigger the election
        # margin exclude (no election keyword present).
        for name in [
            "Micron Q3 adjusted gross margin?",
            "Sweetgreen profit margin in Q2",
            "Will MicroStrategy be margin called in 2026?",
        ]:
            quality = classify_market_quality(name, sport_category="economics")
            assert "margin_turnout_excluded" not in quality.reasons, name


class TestStreamCountSuppression:
    """Lane 2 Queue L2-2 (2026-06-24): artist annual stream-count markets
    ('[artist] Streams in 2026', ~60 variants via KXARTISTSTREAMS*) are the next
    mechanical family after margin/turnout (#968). Hard-exclude; keep awards /
    competition 'stream*' markets eligible. Names below are real prod rows."""

    STREAM_COUNT_NAMES = [
        ("Rihanna Streams in 2026", "KXARTISTSTREAMSY-RIRI26DEC31"),
        ("Drake Streams in 2026", "KXARTISTSTREAMSY-DRAKE26DEC31"),
        ("Ariana Grande Streams in 2026", "KXARTISTSTREAMSY-GRANDE26DEC31"),
        ("Peso Pluma Streams in 2026", "KXARTISTSTREAMSY-PLUMA26DEC31"),
        ("J. Cole Streams in 2026", "KXARTISTSTREAMSY-COLE26DEC31"),
        ("Playboi Carti Streams in 2026", "KXARTISTSTREAMSY-CARTI26DEC31"),
        ("Notorious B.I.G. Streams in 2026", "KXARTISTSTREAMSY-BIG26DEC31"),
    ]

    def test_artist_stream_count_markets_are_hard_suppressed(self):
        for name, ticker in self.STREAM_COUNT_NAMES:
            quality = classify_market_quality(
                name, sport_category="entertainment", external_id=ticker
            )
            assert quality.quality_class == "suppress", f"not suppressed: {name}"
            assert "stream_count_excluded" in quality.reasons, name
            assert quality_score_adjustment(quality) <= -100, name

    def test_ticker_suppresses_even_with_odd_name(self):
        # Ticker is the strong signal; trust it even if the name is unusual.
        quality = classify_market_quality(
            "SOL", sport_category="entertainment", external_id="KXARTISTSTREAMSY-SOL26DEC31"
        )
        assert quality.quality_class == "suppress"
        assert "stream_count_excluded" in quality.reasons

    def test_streaming_awards_and_competitions_stay_eligible(self):
        # Carve-outs: awards / competitions about streaming must NOT be caught.
        for name in [
            "Win Streamer of the Year at the Streamer Awards 2026?",
            "Best Televised or Streamed Motion Picture?",
            "Will Kai Cenat be the Most Watched Kick Streamer in June?",
        ]:
            quality = classify_market_quality(name, sport_category="entertainment")
            assert "stream_count_excluded" not in quality.reasons, name
            assert quality.quality_class != "suppress", name

    def test_industrial_on_stream_idiom_not_caught(self):
        # "comes on stream in <year>" (singular) is an industrial idiom, not a
        # stream-count market.
        quality = classify_market_quality(
            "Will the LNG pipeline come on stream in 2026?",
            sport_category="economics",
        )
        assert "stream_count_excluded" not in quality.reasons


class TestVotePercentAndHouseDistrictSuppression:
    """Lane 2 Queue L2-3 (Alex 2026-06-24): hard-exclude vote-percent ladders
    (~54, KXVOTEPRIMARY*) and individual House-district winners (~359,
    KXHOUSERACE*), the same mechanical shape as margin/turnout (#968). CRITICAL
    carve-out: chamber-CONTROL and major Senate/Gov/President races stay
    eligible. Names below are real prod rows."""

    VOTE_PERCENT_NAMES = [
        ("Alabama Republican Senate primary: Barry Moore vote percent",
         "KXVOTEPRIMARY-SENATEALR26BMOOBMOO"),
        ("CA-11 primary: Scott Wiener vote percent", "KXVOTEPRIMARY-CA11PRIMARY26SWIESWIE"),
        ("California governor primary: Katie Porter vote percent", "KXVOTEPRIMARY-26JUN02KPOR"),
        ("Georgia Republican Senate primary: Mike Collins vote percent",
         "KXVOTEPRIMARY-SENATEGAR26MCOLMCOL"),
    ]

    HOUSE_DISTRICT_NAMES = [
        ("TN-09 House winner?", "KXHOUSERACE-TN09-26"),
        ("AZ-08 House winner?", "KXHOUSERACE-AZ08-26"),
        ("WI-07 House winner?", "KXHOUSERACE-WI07-26"),
        ("AL-03 House winner?", "KXHOUSERACE-AL03-26"),
    ]

    def test_vote_percent_ladders_are_hard_suppressed(self):
        for name, ticker in self.VOTE_PERCENT_NAMES:
            quality = classify_market_quality(
                name, sport_category="politics", external_id=ticker
            )
            assert quality.quality_class == "suppress", f"not suppressed: {name}"
            assert "vote_percent_excluded" in quality.reasons, name
            assert quality_score_adjustment(quality) <= -100, name

    def test_house_district_winners_are_hard_suppressed(self):
        for name, ticker in self.HOUSE_DISTRICT_NAMES:
            quality = classify_market_quality(
                name, sport_category="politics", external_id=ticker
            )
            assert quality.quality_class == "suppress", f"not suppressed: {name}"
            assert "house_district_excluded" in quality.reasons, name

    def test_ticker_suppresses_house_district_even_with_odd_name(self):
        quality = classify_market_quality(
            "House winner", sport_category="politics", external_id="KXHOUSERACE-XX99-26"
        )
        assert quality.quality_class == "suppress"
        assert "house_district_excluded" in quality.reasons

    def test_chamber_control_and_major_races_stay_eligible(self):
        # CRITICAL carve-out: control + major races must NOT be suppressed.
        for name, ticker in [
            ("Which party will win the U.S. House?", "CONTROLH-2026"),
            ("Which party will win the U.S. Senate?", "CONTROLS-2026"),
            ("Which party will win the Senate in 2026?", "32224"),
            ("Will Republicans lose the House majority before the midterms?",
             "KXLOSEMAJORITY-27JAN01"),
            ("Which party wins 2028 US Presidential Election?", "33228"),
        ]:
            quality = classify_market_quality(
                name, sport_category="politics", external_id=ticker
            )
            assert "house_district_excluded" not in quality.reasons, name
            assert "vote_percent_excluded" not in quality.reasons, name
            assert quality.quality_class != "suppress", name

    def test_popular_vote_winner_not_caught_by_vote_percent(self):
        # "win the popular vote" is a major outcome, not a vote-% ladder.
        quality = classify_market_quality(
            "Who will win the popular vote in 2028?",
            sport_category="politics",
            external_id="POPVOTEWIN-28",
        )
        assert "vote_percent_excluded" not in quality.reasons


class TestPayrollsSuppression:
    """Lane 2 Queue L2-4 (Alex 2026-06-24: 'GDP is potentially interesting.
    Payroll is not.'): hard-exclude nonfarm-payrolls jobs-number ladders
    (~9, KXPAYROLLS*); KEEP GDP / Fed / CPI eligible."""

    def test_nonfarm_payrolls_markets_are_hard_suppressed(self):
        for name, ticker in [
            ("How many nonfarm payrolls were added in June 2026?", "KXPAYROLLS-26JUN"),
            ("Nonfarm payrolls above 150k in June?", "KXPAYROLLS-26JUN-150"),
            ("June nonfarm payroll change?", "KXPAYROLLS-26JUN-CHG"),
        ]:
            quality = classify_market_quality(
                name, sport_category="economics", external_id=ticker
            )
            assert quality.quality_class == "suppress", f"not suppressed: {name}"
            assert "payrolls_excluded" in quality.reasons, name
            assert quality_score_adjustment(quality) <= -100, name

    def test_ticker_suppresses_payrolls_even_with_odd_name(self):
        quality = classify_market_quality(
            "Jobs report", sport_category="economics", external_id="KXPAYROLLS-26JUL"
        )
        assert quality.quality_class == "suppress"
        assert "payrolls_excluded" in quality.reasons

    def test_gdp_and_macro_stay_eligible(self):
        # Alex: GDP is potentially interesting — must NOT be suppressed. Fed/CPI
        # also stay eligible. None carry "nonfarm payroll" / KXPAYROLLS.
        for name, ticker in [
            ("Will GDP growth be above 3% in Q2?", "KXGDPNOM-26Q2"),
            ("US nominal GDP above $30T in 2026?", "KXGDPNOM-26"),
            ("Will the Fed cut rates in July?", "KXFEDDECISION-26JUL"),
            ("CPI inflation above 3% in June?", "KXCPI-26JUN"),
        ]:
            quality = classify_market_quality(
                name, sport_category="economics", external_id=ticker
            )
            assert "payrolls_excluded" not in quality.reasons, name
            assert quality.quality_class != "suppress", name

    def test_payroll_tax_policy_not_caught(self):
        # "payroll tax" is a policy market, not the jobs-number ladder.
        quality = classify_market_quality(
            "Will Congress cut the payroll tax in 2026?",
            sport_category="politics",
            external_id="KXPAYROLLTAX-26",
        )
        assert "payrolls_excluded" not in quality.reasons


class TestNoRealPrice:
    """#921 (Lane 2 L2-6): markets with no real price (0%/null on active markets)
    must not earn a Discover card. Real even-odds + longshot-leader races stay."""

    def test_dead_markets_have_no_real_price(self):
        # all-null and all-zero: pure dead markets (prod: 82 + 6 open).
        assert has_no_real_price([None, None, None]) is True
        assert has_no_real_price([0, 0, 0]) is True
        assert has_no_real_price([0.0, None, 0.0]) is True
        assert has_no_real_price([]) is True

    def test_negligible_top_price_has_no_real_price(self):
        # under-0.5% cohort (prod: 480 open) — top outcome rounds to 0%, junk.
        assert has_no_real_price([0.001, 0.0008, 0.0]) is True  # Korea K League shape
        assert has_no_real_price([0.004, 0.002, 0.001]) is True
        assert has_no_real_price([0.0049]) is True  # just below the 0.5% floor

    def test_real_prices_are_kept(self):
        # KEEP: even-odds 50%, decisive favorites, and genuine wide-open races
        # whose leader is meaningfully above the floor.
        assert has_no_real_price([0.5, 0.5]) is False  # even-odds (queue carve-out)
        assert has_no_real_price([0.92, 0.08]) is False
        assert has_no_real_price([0.03, 0.02, 0.01]) is False  # leader 3% — real race
        assert has_no_real_price([0.005]) is False  # exactly at floor stays
        assert has_no_real_price([0.22, None, 0.18]) is False  # mixed, real leader


class TestFabricatedMidpoint:
    """#1574 (UX-P011): a price nobody will trade at is not a price.

    Every specimen below is a real row read off production on 2026-08-07, so these
    tests fail if the rule stops matching the defect it was measured against.
    """

    # --- SUPPRESS: the phantoms -------------------------------------------------

    def test_spacex_all_rungs_are_the_same_empty_book(self):
        # 57782305: every one of 16 rungs quoted 1c/99c -> a confident-looking 50%.
        assert is_fabricated_midpoint(0.5, 0.01, 0.99) is True

    def test_netflix_interior_buckets_are_phantoms(self):
        # 57782215: 2c/94c -> 0.48, printed five times for mutually exclusive buckets.
        assert is_fabricated_midpoint(0.48, 0.02, 0.94) is True
        assert is_fabricated_midpoint(0.475, 0.02, 0.93) is True

    def test_missing_bid_with_a_live_ask_is_still_a_phantom(self):
        # 57782215 "$100-$110": bid NULL / ask 0.93 -> 0.465. "Nobody will buy this at
        # any price" is the WIDEST book, not a missing one. Regression guard: an
        # early draft of this rule exempted any null side and let this rung through.
        assert is_fabricated_midpoint(0.465, None, 0.93) is True

    def test_oscars_phantoms_outranked_the_real_leader(self):
        # 58492238: 3c/82c -> 0.425, ranked ABOVE the genuinely-priced 14% leader.
        assert is_fabricated_midpoint(0.425, 0.03, 0.82) is True
        assert is_fabricated_midpoint(0.415, 0.02, 0.81) is True

    def test_zero_bid_is_not_treated_as_missing(self):
        # An explicit 0.0000 bid is common on Polymarket; it is a real quote of zero.
        assert is_fabricated_midpoint(0.485, 0.0, 0.97) is True

    def test_nvidia_single_bad_rung_breaks_ladder_monotonicity(self):
        # 57782674: one 48c/99c rung -> 0.735, which sat between two REAL rungs and
        # broke the ladder's monotonicity. The rung goes; the card stays (below).
        assert is_fabricated_midpoint(0.735, 0.48, 0.99) is True

    # --- KEEP: the both-direction guard (gotcha #43) -----------------------------

    def test_tight_books_are_real_prices(self):
        # 20570794 Fed decision ladder — the healthy negRisk control.
        assert is_fabricated_midpoint(0.56, 0.55, 0.57) is False
        assert is_fabricated_midpoint(0.385, 0.37, 0.40) is False
        assert is_fabricated_midpoint(0.0605, 0.058, 0.063) is False
        # 58492238's real tail, and 57782674's real rungs.
        assert is_fabricated_midpoint(0.065, 0.03, 0.10) is False
        assert is_fabricated_midpoint(0.845, 0.81, 0.88) is False

    def test_no_book_at_all_is_never_a_phantom(self):
        # DataGolf / odds_api model prices (golf field, MLB World Series, NFL Super
        # Bowl) carry no order book. They survive by CONSTRUCTION, not by exemption —
        # this is what makes the rule safe for every non-orderbook source.
        assert is_fabricated_midpoint(0.84224, None, None) is False
        assert is_fabricated_midpoint(0.5, None, None) is False

    def test_wide_kalshi_book_with_a_real_last_trade_is_kept(self):
        # THE reason the test is midpoint-equality and not spread alone. Kalshi's
        # ingest guard already falls back to last_price on a wide book, so these
        # wide-spread rows carry REAL traded prices. All three are production rows
        # from the FaZe Media CEO, aliens and SDNY-confirmation cards.
        assert is_fabricated_midpoint(0.96, 0.03, 0.97) is False  # real last trade
        assert is_fabricated_midpoint(0.07, 0.02, 0.99) is False
        assert is_fabricated_midpoint(0.01, 0.0, 1.0) is False
        assert is_fabricated_midpoint(0.03, 0.0, 1.0) is False

    def test_genuine_near_zero_edge_buckets_are_kept(self):
        # 57782215's edge buckets: bid NULL / ask 0.01 is a TIGHT book at ~0.
        assert is_fabricated_midpoint(0.005, None, 0.01) is False
        assert is_fabricated_midpoint(0.015, 0.01, 0.02) is False

    def test_null_probability_is_not_judged(self):
        assert is_fabricated_midpoint(None, 0.01, 0.99) is False

    def test_threshold_boundary(self):
        # Measured chasm: healthy tops out at 0.079, phantoms start at 0.44.
        assert is_fabricated_midpoint(0.5, 0.30, 0.70) is True   # 0.40 spread
        assert is_fabricated_midpoint(0.5, 0.45, 0.55) is False  # 0.10 spread
        # No assertion on the exact knife-edge: binary floats make 0.60 - 0.40 come
        # out as 0.19999999999999996, so "exactly 0.20" is not a thing a caller can
        # rely on. It does not matter here — the measured population has an empty
        # band from 0.079 to 0.44, so nothing real lives anywhere near the line.
        assert is_fabricated_midpoint(0.5, 0.395, 0.605) is True   # 0.21
        assert is_fabricated_midpoint(0.5, 0.405, 0.595) is False  # 0.19


class TestPhantomBookLeavesNothingReal:
    """#1574 (UX-P011): the card-level half of the gate."""

    def test_every_tradeable_price_was_a_phantom(self):
        # 57782305 SpaceX and the thirteen "Up or Down on August 10?" cards: the only
        # survivor is a no-book complement ("No" at 0.5), which is not a price either.
        assert (
            phantom_book_leaves_nothing_real(
                book_outcomes=15,
                real_book_outcomes=0,
                is_exclusive=False,
                survivor_probability_sum=0.5,
            )
            is True
        )

    def test_ladder_reduced_below_two_real_rungs(self):
        # 57782891 Amazon: 15 priced rungs, 14 phantom. One rung is not a distribution.
        assert (
            phantom_book_leaves_nothing_real(
                book_outcomes=15,
                real_book_outcomes=1,
                is_exclusive=False,
                survivor_probability_sum=1.0,
            )
            is True
        )

    def test_gapped_exclusive_ladder_is_dropped(self):
        # Alex ruling 2026-08-07: a gapped exclusive ladder asserts something false by
        # omission. Netflix (0.036) and Oscars Best Casting (0.600) both go.
        assert (
            phantom_book_leaves_nothing_real(
                book_outcomes=11,
                real_book_outcomes=5,
                is_exclusive=True,
                survivor_probability_sum=0.036,
            )
            is True
        )
        assert (
            phantom_book_leaves_nothing_real(
                book_outcomes=13,
                real_book_outcomes=8,
                is_exclusive=True,
                survivor_probability_sum=0.600,
            )
            is True
        )

    def test_cumulative_ladder_is_never_judged_by_the_exclusive_sum(self):
        # 57782674 NVIDIA is a polymarket_event bundle of INDEPENDENT cumulative
        # thresholds ("closes above $200"), which legitimately sums to 3.635. Judging
        # it by the exclusive-sum rule would delete a perfectly healthy card.
        assert (
            phantom_book_leaves_nothing_real(
                book_outcomes=15,
                real_book_outcomes=13,
                is_exclusive=False,
                survivor_probability_sum=3.635,
            )
            is False
        )

    def test_exclusive_field_that_still_covers_itself_is_kept(self):
        assert (
            phantom_book_leaves_nothing_real(
                book_outcomes=8,
                real_book_outcomes=6,
                is_exclusive=True,
                survivor_probability_sum=0.98,
            )
            is False
        )

    def test_null_survivor_sum_on_an_exclusive_field_drops(self):
        assert (
            phantom_book_leaves_nothing_real(
                book_outcomes=11,
                real_book_outcomes=2,
                is_exclusive=True,
                survivor_probability_sum=None,
            )
            is True
        )


class TestClassifyFabricatedBook:
    """#1574 (UX-P011): whole-card verdicts on the exact production specimens.

    Every book below is copied from `futures_outcomes` as read on 2026-08-07. These
    are the acceptance criteria expressed as tests: if the feed ever serves one of the
    DROP cards again, or ever loses one of the KEEP cards, one of these goes red.
    """

    # (probability, yes_bid, yes_ask)
    SPACEX = [(0.5, 0.01, 0.99)] * 15 + [(0.5, None, None)]
    NETFLIX = [
        (0.48, 0.02, 0.94), (0.48, 0.02, 0.94), (0.475, 0.02, 0.93),
        (0.475, 0.02, 0.93), (0.475, 0.02, 0.93), (0.465, None, 0.93),
        (0.015, 0.01, 0.02), (0.0055, 0.001, 0.01), (0.0055, 0.001, 0.01),
        (0.005, None, 0.01), (0.005, None, 0.01),
    ]
    OSCARS = [
        (0.425, 0.03, 0.82), (0.425, 0.04, 0.81), (0.415, 0.02, 0.81),
        (0.355, 0.02, 0.69), (0.355, 0.03, 0.68),
        (0.14, 0.10, 0.18), (0.07, 0.04, 0.10), (0.065, 0.03, 0.10),
        (0.065, 0.03, 0.10), (0.065, 0.03, 0.10), (0.065, 0.03, 0.10),
        (0.065, 0.03, 0.10), (0.065, 0.03, 0.10),
    ]
    NVIDIA = [
        (0.845, 0.81, 0.88), (0.735, 0.48, 0.99), (0.73, 0.70, 0.76),
        (0.5, None, None), (0.5, 0.02, 0.98), (0.465, 0.43, 0.50),
        (0.285, 0.25, 0.32), (0.255, 0.22, 0.29), (0.15, 0.12, 0.18),
        (0.125, 0.09, 0.16), (0.085, 0.05, 0.12), (0.055, 0.02, 0.09),
        (0.045, 0.02, 0.07), (0.035, 0.01, 0.06), (0.035, 0.01, 0.06),
        (0.025, 0.01, 0.04),
    ]
    FED = [
        (0.56, 0.55, 0.57), (0.385, 0.37, 0.40), (0.0605, 0.058, 0.063),
        (0.0105, 0.008, 0.013), (0.008, 0.007, 0.009),
    ]
    GOLF_FIELD = [(0.84224, None, None), (0.74604, None, None), (0.718, None, None)]
    UP_OR_DOWN = [(0.5, 0.01, 0.99), (0.5, None, None)]
    ALIENS = [  # kalshi: wide books, but real last-trade prices
        (0.225, 0.22, 0.23), (0.165, 0.16, 0.17), (0.0605, 0.058, 0.063),
        (0.01, 0.0, 1.0), (0.01, 0.0, 1.0),
    ]

    def test_spacex_card_is_dropped(self):
        # 57782305 — all 16 rungs printed 50%. The visible payoff of this cycle.
        _, drop = classify_fabricated_book(self.SPACEX, is_exclusive=False)
        assert drop is True

    def test_up_or_down_binaries_are_dropped(self):
        # The thirteen "X Up or Down on August 10?" coin-flip cards.
        _, drop = classify_fabricated_book(self.UP_OR_DOWN, is_exclusive=False)
        assert drop is True

    def test_netflix_gapped_exclusive_ladder_is_dropped(self):
        # 57782215 — the 289% ladder. Survivors total 3.6%, so the field is gapped.
        keep, drop = classify_fabricated_book(self.NETFLIX, is_exclusive=True)
        assert drop is True
        assert sum(keep) == 5  # the five genuinely-priced edge buckets

    def test_oscars_gapped_exclusive_ladder_is_dropped(self):
        # 58492238 — Alex's ruling: 59.5% surviving is still a gapped partition.
        keep, drop = classify_fabricated_book(self.OSCARS, is_exclusive=True)
        assert drop is True
        assert sum(keep) == 8

    def test_oscars_phantoms_are_exactly_the_top_five(self):
        # The defect was not just wrong numbers: the five phantoms OUTRANKED the real
        # 14% leader. Assert the rule removes precisely those five and keeps the rest.
        keep, _ = classify_fabricated_book(self.OSCARS, is_exclusive=True)
        assert keep[:5] == [False] * 5
        assert all(keep[5:])

    # --- the other direction: healthy cards must survive (gotcha #43) ------------

    def test_nvidia_keeps_its_card_and_loses_only_the_manufactured_coin_flip(self):
        # 57782674 — a genuinely well-priced CUMULATIVE ladder. It must survive, and
        # judging it by the exclusive-sum rule (it totals 3.6) would have killed it.
        #
        # 🔴 #7808 MOVED ONE ASSERTION ON THIS SPECIMEN AND IT IS THE POINT OF THE
        # SHIP, SO IT IS ARGUED HERE RATHER THAN QUIETLY EDITED. `keep[1]` — the
        # 0.735 rung quoting 48c/99c — used to read False and now reads True: 48c is
        # a buyer, so the leg is no longer erased from the card. Its old comment
        # called it "monotonicity-breaking", which the specimen does not support:
        # against the production names for this bundle the ↑ ladder runs
        # $200 0.845 -> $204 0.735 -> $208 0.285, which `drop_incoherent_ladder_
        # outcomes` (#4610) keeps intact — so nothing downstream removes it and the
        # card now prints it, monotone between its neighbours instead of gapped.
        # What #1574 was actually built to stop is untouched two lines down.
        keep, drop = classify_fabricated_book(self.NVIDIA, is_exclusive=False)
        assert drop is False
        assert keep[0] is True    # the real 0.845 leader stays
        assert keep[1] is True    # 48c/99c — somebody is bidding 48c (#7808)
        assert keep[2] is True
        # The bundle's SpaceX-shaped rung: 0.5 on a 2c/98c book, nobody bidding.
        assert self.NVIDIA[4] == (0.5, 0.02, 0.98)
        assert keep[4] is False

    def test_fed_ladder_untouched(self):
        keep, drop = classify_fabricated_book(self.FED, is_exclusive=True)
        assert drop is False
        assert all(keep)

    def test_model_priced_field_untouched(self):
        # Golf / odds_api champion fields have no order book at all.
        keep, drop = classify_fabricated_book(self.GOLF_FIELD, is_exclusive=False)
        assert drop is False
        assert all(keep)

    def test_kalshi_wide_book_card_untouched(self):
        keep, drop = classify_fabricated_book(self.ALIENS, is_exclusive=False)
        assert drop is False
        assert all(keep)

    def test_healthy_card_is_never_judged(self):
        # A market with no phantoms is returned untouched even if its field sums low —
        # this rule must not newly suppress a long-standing under-summing ladder.
        low = [(0.20, 0.19, 0.21), (0.10, 0.09, 0.11)]
        keep, drop = classify_fabricated_book(low, is_exclusive=True)
        assert drop is False
        assert all(keep)

    def test_empty_outcomes_do_not_explode(self):
        assert classify_fabricated_book([], is_exclusive=True) == ([], False)


class TestALegWithABuyerIsNeverErased:
    """#7808: the card stopped naming the wrong favourite.

    Every book below is copied from `futures_outcomes` as read on production
    2026-09-21, market 61308736 `2027 US Open Men's Singles Winner`, the card the
    reader was shown at 390px.
    """

    # (probability, yes_bid, yes_ask) — the five legs that decide the card.
    MENSIK = (0.74, 0.04, 0.74)     # last trade, not a midpoint -> never refused
    SINNER = (0.31, 0.07, 0.55)     # ON its midpoint, 7c bid   -> was erased
    ALCARAZ = (0.27, 0.07, 0.47)    # ON its midpoint, 7c bid   -> was erased
    RUUD = (0.03, 0.00, 0.57)       # NO buyer, but not a midpoint -> kept, then and now
    ZVEREV = (0.01, 0.00, 0.74)     # NO buyer, but not a midpoint -> kept, then and now

    FIELD = [MENSIK, SINNER, ALCARAZ, RUUD, ZVEREV]

    def test_the_two_erased_favourites_are_back_on_the_card(self):
        keep, drop = classify_fabricated_book(self.FIELD, is_exclusive=False)
        assert drop is False
        assert keep == [True, True, True, True, True]

    def test_the_card_no_longer_names_the_wrong_favourite(self):
        # The reader's sentence: before this ship the three printed legs were
        # Mensik 74 / Ruud 3 / Zverev 1, with the field's 2nd and 3rd absent.
        keep, _ = classify_fabricated_book(self.FIELD, is_exclusive=False)
        survivors = [o for o, k in zip(self.FIELD, keep) if k]
        printed = sorted(survivors, key=lambda o: o[0], reverse=True)[:3]
        assert printed == [self.MENSIK, self.SINNER, self.ALCARAZ]

    def test_it_is_the_buyer_and_not_the_probability_that_spares_them(self):
        # The same two legs at the same prices with the bid at the empty-book floor
        # are still refused — otherwise this ship is "stop refusing", not "stop
        # refusing a leg somebody is bidding for".
        no_buyer = [self.MENSIK, (0.31, 0.02, 0.60), (0.25, 0.00, 0.50), self.RUUD]
        keep, _ = classify_fabricated_book(no_buyer, is_exclusive=False)
        assert keep == [True, False, False, True]

    def test_a_spared_leg_can_still_drop_an_exclusive_card(self):
        # The honest limit of the claim above. The mask only widens, but a wider mask
        # RAISES the survivor sum, and an exclusive field is refused above
        # FEED_EXCLUSIVE_SUM_MAX — so "no card is newly dropped" is a MEASUREMENT (0
        # across 17,603 open markets, over a non-vacuous cohort: 20 of 3,075 negRisk
        # fields are touched by this gate and 10 hold a leg the clause spares), never
        # a structural guarantee. This board is the path that measurement could have
        # found, built so nobody later calls it impossible.
        field = [
            (0.60, 0.59, 0.61),   # real, tight book
            (0.60, 0.58, 0.62),   # real, tight book
            (0.31, 0.07, 0.55),   # ON its midpoint, 7c bid -> spared by #7808
            (0.50, 0.02, 0.98),   # ON its midpoint, no buyer -> still refused
        ]
        from app.utils.feed_market_quality import (
            FEED_EXCLUSIVE_SUM_MAX,
            FEED_EXCLUSIVE_SUM_MIN,
        )

        old_keep = [not is_fabricated_midpoint(p, b, a) for (p, b, a) in field]
        old_sum = sum(o[0] for o, k in zip(field, old_keep) if k)
        assert abs(old_sum - 1.20) < 1e-9
        assert FEED_EXCLUSIVE_SUM_MIN <= old_sum <= FEED_EXCLUSIVE_SUM_MAX

        keep, drop = classify_fabricated_book(field, is_exclusive=True)
        assert keep == [True, True, True, False]
        assert drop is True  # 1.51 is over FEED_EXCLUSIVE_SUM_MAX

    def test_the_mask_can_only_widen(self):
        # The clause is an AND on top of the old predicate, so on any input the new
        # mask keeps a superset of what the old one kept — no card loses a leg it
        # holds today. What that does NOT imply is the test directly above.
        books = [
            (0.5, 0.01, 0.99), (0.48, 0.02, 0.94), (0.735, 0.48, 0.99),
            (0.31, 0.07, 0.55), (0.845, 0.81, 0.88), (0.5, None, None),
            (0.01, 0.0, 1.0), (0.465, None, 0.93), (0.065, 0.03, 0.10),
        ]
        keep, _ = classify_fabricated_book(books, is_exclusive=False)
        old_keep = [not is_fabricated_midpoint(p, b, a) for (p, b, a) in books]
        assert all(new or not old for new, old in zip(keep, old_keep))
        assert keep != old_keep  # and it is not a no-op on this population

    def test_the_bid_bound_keeps_1574s_own_specimens_refused(self):
        # The floor under `EMPTY_BOOK_MAX_BID` for this ship: the bids on the
        # phantoms #1574 was built to catch run 1c-4c, so any bound at or above 4c
        # leaves its acceptance set intact. Asserted on the bids themselves so a
        # later widening of the constant trips here and not on a reader's card.
        from app.utils.feed_market_quality import EMPTY_BOOK_MAX_BID

        worst_1574_phantom_bid = 0.04  # the Oscars 4c leg
        assert EMPTY_BOOK_MAX_BID >= worst_1574_phantom_bid
        assert not book_has_a_buyer(worst_1574_phantom_bid)
        assert not book_has_a_buyer(0.05)
        assert not book_has_a_buyer(None)
        assert not book_has_a_buyer(0.0)
        assert book_has_a_buyer(0.07)  # Sinner and Alcaraz

    def test_the_clause_is_confined_to_the_feed(self):
        # `is_fabricated_midpoint` is shared with the Polymarket ingest,
        # `futures_unsupported_price` and — through `fabricated_midpoint_sql` —
        # calibration's closing-line selection. None of those erase a leg from a
        # reader's field, none was measured by #7808, and all must still see the
        # Sinner shape as a fabricated midpoint.
        from app.utils.calibration_closing_line import is_eligible_closing_snapshot
        from app.utils.feed_market_quality import fabricated_midpoint_sql

        p, b, a = TestALegWithABuyerIsNeverErased.SINNER
        assert is_fabricated_midpoint(p, b, a) is True
        assert is_eligible_closing_snapshot(p, b, a) is False
        assert "0.05" not in fabricated_midpoint_sql("p", "b", "a")


class TestFabricatedMidpointWiring:
    """The gate is only worth anything if the route still calls it, and only safe if
    the book columns are eagerly loaded. Both have bitten this repo before."""

    def test_feed_route_calls_the_gate(self):
        import inspect

        from app.routes import feed as feed_module

        src = inspect.getsource(feed_module)
        assert "classify_fabricated_book(" in src

    def test_book_columns_are_in_every_outcome_load_only_list(self):
        # L2-172 / gotcha: a column read inside GET /api/feed but absent from
        # load_only lazy-loads per outcome and crashes the async route.
        #
        # 🔴 THIS ASSERTION USED TO SAY `== 2`, and its own comment said "if this
        # changed, the assertions below need to follow". It changed, so they do.
        # There was one outcome load_only list per feed path — two byte-identical
        # copies — and CERT-622 caught the cost: Q480 added a read of
        # `FuturesOutcome.external_id` and NEITHER copy grew the column, so the
        # deferred read raised MissingGreenlet and emptied the futures pool. The two
        # copies are now one shared `_futures_feed_load_options()`, so the count is
        # ONE, and `== 1` still fails the moment anyone inlines a copy again.
        #
        # LAT-P174 then moved that one list's COLUMNS out of `feed.py` and into
        # `futures_market_snapshot.OUTCOME_COLUMNS`, where they are both the
        # query's load_only and the wire format of the shared hydration artifact.
        # The count therefore spans BOTH homes: counting only `feed.py` would now
        # read ZERO and pass by absence — a guard going vacuous is the failure
        # mode this guard exists to prevent — while counting both keeps `== 1`
        # meaning what CERT-622 made it mean, one projection and no inlined copy.
        #
        # That both paths still USE the shared list is proved separately, per
        # scorer, in tests/test_feed_market_type_load_only_1698.py. The columns
        # actually READ are derived by AST in
        # tests/test_feed_outcome_projection_cert622.py — this stays a cheap
        # sentinel on the book columns specifically.
        import inspect

        from app.routes import feed as feed_module
        from app.utils import futures_market_snapshot as fms

        src = inspect.getsource(feed_module)

        def _sites(column: str) -> int:
            """How many homes carry this outcome column — `feed.py` AND the tuple."""
            name = column.split(".", 1)[1]
            return src.count(column) + (1 if name in fms.OUTCOME_COLUMNS else 0)

        assert _sites("FuturesOutcome.current_probability") == 1, (
            "expected exactly ONE outcome load_only list — the shared "
            "`_futures_feed_load_options()`, whose columns live in "
            "`futures_market_snapshot.OUTCOME_COLUMNS`. More than one means a query "
            "site has inlined its own copy again, which is the CERT-622 defect "
            "returning; ZERO means the column left both homes and the book is "
            "unprojected, which is the L2-172 crash."
        )
        assert _sites("FuturesOutcome.current_yes_bid") == 1
        assert _sites("FuturesOutcome.current_yes_ask") == 1


class TestFeedQualityDebug:
    def test_builds_summary_and_item_diagnostics(self):
        now = datetime(2026, 5, 18, tzinfo=timezone.utc)
        items = [
            {
                "type": "futures",
                "score": 100,
                "headline": "Yes side up 30.0 points from opening",
                "reason": "Yes side moved up 30.0 points from opening in Iran closes its airspace by...?",
                "data": {
                    "id": 1,
                    "name": "Iran closes its airspace by...?",
                    "llm_sport_category": "geopolitics",
                    "source": "kalshi",
                    "status": "open",
                    "top_outcomes": [{"name": "Yes", "probability": 0.8}],
                    "hook_description": None,
                    "image_url": None,
                },
            },
            {
                "type": "futures",
                "score": 70,
                "headline": "Yes side up 5.0 points today",
                "reason": "Oil moved today",
                "data": {
                    "id": 2,
                    "name": "Oil Price (WTI) on May 1, 2026?",
                    "llm_sport_category": "economics",
                    "source": "kalshi",
                    "status": "open",
                    "resolution_date": "2026-05-01T00:00:00+00:00",
                    "top_outcomes": [{"name": "Yes", "probability": 0.55}],
                    "hook_description": None,
                    "image_url": None,
                },
            },
        ]

        debug = build_feed_quality_debug(
            items,
            ground_truth_items=[
                {
                    "source": "kalshi",
                    "category": "geopolitics",
                    "name": "Iran closes its airspace by...?",
                    "probability": "Yes 80%, No 20%",
                },
                {
                    "source": "polymarket",
                    "category": "Technology",
                    "name": "Will OpenAI announce GPT-6 in 2026?",
                    "probability": "Yes 35%, No 65%",
                },
                {
                    "source": "polymarket",
                    "category": "Sports",
                    "name": "Celtics vs. Knicks",
                    "probability": "Celtics 55%, Knicks 45%",
                },
                {
                    "source": "polymarket",
                    "category": "Sports",
                    "name": "Lakers vs. Knicks",
                    "probability": "Lakers 100%, Knicks 0%",
                },
            ],
            top_n=2,
            now=now,
        )

        assert debug["summary"]["items"] == 2
        assert debug["summary"]["boring_count"] == 1
        assert debug["summary"]["ladder_count"] == 1
        assert debug["summary"]["ground_truth_hit_count_50"] == 1
        assert debug["items"][0]["quality_class"] == "compelling"
        assert debug["items"][0]["ground_truth"] is True
        assert debug["items"][1]["quality_class"] == "low_quality"
        assert debug["items"][1]["stale_root_cause"]["code"] == "past_resolution_date"
        assert [item["name"] for item in debug["missing_ground_truth"]] == [
            "Will OpenAI announce GPT-6 in 2026?",
            "Celtics vs. Knicks",
        ]
        buckets = {
            item["name"]: item["triage_bucket"]
            for item in debug["missing_ground_truth"]
        }
        assert buckets["Will OpenAI announce GPT-6 in 2026?"] == "candidate_recall_gap"
        assert buckets["Celtics vs. Knicks"] == "game_market_noise"
        assert debug["missing_ground_truth_summary"]["bucket_counts"] == {
            "candidate_recall_gap": 1,
            "game_market_noise": 1,
        }

    def test_stale_root_cause_labels_obvious_futures_and_event_causes(self):
        now = datetime(2026, 5, 18, 12, tzinfo=timezone.utc)

        closed = diagnose_stale_card_root_cause(
            {"type": "futures", "data": {"status": "resolved"}},
            now=now,
        )
        stale_update = diagnose_stale_card_root_cause(
            {
                "type": "futures",
                "data": {
                    "status": "open",
                    "updated_at": "2026-05-15T00:00:00+00:00",
                },
            },
            now=now,
        )
        completed_event = diagnose_stale_card_root_cause(
            {
                "type": "event",
                "data": {
                    "status": "completed",
                    "commence_time": "2026-05-17T00:00:00+00:00",
                },
            },
            now=now,
        )

        assert closed["label"] == "Market is closed or resolved"
        assert stale_update["code"] == "no_recent_market_update"
        assert completed_event["reason"] == "completed_old"

    def test_ground_truth_matching_normalizes_us_punctuation(self):
        debug = build_feed_quality_debug(
            [
                {
                    "type": "futures",
                    "score": 93,
                    "headline": "Yes side up 2.7 points today",
                    "reason": "Yes side moved today",
                    "data": {
                        "id": 109435,
                        "name": "Will the U.S. confirm that aliens exist before 2027?",
                        "llm_sport_category": "tech",
                        "source": "kalshi",
                        "top_outcomes": [{"name": "Yes", "probability": 0.12}],
                    },
                }
            ],
            ground_truth_items=[
                {
                    "source": "polymarket",
                    "category": "trending",
                    "name": "Will the US confirm that aliens exist before 2027?",
                    "probability": "Yes 12%, No 88%",
                }
            ],
            top_n=1,
        )

        assert debug["summary"]["ground_truth_hit_count_50"] == 1
        assert debug["missing_ground_truth"] == []

    def test_trace_search_tokens_ignore_win_for_advance_markets(self):
        tokens = _trace_search_tokens(
            "Will the Boston Celtics win the 2026 NBA Finals?"
        )

        assert tokens[:3] == ["boston", "celtics", "nba"]
        assert "win" not in tokens

    def test_ground_truth_matching_treats_win_and_advance_as_same_finals_story(self):
        debug = build_feed_quality_debug(
            [
                {
                    "type": "futures",
                    "score": 100,
                    "headline": "No side up 42.5 points from opening",
                    "reason": "No side shifted from opening",
                    "data": {
                        "id": 13805266,
                        "name": "Will Boston Celtics advance to the 2026 NBA Finals?",
                        "llm_sport_category": "basketball",
                        "source": "polymarket",
                        "top_outcomes": [{"name": "No", "probability": 0.58}],
                    },
                }
            ],
            ground_truth_items=[
                {
                    "source": "polymarket",
                    "category": "trending",
                    "name": "Will the Boston Celtics win the 2026 NBA Finals?",
                    "probability": "Yes 42%, No 58%",
                }
            ],
            top_n=1,
        )

        assert debug["summary"]["ground_truth_hit_count_50"] == 1
        assert debug["missing_ground_truth"] == []

    def test_ground_truth_matching_treats_recession_year_phrasings_as_same_story(self):
        debug = build_feed_quality_debug(
            [
                {
                    "type": "futures",
                    "score": 100,
                    "headline": "Tracked by 2 sources",
                    "reason": "Multi-source recession market",
                    "data": {
                        "id": 108622,
                        "name": "US recession by end of 2026?",
                        "llm_sport_category": "economics",
                        "source": "kalshi",
                        "top_outcomes": [{"name": "Yes", "probability": 0.28}],
                    },
                }
            ],
            ground_truth_items=[
                {
                    "source": "kalshi",
                    "category": "Economics",
                    "name": "Recession this year?",
                    "probability": "Yes 28%, No 72%",
                }
            ],
            top_n=1,
        )

        assert debug["summary"]["ground_truth_hit_count_50"] == 1
        assert debug["missing_ground_truth"] == []

    def test_missing_ground_truth_db_trace_explains_no_match(self):
        trace = summarize_missing_ground_truth_db_trace(
            {"name": "Will OpenAI announce GPT-6 in 2026?"},
            [],
        )

        assert trace["trace_status"] == "no_db_match"
        assert "ingestion" in trace["recommended_action"].lower()

    def test_missing_ground_truth_db_trace_explains_eligible_match(self):
        trace = summarize_missing_ground_truth_db_trace(
            {"name": "Will OpenAI announce GPT-6 in 2026?"},
            [
                {
                    "id": 123,
                    "name": "Will OpenAI announce GPT-6 in 2026?",
                    "source": "kalshi",
                    "status": "open",
                    "event_id": None,
                    "llm_sport_category": "tech",
                    "volume_24h": 2000,
                    "resolution_date": None,
                }
            ],
        )

        assert trace["trace_status"] == "eligible_but_not_top_50"
        assert trace["matches"][0]["blocked_reasons"] == []

    def test_missing_ground_truth_db_trace_distinguishes_related_world_cup_props(self):
        trace = summarize_missing_ground_truth_db_trace(
            {"name": "Will Germany win the 2026 FIFA World Cup?"},
            [
                {
                    "id": 125,
                    "name": "2026 FIFA World Cup: Player to make Germany Squad",
                    "source": "kalshi",
                    "status": "open",
                    "event_id": None,
                    "llm_sport_category": "soccer",
                    "volume_24h": 2000,
                    "resolution_date": None,
                }
            ],
        )

        assert trace["trace_status"] == "related_market_only"
        assert trace["matches"][0]["blocked_reasons"] == ["loose_related_market"]

    def test_missing_ground_truth_db_trace_distinguishes_world_cup_final_from_winner(
        self,
    ):
        trace = summarize_missing_ground_truth_db_trace(
            {"name": "Will France win the 2026 FIFA World Cup?"},
            [
                {
                    "id": 126,
                    "name": "Will France reach the 2026 FIFA World Cup final?",
                    "source": "kalshi",
                    "status": "open",
                    "event_id": None,
                    "llm_sport_category": "soccer",
                    "volume_24h": 2000,
                    "resolution_date": None,
                }
            ],
        )

        assert trace["trace_status"] == "related_market_only"
        assert trace["matches"][0]["blocked_reasons"] == ["loose_related_market"]

    def test_db_trace_triage_updates_missing_ground_truth_buckets(self):
        missing = [
            {
                "name": "Will France win the 2026 FIFA World Cup?",
                "triage_bucket": "candidate_recall_gap",
                "db_trace": {
                    "trace_status": "related_market_only",
                    "recommended_action": "No ranking fix.",
                },
            },
            {
                "name": "Kehlani: First Week Pure Album Sales",
                "triage_bucket": "candidate_recall_gap",
                "db_trace": {
                    "trace_status": "blocked:not_open",
                    "recommended_action": "No ranking fix.",
                },
            },
            {
                "name": "Pistons vs. Magic",
                "triage_bucket": "game_market_noise",
                "db_trace": {"trace_status": "no_db_match"},
            },
        ]

        summary = apply_db_trace_missing_ground_truth_triage(missing)

        assert summary["bucket_counts"] == {
            "related_market_only": 1,
            "db_blocked_not_open": 1,
            "game_market_noise": 1,
        }
        assert [item["triage_bucket"] for item in missing] == [
            "related_market_only",
            "db_blocked_not_open",
            "game_market_noise",
        ]

    def test_missing_ground_truth_db_trace_explains_game_market_block(self):
        trace = summarize_missing_ground_truth_db_trace(
            {"name": "Pistons vs. Magic"},
            [
                {
                    "id": 124,
                    "name": "Pistons vs. Magic",
                    "source": "polymarket",
                    "status": "open",
                    "event_id": 55,
                    "llm_sport_category": "basketball",
                    "volume_24h": 2000,
                    "resolution_date": None,
                }
            ],
        )

        assert trace["trace_status"] == "blocked:event_linked_game_market"
        assert "event_linked_game_market" in trace["matches"][0]["blocked_reasons"]

    def test_discover_market_base_trace_blocks_event_linked_games(self):
        trace = _market_base_trace(
            SimpleNamespace(
                status="open",
                event_id=55,
                resolution_date=datetime.now(timezone.utc) + timedelta(days=1),
                name="Pistons vs. Magic",
            ),
            datetime.now(timezone.utc),
        )

        assert trace["eligible"] is False
        assert "event_linked_game_market" in trace["blockers"]
        assert "game_name_filtered" in trace["blockers"]

    def test_discover_runtime_trace_ignores_past_commence_for_open_futures(self):
        now = datetime.now(timezone.utc)
        trace = _market_runtime_filter_trace(
            SimpleNamespace(
                updated_at=now,
                commence_time=now - timedelta(days=30),
            ),
            [
                {
                    "name": "Yes",
                    "probability": 0.45,
                    "probability_change_24h": 0,
                    "opening_probability": 0.4,
                },
                {
                    "name": "No",
                    "probability": 0.55,
                    "probability_change_24h": 0,
                    "opening_probability": 0.6,
                },
            ],
            "No",
            0.55,
            now,
            # UX-P251: written when the two clocks were one row. Stated
            # explicitly so each case still measures the blocker it names.
            newest_outcome_at=now,
        )

        assert trace["eligible"] is True
        assert trace["blockers"] == []
        assert trace["checks"]["commence_time_staleness_applied"] is False

    def test_sports_futures_resolve_at_lower_probability_threshold(self):
        now = datetime.now(timezone.utc)
        trace = _market_runtime_filter_trace(
            SimpleNamespace(
                updated_at=now,
                commence_time=None,
            ),
            [
                {
                    "name": "No",
                    "probability": 0.92,
                    "probability_change_24h": 0,
                    "opening_probability": 0.75,
                },
                {
                    "name": "Yes",
                    "probability": 0.08,
                    "probability_change_24h": 0,
                    "opening_probability": 0.25,
                },
            ],
            "No",
            0.92,
            now,
            sport_category="basketball",
            # UX-P251: written when the two clocks were one row. Stated
            # explicitly so each case still measures the blocker it names.
            newest_outcome_at=now,
        )

        assert trace["eligible"] is False
        assert "effectively_resolved" in trace["blockers"]
        assert trace["checks"]["effective_resolution_threshold"] == 0.90

    def test_non_sports_futures_keep_generic_resolved_threshold(self):
        now = datetime.now(timezone.utc)
        trace = _market_runtime_filter_trace(
            SimpleNamespace(
                updated_at=now,
                commence_time=None,
            ),
            [
                {
                    "name": "No",
                    "probability": 0.92,
                    "probability_change_24h": 0,
                    "opening_probability": 0.75,
                },
                {
                    "name": "Yes",
                    "probability": 0.08,
                    "probability_change_24h": 0,
                    "opening_probability": 0.25,
                },
            ],
            "No",
            0.92,
            now,
            sport_category="politics",
            # UX-P251: written when the two clocks were one row. Stated
            # explicitly so each case still measures the blocker it names.
            newest_outcome_at=now,
        )

        assert trace["eligible"] is True
        assert "effectively_resolved" not in trace["blockers"]
        assert trace["checks"]["effective_resolution_threshold"] == 0.95

    def test_sports_futures_with_real_surprise_can_still_surface(self):
        now = datetime.now(timezone.utc)
        trace = _market_runtime_filter_trace(
            SimpleNamespace(
                updated_at=now,
                commence_time=None,
            ),
            [
                {
                    "name": "Yes",
                    "probability": 0.91,
                    "probability_change_24h": 0.12,
                    "opening_probability": 0.18,
                },
                {
                    "name": "No",
                    "probability": 0.09,
                    "probability_change_24h": -0.12,
                    "opening_probability": 0.82,
                },
            ],
            "Yes",
            0.91,
            now,
            sport_category="hockey",
            # UX-P251: written when the two clocks were one row. Stated
            # explicitly so each case still measures the blocker it names.
            newest_outcome_at=now,
        )

        assert trace["eligible"] is True
        assert "effectively_resolved" not in trace["blockers"]

    def test_sports_futures_flat_at_high_probability_are_effectively_settled(self):
        """A stale underdog journey at 90%+ should not keep resurfacing."""
        now = datetime.now(timezone.utc)
        trace = _market_runtime_filter_trace(
            SimpleNamespace(
                updated_at=now,
                commence_time=None,
            ),
            [
                {
                    "name": "Yes",
                    "probability": 0.91,
                    "probability_change_24h": 0.004,
                    "opening_probability": 0.18,
                },
                {
                    "name": "No",
                    "probability": 0.09,
                    "probability_change_24h": -0.004,
                    "opening_probability": 0.82,
                },
            ],
            "Yes",
            0.91,
            now,
            sport_category="hockey",
            # UX-P251: written when the two clocks were one row. Stated
            # explicitly so each case still measures the blocker it names.
            newest_outcome_at=now,
        )

        assert trace["eligible"] is False
        assert "sports_effectively_settled" in trace["blockers"]
        assert "effectively_resolved" not in trace["blockers"]
        assert trace["checks"]["sports_effectively_settled"] is True
        assert trace["checks"]["max_recent_movement"] == 0.004

    def test_sports_effectively_settled_has_admin_root_cause(self):
        cause = stale_root_cause_for_reason("sports_effectively_settled")

        assert cause["code"] == "sports_effectively_settled"
        assert cause["label"] == "Sports market appears effectively settled"

    def test_soft_settled_binary_suppresses_stale_sports_elimination(self):
        """A basketball binary market at 69% No with no movement = soft settled."""
        now = datetime.now(timezone.utc)
        trace = _market_runtime_filter_trace(
            SimpleNamespace(
                updated_at=now,
                commence_time=None,
            ),
            [
                {
                    "name": "No",
                    "probability": 0.69,
                    "probability_change_24h": 0.003,
                    "opening_probability": 0.55,
                },
                {
                    "name": "Yes",
                    "probability": 0.31,
                    "probability_change_24h": -0.003,
                    "opening_probability": 0.45,
                },
            ],
            "No",
            0.69,
            now,
            sport_category="basketball",
            # UX-P251: written when the two clocks were one row. Stated
            # explicitly so each case still measures the blocker it names.
            newest_outcome_at=now,
        )

        assert trace["eligible"] is False
        assert "soft_settled_binary" in trace["blockers"]
        assert trace["checks"]["soft_settled_binary"] is True

    def test_soft_settled_binary_allows_active_sports_market(self):
        """A basketball binary market at 65% with significant movement = keep it."""
        now = datetime.now(timezone.utc)
        trace = _market_runtime_filter_trace(
            SimpleNamespace(
                updated_at=now,
                commence_time=None,
            ),
            [
                {
                    "name": "Yes",
                    "probability": 0.65,
                    "probability_change_24h": 0.05,
                    "opening_probability": 0.50,
                },
                {
                    "name": "No",
                    "probability": 0.35,
                    "probability_change_24h": -0.05,
                    "opening_probability": 0.50,
                },
            ],
            "Yes",
            0.65,
            now,
            sport_category="basketball",
            # UX-P251: written when the two clocks were one row. Stated
            # explicitly so each case still measures the blocker it names.
            newest_outcome_at=now,
        )

        assert trace["eligible"] is True
        assert "soft_settled_binary" not in trace["blockers"]

    def test_soft_settled_binary_does_not_apply_to_politics(self):
        """A politics binary market at 69% with no movement should stay eligible."""
        now = datetime.now(timezone.utc)
        trace = _market_runtime_filter_trace(
            SimpleNamespace(
                updated_at=now,
                commence_time=None,
            ),
            [
                {
                    "name": "No",
                    "probability": 0.69,
                    "probability_change_24h": 0.001,
                    "opening_probability": 0.55,
                },
                {
                    "name": "Yes",
                    "probability": 0.31,
                    "probability_change_24h": -0.001,
                    "opening_probability": 0.45,
                },
            ],
            "No",
            0.69,
            now,
            sport_category="politics",
            # UX-P251: written when the two clocks were one row. Stated
            # explicitly so each case still measures the blocker it names.
            newest_outcome_at=now,
        )

        assert trace["eligible"] is True
        assert "soft_settled_binary" not in trace["blockers"]

    def test_soft_settled_binary_spares_underdog_rise(self):
        """Sports binary at 65% where leader opened at 30% = genuine story, keep it."""
        now = datetime.now(timezone.utc)
        trace = _market_runtime_filter_trace(
            SimpleNamespace(
                updated_at=now,
                commence_time=None,
            ),
            [
                {
                    "name": "Yes",
                    "probability": 0.65,
                    "probability_change_24h": 0.005,
                    "opening_probability": 0.30,
                },
                {
                    "name": "No",
                    "probability": 0.35,
                    "probability_change_24h": -0.005,
                    "opening_probability": 0.70,
                },
            ],
            "Yes",
            0.65,
            now,
            sport_category="hockey",
            # UX-P251: written when the two clocks were one row. Stated
            # explicitly so each case still measures the blocker it names.
            newest_outcome_at=now,
        )

        assert trace["eligible"] is True
        assert "soft_settled_binary" not in trace["blockers"]

    def test_soft_settled_binary_does_not_apply_to_multi_outcome(self):
        """Multi-outcome sports market at 60% leader should not be soft-settled."""
        now = datetime.now(timezone.utc)
        trace = _market_runtime_filter_trace(
            SimpleNamespace(
                updated_at=now,
                commence_time=None,
            ),
            [
                {
                    "name": "Team A",
                    "probability": 0.60,
                    "probability_change_24h": 0.001,
                    "opening_probability": 0.55,
                },
                {
                    "name": "Team B",
                    "probability": 0.25,
                    "probability_change_24h": 0.001,
                    "opening_probability": 0.25,
                },
                {
                    "name": "Team C",
                    "probability": 0.15,
                    "probability_change_24h": -0.002,
                    "opening_probability": 0.20,
                },
            ],
            "Team A",
            0.60,
            now,
            sport_category="basketball",
            # UX-P251: written when the two clocks were one row. Stated
            # explicitly so each case still measures the blocker it names.
            newest_outcome_at=now,
        )

        assert trace["eligible"] is True
        assert "soft_settled_binary" not in trace["blockers"]

    def test_runtime_filter_suppresses_locked_markets(self):
        now = datetime.now(timezone.utc)
        trace = _market_runtime_filter_trace(
            SimpleNamespace(
                updated_at=now,
                commence_time=None,
            ),
            [
                {
                    "name": "Yes",
                    "probability": 1.0,
                    "probability_change_24h": 0.48,
                    "opening_probability": 0.52,
                }
            ],
            "Yes",
            1.0,
            now,
            sport_category="health",
            # UX-P251: written when the two clocks were one row. Stated
            # explicitly so each case still measures the blocker it names.
            newest_outcome_at=now,
        )

        assert trace["eligible"] is False
        assert "locked_market" in trace["blockers"]

    def test_runtime_filter_suppresses_near_zero_binary(self):
        now = datetime.now(timezone.utc)
        trace = _market_runtime_filter_trace(
            SimpleNamespace(
                updated_at=now,
                commence_time=None,
            ),
            [
                {
                    "name": "Yes",
                    "probability": 0.0,
                    "probability_change_24h": -0.25,
                    "opening_probability": 0.25,
                }
            ],
            "Yes",
            0.0,
            now,
            sport_category="politics",
            # UX-P251: written when the two clocks were one row. Stated
            # explicitly so each case still measures the blocker it names.
            newest_outcome_at=now,
        )

        assert trace["eligible"] is False
        assert "near_zero_binary" in trace["blockers"]

    def test_runtime_filter_suppresses_stale_golf_tournament(self):
        now = datetime.now(timezone.utc)
        trace = _market_runtime_filter_trace(
            SimpleNamespace(
                updated_at=now,
                commence_time=now - timedelta(days=7),
            ),
            [
                {
                    "name": "Rory McIlroy",
                    "probability": 0.13,
                    "probability_change_24h": 0.0,
                    "opening_probability": 0.12,
                },
                {
                    "name": "Jon Rahm",
                    "probability": 0.10,
                    "probability_change_24h": 0.0,
                    "opening_probability": 0.09,
                },
            ],
            "Rory McIlroy",
            0.13,
            now,
            sport_category="golf",
            # UX-P251: written when the two clocks were one row. Stated
            # explicitly so each case still measures the blocker it names.
            newest_outcome_at=now,
        )

        assert trace["eligible"] is False
        assert "stale_golf_tournament" in trace["blockers"]
        assert trace["checks"]["commence_time_staleness_applied"] is True

    def test_discover_event_noise_filter_removes_completed_and_low_score_events(self):
        items = [
            {
                "type": "event",
                "score": 35,
                "headline": "Final",
                "data": {"status": "completed", "sport": "baseball"},
            },
            {
                "type": "event",
                "score": 35,
                "headline": "Live",
                "data": {"status": "live", "sport": "soccer_argentina_primera"},
            },
            {
                "type": "futures",
                "score": 80,
                "data": {"name": "Who will be Taylor Swift's bridesmaids?"},
            },
        ]

        filtered = _filter_discover_event_noise(items)

        assert [item["type"] for item in filtered] == ["futures"]

    def test_canonical_dedupe_does_not_collapse_unrelated_yes_no_markets(self):
        china_invade = {
            "data": {
                "name": "Will China invade Taiwan by end of 2026?",
                "top_outcomes": [{"name": "Yes"}, {"name": "No"}],
            }
        }
        trump_china = {
            "data": {
                "name": "Will Trump visit China on May 13?",
                "top_outcomes": [{"name": "Yes"}, {"name": "No"}],
            }
        }

        assert _outcomes_overlap(china_invade, trump_china) is False

    def test_canonical_dedupe_keeps_similar_yes_no_markets_collapsible(self):
        kalshi = {
            "data": {
                "name": "Will the U.S. confirm that aliens exist before 2027?",
                "top_outcomes": [{"name": "Yes"}, {"name": "No"}],
            }
        }
        polymarket = {
            "data": {
                "name": "Will the US confirm that aliens exist by...?",
                "top_outcomes": [{"name": "Yes"}, {"name": "No"}],
            }
        }

        assert _outcomes_overlap(kalshi, polymarket) is True

    def test_canonical_dedupe_does_not_collapse_binary_against_date_market(self):
        musk_altman = {
            "data": {
                "name": "Will Elon Musk win his case against Sam Altman?",
                "top_outcomes": [{"name": "Yes"}],
            }
        }
        ice_nice = {
            "data": {
                "name": "Trump renames ICE to NICE by...?",
                "top_outcomes": [{"name": "December 31"}, {"name": "June 30"}],
            }
        }

        assert _outcomes_overlap(musk_altman, ice_nice) is False

    def test_canonical_dedupe_ignores_broad_non_sports_keys(self):
        musk_altman = {
            "type": "futures",
            "score": 100,
            "data": {
                "id": 114434,
                "name": "Will Elon Musk win his case against Sam Altman?",
                "canonical_market_key": "politics::championship:2026",
                "top_outcomes": [{"name": "Yes"}],
            },
        }
        ice_nice = {
            "type": "futures",
            "score": 93,
            "data": {
                "id": 13543672,
                "name": "Trump renames ICE to NICE by...?",
                "canonical_market_key": "politics::championship:2026",
                "top_outcomes": [{"name": "December 31"}, {"name": "June 30"}],
            },
        }

        deduped = _dedupe_futures_by_canonical([musk_altman, ice_nice])

        assert {item["data"]["id"] for item in deduped} == {114434, 13543672}

    def test_external_curator_recall_boost_is_bounded(self):
        reasons = []

        score = _apply_external_curator_recall_score(
            78.0,
            reasons,
            is_external_curator_recall=True,
        )

        assert score == 98
        assert reasons == ["external_curator_recall:+20"]

    def test_external_curator_recall_boost_skips_non_recalled_market(self):
        reasons = []

        score = _apply_external_curator_recall_score(
            93,
            reasons,
            is_external_curator_recall=False,
        )

        assert score == 93
        assert reasons == []

    def test_strong_hook_boosts_score(self):
        quality = classify_market_quality(
            "Will GameStop acquire eBay?",
            sport_category="economics",
        )
        hook = "A surprise acquisition would reshape the meme-stock story and signal a much bigger retail strategy."

        assert has_strong_hook(hook)
        assert (
            apply_explanation_quality_score(
                88,
                hook_description=hook,
                headline="Multi-source",
                quality=quality,
            )
            == 91
        )

    def test_generic_explanation_caps_normal_market(self):
        quality = classify_market_quality(
            "PGA Tour: Truist Championship Top 20",
            sport_category="golf",
        )

        assert not has_specific_explanation(
            hook_description=None,
            headline="New favorite",
            quality=quality,
        )
        assert (
            apply_explanation_quality_score(
                94,
                hook_description=None,
                headline="New favorite",
                quality=quality,
            )
            == 80
        )

    def test_health_outbreak_counts_as_specific_without_hook(self):
        quality = classify_market_quality(
            "Hantavirus pandemic in 2026?",
            sport_category="health",
        )

        assert has_specific_explanation(
            hook_description=None,
            headline="Multi-source",
            quality=quality,
        )
        assert (
            apply_explanation_quality_score(
                100,
                hook_description=None,
                headline="Multi-source",
                quality=quality,
            )
            == 100
        )


class TestLowQualityFamilyCap:
    def test_cap_keeps_only_best_low_quality_family_member(self):
        items = [
            {
                "score": 82,
                "_quality_class": "low_quality",
                "_quality_family_key": "oil <range>",
            },
            {
                "score": 75,
                "_quality_class": "low_quality",
                "_quality_family_key": "oil <range>",
            },
            {
                "score": 70,
                "_quality_class": "low_quality",
                "_quality_family_key": "oil <range>",
            },
            {
                "score": 65,
                "_quality_class": "compelling",
                "_quality_family_key": "vrabel fired",
            },
        ]

        capped = cap_low_quality_families(items, cap=1)

        assert len(capped) == 2
        assert any(i["_quality_family_key"] == "vrabel fired" for i in capped)
        oil_items = [i for i in capped if i["_quality_family_key"] == "oil <range>"]
        assert len(oil_items) == 1
        assert oil_items[0]["score"] == 82

    def test_cap_does_not_limit_compelling_same_family(self):
        items = [
            {
                "score": 90,
                "_quality_class": "compelling",
                "_quality_family_key": "ai regulation",
            },
            {
                "score": 80,
                "_quality_class": "compelling",
                "_quality_family_key": "ai regulation",
            },
        ]

        capped = cap_low_quality_families(items, cap=1)

        assert len(capped) == 2

    def test_cap_uses_story_key_for_low_quality_story_families(self):
        items = [
            {
                "score": 100,
                "_quality_class": "low_quality",
                "_quality_family_key": "ky 04 republican nominee",
                "_quality_story_key": "story:regional_us_elections",
            },
            {
                "score": 95,
                "_quality_class": "low_quality",
                "_quality_family_key": "ok 01 republican nominee",
                "_quality_story_key": "story:regional_us_elections",
            },
            {
                "score": 90,
                "_quality_class": "low_quality",
                "_quality_family_key": "women table tennis winner",
                "_quality_story_key": "story:niche_low_signal_sports",
            },
        ]

        capped = cap_low_quality_families(items, cap=1)

        assert len(capped) == 2
        assert [i["_quality_story_key"] for i in capped] == [
            "story:regional_us_elections",
            "story:niche_low_signal_sports",
        ]


class TestQualityFamilyDiversity:
    def test_diversify_caps_exact_duplicate_families(self):
        items = [
            {
                "score": 100,
                "_quality_class": "compelling",
                "_quality_family_key": "russia x ukraine ceasefire by <month> <num> <num>",
                "_quality_story_key": "story:russia_ukraine",
            },
            {
                "score": 95,
                "_quality_class": "compelling",
                "_quality_family_key": "russia x ukraine ceasefire by <month> <num> <num>",
                "_quality_story_key": "story:russia_ukraine",
            },
            {
                "score": 94,
                "_quality_class": "normal",
                "_quality_family_key": "pga tour top 20",
                "_quality_story_key": None,
            },
        ]

        capped = diversify_quality_families(
            items, exact_family_cap=1, story_family_cap=5
        )

        assert len(capped) == 2
        assert capped[0]["score"] == 100
        assert any(i["_quality_family_key"] == "pga tour top 20" for i in capped)

    def test_diversify_caps_hot_story_without_removing_all_cards(self):
        items = [
            {
                "score": 100 - i,
                "_quality_class": "compelling",
                "_quality_family_key": f"middle east variant {i}",
                "_quality_story_key": "story:middle_east_conflict",
            }
            for i in range(6)
        ]
        items.append(
            {
                "score": 80,
                "_quality_class": "compelling",
                "_quality_family_key": "openai valuation",
                "_quality_story_key": "story:ai",
            }
        )

        capped = diversify_quality_families(
            items, exact_family_cap=1, story_family_cap=3
        )

        middle_east = [
            i for i in capped if i["_quality_story_key"] == "story:middle_east_conflict"
        ]
        assert len(middle_east) == 3
        assert any(i["_quality_story_key"] == "story:ai" for i in capped)

    def test_diversify_uses_tighter_caps_for_some_story_families(self):
        items = [
            {
                "score": 100 - i,
                "_quality_class": "compelling",
                "_quality_family_key": f"2028 election variant {i}",
                "_quality_story_key": "story:us_2028_election",
            }
            for i in range(4)
        ]
        items.extend(
            [
                {
                    "score": 90 - i,
                    "_quality_class": "normal",
                    "_quality_family_key": f"government stake variant {i}",
                    "_quality_story_key": "story:us_government_stakes",
                }
                for i in range(4)
            ]
        )

        capped = diversify_quality_families(
            items, exact_family_cap=1, story_family_cap=5
        )

        election = [
            i for i in capped if i["_quality_story_key"] == "story:us_2028_election"
        ]
        stakes = [
            i for i in capped if i["_quality_story_key"] == "story:us_government_stakes"
        ]
        assert len(election) == 2
        assert len(stakes) == 2

    def test_diversify_caps_single_stock_earnings_to_one(self):
        names = [
            "Will Semtech (SMTC) beat quarterly earnings?",
            "Will Okta (OKTA) beat quarterly earnings?",
            "Will Hewlett Packard Enterprise (HPE) beat quarterly earnings?",
        ]
        items = []
        for idx, name in enumerate(names):
            quality = classify_market_quality(name, sport_category="economics")
            items.append(
                {
                    "score": 100 - idx,
                    "_quality_class": quality.quality_class,
                    "_quality_family_key": quality.family_key,
                    "_quality_story_key": quality.story_key,
                }
            )

        capped = diversify_quality_families(
            items, exact_family_cap=1, story_family_cap=5
        )

        assert len(capped) == 1
        assert capped[0]["_quality_story_key"] == "story:single_stock_earnings"

    def test_diversify_caps_music_chart_story_to_one_per_chart(self):
        names = [
            "Will Drake have the top 3 albums on the Billboard 200?",
            "Will Taylor Swift top the Billboard 200 in May?",
            "Who will have a #1 song on Spotify USA in May?",
            "Who will be #1 on Spotify Global in May?",
        ]
        items = []
        for idx, name in enumerate(names):
            quality = classify_market_quality(name, sport_category="entertainment")
            items.append(
                {
                    "score": 100 - idx,
                    "_quality_class": quality.quality_class,
                    "_quality_family_key": quality.family_key,
                    "_quality_story_key": quality.story_key,
                }
            )

        capped = diversify_quality_families(
            items, exact_family_cap=1, story_family_cap=5
        )

        assert [c["_quality_story_key"] for c in capped] == [
            "story:billboard_200",
            "story:spotify_charts",
        ]

    def test_diversify_caps_russia_war_territory_story_to_two(self):
        names = [
            "Will Russia capture Kharkiv before July?",
            "Will Russia capture Sumy before July?",
            "Will Russia advance toward Dnipro before July?",
            "Will Russia launch an offensive near Pokrovsk?",
        ]
        items = []
        for idx, name in enumerate(names):
            quality = classify_market_quality(name, sport_category="geopolitics")
            items.append(
                {
                    "score": 100 - idx,
                    "_quality_class": quality.quality_class,
                    "_quality_family_key": quality.family_key,
                    "_quality_story_key": quality.story_key,
                }
            )
        items.append(
            {
                "score": 80,
                "_quality_class": "compelling",
                "_quality_family_key": "openai release gpt 5",
                "_quality_story_key": "story:ai",
            }
        )

        capped = diversify_quality_families(
            items, exact_family_cap=1, story_family_cap=5
        )

        russia_war = [
            i for i in capped if i["_quality_story_key"] == "story:russia_ukraine"
        ]
        assert len(russia_war) == 2
        assert [i["score"] for i in russia_war] == [100, 99]
        assert any(i["_quality_story_key"] == "story:ai" for i in capped)

    def test_diversify_caps_minor_soccer_story_to_one(self):
        items = [
            {
                "score": 100,
                "_quality_class": "compelling",
                "_quality_family_key": "chilean primera division",
                "_quality_story_key": "story:minor_soccer_leagues",
            },
            {
                "score": 95,
                "_quality_class": "compelling",
                "_quality_family_key": "peruvian liga 1",
                "_quality_story_key": "story:minor_soccer_leagues",
            },
            {
                "score": 90,
                "_quality_class": "compelling",
                "_quality_family_key": "premier league",
                "_quality_story_key": None,
            },
        ]

        capped = diversify_quality_families(
            items, exact_family_cap=1, story_family_cap=5
        )

        minor_soccer = [
            item
            for item in capped
            if item["_quality_story_key"] == "story:minor_soccer_leagues"
        ]
        assert len(minor_soccer) == 1
        assert minor_soccer[0]["score"] == 100
        assert any(item["_quality_family_key"] == "premier league" for item in capped)

    def test_diversify_caps_aliens_disclosure_story_to_two(self):
        names = [
            "Will the US confirm that aliens exist by...?",
            "Will Trump release new UFO files before 2027?",
            "Japan declassifies new UFO files in 2026?",
            "Will the U.S. confirm that aliens exist before 2027?",
        ]
        items = []
        for idx, name in enumerate(names):
            quality = classify_market_quality(name, sport_category="culture")
            items.append(
                {
                    "score": 100 - idx,
                    "_quality_class": quality.quality_class,
                    "_quality_family_key": quality.family_key,
                    "_quality_story_key": quality.story_key,
                }
            )
        items.append(
            {
                "score": 80,
                "_quality_class": "compelling",
                "_quality_family_key": "fed rates",
                "_quality_story_key": "story:macro_rates",
            }
        )

        capped = diversify_quality_families(
            items, exact_family_cap=1, story_family_cap=5
        )

        aliens = [
            item
            for item in capped
            if item["_quality_story_key"] == "story:aliens_disclosure"
        ]
        assert len(aliens) == 2
        assert [item["score"] for item in aliens] == [100, 99]
        assert any(item["_quality_story_key"] == "story:macro_rates" for item in capped)

    def test_diversify_hard_caps_regional_and_niche_low_signal_stories(self):
        items = [
            {
                "score": 100 - i,
                "_quality_class": "low_quality",
                "_quality_family_key": f"regional race {i}",
                "_quality_story_key": "story:regional_us_elections",
            }
            for i in range(4)
        ]
        items.extend(
            [
                {
                    "score": 90 - i,
                    "_quality_class": "low_quality",
                    "_quality_family_key": f"table tennis {i}",
                    "_quality_story_key": "story:niche_low_signal_sports",
                }
                for i in range(3)
            ]
        )

        capped = diversify_quality_families(
            items, exact_family_cap=1, story_family_cap=5
        )

        regional = [
            i
            for i in capped
            if i["_quality_story_key"] == "story:regional_us_elections"
        ]
        niche = [
            i
            for i in capped
            if i["_quality_story_key"] == "story:niche_low_signal_sports"
        ]
        assert len(regional) == 1
        assert len(niche) == 1



class TestOneNationalPresidentialRaceIsOneStory9877:
    """#9877 — one national presidential race reaches the opening feed as one card.

    Alex's September 30 feed (production, 390px, `artifacts/discover-9642/`)
    served "Brazil Presidential Election First Round Winner" at slot 7 and
    "Brazil Presidential Election" at slot 16; he read the second as a duplicate
    of the first. Rows, ids and PERSISTED `futures_markets.story_key` values below
    are read from production 2026-09-30 ~23:30Z, not written for the test: the
    first row stores no key, the second stores its own one-member slug, so the
    story cap saw two families.
    """

    # (market id, source, name, persisted story_key) — production 2026-09-30.
    FIRST_ROUND = (
        59934255,
        "polymarket",
        "Brazil Presidential Election First Round Winner",
        None,
    )
    WINNER_POLY = (
        112996,
        "polymarket",
        "Brazil Presidential Election",
        "story:brazil_presidential_election",
    )
    WINNER_KALSHI = (
        109952,
        "kalshi",
        "Brazil Presidential election winner?",
        "story:brazil_presidential_election_winner",
    )
    FRANCE = (
        113364,
        "polymarket",
        "Next French Presidential Election",
        "story:next-french-presidential-election",
    )

    @staticmethod
    def _item(row, score):
        market_id, source, name, persisted = row
        quality = classify_market_quality(
            name, "politics", persisted_story_key=persisted
        )
        return {
            "score": score,
            "_quality_class": quality.quality_class,
            "_quality_family_key": quality.family_key,
            "_quality_story_key": quality.story_key,
            "data": {"id": market_id, "name": name, "source": source},
        }

    def test_the_september_30_pair_is_one_story(self):
        first = self._item(self.FIRST_ROUND, 90)
        winner = self._item(self.WINNER_POLY, 80)
        # Two different questions, so the exact-family key must still differ —
        # the fold is a story fold, never a claim that the questions are equal.
        assert first["_quality_family_key"] != winner["_quality_family_key"]
        assert first["_quality_story_key"] == "story:brazil_presidential_election"
        assert winner["_quality_story_key"] == "story:brazil_presidential_election"

    def test_the_pair_serves_one_card_and_reserves_the_other(self):
        items = [
            self._item(self.FIRST_ROUND, 90),
            self._item(self.FRANCE, 85),
            self._item(self.WINNER_POLY, 80),
        ]
        capped = diversify_quality_families(
            items, exact_family_cap=1, story_family_cap=5
        )
        names = [i["data"]["name"] for i in capped]
        # #10356 (Alex, October 7): the race's card is its overall-winner
        # question, not whichever member ranks highest — so the first-round
        # question, though it ranks higher here, is the one held back.
        assert names == [
            "Next French Presidential Election",
            "Brazil Presidential Election",
        ]
        # Not hidden: the second question rides the #7426 reserve into the
        # race's bundle if one forms.
        reserve = capped[1]["_story_overflow_members"]
        assert [m["data"]["name"] for m in reserve] == [
            "Brazil Presidential Election First Round Winner"
        ]

    def test_the_4170_cross_venue_pair_is_the_same_story(self):
        poly = self._item(self.WINNER_POLY, 80)
        kalshi = self._item(self.WINNER_KALSHI, 79)
        assert poly["_quality_story_key"] == kalshi["_quality_story_key"]
        capped = diversify_quality_families(
            [poly, kalshi], exact_family_cap=1, story_family_cap=5
        )
        assert [i["data"]["id"] for i in capped] == [112996]

    def test_a_different_country_is_a_different_story(self):
        brazil = self._item(self.WINNER_POLY, 80)
        france = self._item(self.FRANCE, 80)
        assert france["_quality_story_key"] == "story:france_presidential_election"
        assert brazil["_quality_story_key"] != france["_quality_story_key"]
        # Real open titles for another race, both venues' spellings.
        assert (
            national_presidential_election_story_key("Bulgaria Presidential Election")
            == national_presidential_election_story_key(
                "Bulgarian presidential election winner?"
            )
            == "story:bulgaria_presidential_election"
        )

    def test_an_explicit_edition_keys_its_year(self):
        assert (
            national_presidential_election_story_key(
                "2027 French Presidential Election: who will be on the ballot?"
            )
            == "story:2027_france_presidential_election"
        )
        assert (
            national_presidential_election_story_key(
                "Who will win the 2026 Costa Rican Presidential election?"
            )
            == "story:2026_costa_rica_presidential_election"
        )

    def test_us_races_and_earlier_arms_keep_their_keys(self):
        for name, expected in [
            ("2028 U.S. Presidential Election winner?", "story:us_2028_election"),
            ("Presidential Election Winner 2028", "story:us_2028_election"),
            ("US Presidential Elections Winner", None),
            ("Which party will win the 2032 Presidential Election?", None),
            ("When will Ukraine hold a presidential election?", None),
        ]:
            assert classify_market_quality(name, "politics").story_key == expected, name

    def test_the_new_key_caps_at_one_and_other_stories_are_untouched(self):
        items = [
            {
                "score": 100 - i,
                "_quality_class": "normal",
                "_quality_family_key": f"brazil question {i}",
                "_quality_story_key": "story:brazil_presidential_election",
            }
            for i in range(3)
        ] + [
            {
                "score": 90 - i,
                "_quality_class": "normal",
                "_quality_family_key": f"ai question {i}",
                "_quality_story_key": "story:ai",
            }
            for i in range(3)
        ]
        capped = diversify_quality_families(
            items, exact_family_cap=1, story_family_cap=5
        )
        stories = [i["_quality_story_key"] for i in capped]
        assert stories.count("story:brazil_presidential_election") == 1
        assert stories.count("story:ai") == 2  # its authored cap, unchanged

    # Production 2026-10-01 05:21Z, after the venue pair folded: this row was the
    # race's second card (slot 15 behind FIRST_ROUND at slot 3). Persisted key NULL.
    OUTRIGHT = (
        112998,
        "polymarket",
        "Will any presidential candidate win outright in the first round of the "
        "Brazil election?",
        None,
    )

    def test_a_first_round_title_that_never_says_the_phrase_is_the_same_race(self):
        outright = self._item(self.OUTRIGHT, 93)
        first = self._item(self.FIRST_ROUND, 95)
        assert outright["_quality_story_key"] == "story:brazil_presidential_election"
        assert outright["_quality_family_key"] != first["_quality_family_key"]
        capped = diversify_quality_families(
            [first, outright], exact_family_cap=1, story_family_cap=5
        )
        assert [i["data"]["id"] for i in capped] == [59934255]
        # The other open row of this shape (61980409) keys its own race.
        assert (
            national_presidential_election_story_key(
                "Will any presidential candidate win outright in the first round "
                "of the Bulgaria election?"
            )
            == "story:bulgaria_presidential_election"
        )

    def test_the_first_round_arm_needs_a_presidential_title_and_a_foreign_place(self):
        for name in [
            # No "presidential": the round of some other election.
            "Will any candidate win outright in the first round of the Brazil election?",
            # The US race is never a national-presidential story.
            "Will any presidential candidate win outright in the first round of "
            "the US election?",
        ]:
            assert national_presidential_election_story_key(name) is None, name


class TestDiscoverFirstPageMixer:
    def _item(
        self,
        idx: int,
        category: str,
        score: int = 100,
        name: str | None = None,
        story_key: str | None = None,
    ):
        return {
            "type": "futures",
            "score": score,
            "_quality_story_key": story_key,
            "data": {
                "id": idx,
                "name": name or f"{category} market {idx}",
                "llm_sport_category": category,
            },
        }

    def _tournament(self, idx: int, score: int = 100, name: str | None = None):
        """A golf tournament card as emitted by _score_golf_tournaments —
        note the data dict carries NO llm_sport_category / sport / sport_name
        field (feed.py:6099), which is exactly what let these cards escape the
        sports cap in #1087."""
        return {
            "type": "tournament",
            "score": score,
            "data": {
                "key": f"golf-{idx}",
                "name": name or f"Golf Tournament {idx}",
                "tour": "pga",
            },
        }

    def _concept(self, idx: int, domain: str = "mma", score: int = 100):
        """A UFC/F1 concept card as emitted by _score_event_concepts
        (feed.py:6330) — also carries no llm_sport_category."""
        return {
            "type": "concept",
            "score": score,
            "data": {
                "key": f"concept-{idx}",
                "name": f"{domain} concept {idx}",
                "domain": domain,
            },
        }

    def test_category_less_tournament_card_buckets_as_sports_not_other(self):
        # #1087 guard: a tournament card with NO category field must not fall
        # through to the "other" bucket (which gave golf its own escape hatch).
        assert _discover_category_group(self._tournament(1)) == "sports_culture"

    def test_category_less_concept_card_buckets_as_sports_not_other(self):
        # Sibling escape class: UFC/F1 concept cards also carry no category.
        assert _discover_category_group(self._concept(1, domain="mma")) == "sports_culture"
        assert _discover_category_group(self._concept(2, domain="f1")) == "sports_culture"

    def test_golf_tournament_flood_is_capped_on_first_page(self):
        # #1087: a saturated pool of category-less golf tournament cards must be
        # capped on the first page (sports_culture cap = 3), not flood it.
        tournaments = [self._tournament(i, score=100 - i) for i in range(11)]
        fillers = [
            self._item(100 + i, category, 60 - i)
            for i, category in enumerate(
                ["politics", "tech", "entertainment", "economics", "geopolitics", "weather"]
            )
        ]
        items = tournaments + fillers

        mixed = diversify_discover_first_page(items, first_page_size=8)
        first_page = mixed[:8]

        assert len(mixed) == len(items)  # nothing dropped
        golf_on_first_page = sum(1 for it in first_page if it["type"] == "tournament")
        assert golf_on_first_page <= 3, (
            f"golf tournaments flooded first page: {golf_on_first_page}"
        )
        # other categories should get room instead of a golf wall
        assert any(it.get("data", {}).get("llm_sport_category") == "politics" for it in first_page)

    def test_thin_golf_heavy_pool_fallback_still_bounds_golf(self):
        # #1090: the thin-slate case. When the diverse selection CANNOT fill the
        # first page (Open week: mostly golf, few other categories), the fallback
        # must NOT dump every remaining golf card into the page. Progressive cap
        # relaxation keeps golf bounded (cap 3 + 2) so >=1 non-golf card survives
        # and the page isn't a golf wall. Regression guard for the old blind
        # sorted-append fallback that bypassed all caps.
        tournaments = [self._tournament(i, score=100 - i) for i in range(15)]
        fillers = [
            self._item(200, "politics", 50),
            self._item(201, "tech", 49),
            self._item(202, "economics", 48),
        ]
        items = tournaments + fillers

        mixed = diversify_discover_first_page(items, first_page_size=8)
        first_page = mixed[:8]

        assert len(mixed) == len(items)  # nothing dropped
        golf_on_first_page = sum(1 for it in first_page if it["type"] == "tournament")
        # Old blind-append fallback would put 3 (strict) + 5 (fill) = 8 golf here.
        # The progressive-relaxation fix bounds golf at cap 3 + first step 2 = 5,
        # leaving room for every scarce non-golf card.
        assert golf_on_first_page <= 5, (
            f"thin-pool fallback let golf flood: {golf_on_first_page}"
        )
        for cat in ("politics", "tech", "economics"):
            assert any(
                it.get("data", {}).get("llm_sport_category") == cat for it in first_page
            ), f"{cat} buried under golf on the first page"

    def test_mixer_caps_politics_in_first_page_without_dropping_items(self):
        items = [self._item(i, "politics", 100 - i) for i in range(8)] + [
            self._item(100 + i, category, 80 - i)
            for i, category in enumerate(
                [
                    "tech",
                    "entertainment",
                    "weather",
                    "economics",
                    "geopolitics",
                    "golf",
                ]
            )
        ]

        mixed = diversify_discover_first_page(items, first_page_size=8)
        first_page = mixed[:8]

        assert len(mixed) == len(items)
        assert (
            sum(
                1
                for item in first_page
                if item["data"]["llm_sport_category"] == "politics"
            )
            <= 5
        )
        assert any(item["data"]["llm_sport_category"] == "tech" for item in first_page)
        assert any(
            item["data"]["llm_sport_category"] == "entertainment" for item in first_page
        )

    def test_mixer_fills_when_category_caps_are_tighter_than_available_categories(self):
        items = [self._item(i, "politics", 100 - i) for i in range(7)]

        mixed = diversify_discover_first_page(items, first_page_size=7)

        assert [item["data"]["id"] for item in mixed] == list(range(7))

    def test_mixer_caps_world_event_archetype_when_other_stories_are_available(self):
        items = [
            self._item(
                i,
                "geopolitics",
                100 - i,
                name=f"Will Iran conflict variant {i} happen?",
                story_key="story:middle_east_conflict",
            )
            for i in range(8)
        ] + [
            self._item(100, "tech", 80, name="OpenAI $1T+ valuation in 2026?"),
            self._item(
                101, "entertainment", 79, name='Will "Super Bowl" be said on ICEMAN?'
            ),
            self._item(102, "weather", 78, name="Hantavirus pandemic in 2026?"),
            self._item(103, "economics", 77, name="How many Fed rate cuts in 2026?"),
            self._item(104, "golf", 76, name="PGA Tour: Truist Championship Top 20"),
            self._item(
                105, "politics", 75, name="2028 U.S. Presidential Election winner?"
            ),
        ]

        mixed = diversify_discover_first_page(items, first_page_size=8)
        first_page = mixed[:8]

        world_events = [
            item
            for item in first_page
            if editorial_archetype(
                item["data"]["name"],
                item["data"]["llm_sport_category"],
            )
            == "world_event"
        ]
        middle_east = [
            item
            for item in first_page
            if item.get("_quality_story_key") == "story:middle_east_conflict"
        ]

        assert len(world_events) <= 4
        assert len(middle_east) <= 2
        assert any(item["data"]["llm_sport_category"] == "tech" for item in first_page)
        assert any(
            item["data"]["llm_sport_category"] == "entertainment" for item in first_page
        )

    def test_mixer_repairs_top_10_non_political_texture(self):
        items = [
            self._item(i, "politics", 100 - i, name=f"2028 election variant {i}")
            for i in range(7)
        ] + [
            self._item(100, "economics", 94, name="How many Fed rate cuts in 2026?"),
            self._item(101, "entertainment", 93, name="Eurovision Winner 2026?"),
            self._item(102, "tech", 92, name="Gemini 3.2 released by...?"),
            self._item(103, "weather", 91, name="Hantavirus pandemic in 2026?"),
        ]

        mixed = diversify_discover_first_page(items, first_page_size=11)
        top10 = mixed[:10]

        assert (
            sum(
                1
                for item in top10
                if item["data"]["llm_sport_category"] not in {"politics", "geopolitics"}
            )
            >= 4
        )

    def test_mixer_pulls_strong_weird_news_into_first_page(self):
        items = [
            self._item(i, "politics", 100 - i, name=f"2028 election variant {i}")
            for i in range(5)
        ] + [
            self._item(100, "economics", 94, name="Fed Decision in July?"),
            self._item(
                101, "entertainment", 93, name='Will "Super Bowl" be said on ICEMAN?'
            ),
            self._item(102, "weather", 92, name="Hantavirus pandemic in 2026?"),
            self._item(103, "golf", 91, name="PGA Tour: Truist Championship Top 20"),
            self._item(
                104,
                "tech",
                90,
                name="Will the U.S. confirm that aliens exist before 2027?",
            ),
        ]

        mixed = diversify_discover_first_page(items, first_page_size=8)
        first_page = mixed[:8]

        assert any(
            editorial_archetype(
                item["data"]["name"],
                item["data"]["llm_sport_category"],
            )
            == "absurd_but_real"
            for item in first_page
        )

    def test_mixer_pulls_real_fun_market_into_top_10(self):
        items = [
            self._item(i, "politics", 100 - i, name=f"2028 election variant {i}")
            for i in range(5)
        ] + [
            self._item(100, "economics", 95, name="How many Fed rate cuts in 2026?"),
            self._item(
                101,
                "basketball",
                94,
                name="Will Cleveland Cavaliers advance to the 2026 NBA Finals?",
            ),
            self._item(102, "geopolitics", 93, name="US-Iran nuclear deal by May 31?"),
            self._item(103, "tech", 92, name="GPT-5.6 released by...?"),
            self._item(104, "economics", 91, name="Fed Decision in July?"),
            self._item(
                105, "entertainment", 90, name="Will Taylor Swift be pregnant in 2026?"
            ),
        ]

        mixed = diversify_discover_first_page(items, first_page_size=11)
        top10 = mixed[:10]

        assert any(
            editorial_archetype(
                item["data"]["name"],
                item["data"]["llm_sport_category"],
            )
            in {
                "culture_moment",
                "absurd_but_real",
                "big_name",
                "sports_drama",
                "weird_news",
            }
            for item in top10
        )

    def test_editorial_tail_backfill_preserves_top_20_and_adds_recall_story(self):
        items = [
            self._item(i, "economics", 100, name=f"Company IPO Closing Market Cap {i}")
            for i in range(55)
        ]
        items.extend(
            [
                self._item(
                    1000, "entertainment", 99, name="Who will win Survivor Season 50?"
                ),
                self._item(1001, "geopolitics", 93, name="Xi Jinping out before 2027?"),
            ]
        )

        mixed = backfill_discover_editorial_tail(items, window_size=50, preserve_top=20)

        assert [item["data"]["id"] for item in mixed[:20]] == list(range(20))
        top50_names = [item["data"]["name"] for item in mixed[:50]]
        assert "Who will win Survivor Season 50?" in top50_names
        assert "Xi Jinping out before 2027?" in top50_names

    def test_editorial_tail_backfill_adds_2028_presidential_story(self):
        items = [
            self._item(i, "economics", 100, name=f"Company IPO Closing Market Cap {i}")
            for i in range(55)
        ]
        items.extend(
            [
                self._item(
                    1000, "entertainment", 99, name="Who will win Survivor Season 50?"
                ),
                self._item(
                    1001,
                    "entertainment",
                    99,
                    name='"In the Grey" Rotten Tomatoes score?',
                ),
                self._item(1002, "geopolitics", 93, name="Xi Jinping out before 2027?"),
                self._item(
                    1003,
                    "politics",
                    100,
                    name="2028 U.S. Presidential Election winner?",
                ),
                self._item(1004, "soccer", 99, name="World Cup Group A Winner"),
                self._item(1005, "politics", 99, name="Los Angeles Mayor winner?"),
            ]
        )

        mixed = backfill_discover_editorial_tail(items, window_size=50, preserve_top=20)
        top50_names = [item["data"]["name"] for item in mixed[:50]]

        assert "Who will win Survivor Season 50?" in top50_names
        assert '"In the Grey" Rotten Tomatoes score?' in top50_names
        assert "Xi Jinping out before 2027?" in top50_names
        assert "2028 U.S. Presidential Election winner?" in top50_names
        assert "World Cup Group A Winner" in top50_names
        assert "Los Angeles Mayor winner?" in top50_names

    def test_editorial_tail_backfill_adds_major_us_civic_power_story(self):
        items = [
            self._item(i, "economics", 100, name=f"Company IPO Closing Market Cap {i}")
            for i in range(55)
        ]
        items.append(
            self._item(
                1000,
                "politics",
                99,
                name="Los Angeles Mayor winner?",
            )
        )

        mixed = backfill_discover_editorial_tail(items, window_size=50, preserve_top=20)
        top50_names = [item["data"]["name"] for item in mixed[:50]]

        assert "Los Angeles Mayor winner?" in top50_names

    def test_editorial_tail_backfill_adds_shareable_life_story(self):
        items = [
            self._item(i, "economics", 100, name=f"Company IPO Closing Market Cap {i}")
            for i in range(55)
        ]
        items.append(
            self._item(
                1000,
                "politics",
                93,
                name="Will Trump attend his son's wedding?",
            )
        )

        mixed = backfill_discover_editorial_tail(items, window_size=50, preserve_top=20)
        top50_names = [item["data"]["name"] for item in mixed[:50]]

        assert "Will Trump attend his son's wedding?" in top50_names

    def test_editorial_tail_backfill_does_not_replace_much_stronger_cards(self):
        items = [
            self._item(i, "economics", 100, name=f"Strong macro story {i}")
            for i in range(50)
        ]
        items.append(
            self._item(
                1000, "soccer", 70, name="2026 FIFA World Cup: Nation to Reach Final"
            )
        )

        mixed = backfill_discover_editorial_tail(items, window_size=50, preserve_top=20)

        assert "2026 FIFA World Cup: Nation to Reach Final" not in [
            item["data"]["name"] for item in mixed[:50]
        ]

    def test_event_category_mix_defers_over_budget_soccer_events(self):
        items = [
            {
                "type": "event",
                "score": 70,
                "data": {"id": i, "sport": "soccer_france_ligue_two"},
            }
            for i in range(7)
        ] + [
            self._item(100, "entertainment", 69, name="Eurovision Winner 2026?"),
        ]

        mixed = balance_discover_event_category_mix(items)
        entertainment_index = next(
            idx for idx, item in enumerate(mixed) if item["type"] == "futures"
        )

        assert entertainment_index == 5
        assert [item["data"]["id"] for item in mixed[-2:]] == [5, 6]

    def test_event_category_mix_defers_low_score_events_behind_futures(self):
        event = {
            "type": "event",
            "score": 35,
            "data": {"id": 1, "sport": "baseball_mlb"},
        }
        future = self._item(2, "tech", 34, name="OpenAI $1T+ valuation in 2026?")

        mixed = balance_discover_event_category_mix([event, future])

        assert mixed == [future, event]

    def test_mixer_gives_entertainment_floor_to_strong_candidate(self):
        items = [
            self._item(
                i,
                "geopolitics",
                100 - i,
                name=f"Will Russia conflict variant {i} happen?",
            )
            for i in range(6)
        ] + [
            self._item(
                100, "politics", 93, name="2028 U.S. Presidential Election winner?"
            ),
            self._item(101, "economics", 92, name="How many Fed rate cuts in 2026?"),
            self._item(102, "tech", 91, name="GPT-5.6 released by...?"),
            self._item(103, "entertainment", 80, name="Eurovision Winner 2026?"),
        ]

        mixed = diversify_discover_first_page(items, first_page_size=8)
        first_page = mixed[:8]

        assert any(
            item["data"]["llm_sport_category"] == "entertainment" for item in first_page
        )

    def test_category_hunger_preserves_required_archetype_singletons(self):
        items = [
            self._item(
                1, "politics", 100, name="2028 U.S. Presidential Election winner?"
            ),
            self._item(
                2, "politics", 99, name="Will China invade Taiwan by June 30, 2026?"
            ),
            self._item(
                3,
                "politics",
                98,
                name="Will Elon Musk announce Presidential run before 2027?",
            ),
            self._item(4, "tech", 97, name="Anthropic IPO Closing Market Cap"),
            self._item(5, "tech", 96, name="SpaceX IPO Closing Market Cap"),
            self._item(6, "economics", 95, name="How many Fed rate cuts in 2026?"),
            self._item(
                7, "entertainment", 94, name="Taylor Swift pregnant before marriage?"
            ),
            self._item(
                8,
                "basketball",
                93,
                name="Will New York Knicks advance to the 2026 NBA Finals?",
            ),
            self._item(9, "tech", 92, name="Gemini 3.5 released by...?"),
            self._item(10, "weather", 91, name="Hantavirus pandemic in 2026?"),
        ]

        mixed = diversify_discover_first_page(items, first_page_size=8)
        first_page = mixed[:8]
        archetypes = {
            editorial_archetype(
                item["data"]["name"],
                item["data"]["llm_sport_category"],
            )
            for item in first_page
        }

        assert "tech_frontier" in archetypes
        assert "health_weather_risk" in archetypes


class TestEditorialArchetypes:
    def test_editorial_archetype_detects_positive_story_roles(self):
        examples = {
            "Will China invade Taiwan by end of 2026?": "world_event",
            "Next US x Iran diplomatic meeting on...?": "breaking_news",
            "OpenAI $1T+ valuation in 2026?": "tech_frontier",
            "How many Fed rate cuts in 2026?": "macro_signal",
            'Will "Super Bowl" be said on ICEMAN?': "culture_moment",
            "Hantavirus pandemic in 2026?": "health_weather_risk",
            "PGA Tour: Truist Championship Top 20": "sports_story",
            "Will Mike Vrabel be fired before the Patriots' next game?": "sports_drama",
            "Will Elon win his case against OpenAI?": "company_drama",
            "Will the U.S. confirm that aliens exist before 2027?": "absurd_but_real",
            "Will Taylor Swift be pregnant in 2026?": "absurd_but_real",
            "Who will be Taylor Swift's bridesmaids?": "absurd_but_real",
            "Will Trump attend his son's wedding?": "absurd_but_real",
        }

        for name, expected in examples.items():
            assert editorial_archetype(name, None) == expected


class TestLockedNearCertain:
    """#1004: suppress unresolved markets pinned at a dead extreme (100%/0%)."""

    def test_high_extreme_no_interest_suppressed(self):
        assert is_locked_near_certain(0.99) is True
        assert is_locked_near_certain(0.995, None, None) is True

    def test_low_extreme_no_interest_suppressed(self):
        assert is_locked_near_certain(0.01) is True
        assert is_locked_near_certain(0.005) is True

    def test_normal_probability_not_suppressed(self):
        assert is_locked_near_certain(0.60) is False
        assert is_locked_near_certain(0.90) is False   # near but not dead-extreme
        assert is_locked_near_certain(0.985) is False

    def test_none_leader_not_suppressed(self):
        assert is_locked_near_certain(None) is False

    def test_genuine_mover_kept(self):
        # jumped to 99% on a big 24h swing → interesting, keep
        assert is_locked_near_certain(0.99, 0.35, None) is False
        assert is_locked_near_certain(0.99, 0.10, None) is False  # exactly at bar

    def test_small_move_still_suppressed(self):
        assert is_locked_near_certain(0.99, 0.02, None) is True

    def test_high_volume_kept(self):
        assert is_locked_near_certain(0.995, None, 25000.0) is False
        assert is_locked_near_certain(0.995, 0.0, 100000.0) is False

    def test_low_volume_still_suppressed(self):
        assert is_locked_near_certain(0.995, 0.0, 100.0) is True

    def test_all_outcomes_in_95_5_extremes_suppressed_even_under_99(self):
        # #13093: #59616424 Liga Profesional relegation (98.5% / 97.0% / 4.7% / 3.3%)
        probs = [0.985, 0.970, 0.047, 0.033]
        assert is_locked_near_certain(0.985, 0.0, None, outcome_probabilities=probs) is True
        # Even high 24h volume does not rescue an all-extreme multi-row field without >=10pt move
        assert is_locked_near_certain(0.985, 0.0, 50000.0, outcome_probabilities=probs) is True
        assert is_locked_near_certain(0.951, 0.02, 50000.0, outcome_probabilities=[0.951, 0.049]) is True

    def test_single_outcome_binary_uses_older_99_1_and_volume_rule(self):
        # #13093 Fable narrowing: one-outcome markets stay on the older 99%/1% rule
        # so a heavily traded 3% yes-or-no market stays shown on Discover.
        assert is_locked_near_certain(0.032, 0.0, 32176.0, outcome_probabilities=[0.032]) is False
        assert is_locked_near_certain(0.040, 0.0, None, outcome_probabilities=[0.040]) is False
        assert is_locked_near_certain(0.975, 0.0, None, outcome_probabilities=[0.975]) is False
        # One-outcome at <=1% without high volume or >=10pt move still suppressed under older rule
        assert is_locked_near_certain(0.008, 0.0, 100.0, outcome_probabilities=[0.008]) is True
        assert is_locked_near_certain(0.008, 0.0, 32176.0, outcome_probabilities=[0.008]) is False

    def test_all_outcomes_in_95_5_kept_on_10pt_24h_move(self):
        probs = [0.96, 0.04]
        assert is_locked_near_certain(0.96, 0.10, None, outcome_probabilities=probs) is False
        assert is_locked_near_certain(0.96, -0.14, None, outcome_probabilities=probs) is False

    def test_contested_outcome_including_exact_5_and_95_not_suppressed(self):
        # Exact [0.05, 0.95] boundaries stay eligible (#4079 META_ID 0.05/0.95 & #6552 0.95)
        assert is_locked_near_certain(0.95, None, None, outcome_probabilities=[0.95, 0.05]) is False
        assert is_locked_near_certain(
            0.95, 0.05, None, outcome_probabilities=[0.95, 0.03, 0.01, 0.01]
        ) is False
        # 0.239 and 0.215 are strictly inside [0.05, 0.95]
        probs = [0.974, 0.239, 0.215, 0.170]
        assert is_locked_near_certain(0.974, 0.0, None, outcome_probabilities=probs) is False


class TestConfidenceSignal:
    """#490 — data-driven confidence signal (1-3 bars). Guards the tier cut
    points, the renormalization when a signal is absent, and the absent state."""

    def test_score_monotonic_in_source_count(self):
        one = compute_confidence_score(source_count=1)
        two = compute_confidence_score(source_count=2)
        three = compute_confidence_score(source_count=3)
        assert one < two < three
        # saturates at 3 — a 5th source adds nothing
        assert compute_confidence_score(source_count=5) == three

    def test_full_signals_reach_high(self):
        score = compute_confidence_score(
            source_count=3, has_recent_movement=True, has_volume=True
        )
        assert score == 1.0
        assert confidence_tier(score) == "high"

    def test_single_source_is_low(self):
        score = compute_confidence_score(source_count=1)
        assert confidence_tier(score) == "low"

    def test_absent_signal_renormalizes(self):
        # sources_agree unknown -> its weight drops, the rest fill the 0-1 range,
        # so a fully-sourced active market still reaches high without it.
        with_agree = compute_confidence_score(
            source_count=3, has_recent_movement=True, sources_agree=True
        )
        without_agree = compute_confidence_score(
            source_count=3, has_recent_movement=True
        )
        assert confidence_tier(with_agree) == "high"
        assert confidence_tier(without_agree) == "high"

    def test_tier_cut_points(self):
        assert confidence_tier(0.70) == "high"
        assert confidence_tier(0.69) == "moderate"
        assert confidence_tier(0.40) == "moderate"
        assert confidence_tier(0.39) == "low"
        assert confidence_tier(0.0) == "low"

    def test_bars_map_matches_tiers(self):
        assert CONFIDENCE_TIER_BARS == {"high": 3, "moderate": 2, "low": 1}

    def test_signal_absent_without_sources(self):
        # No source count -> no glyph at all (render-only-where-present).
        assert confidence_signal(source_count=0) is None
        assert confidence_signal(source_count=None) is None

    def test_signal_payload_shape(self):
        sig = confidence_signal(
            source_count=2, has_recent_movement=True
        )
        assert sig is not None
        # No calibration signals passed -> no "signals" key (base payload only).
        assert set(sig.keys()) == {"score", "tier", "bars"}
        assert sig["tier"] == "moderate"
        assert sig["bars"] == 2
        assert 0.0 <= sig["score"] <= 1.0

    # --- L2-172: calibration-ready signals recorded without moving the tier ---

    def test_calibration_signals_recorded_without_moving_tier(self):
        base = confidence_signal(source_count=2, has_recent_movement=True)
        with_signals = confidence_signal(
            source_count=2,
            has_recent_movement=True,
            sources_agree=True,
            has_closing_line=False,
        )
        assert with_signals is not None
        # The live tier/score is frozen — sources_agree/has_closing_line are
        # recorded for later calibration, NOT fed into the weighted score today.
        assert with_signals["tier"] == base["tier"]
        assert with_signals["score"] == base["score"]
        assert with_signals["signals"] == {
            "sources_agree": True,
            "has_closing_line": False,
        }

    def test_calibration_signals_are_omitted_when_absent(self):
        # None -> not measurable -> the key is dropped, not recorded as False.
        sig = confidence_signal(
            source_count=3, has_recent_movement=True, sources_agree=None
        )
        assert "signals" not in sig

    def test_partial_calibration_signal_recorded(self):
        sig = confidence_signal(source_count=1, has_closing_line=True)
        assert sig["signals"] == {"has_closing_line": True}


class TestCrossSourceAgreement:
    """L2-172 — cross-source agreement from the win-prob spread (calibration signal)."""

    def test_none_below_two_readings(self):
        assert cross_source_agreement(None) is None
        assert cross_source_agreement([]) is None
        assert cross_source_agreement([0.5]) is None

    def test_agree_within_band(self):
        assert cross_source_agreement([0.55, 0.60, 0.58]) is True
        # exactly at the 10-point band edge still agrees
        assert cross_source_agreement([0.50, 0.60]) is True

    def test_disagree_outside_band(self):
        assert cross_source_agreement([0.40, 0.62]) is False

    def test_ignores_non_numeric_and_bools(self):
        # bools must not be counted as numeric probabilities
        assert cross_source_agreement([True, False]) is None
        assert cross_source_agreement([0.55, 0.58, None]) is True
