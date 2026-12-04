"""#14522 — everyday Search queries (`elections`, `rain`, `weather`) lead with
what a person in the U.S. means.
"""

from __future__ import annotations

import ast
import inspect
import random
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


class TestPersonNameMatchesLeadContenderFields14522:
    @staticmethod
    def _altman_pool(*, person_of_year_volume: float = 5_000.0):
        name_matches = [
            _market(
                109477,
                "Sam Altman replaced as OpenAI CEO this year?",
                tier=2,
                volume=192_001.0,
                cat="other",
                outcomes=[("Yes", 0.04, None)],
            ),
            _market(
                65521676,
                "Will Sam Altman hold super-voting OpenAI shares at IPO?",
                tier=2,
                volume=3_730.0,
                cat="other",
                outcomes=[("Yes", 0.09, None)],
            ),
            _market(
                69998029,
                "Will Sam Altman attend Super Bowl LXI?",
                tier=1,
                volume=1_500.0,
                cat="game_prop",
                outcomes=[("Yes", 0.24, None)],
            ),
            _market(
                27467319,
                "Will Sam Altman be TIME Person of the Year 2026?",
                tier=2,
                volume=person_of_year_volume,
                cat="game_prop",
                outcomes=[("No", 0.988, None), ("Yes", 0.012, None)],
            ),
        ]
        outcome_only = [
            _market(
                109257,
                "Who will Donald Trump meet in 2026?",
                tier=2,
                volume=2_000_000.0,
                cat="politics",
                outcomes=[("Sam Altman", 0.971, None)],
            ),
            _market(
                109235,
                "Who will visit the White House in 2026?",
                tier=2,
                volume=1_800_000.0,
                cat="politics",
                outcomes=[("Sam Altman", 0.96, None)],
            ),
            _market(
                109410,
                "Who will testify in front of Congress in 2026?",
                tier=2,
                volume=1_200_000.0,
                cat="politics",
                outcomes=[("Sam Altman", 0.0755, None)],
            ),
            _market(
                108254,
                "Time's Person of the Decade",
                tier=2,
                volume=900_000.0,
                cat="entertainment",
                outcomes=[("Sam Altman", 0.067, None)],
            ),
            _market(
                109287,
                "The Joe Rogan Experience: Guests in 2026",
                tier=2,
                volume=800_000.0,
                cat="entertainment",
                outcomes=[("Sam Altman", 0.07, None)],
            ),
            _market(
                72836018,
                "Who will Trump meet with by December 31?",
                tier=2,
                volume=600_000.0,
                cat="politics",
                outcomes=[("Sam Altman", 0.54, None)],
            ),
        ]
        return name_matches, outcome_only

    def test_altman_name_matches_lead_even_when_traded_ceo_market_ticks_decided(self):
        expanded = _expand("altman")
        name_matches, outcome_only = self._altman_pool(person_of_year_volume=5_000.0)
        ranked = events_route._rerank_search_futures(
            outcome_only + list(reversed(name_matches)),
            expanded,
        )
        assert [m.id for m in ranked[:3]] == [65521676, 69998029, 109477]
        assert not events_route._window_cut_contender_armed(
            ranked, outcome_only + name_matches, len(outcome_only + name_matches), expanded
        )

    def test_altman_all_four_name_matches_lead_when_two_are_traded_and_decided(self):
        expanded = _expand("altman")
        name_matches, outcome_only = self._altman_pool(person_of_year_volume=50_000.0)
        ranked = events_route._rerank_search_futures(
            outcome_only + list(reversed(name_matches)),
            expanded,
        )
        assert [m.id for m in ranked[:4]] == [65521676, 69998029, 109477, 27467319]

    def test_judge_still_leads_with_traded_aaron_judge_contender_when_all_name_matches_are_thin(self):
        expanded = _expand("judge")
        county = _market(
            60481098,
            "Harris County Judge winner?",
            tier=1,
            volume=4_005.0,
            cat="politics",
            outcomes=[("Letitia Plummer", 0.86, None)],
        )
        impeach = _market(
            112810,
            "Will the House impeach a federal judge this year?",
            tier=5,
            volume=8_056.0,
            cat="legal",
            outcomes=[("Yes", 0.0905, None)],
        )
        show_cover = _market(
            24014885,
            "MLB The Show 27: Cover Athlete",
            tier=5,
            volume=21_820.0,
            cat="baseball",
            outcomes=[("Cal Raleigh", 0.40, None), ("Aaron Judge", 0.085, None)],
        )
        ranked = events_route._rerank_search_futures(
            [county, impeach, show_cover],
            expanded,
        )
        assert [m.id for m in ranked] == [24014885, 112810, 60481098]

    def test_judge_production_shape_with_traded_decided_tier5_impeachment_last_leads_with_cover_athlete(
        self,
    ):
        expanded = _expand("judge")
        thin_confirmations = [
            _market(
                69150169,
                "New Senate confirms a Trump Cabinet or federal judge nominee by...?",
                tier=2,
                volume=4_500.0,
                cat="politics",
                outcomes=[("January 31, 2027", 0.115, None), ("June 30, 2027", 0.365, None)],
            ),
            _market(
                70150730,
                "How many federal judges will be confirmed in 2027?",
                tier=2,
                volume=4_200.0,
                cat="politics",
                outcomes=[("At least 1", 0.73, None), ("At least 3", 0.65, None)],
            ),
            _market(
                70160335,
                "Will the Senate confirm James Sullivan as a federal judge?",
                tier=2,
                volume=4_000.0,
                cat="politics",
                outcomes=[("Yes", 0.765, None)],
            ),
            _market(
                70150719,
                "When will the new Senate first confirm a federal judge?",
                tier=2,
                volume=3_800.0,
                cat="politics",
                outcomes=[("Before Mar 1, 2027", 0.08, None), ("Before Jul 1, 2027", 0.435, None)],
            ),
            _market(
                69157379,
                "Will the new Senate confirm a Trump Cabinet or federal judge nominee by January 31, 2027?",
                tier=2,
                volume=3_500.0,
                cat="game_prop",
                outcomes=[("No", 0.885, None), ("Yes", 0.115, None)],
            ),
            _market(
                69157380,
                "Will the new Senate confirm a Trump Cabinet or federal judge nominee by March 31, 2027?",
                tier=2,
                volume=3_200.0,
                cat="game_prop",
                outcomes=[("No", 0.85, None), ("Yes", 0.15, None)],
            ),
            _market(
                69157381,
                "Will the new Senate confirm a Trump Cabinet or federal judge nominee by June 30, 2027?",
                tier=2,
                volume=3_000.0,
                cat="game_prop",
                outcomes=[("No", 0.635, None), ("Yes", 0.365, None)],
            ),
            _market(
                70160365,
                "How many federal judges will be confirmed in Dec 2026?",
                tier=2,
                volume=2_800.0,
                cat="politics",
                outcomes=[("At least 3", 0.965, None), ("At least 10", 0.945, None)],
            ),
        ]
        impeach = _market(
            112810,
            "Will the House impeach a federal judge this year?",
            tier=5,
            volume=50_000.0,
            cat="politics",
            outcomes=[("Yes", 0.006, None)],
        )
        show_cover = _market(
            24014885,
            "MLB The Show 27: Cover Athlete",
            tier=5,
            volume=21_820.0,
            cat="championship",
            outcomes=[("Ben Rice", 0.555, None), ("Bryan Woo", 0.535, None), ("Aaron Judge", 0.075, None)],
        )

        assert events_route._anchors_contender_jump(impeach, expanded) is False
        ranked = events_route._rerank_search_futures(
            thin_confirmations + [impeach, show_cover],
            expanded,
        )
        assert ranked[0].id == 24014885
        assert [m.id for m in ranked[:4]] == [24014885, 69150169, 70150730, 70160335]

        ta_pool = thin_confirmations + [impeach]
        assert events_route._window_cut_contender_armed(
            ta_pool[:5], ta_pool, len(ta_pool), expanded
        ) is True
        ta_after = events_route._insert_window_cut_contender(
            ta_pool[:5], [show_cover], expanded, lambda m: str(m.id)
        )
        assert [m.id for m in ta_after[:4]] == [24014885, 69150169, 70150730, 70160335]

    def test_altman_production_shape_keeps_tier2_decided_ceo_anchor_on_both_routes(self):
        expanded = _expand("altman")
        name_matches, outcome_only = self._altman_pool(person_of_year_volume=5_000.0)
        ceo_market = next(m for m in name_matches if m.id == 109477)
        assert events_route._anchors_contender_jump(ceo_market, expanded) is True

        ranked = events_route._rerank_search_futures(
            outcome_only + list(reversed(name_matches)),
            expanded,
        )
        assert [m.id for m in ranked[:3]] == [65521676, 69998029, 109477]
        assert ranked[3] in outcome_only
        assert (
            events_route._window_cut_contender_armed(
                ranked[:5], ranked, len(ranked), expanded
            )
            is False
        )


class TestLebronDecidedOneTickStability14522:
    @staticmethod
    def _lebron_pool(leader_prob: float):
        next_team = _market(
            60473179,
            "LeBron James Next Team",
            tier=5,
            volume=500_000.0,
            cat="basketball",
            event_id=None,
            outcomes=[
                ("Philadelphia", leader_prob, None),
                ("Retires / No Team", round(max(0.005, 0.99 - leader_prob), 4), None),
                ("Charlotte", None, None),
            ],
        )
        retirement = _market(
            28143258,
            "LeBron James: Retirement",
            tier=5,
            volume=250_000.0,
            cat="basketball",
            event_id=None,
            outcomes=[
                ("Before the 2029-30 season", 0.90, None),
                ("Before the 2028-29 season", 0.805, None),
            ],
        )
        majority_owner = _market(
            172,
            "Will LeBron James be a majority owner of a men's NBA team before 2030?",
            tier=5,
            volume=90_000.0,
            cat="basketball",
            event_id=None,
            outcomes=[("Yes", 0.10, None)],
        )
        super_bowl = _market(
            69998023,
            "Will LeBron James attend Super Bowl LXI?",
            tier=1,
            volume=60_000.0,
            cat="other",
            event_id=None,
            outcomes=[("No", 0.65, None), ("Yes", 0.35, None)],
        )
        presidential_yes_no = _market(
            58336022,
            "Will LeBron James announce a presidential run before 2028?",
            tier=2,
            volume=40_000.0,
            cat="politics",
            event_id=None,
            outcomes=[("No", 0.9245, None), ("Yes", 0.0755, None)],
        )
        assists_prop = _market(
            74181133,
            "LeBron James: Assists O/U 7.5",
            tier=5,
            volume=35_000.0,
            cat="game_prop",
            event_id=9901,
            outcomes=[("Under", 0.53, None), ("Over", 0.47, None)],
        )
        steals_prop = _market(
            74181193,
            "LeBron James: Steals O/U 2.5",
            tier=5,
            volume=30_000.0,
            cat="game_prop",
            event_id=9901,
            outcomes=[("Under", 0.905, None), ("Over", 0.095, None)],
        )
        avg_25_ppg = _market(
            68875744,
            "Will LeBron James average 25+ PPG in the 2026-27 NBA regular season?",
            tier=5,
            volume=38_000.0,
            cat="basketball",
            event_id=None,
            outcomes=[("No", 0.945, None), ("Yes", 0.055, None)],
        )
        presidential_field = _market(
            58335992,
            "Who will announce Presidential run before 2028?",
            tier=2,
            volume=1_000_000.0,
            cat="politics",
            event_id=None,
            outcomes=[("Ro Khanna", 0.946, None), ("LeBron James", 0.0755, None)],
        )
        return [
            steals_prop,
            assists_prop,
            presidential_field,
            avg_25_ppg,
            presidential_yes_no,
            super_bowl,
            majority_owner,
            retirement,
            next_team,
        ]

    def test_lebron_next_team_at_945_leads_first(self):
        expanded = _expand("lebron")
        ranked = events_route._rerank_search_futures(
            self._lebron_pool(0.945),
            expanded,
            resolved_sport_category="basketball",
        )
        assert [m.id for m in ranked[:5]] == [60473179, 28143258, 172, 69998023, 68875744]

    def test_lebron_one_tick_to_950_moves_one_slot_never_seven_and_stays_ahead_of_game_props(self):
        expanded = _expand("lebron")
        ranked_945 = events_route._rerank_search_futures(
            self._lebron_pool(0.945),
            expanded,
            resolved_sport_category="basketball",
        )
        ranked_950 = events_route._rerank_search_futures(
            self._lebron_pool(0.950),
            expanded,
            resolved_sport_category="basketball",
        )
        pos_945 = [m.id for m in ranked_945].index(60473179)
        pos_950 = [m.id for m in ranked_950].index(60473179)
        assert pos_945 == 0
        assert pos_950 == 1
        assert [m.id for m in ranked_950[:5]] == [28143258, 60473179, 172, 69998023, 68875744]

    def test_lebron_strong_band_at_960_and_970_stays_top_4_while_foregone_990_yields_all(self):
        expanded = _expand("lebron")
        ranked_960 = events_route._rerank_search_futures(
            self._lebron_pool(0.960),
            expanded,
            resolved_sport_category="basketball",
        )
        ranked_970 = events_route._rerank_search_futures(
            self._lebron_pool(0.970),
            expanded,
            resolved_sport_category="basketball",
        )
        ranked_990 = events_route._rerank_search_futures(
            self._lebron_pool(0.990),
            expanded,
            resolved_sport_category="basketball",
        )
        ids_960 = [m.id for m in ranked_960]
        ids_970 = [m.id for m in ranked_970]
        ids_990 = [m.id for m in ranked_990]
        ranked_990_no_sport = events_route._rerank_search_futures(
            self._lebron_pool(0.990),
            expanded,
            resolved_sport_category=None,
        )
        ids_990_no_sport = [m.id for m in ranked_990_no_sport]
        assert ids_960.index(60473179) == 3
        assert ids_970.index(60473179) == 3
        assert ids_970.index(60473179) < ids_970.index(74181133) < ids_970.index(74181193)
        # Band 3 foregone (99%) yields behind all 4 open sport-aligned name matches,
        # and without sport-demotion yields behind all 7 open name matches (including props).
        assert ids_990.index(60473179) == 4
        assert ids_990.index(68875744) < ids_990.index(60473179)
        assert ids_990_no_sport.index(74181193) < ids_990_no_sport.index(60473179)
        assert ids_990_no_sport.index(60473179) == 7

    def test_foregone_non_game_yields_behind_open_game_market_8726(self):
        foregone_season = _market(
            82001,
            "Season Winner",
            tier=2,
            volume=500_000.0,
            cat="basketball",
            event_id=None,
            outcomes=[("Yes", 0.99, None), ("No", 0.01, None)],
        )
        open_event = _market(
            82002,
            "Game Roster / Event Market",
            tier=2,
            volume=100_000.0,
            cat="basketball",
            event_id=9901,
            outcomes=[("Yes", 0.55, None), ("No", 0.45, None)],
        )
        out = events_route._decided_boards_last([foregone_season, open_event])
        assert [m.id for m in out] == [82002, 82001]

    def test_borderline_band_yields_at_most_one_open_regardless_of_event_id(self):
        borderline = _market(
            83001,
            "Borderline Market",
            tier=2,
            volume=500_000.0,
            cat="basketball",
            event_id=None,
            outcomes=[("Yes", 0.955, None), ("No", 0.045, None)],
        )
        open_ev_1 = _market(
            83002,
            "Open Event 1",
            tier=2,
            volume=200_000.0,
            cat="basketball",
            event_id=9901,
            outcomes=[("Yes", 0.60, None), ("No", 0.40, None)],
        )
        open_ev_2 = _market(
            83003,
            "Open Event 2",
            tier=2,
            volume=150_000.0,
            cat="basketball",
            event_id=9901,
            outcomes=[("Yes", 0.55, None), ("No", 0.45, None)],
        )
        open_non = _market(
            83004,
            "Open Non-Event",
            tier=2,
            volume=100_000.0,
            cat="basketball",
            event_id=None,
            outcomes=[("Yes", 0.50, None), ("No", 0.50, None)],
        )
        out = events_route._decided_boards_last(
            [borderline, open_ev_1, open_ev_2, open_non]
        )
        assert [m.id for m in out] == [83002, 83001, 83003, 83004]

    def test_prop_only_query_keeps_contested_before_decided(self):
        expanded = _expand("lebron assists")
        open_prop = _market(
            74181133,
            "LeBron James: Assists O/U 7.5",
            tier=5,
            volume=35_000.0,
            cat="game_prop",
            event_id=9901,
            outcomes=[("Under", 0.53, None), ("Over", 0.47, None)],
        )
        decided_prop = _market(
            74181134,
            "LeBron James: Assists O/U 4.5",
            tier=5,
            volume=80_000.0,
            cat="game_prop",
            event_id=9901,
            outcomes=[("Over", 0.99, None), ("Under", 0.01, None)],
        )
        ranked = events_route._rerank_search_futures([decided_prop, open_prop], expanded)
        assert [m.id for m in ranked] == [74181133, 74181134]

    def test_contested_game_line_higher_volume_keeps_lead_over_lower_volume_season_market(self):
        expanded = _expand("lakers")
        tonight_line = _market(
            81001,
            "Lakers vs Nuggets Moneyline",
            tier=2,
            volume=250_000.0,
            cat="basketball",
            event_id=9902,
            outcomes=[("Lakers", 0.58, None), ("Nuggets", 0.42, None)],
        )
        season_market = _market(
            81002,
            "Lakers Make Playoffs 2027?",
            tier=2,
            volume=50_000.0,
            cat="basketball",
            event_id=None,
            outcomes=[("Yes", 0.72, None), ("No", 0.28, None)],
        )
        ranked = events_route._rerank_search_futures([season_market, tonight_line], expanded)
        assert [m.id for m in ranked] == [81001, 81002]


def _old_decided_boards_last(markets: list) -> list:
    if len(markets) < 2:
        return markets
    decided = [events_route._search_board_is_decided(m) for m in markets]
    if not any(decided) or all(decided):
        return markets
    return [m for m, d in zip(markets, decided) if not d] + [
        m for m, d in zip(markets, decided) if d
    ]


class TestDecidedBoardsLastProperties14522:
    @staticmethod
    def _rand_market(mid: int, band: int, event_id: int | None):
        probs_by_band = {
            0: 0.60,
            1: 0.955,
            2: 0.970,
            3: 0.990,
        }
        p = probs_by_band[band]
        return _market(
            mid,
            f"Market {mid}",
            tier=2,
            volume=float(100_000 - mid),
            cat="basketball",
            event_id=event_id,
            outcomes=[("Yes", p, None), ("No", round(max(0.005, 1.0 - p), 4), None)],
        )

    def test_property_a_contested_relative_order_is_identical_before_and_after(self):
        rng = random.Random(14522)
        for trial in range(300):
            n = rng.randint(2, 15)
            markets = [
                self._rand_market(
                    trial * 100 + i,
                    rng.choice([0, 0, 1, 2, 3]),
                    rng.choice([None, 9901]),
                )
                for i in range(n)
            ]
            out = events_route._decided_boards_last(list(markets))
            in_contested = [
                m.id for m in markets if events_route._search_board_decided_band(m) == 0
            ]
            out_contested = [
                m.id for m in out if events_route._search_board_decided_band(m) == 0
            ]
            assert out_contested == in_contested

    def test_property_b_no_decided_market_ends_lower_than_old_rule(self):
        rng = random.Random(14522 + 1)
        # Single-decided random lists: index(d) never exceeds old index(d).
        for trial in range(300):
            n = rng.randint(2, 15)
            d_pos = rng.randrange(n)
            d_band = rng.choice([1, 2, 3])
            markets = [
                self._rand_market(
                    trial * 100 + i,
                    d_band if i == d_pos else 0,
                    rng.choice([None, 9901]),
                )
                for i in range(n)
            ]
            d_id = markets[d_pos].id
            old_ids = [m.id for m in _old_decided_boards_last(list(markets))]
            new_ids = [m.id for m in events_route._decided_boards_last(list(markets))]
            assert new_ids.index(d_id) <= old_ids.index(d_id)

        # Multi-decided random lists: every decided market precedes at least as many
        # trailing open markets (never falls behind more open markets than old rule).
        for trial in range(300, 600):
            n = rng.randint(2, 15)
            markets = [
                self._rand_market(
                    trial * 100 + i,
                    rng.choice([0, 0, 1, 2, 3]),
                    rng.choice([None, 9901]),
                )
                for i in range(n)
            ]
            old_out = _old_decided_boards_last(list(markets))
            new_out = events_route._decided_boards_last(list(markets))
            for m in markets:
                if events_route._search_board_decided_band(m) == 0:
                    continue
                old_open_before = sum(
                    1
                    for x in old_out[: old_out.index(m)]
                    if events_route._search_board_decided_band(x) == 0
                )
                new_open_before = sum(
                    1
                    for x in new_out[: new_out.index(m)]
                    if events_route._search_board_decided_band(x) == 0
                )
                assert new_open_before <= old_open_before

    def test_property_c_foregone_markets_end_behind_all_open_on_any_mixed_list(self):
        rng = random.Random(14522 + 2)
        for trial in range(300):
            n = rng.randint(2, 15)
            markets = [
                self._rand_market(
                    trial * 100 + i,
                    rng.choice([0, 3]),
                    rng.choice([None, 9901]),
                )
                for i in range(n)
            ]
            old_ids = [m.id for m in _old_decided_boards_last(list(markets))]
            new_ids = [m.id for m in events_route._decided_boards_last(list(markets))]
            assert new_ids == old_ids

        # On arbitrary full-band mixed lists (bands 0/1/2/3, mixed event_id),
        # every foregone market (band 3) still trails all open markets and
        # preserves incoming order among foregone markets.
        for trial in range(300, 600):
            n = rng.randint(2, 15)
            markets = [
                self._rand_market(
                    trial * 100 + i,
                    rng.choice([0, 0, 1, 2, 3]),
                    rng.choice([None, 9901]),
                )
                for i in range(n)
            ]
            out = events_route._decided_boards_last(list(markets))
            total_open = sum(
                1 for m in markets if events_route._search_board_decided_band(m) == 0
            )
            in_foregone = [
                m.id for m in markets if events_route._search_board_decided_band(m) == 3
            ]
            out_foregone = [
                m.id for m in out if events_route._search_board_decided_band(m) == 3
            ]
            assert out_foregone == in_foregone
            for m in markets:
                if events_route._search_board_decided_band(m) != 3:
                    continue
                open_before_out = sum(
                    1
                    for x in out[: out.index(m)]
                    if events_route._search_board_decided_band(x) == 0
                )
                assert open_before_out == total_open

    def test_property_d_decided_market_never_yields_past_its_band_cap(self):
        rng = random.Random(14522 + 3)
        for trial in range(600):
            n = rng.randint(2, 15)
            markets = [
                self._rand_market(
                    trial * 100 + i,
                    rng.choice([0, 0, 1, 2, 3]),
                    rng.choice([None, 9901]),
                )
                for i in range(n)
            ]
            out = events_route._decided_boards_last(list(markets))
            for idx, m in enumerate(markets):
                band = events_route._search_board_decided_band(m)
                if band not in (1, 2):
                    continue
                cap = events_route._DECIDED_BAND_YIELD_CAP[band]
                assert cap is not None
                trailing_open_ids = {
                    x.id
                    for x in markets[idx + 1 :]
                    if events_route._search_board_decided_band(x) == 0
                }
                passed_trailing = sum(
                    1 for x in out[: out.index(m)] if x.id in trailing_open_ids
                )
                assert passed_trailing <= cap
                assert passed_trailing == min(cap, len(trailing_open_ids))
