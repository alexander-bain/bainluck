"""#12288 Slice 6 tests:
2a. First section never repeats the page headline (Oscars embedded paired card & section 0 heading).
2b. Every number on a card or page equals that member's own page at the same moment; report fails on any mismatch.
2c. Failed reads surface an explicit error state, never an empty or shorter grouping.
"""

from __future__ import annotations

import copy
from datetime import datetime, timezone

import pytest
from fastapi import HTTPException

from app.utils.container_machinery import (
    CANDIDATE_2028_PRESIDENTIAL_PATH,
    CANDIDATE_NFL_WEEK_PATH,
    CANDIDATE_OSCARS_BEST_PICTURE_PATH,
    _canonical_market_outcome_map,
    compute_visual_diversity_report,
    discover_machinery_candidate_paths,
    evaluate_machinery_candidates_preview,
    load_machinery_definition,
    produce_container_machinery,
    serve_machinery_candidate_preview,
)
from tests.test_container_machinery_slice1_12288 import FIXED_NOW, _sample_snapshot
from tests.finished_cards import machinery_paths_with_finished

CORE_FOUR_SLUGS = [
    "machinery-nfl-week",
    "machinery-oscars-best-picture",
    "machinery-2028-presidential",
    "machinery-fed-and-macro",
]


@pytest.mark.parametrize(
    "probability,allocated,unfloored,legacy",
    [(0.007, 0, 0, 1), (0.003, None, 0, 1), (0.997, 100, 100, 99), (0.997, None, 99, 99)],
)
def test_grouped_field_keeps_legacy_integer_and_passes_unfloored_allocation(
    probability, allocated, unfloored, legacy,
):
    outcomes = [
        {"id": 101, "name": "Contender", "probability": probability, "rendered_percent": allocated},
        {"id": 102, "name": "Reference", "probability": 0.01, "rendered_percent": 1},
        {"id": 103, "name": "Other", "probability": None},
    ]
    rows, by_id, by_name = _canonical_market_outcome_map(outcomes)
    assert by_id == {101: legacy, 102: 1}
    assert by_name["contender"] == legacy
    assert rows[0]["probability"] == probability
    assert rows[0]["rendered_percent"] == legacy
    assert rows[0]["unfloored_percent"] == unfloored
    # Hydration from the already serialized snapshot keeps the original allocation.
    replay, _, _ = _canonical_market_outcome_map(rows)
    assert replay == rows


@pytest.mark.asyncio
async def test_slice6_2a_oscars_and_section0_never_repeat_page_headline() -> None:
    snap = _sample_snapshot()
    oscars = await serve_machinery_candidate_preview(
        "machinery-oscars-best-picture", snap, now=FIXED_NOW
    )
    assert oscars is not None and oscars["status"] == "ok"
    page_headline = oscars["container"]["container"]["name"]
    sec0 = oscars["container"]["sections"][0]
    assert sec0["title"].strip().casefold() != page_headline.strip().casefold()
    # Embedded paired card inside section 0 suppresses its duplicate internal header
    assert (
        sec0["visual_block"]["paired_metric_set"]["suppress_card_header_in_section"]
        is True
    )
    # Standalone Discover card keeps its own header
    card_pms = oscars["feed_item"]["data"]["roundup"]["paired_metric_set"]
    assert card_pms["suppress_card_header_in_section"] is False

    # Even if a definition's section 0 title matches the dynamic page headline verbatim,
    # produce_container_machinery replaces or suppresses it so it never repeats twice in a row.
    defn = load_machinery_definition(CANDIDATE_OSCARS_BEST_PICTURE_PATH)
    defn_dup = copy.deepcopy(defn)
    defn_dup["rule"]["sections"][0]["title"] = page_headline
    defn_dup["rule"]["sections"][0]["fallback_title"] = "Category Contenders"
    outcome = await produce_container_machinery(snap, defn_dup, now=FIXED_NOW)
    assert outcome.sections[0]["title"] == "Category Contenders"
    assert outcome.sections[0]["title"].casefold() != outcome.title.casefold()


@pytest.mark.asyncio
async def test_slice6_2b_member_page_number_parity_passes_all_four_and_fails_on_drift() -> (
    None
):
    snap = _sample_snapshot()
    # Inject aKalshi-style vig pair (0.675 + 0.335 = 1.01) on 2028 Party Control (#108327):
    # /futures/108327 normalizes 0.675/1.01 -> 67% and 0.335/1.01 -> 33% (NOT 68% / 32%).
    for m in snap["markets"]:
        if int(m["id"]) == 108327:
            m["top_outcomes"] = [
                {"id": 501, "name": "Democratic Party", "probability": 0.675},
                {"id": 502, "name": "Republican Party", "probability": 0.335},
            ]

    items = await evaluate_machinery_candidates_preview(
        snap, slugs=CORE_FOUR_SLUGS, now=FIXED_NOW
    )
    assert len(items) == 4
    by_slug = {it["slug"]: it for it in items}

    # Verify 108327 normalized to 67% / 33% matching /futures/108327
    pol_sec0_outs = by_slug["machinery-2028-presidential"]["container"]["sections"][0][
        "visual_block"
    ]["items"][0]["outcomes"]
    assert [o["rendered_percent"] for o in pol_sec0_outs] == [67, 33]
    pol_name = by_slug["machinery-2028-presidential"]["container"]["container"]["name"]
    assert pol_name == "2028 Presidential Race"
    assert "%" not in pol_name

    # Every grouping passes member_number_parity with 0 mismatches across card & page
    for it in items:
        rep = it["diversity_report"]
        assert rep is not None
        assert rep["overall_passes"] is True, f"{it['slug']} failed: {rep}"
        assert rep["member_number_parity"]["passes"] is True
        assert rep["member_number_parity"]["checked_numbers"] >= 8
        assert rep["member_number_parity"]["mismatch_count"] == 0
        assert rep["card"]["member_number_parity"]["passes"] is True
        assert rep["page"]["member_number_parity"]["passes"] is True

    # 1. Drift on a market outcome's own page fails the grouping
    pol_entry = copy.deepcopy(by_slug["machinery-2028-presidential"])
    pol_defn = load_machinery_definition(CANDIDATE_2028_PRESIDENTIAL_PATH)
    pol_entry["container"]["sections"][0]["visual_block"]["items"][0]["outcomes"][0][
        "rendered_percent"
    ] = 68
    bad_pol_report = compute_visual_diversity_report(
        pol_defn, pol_entry["feed_item"], pol_entry["container"]
    )
    assert bad_pol_report["overall_passes"] is False
    assert bad_pol_report["member_number_parity"]["passes"] is False
    assert bad_pol_report["member_number_parity"]["mismatch_count"] >= 1
    assert "member_number_parity" in bad_pol_report["page"]["failing_points"]

    # 2. Drift on a Discover card row fails card & overall report
    nfl_entry = copy.deepcopy(by_slug["machinery-nfl-week"])
    nfl_defn = load_machinery_definition(CANDIDATE_NFL_WEEK_PATH)
    nfl_entry["feed_item"]["data"]["roundup"]["machinery_card"]["rows"][0][
        "away_pct"
    ] += 1
    bad_nfl_report = compute_visual_diversity_report(
        nfl_defn, nfl_entry["feed_item"], nfl_entry["container"]
    )
    assert bad_nfl_report["overall_passes"] is False
    assert bad_nfl_report["card"]["overall_passes"] is False
    assert "member_number_parity" in bad_nfl_report["card"]["failing_points"]

    # 3. Drift on Oscars paired_stage_bars Nominated % vs /futures/5165726 fails the grouping
    osc_entry = copy.deepcopy(by_slug["machinery-oscars-best-picture"])
    osc_defn = load_machinery_definition(CANDIDATE_OSCARS_BEST_PICTURE_PATH)
    osc_entry["container"]["sections"][0]["visual_block"]["paired_metric_set"][
        "entries"
    ][0]["stage_1_rendered_percent"] = 81
    bad_osc_report = compute_visual_diversity_report(
        osc_defn, osc_entry["feed_item"], osc_entry["container"]
    )
    assert bad_osc_report["overall_passes"] is False
    assert bad_osc_report["page"]["overall_passes"] is False
    assert "member_number_parity" in bad_osc_report["page"]["failing_points"]


@pytest.mark.asyncio
async def test_slice6_2c_failed_read_returns_error_state_never_empty_or_shorter_grouping() -> (
    None
):
    snap = _sample_snapshot()

    # Break ONLY Oscars' paired_sets read; the other 3 groupings remain healthy
    broken_oscars_snap = copy.deepcopy(snap)
    broken_oscars_snap["paired_sets"] = {}

    # 1. Direct container read raises HTTP 503 unavailable (never None -> empty unpublished hub)
    with pytest.raises(HTTPException) as exc_info:
        await serve_machinery_candidate_preview(
            "machinery-oscars-best-picture", broken_oscars_snap, now=FIXED_NOW
        )
    assert exc_info.value.status_code == 503
    assert exc_info.value.detail["state"] == "unavailable"
    assert exc_info.value.detail["slug"] == "machinery-oscars-best-picture"

    # 2. Preview list keeps every requested grouping (never drops Oscars to return a shorter list!), with status='error' on Oscars
    preview_items = await evaluate_machinery_candidates_preview(
        broken_oscars_snap, slugs=CORE_FOUR_SLUGS, now=FIXED_NOW
    )
    assert len(preview_items) == 4
    by_slug = {it["slug"]: it for it in preview_items}
    assert by_slug["machinery-oscars-best-picture"]["status"] == "error"
    assert by_slug["machinery-oscars-best-picture"]["container"] is None
    assert "Couldn't load" in by_slug["machinery-oscars-best-picture"]["error"]
    for ok_slug in (
        "machinery-nfl-week",
        "machinery-2028-presidential",
        "machinery-fed-and-macro",
    ):
        assert by_slug[ok_slug]["status"] == "ok"
        assert by_slug[ok_slug]["container"]["state"] == "published"

    # 3. Missing one section inside NFL (e.g. zero division markets) refuses the whole NFL grouping
    #    rather than emitting a shorter 4-section NFL page.
    shorter_nfl_snap = copy.deepcopy(snap)
    shorter_nfl_snap["markets"] = [
        m
        for m in shorter_nfl_snap["markets"]
        if "division" not in m["name"].lower()
        and "north champion" not in m["name"].lower()
    ]
    with pytest.raises(HTTPException) as exc_nfl:
        await serve_machinery_candidate_preview(
            "machinery-nfl-week", shorter_nfl_snap, now=FIXED_NOW
        )
    assert exc_nfl.value.status_code == 503

    # 4. Full DB read exception surfaces status='error' on every grouping (never [] or 500 crash on preview)
    class _ExplodingSession:
        async def execute(self, *_args: object, **_kwargs: object) -> object:
            raise RuntimeError("simulated database connection failure")

    exploded = await evaluate_machinery_candidates_preview(
        _ExplodingSession(), now=FIXED_NOW
    )
    assert len(exploded) == len(discover_machinery_candidate_paths())
    assert all(it["status"] == "error" and it["container"] is None for it in exploded)


@pytest.mark.asyncio
async def test_general_sport_titles_and_single_diacritic_spelling_across_sections() -> (
    None
):
    from datetime import datetime, timezone

    from app.utils.container_machinery import (
        SubjectArtResolver,
        _clean_section_market_label,
        _default_art_resolver,
    )

    _default_art_resolver.cache_clear()
    # 1. General sport/stat/award title cleaning across sports (no per-grouping rewrite)
    assert (
        _clean_section_market_label("Pro Basketball Points Per Game (PPG) Leader")
        == "Points Per Game Leader"
    )
    assert (
        _clean_section_market_label("Pro Basketball Rebounds Per Game (RPG) Leader")
        == "Rebounds Per Game Leader"
    )
    assert (
        _clean_section_market_label(
            "Pro Basketball Defensive Player of the Year Winner"
        )
        == "Defensive Player of the Year"
    )
    assert (
        _clean_section_market_label("Pro Basketball Sixth Man of the Year Winner")
        == "Sixth Man of the Year"
    )
    assert (
        _clean_section_market_label("Pro Baseball Home Runs (HR) Leader")
        == "Home Runs Leader"
    )

    # 2. SubjectArtResolver canonicalizes ASCII 'Luka Doncic' to accented 'Luka Dončić'
    resolver = SubjectArtResolver()
    luka_art = resolver.resolve("Luka Doncic")
    assert luka_art.get("canonical_name") == "Luka Dončić"
    assert luka_art["url"].startswith("https://a.espncdn.com/")

    # 3. Full NBA Slate grouping serves 'Luka Dončić' identically in both stat leaders and MVP tiles
    nba_snap = {
        "events": [
            {
                "id": 9001,
                "sport": "basketball_nba",
                "home_team": "Atlanta Hawks",
                "away_team": "Detroit Pistons",
                "commence_time": "2026-06-16T00:00:00+00:00",
                "status": "scheduled",
                "hero_probability": 0.50,
                "hero_probability_away": 0.50,
            },
            {
                "id": 9002,
                "sport": "basketball_nba",
                "home_team": "Orlando Magic",
                "away_team": "Philadelphia 76ers",
                "commence_time": "2026-06-16T00:30:00+00:00",
                "status": "scheduled",
                "hero_probability": 0.51,
                "hero_probability_away": 0.49,
            },
            {
                "id": 9003,
                "sport": "basketball_nba",
                "home_team": "Boston Celtics",
                "away_team": "Chicago Bulls",
                "commence_time": "2026-06-16T01:00:00+00:00",
                "status": "scheduled",
                "hero_probability": 0.74,
                "hero_probability_away": 0.26,
            },
            {
                "id": 9004,
                "sport": "basketball_nba",
                "home_team": "Cleveland Cavaliers",
                "away_team": "Memphis Grizzlies",
                "commence_time": "2026-06-16T01:30:00+00:00",
                "status": "scheduled",
                "hero_probability": 0.71,
                "hero_probability_away": 0.29,
            },
        ],
        "markets": [
            {
                "id": 8101,
                "name": "Pro Basketball Points Per Game (PPG) Leader",
                "status": "open",
                "source": "kalshi",
                "top_outcomes": [
                    {"id": 81011, "name": "Luka Dončić", "probability": 0.58},
                    {
                        "id": 81012,
                        "name": "Shai Gilgeous-Alexander",
                        "probability": 0.27,
                    },
                    {"id": 81013, "name": "Giannis Antetokounmpo", "probability": 0.15},
                ],
            },
            {
                "id": 8102,
                "name": "Pro Basketball Assists Per Game (APG) Leader",
                "status": "open",
                "source": "kalshi",
                "top_outcomes": [
                    {"id": 81021, "name": "Trae Young", "probability": 0.46},
                    {"id": 81022, "name": "Nikola Jokić", "probability": 0.34},
                    {"id": 81023, "name": "Cade Cunningham", "probability": 0.20},
                ],
            },
            {
                "id": 8103,
                "name": "Pro Basketball MVP Winner",
                "status": "open",
                "source": "kalshi",
                "top_outcomes": [
                    {"id": 81031, "name": "Victor Wembanyama", "probability": 0.43},
                    {"id": 81032, "name": "Luka Doncic", "probability": 0.38},
                    {"id": 81033, "name": "Nikola Jokic", "probability": 0.19},
                ],
            },
            {
                "id": 8104,
                "name": "Pro Basketball Defensive Player of the Year Winner",
                "status": "open",
                "source": "kalshi",
                "top_outcomes": [
                    {"id": 81041, "name": "Victor Wembanyama", "probability": 0.52},
                    {"id": 81042, "name": "Chet Holmgren", "probability": 0.28},
                    {"id": 81043, "name": "Evan Mobley", "probability": 0.20},
                ],
            },
            {
                "id": 8105,
                "name": "Pro Basketball Sixth Man of the Year Winner",
                "status": "open",
                "source": "kalshi",
                "top_outcomes": [
                    {"id": 81051, "name": "Payton Pritchard", "probability": 0.44},
                    {"id": 81052, "name": "Malik Monk", "probability": 0.31},
                    {"id": 81053, "name": "Naz Reid", "probability": 0.25},
                ],
            },
            {
                "id": 8106,
                "name": "Women's Pro Basketball Defensive Player of the Year Winner",
                "status": "open",
                "source": "kalshi",
                "top_outcomes": [
                    {"id": 81061, "name": "A'ja Wilson", "probability": 0.49},
                    {"id": 81062, "name": "Angel Reese", "probability": 0.28},
                    {"id": 81063, "name": "Gabby Williams", "probability": 0.23},
                ],
            },
        ],
        "paired_sets": {},
        "market_histories": {},
    }
    res = await serve_machinery_candidate_preview(
        "machinery-nba-night",
        nba_snap,
        now=datetime(2026, 6, 15, 18, 0, tzinfo=timezone.utc),
    )
    assert res is not None and res["status"] == "ok"
    assert res["diversity_report"]["member_number_parity"]["passes"] is True
    secs = {s["class"]: s for s in res["container"]["sections"]}
    prop_titles = [it["title"] for it in secs["prop_leaders"]["visual_block"]["items"]]
    assert prop_titles == ["Points Per Game Leader", "Assists Per Game Leader"]
    award_titles = [it["title"] for it in secs["award_races"]["visual_block"]["items"]]
    assert award_titles == ["Defensive Player of the Year", "Sixth Man of the Year"]
    mvp_names = [
        o["name"] for o in secs["mvp_race"]["visual_block"]["items"][0]["outcomes"]
    ]
    assert "Luka Dončić" in mvp_names and "Luka Doncic" not in mvp_names
    assert "Nikola Jokić" in mvp_names and "Nikola Jokic" not in mvp_names


@pytest.mark.asyncio
async def test_dotted_initial_spellings_unify_across_sections_and_charts() -> None:
    """'JD Vance' and 'J.D. Vance' unify to one spelling across spotlight, sparklines, and sibling rows."""
    pol_snap = {
        "events": [],
        "markets": [
            {
                "id": 9101,
                "name": "2028 U.S. Presidential Election Party Winner",
                "status": "open",
                "source": "polymarket",
                "top_outcomes": [
                    {"id": 91011, "name": "Democratic Party", "probability": 0.67},
                    {"id": 91012, "name": "Republican Party", "probability": 0.33},
                ],
            },
            {
                "id": 9102,
                "name": "Presidential Election Winner 2028",
                "status": "open",
                "source": "polymarket",
                "top_outcomes": [
                    {"id": 91021, "name": "Jon Ossoff", "probability": 0.22},
                    {"id": 91022, "name": "JD Vance", "probability": 0.18},
                    {
                        "id": 91023,
                        "name": "Alexandria Ocasio-Cortez",
                        "probability": 0.12,
                    },
                ],
            },
            {
                "id": 9103,
                "name": "2028 Iowa Republican Presidential Caucus Winner",
                "status": "open",
                "source": "kalshi",
                "top_outcomes": [
                    {"id": 91031, "name": "J.D. Vance", "probability": 0.31},
                    {"id": 91032, "name": "Marco Rubio", "probability": 0.18},
                    {"id": 91033, "name": "Ron DeSantis", "probability": 0.14},
                ],
            },
            {
                "id": 9104,
                "name": "2028 Republican Presidential Nominee",
                "status": "open",
                "source": "kalshi",
                "top_outcomes": [
                    {"id": 91041, "name": "J.D. Vance", "probability": 0.35},
                    {"id": 91042, "name": "Marco Rubio", "probability": 0.19},
                    {"id": 91043, "name": "Ron DeSantis", "probability": 0.15},
                ],
            },
            {
                "id": 9105,
                "name": "2028 Democratic Presidential Nominee",
                "status": "open",
                "source": "kalshi",
                "top_outcomes": [
                    {"id": 91051, "name": "Jon Ossoff", "probability": 0.28},
                    {
                        "id": 91052,
                        "name": "Alexandria Ocasio-Cortez",
                        "probability": 0.16,
                    },
                    {"id": 91053, "name": "Gavin Newsom", "probability": 0.12},
                ],
            },
        ],
        "paired_sets": {},
        "market_histories": {
            91031: [
                {"timestamp": "2026-06-10T00:00:00+00:00", "probability": 0.24},
                {"timestamp": "2026-06-15T12:00:00+00:00", "probability": 0.31},
            ],
            91032: [
                {"timestamp": "2026-06-10T00:00:00+00:00", "probability": 0.21},
                {"timestamp": "2026-06-15T12:00:00+00:00", "probability": 0.18},
            ],
            91033: [
                {"timestamp": "2026-06-10T00:00:00+00:00", "probability": 0.14},
                {"timestamp": "2026-06-15T12:00:00+00:00", "probability": 0.14},
            ],
        },
    }
    res = await serve_machinery_candidate_preview(
        "machinery-2028-presidential",
        pol_snap,
        now=datetime(2026, 6, 15, 18, 0, tzinfo=timezone.utc),
    )
    assert res is not None and res["status"] == "ok"
    assert res["diversity_report"]["member_number_parity"]["passes"] is True
    secs = {s["class"]: s for s in res["container"]["sections"]}
    iowa_series = [
        s["name"] for s in secs["race_history"]["visual_block"]["items"][0]["series"]
    ]
    assert "JD Vance" in iowa_series and "J.D. Vance" not in iowa_series
    gop_nom_names = [
        o["name"]
        for o in secs["party_nominations"]["visual_block"]["items"][0]["outcomes"]
    ]
    assert "JD Vance" in gop_nom_names and "J.D. Vance" not in gop_nom_names


def test_event_date_span_uses_local_play_timezone_not_utc() -> None:
    """Fable #12288 turn-on note 1: slate dates reflect where games are played, never UTC rollover."""
    from app.utils.container_machinery import _format_event_date_span

    # NFL Thu Nov 19 8:15 PM ET (2026-11-20T01:15Z) through Sun Nov 22 8:20 PM ET (2026-11-23T01:20Z)
    nfl_events = [
        {"sport": "americanfootball_nfl", "commence_time": "2026-11-20T01:15:00+00:00"},
        {"sport": "americanfootball_nfl", "commence_time": "2026-11-22T18:00:00+00:00"},
        {"sport": "americanfootball_nfl", "commence_time": "2026-11-23T01:20:00+00:00"},
    ]
    assert _format_event_date_span(nfl_events) == "Nov 19–22"

    # NBA Wed Nov 18 7:00 PM ET (2026-11-19T00:00Z) through Thu Nov 19 8:00 PM ET (2026-11-20T01:00Z)
    nba_events = [
        {"sport": "basketball_nba", "commence_time": "2026-11-19T00:00:00+00:00"},
        {"sport": "basketball_nba", "commence_time": "2026-11-19T02:30:00+00:00"},
        {"sport": "basketball_nba", "commence_time": "2026-11-20T01:00:00+00:00"},
    ]
    assert _format_event_date_span(nba_events) == "Nov 18–19"

    # Single-day NBA evening slate crossing UTC midnight stays one local day
    single_night = [
        {"sport": "basketball_nba", "commence_time": "2026-11-19T00:00:00+00:00"},
        {"sport": "basketball_nba", "commence_time": "2026-11-19T03:30:00+00:00"},
    ]
    assert _format_event_date_span(single_night) == "Nov 18"

    # European soccer keeps Europe/London local matchday
    epl_events = [
        {"sport": "soccer_epl", "commence_time": "2026-11-21T12:30:00+00:00"},
        {"sport": "soccer_epl", "commence_time": "2026-11-22T16:30:00+00:00"},
    ]
    assert _format_event_date_span(epl_events) == "Nov 21–22"


@pytest.mark.asyncio
async def test_dated_candidate_past_window_says_dates_passed_not_error_15580(
    monkeypatch, caplog
) -> None:
    """#15580: a dated candidate evaluated past `valid_until` returns non-error `expired` state."""
    import logging
    import time

    from app.utils import container_machinery as cm

    monkeypatch.setattr(cm, "discover_machinery_candidate_paths", machinery_paths_with_finished)
    after_window_dt = datetime(2026, 12, 13, 12, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(cm.time, "time", lambda: after_window_dt.timestamp())
    monkeypatch.setattr(time, "time", lambda: after_window_dt.timestamp())

    class _NeverHitSession:
        async def execute(self, *_args: object, **_kwargs: object) -> object:
            raise AssertionError("expired dated candidate should not hit DB")

    caplog.set_level(logging.WARNING, logger=cm.__name__)
    items = await evaluate_machinery_candidates_preview(
        _NeverHitSession(),
        slugs=["machinery-nba-cup-final-2026"],
        now=after_window_dt,
    )
    assert len(items) == 1
    entry = items[0]
    assert entry["slug"] == "machinery-nba-cup-final-2026"
    assert entry["status"] == "expired"
    assert entry["error"] is None
    assert entry["error_code"] == "dates_passed"
    assert entry["valid_until"] == "2026-12-12T00:00:00-08:00"
    assert "dates" in entry["message"].lower() and "passed" in entry["message"].lower()
    assert entry["container"] is None
    assert [r.getMessage() for r in caplog.records if "machinery_preview_error" in r.getMessage()] == []

    # Cache hit before expiry must not outlive `valid_until` when `now=None`.
    cm.reset_machinery_preview_cache_for_tests()
    monkeypatch.setenv("CONTAINERS_READ_CACHE_ENABLED", "true")
    cm._machinery_preview_local_cache[("machinery-nba-cup-final-2026", True)] = (
        after_window_dt.timestamp() - 5.0,
        {"slug": "machinery-nba-cup-final-2026", "status": "ok"},
    )
    try:
        from sqlalchemy.ext.asyncio import AsyncSession

        class _ExpiredCacheSession(AsyncSession):
            async def execute(self, *_args: object, **_kwargs: object) -> object:
                raise AssertionError("expired dated candidate should not hit DB")

        expired_no_now = await serve_machinery_candidate_preview(
            "machinery-nba-cup-final-2026",
            _ExpiredCacheSession(),
            allow_error_envelope=True,
        )
        assert expired_no_now is not None and expired_no_now["status"] == "expired"
    finally:
        cm.reset_machinery_preview_cache_for_tests()

    # Direct read (`allow_error_envelope=False`) raises HTTPException 410 Gone with state='expired'.
    with pytest.raises(HTTPException) as exc_info:
        await serve_machinery_candidate_preview(
            "machinery-nba-cup-final-2026",
            _NeverHitSession(),
            now=after_window_dt,
            allow_error_envelope=False,
        )
    assert exc_info.value.status_code == 410
    assert exc_info.value.detail["state"] == "expired"
    assert exc_info.value.detail["error_code"] == "dates_passed"
    assert exc_info.value.detail["slug"] == "machinery-nba-cup-final-2026"
    assert exc_info.value.detail["valid_until"] == "2026-12-12T00:00:00-08:00"
    assert "dates" in exc_info.value.detail["message"].lower()

    # Direct HTTP route (`get_container`) surfaces that same 410 Gone status + body.
    from types import SimpleNamespace

    from app.routes import admin_utils
    from app.routes.containers import get_container

    monkeypatch.setenv("CONTAINERS_READ_ENABLED", "true")
    monkeypatch.setattr(cm, "container_machinery_enabled", lambda: False)

    async def _admin_ok(*_a: object, **_kw: object) -> bool:
        return True

    monkeypatch.setattr(admin_utils, "_check_admin_auth", _admin_ok)
    req_admin = SimpleNamespace(
        headers={"Authorization": "Bearer admin-ok"},
        url=SimpleNamespace(path="/api/containers/machinery-nba-cup-final-2026"),
    )
    with pytest.raises(HTTPException) as route_exc:
        await get_container(
            slug="machinery-nba-cup-final-2026",
            include_children=True,
            revision=None,
            cursor=None,
            limit=None,
            market_revision=None,
            market_cursor=None,
            market_limit=None,
            compact=True,
            debug_timing=False,
            db=_NeverHitSession(),
            request=req_admin,
        )
    assert route_exc.value.status_code == 410
    assert route_exc.value.detail == exc_info.value.detail
