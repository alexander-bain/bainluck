"""#14522 — everyday Search queries (`elections`, `rain`, `weather`) lead with
what a person in the U.S. means.
"""

from __future__ import annotations

import ast
import inspect
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy.dialects import postgresql

from app.routes import events as events_route
from app.utils.name_normalization import expand_search_terms
from app.utils.search_headline_contender import promote_headline_contenders


class _FrozenDateTime(datetime):
    @classmethod
    def now(cls, tz=None):
        fixed = datetime(2026, 12, 3, 12, 0, tzinfo=timezone.utc)
        return fixed if tz is None else fixed.astimezone(tz)


@pytest.fixture(autouse=True)
def _freeze_clock(monkeypatch):
    monkeypatch.setattr(events_route, "datetime", _FrozenDateTime)


def _expand(q: str) -> list[tuple[str, str | None]]:
    terms = events_route._strip_search_scaffolding(
        events_route._clean_search_terms(q.strip().split())
    )
    return events_route._apply_search_synonyms(expand_search_terms(terms))


def _compile(expr) -> str:
    return str(
        expr.compile(
            dialect=postgresql.dialect(),
            compile_kwargs={"literal_binds": True},
        )
    )


def _market(
    market_id: int,
    name: str,
    *,
    tier: int = 2,
    volume: float | None = 50_000.0,
    cat: str | None = "weather",
    event_id: int | None = None,
    outcomes: list[tuple[str, float | None, int | None]] = (),
):
    now = datetime.now(timezone.utc)
    return SimpleNamespace(
        id=market_id,
        name=name,
        source="kalshi",
        external_id=f"ext-{market_id}",
        market_tier=tier,
        volume=volume,
        category=cat,
        llm_sport_category=cat,
        event_id=event_id,
        status="open",
        resolution_date=now + timedelta(days=30),
        updated_at=now,
        sport=None,
        canonical_market_key=None,
        outcomes=[
            SimpleNamespace(
                name=oname,
                current_probability=prob,
                team_id=tid,
            )
            for oname, prob, tid in outcomes
        ],
    )


class TestElectionsEverydayQuery:
    def test_elections_synonym_widens_to_singular_election(self):
        assert events_route._SEARCH_TERM_SYNONYMS.get("elections") == "election"
        expanded = _expand("elections")
        assert expanded == [("elections", "election")]

        ilike_sql = _compile(
            events_route._build_expanded_ilike(
                events_route.FuturesMarket.name, "elections", "election"
            )
        )
        assert "'%%elections%%'" in ilike_sql
        assert "'%%election%%'" in ilike_sql
        assert " OR " in ilike_sql

        pres_2028 = _market(
            112897,
            "Presidential Election Winner 2028",
            tier=1,
            volume=667_000_000.0,
            cat="politics",
        )
        us_inaug = _market(
            108326,
            "2028 U.S. Presidential Election winner?",
            tier=1,
            volume=56_000_000.0,
            cat="politics",
        )
        italy = _market(
            70001,
            "Italy general elections winner?",
            tier=1,
            volume=120_000.0,
            cat="politics",
        )
        taiwan = _market(
            70002,
            "Taiwan Local Elections winner?",
            tier=1,
            volume=90_000.0,
            cat="politics",
        )

        for m in (pres_2028, us_inaug, italy, taiwan):
            assert events_route._query_name_match(m, expanded) is True

        ranked = events_route._rerank_search_futures(
            [taiwan, italy, us_inaug, pres_2028], expanded
        )
        assert [m.id for m in ranked[:2]] == [112897, 108326]


class TestRainOutcomeOnlyGuard:
    def test_rain_weather_markets_are_not_outranked_by_grammy_album_outcome(self):
        expanded = _expand("rain")
        rain_today = _market(
            73736792,
            "Where will it rain on Dec 3, 2026?",
            tier=2,
            volume=120_000.0,
            cat="weather",
            outcomes=[("Seattle", 0.55, None)],
        )
        rain_tomorrow = _market(
            73978873,
            "Where will it rain on Dec 4, 2026?",
            tier=2,
            volume=80_000.0,
            cat="weather",
            outcomes=[("Seattle", 0.45, None)],
        )
        grammy_rain = _market(
            71652311,
            "Grammy Winner: Best Spoken Word Poetry Album",
            tier=1,
            volume=50_000.0,
            cat="entertainment",
            outcomes=[("the color of rain", 0.25, None)],
        )

        reranked = events_route._rerank_search_futures(
            [grammy_rain, rain_tomorrow, rain_today], expanded
        )
        assert [m.id for m in reranked[:2]] == [73736792, 73978873]

        filtered_contenders = events_route._filter_headline_contenders_against_subject_page(
            reranked, [grammy_rain], expanded
        )
        assert filtered_contenders == []

        final_page, promoted = promote_headline_contenders(
            reranked, filtered_contenders
        )
        assert promoted == 0
        assert final_page[0].id == 73736792

    def test_headline_contenders_still_promote_for_player_and_club_queries(self):
        alcaraz_exp = _expand("alcaraz")
        set_prop = _market(
            501,
            "Safiullin vs Carlos Alcaraz: Set 1 Winner",
            tier=1,
            volume=25_000.0,
            cat="tennis",
            event_id=9001,
            outcomes=[("Carlos Alcaraz", 0.80, None)],
        )
        us_open = _market(
            114159,
            "2026 Men's US Open Winner (Tennis)",
            tier=1,
            volume=4_108_808.0,
            cat="tennis",
            outcomes=[("Carlos Alcaraz", 0.355, None)],
        )
        kept = events_route._filter_headline_contenders_against_subject_page(
            [set_prop], [us_open], alcaraz_exp
        )
        assert kept == [us_open]

        sox_exp = _expand("red sox")
        team_prop = _market(
            502,
            "Boston Red Sox 2026 Regular Season Wins O/U",
            tier=2,
            volume=15_000.0,
            cat="baseball",
            outcomes=[("Over", 0.50, None)],
        )
        world_series = _market(
            114584,
            "MLB World Series Champion 2026",
            tier=1,
            volume=40_000_000.0,
            cat="baseball",
            outcomes=[("Boston Red Sox", 0.045, 42)],
        )
        assert (
            events_route._filter_headline_contenders_against_subject_page(
                [team_prop], [world_series], sox_exp
            )
            == [world_series]
        )


class TestWeatherTopicArmAndRerank:
    def test_weather_topic_arm_is_narrow_and_compiled(self):
        weather_exp = _expand("weather")
        assert events_route._topic_category_for_query(weather_exp) == "weather"
        arms = events_route._topic_category_futures_arms(weather_exp)
        assert len(arms) == 1
        assert "futures_markets.llm_sport_category = 'weather'" in _compile(arms[0])

        for other in ("rain", "elections", "weather delay", "alcaraz"):
            exp = _expand(other)
            assert events_route._topic_category_for_query(exp) is None
            assert events_route._topic_category_futures_arms(exp) == []

    def test_weather_topic_markets_rank_above_delays_and_earnings_calls(self):
        expanded = _expand("weather")
        disasters = _market(
            59232426,
            "Will the US break its record for billion-dollar weather and climate disasters in 2026?",
            tier=2,
            volume=250_000.0,
            cat="weather",
        )
        rain_today = _market(
            73736792,
            "Where will it rain on Dec 3, 2026?",
            tier=2,
            volume=180_000.0,
            cat="weather",
        )
        delay_prop = _market(
            72182734,
            "Miami vs Denver: Weather Delay",
            tier=5,
            volume=500_000.0,
            cat="football",
        )
        delta_call = _market(
            67820573,
            "What will Delta Air Lines say during their next earnings call?",
            tier=2,
            volume=1_000_000.0,
            cat="economics",
            outcomes=[("Weather", 0.62, None)],
        )

        ranked = events_route._rerank_search_futures(
            [delta_call, delay_prop, rain_today, disasters], expanded
        )
        assert [m.id for m in ranked[:3]] == [73736792, 59232426, 72182734]
        assert ranked[-1].id == 67820573

    def test_weather_core_forecasts_rank_ahead_of_earthquakes_volcanoes_and_hottest_year(self):
        expanded = _expand("weather")
        core_arms = events_route._topic_core_futures_arms(expanded)
        assert len(core_arms) == 1
        compiled = _compile(core_arms[0])
        assert "futures_markets.llm_sport_category = 'weather'" in compiled
        for kw in ("temperature", "rain", "snow", "storm"):
            assert f"%%{kw}%%" in compiled

        for other in ("rain", "elections", "weather delay", "alcaraz"):
            assert events_route._topic_core_futures_arms(_expand(other)) == []

        earthquakes = _market(
            114134,
            "How many 7.0 or above earthquakes in 2026?",
            tier=2,
            volume=900_000.0,
            cat="weather",
        )
        volcanoes = _market(
            114137,
            "How many large volcano eruptions (VEI >=4) in 2026?",
            tier=2,
            volume=800_000.0,
            cat="weather",
        )
        hottest_year = _market(
            109358,
            "Will 2026 be the hottest year ever?",
            tier=2,
            volume=700_000.0,
            cat="weather",
        )
        nyc_temp = _market(
            73698464,
            "Highest temperature in NYC on December 4?",
            tier=2,
            volume=40_000.0,
            cat="weather",
        )
        la_rain = _market(
            72422656,
            "Rain in Los Angeles in Dec 2026?",
            tier=2,
            volume=35_000.0,
            cat="weather",
        )
        seattle_snow = _market(
            65536370,
            "Snow in Seattle in Dec 2026?",
            tier=2,
            volume=30_000.0,
            cat="weather",
        )
        us_hurricane = _market(
            73885375,
            "Will any Category 5 hurricane make landfall in the US before 2028?",
            tier=2,
            volume=25_000.0,
            cat="weather",
        )
        winter_storms = _market(
            73990001,
            "How many winter storms in New York this season?",
            tier=2,
            volume=20_000.0,
            cat="weather",
        )
        delay_prop = _market(
            72182734,
            "Miami vs Denver: Weather Delay",
            tier=5,
            volume=1_500_000.0,
            cat="football",
        )

        ranked = events_route._rerank_search_futures(
            [
                delay_prop,
                hottest_year,
                earthquakes,
                volcanoes,
                winter_storms,
                seattle_snow,
                nyc_temp,
                us_hurricane,
                la_rain,
            ],
            expanded,
        )
        assert [m.id for m in ranked[:5]] == [
            73698464,
            72422656,
            65536370,
            73885375,
            73990001,
        ]
        assert [m.id for m in ranked[5:8]] == [114134, 114137, 109358]
        assert ranked[-1].id == 72182734

    def test_both_endpoints_wire_topic_arm_and_subject_filter(self):
        for fn_name in ("search_events", "typeahead_search"):
            src = inspect.getsource(getattr(events_route, fn_name))
            tree = ast.parse(inspect.cleandoc(src))
            called = {
                node.func.id
                for node in ast.walk(tree)
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
            }
            assert "_topic_category_futures_arms" in called, fn_name
            assert "_topic_core_futures_arms" in called, fn_name
            assert "_filter_headline_contenders_against_subject_page" in called, fn_name
