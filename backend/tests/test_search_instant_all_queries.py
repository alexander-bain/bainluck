"""Tests for zero-regression Search template-stem demotion and team disambiguation (#14073)."""

import itertools
import json
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from app.utils import search_instant_page as sip
from app.utils.search_instant_page import (
    headline,
    prioritize_window,
    promote_market,
)


def _future_iso(days: int = 30) -> str:
    return (datetime.now(UTC) + timedelta(days=days)).isoformat()


def _card(
    market_id: int,
    name: str,
    *,
    tier: int | None = 1,
    volume_24h: float = 0.0,
    top_outcomes: list[dict] | None = None,
    resolution_date: str | None = None,
) -> dict:
    return {
        "id": market_id,
        "name": name,
        "status": "open",
        "market_tier": tier,
        "volume_24h": volume_24h,
        "top_outcomes": top_outcomes or [],
        "contributing_sources": ["kalshi"],
        "resolution_date": resolution_date or _future_iso(),
    }


def test_openai_demotes_underscore_blanks_below_clean_markets() -> None:
    stem_blank = _card(
        1, "OpenAI IPO closing market cap above ___ ?", tier=1, volume_24h=350000
    )
    clean_val = _card(2, "What will OpenAI's IPO valuation be?", tier=2, volume_24h=90000)
    clean_ipo = _card(3, "Will OpenAI complete an IPO?", tier=1, volume_24h=150000)

    out = promote_market(
        {
            "query": "openai",
            "futures": [stem_blank, clean_val, clean_ipo],
            "pagination": {"page": 1, "per_page": 25},
        }
    )
    # Clean markets preserve exact upstream order ahead of raw underscore blank stems.
    assert [c["id"] for c in out["futures"]] == [2, 3, 1]


def test_fed_rate_demotes_underscore_blank_preserving_clean_order() -> None:
    stem = _card(1, "Fed rate cut above ___ bps?", tier=1, volume_24h=250000)
    clean = _card(2, "Fed interest rate decision", tier=1, volume_24h=120000)
    out = promote_market(
        {
            "query": "fed rate",
            "futures": [stem, clean],
            "pagination": {"page": 1, "per_page": 25},
        }
    )
    assert [c["id"] for c in out["futures"]] == [2, 1]


def test_tight_title_match_stays_ahead_of_scattered_substring_match() -> None:
    """#8689 r2: tight phrase match with ___ never yields to scattered substring hit."""
    stem = _card(1, "US Open winning margin above ___ ?", tier=1, volume_24h=250000)
    scattered = _card(2, "US job openings in August", tier=1, volume_24h=500000)
    out = promote_market(
        {
            "query": "us open",
            "futures": [stem, scattered],
            "pagination": {"page": 1, "per_page": 25},
        }
    )
    assert [c["id"] for c in out["futures"]] == [1, 2]


def test_lakers_promotes_pro_club_without_dropping_college_namesakes() -> None:
    teams = [
        {"id": 10, "name": "Mercyhurst Lakers", "sport_key": "basketball_ncaab"},
        {"id": 11, "name": "Los Angeles Lakers", "sport_key": "basketball_nba"},
        {"id": 12, "name": "Wright State-Lake Lakers", "sport_key": "basketball_ncaab"},
    ]
    out = promote_market(
        {
            "query": "lakers",
            "teams": teams,
            "futures": [],
            "pagination": {"page": 1, "per_page": 25},
        }
    )
    assert [t["name"] for t in out["teams"]] == [
        "Los Angeles Lakers",
        "Mercyhurst Lakers",
        "Wright State-Lake Lakers",
    ]

    college_out = promote_market(
        {
            "query": "mercyhurst lakers",
            "teams": teams,
            "futures": [],
            "pagination": {"page": 1, "per_page": 25},
        }
    )
    assert [t["name"] for t in college_out["teams"]] == [
        "Mercyhurst Lakers",
        "Los Angeles Lakers",
        "Wright State-Lake Lakers",
    ]


def test_teams_order_consistent_across_game_pagination_round_trip(monkeypatch) -> None:
    """Checker #16550: linked team list stays identical across Next/Prev game pages."""
    monkeypatch.setitem(
        sip._MAJOR_ALIAS_LOOKUP,
        "meteors",
        (
            ("basketball_nba", "Baytown Meteors"),
            ("hockey_nhl", "Northport Meteors"),
        ),
    )
    games_all = [{"id": 9000 + i, "title": f"Game {i}"} for i in range(26)]

    for num_pros in (1, 2):
        base_teams = [
            {"id": 1, "name": "Pinecrest College Meteors", "sport_key": "basketball_ncaab"},
            {"id": 2, "name": "Baytown Meteors", "sport_key": "basketball_nba"},
        ]
        if num_pros == 2:
            base_teams.append(
                {"id": 3, "name": "Northport Meteors", "sport_key": "hockey_nhl"}
            )
        for perm in itertools.permutations(base_teams):
            teams_list = list(perm)
            page1 = promote_market(
                {
                    "query": "meteors",
                    "teams": deepcopy(teams_list),
                    "events": games_all[:25],
                    "futures": [],
                    "pagination": {"page": 1, "per_page": 25, "total": 26},
                }
            )
            page2 = promote_market(
                json.loads(
                    json.dumps(
                        {
                            "query": "meteors",
                            "teams": deepcopy(teams_list),
                            "events": games_all[25:],
                            "futures": [],
                            "pagination": {"page": 2, "per_page": 25, "total": 26},
                        }
                    )
                )
            )
            page1_return = promote_market(
                json.loads(
                    json.dumps(
                        {
                            "query": "meteors",
                            "teams": deepcopy(teams_list),
                            "events": games_all[:25],
                            "futures": [],
                            "pagination": {"page": 1, "per_page": 25, "total": 26},
                        }
                    )
                )
            )
            # Teams list (both count and order) stays identical across Next and Prev.
            assert page1["teams"] == page2["teams"] == page1_return["teams"]
            assert len(page1["teams"]) == len(teams_list)
            # Pro club(s) lead while the college namesake stays present.
            names = [t["name"] for t in page1["teams"]]
            assert names[0] == ("Baytown Meteors" if num_pros == 1 else names[0])
            if num_pros == 2:
                assert set(names[:2]) == {"Baytown Meteors", "Northport Meteors"}
            assert "Pinecrest College Meteors" in names
            # Game order is completely untouched.
            assert page1["events"] == games_all[:25]
            assert page2["events"] == games_all[25:]
            assert page1_return["events"] == games_all[:25]


def test_preserves_sport_match_7259_contested_8726_override_14459_and_game_14522() -> None:
    future_dt = datetime.now(UTC) + timedelta(days=30)

    # #7259: right sport keeps lead over higher-volume namesake club.
    out_7259 = promote_market(
        {
            "query": "panthers",
            "futures": [
                _card(10, "Panthers NHL Stanley Cup winner", volume_24h=10000),
                _card(11, "Panthers NFL Super Bowl winner", volume_24h=900000),
            ],
            "pagination": {"page": 1, "per_page": 25},
        }
    )
    assert [c["id"] for c in out_7259["futures"]] == [10, 11]

    # #8726 & #14459 & #14522: clean outcome-matched, overridden, and contested game
    # lines preserve their exact upstream order inside prioritize_window.
    m_game = SimpleNamespace(
        id=81001, name="Eagles vs. Cowboys", status="open", market_tier=1,
        resolution_date=future_dt, volume_24h=900000, source="kalshi",
    )
    m_season = SimpleNamespace(
        id=81002, name="Eagles win NFC East", status="open", market_tier=1,
        resolution_date=future_dt, volume_24h=50000, source="kalshi",
    )
    m_stem = SimpleNamespace(
        id=81003, name="Eagles win total above ___ ?", status="open", market_tier=1,
        resolution_date=future_dt, volume_24h=500000, source="kalshi",
    )
    # #8726 & #14459 & #14522: non-alias prioritize_window leaves window membership
    # untouched so top-10 slicing cannot drop high-volume contested markets;
    # promote_market cleans consecutive same-(sport, band) cards afterward.
    assert [
        m.id for m in prioritize_window([m_game, m_stem, m_season], [("eagles", None)])
    ] == [81001, 81003, 81002]
    promoted = promote_market(
        {
            "query": "eagles",
            "futures": [
                _card(81001, "Eagles vs. Cowboys", top_outcomes=[{"probability": 0.55}]),
                _card(81003, "Eagles win total above ___ ?", top_outcomes=[{"probability": 0.55}]),
                _card(81002, "Eagles win NFC East", top_outcomes=[{"probability": 0.55}]),
            ],
            "pagination": {"page": 1, "per_page": 25},
        }
    )
    assert [c["id"] for c in promoted["futures"]] == [81001, 81002, 81003]

    # Non-alias dropdown headline stays None so upstream dropdown ordering is untouched.
    assert (
        headline(
            "eagles",
            [{"market_id": 1, "text": "Eagles win NFC East", "status": "open", "market_tier": 1}],
            dropdown=True,
        )
        is None
    )


def test_promote_market_is_idempotent_and_preserves_cache() -> None:
    payload = {
        "query": "openai",
        "futures": [
            _card(1, "OpenAI IPO market cap above ___ ?", tier=1),
            _card(2, "Will OpenAI complete an IPO?", tier=1),
        ],
        "teams": [
            {"id": 10, "name": "Mercyhurst Lakers", "sport_key": "basketball_ncaab"},
            {"id": 11, "name": "Los Angeles Lakers", "sport_key": "basketball_nba"},
        ],
        "pagination": {"page": 1, "per_page": 25},
        "results": [{"id": 99}],
    }
    snap = deepcopy(payload)
    out = promote_market(payload)
    assert payload == snap
    assert promote_market(out) is out
    assert out["results"] is payload["results"]
    assert out["pagination"] is payload["pagination"]


def _bin_market(
    market_id: int,
    name: str,
    sport_cat: str,
    p_yes: float,
    *,
    volume_24h: float = 50_000.0,
    tier: int = 1,
    resolution_date: datetime | None = None,
) -> SimpleNamespace:
    return SimpleNamespace(
        id=market_id,
        name=name,
        status="open",
        market_tier=tier,
        market_type="duel",
        category=sport_cat,
        llm_sport_category=sport_cat,
        sport=SimpleNamespace(key=sport_cat, name=sport_cat),
        resolution_date=resolution_date or (datetime.now(UTC) + timedelta(days=30)),
        volume=volume_24h,
        volume_24h=volume_24h,
        total_volume=volume_24h,
        source="kalshi",
        external_id=f"KXTEST-{market_id}",
        outcomes=[
            SimpleNamespace(id=market_id * 10 + 1, name="Yes", current_probability=p_yes, is_winner=None, resolution_source=None),
            SimpleNamespace(id=market_id * 10 + 2, name="No", current_probability=round(1.0 - p_yes, 6), is_winner=None, resolution_source=None),
        ],
    )


def _card_from_market(m: SimpleNamespace) -> dict:
    return {
        "id": m.id,
        "name": m.name,
        "status": m.status,
        "market_tier": m.market_tier,
        "llm_sport_category": m.llm_sport_category,
        "category": m.category,
        "sport": m.sport.key,
        "resolution_date": m.resolution_date.isoformat(),
        "top_outcomes": [
            {"name": o.name, "probability": o.current_probability} for o in m.outcomes
        ],
    }


def test_alias_queries_preserve_upstream_order_when_second_row_volume_rises() -> None:
    """claude[bot] / Coordinator #16550: alias tie-break keeps upstream order (volume=0)."""
    exp = datetime.now(UTC) + timedelta(days=45)
    for query, first_name, second_name in (
        ("oscars", "Oscars Best Picture winner", "Oscars Best Director winner"),
        ("gta vi", "GTA VI released by June", "GTA VI released by December"),
        ("fed cut", "Fed cut in January", "Fed cut in March"),
    ):
        m1 = _bin_market(1, first_name, "other", 0.50, volume_24h=1_000.0, resolution_date=exp)
        m2 = _bin_market(2, second_name, "other", 0.50, volume_24h=9_000_000.0, resolution_date=exp)
        expanded = [(t, None) for t in query.split()]
        assert [m.id for m in prioritize_window([m1, m2], expanded)] == [1, 2]

        c1 = {**_card_from_market(m1), "volume_24h": 1_000.0, "contributing_sources": ["kalshi"]}
        c2 = {**_card_from_market(m2), "volume_24h": 9_000_000.0, "contributing_sources": ["kalshi"]}
        assert headline(query, [c1, c2]) is c1
        out = promote_market({"query": query, "futures": [c1, c2], "pagination": {"page": 1, "per_page": 25}})
        assert [c["id"] for c in out["futures"]] == [1, 2]


def test_cloud_b_sport_and_contested_precede_blank_cleanup() -> None:
    """Cloud B 8023405216: 6 wrong-sport + 18 contested-vs-decided + 12 same-sport + 72 controls."""
    from app.routes.events import _rerank_search_futures

    exp = datetime.now(UTC) + timedelta(days=30)
    expanded = [("zephyrs", None)]

    # 6 wrong-sport cases: preferred hockey 60/40 with ___ vs football 60/40 clean.
    for rev in (False, True):
        for vol_other in (10_000.0, 50_000.0, 100_000.0):
            pref = _bin_market(1, "Zephyrs win above ___ goals?", "hockey", 0.60, volume_24h=50_000.0, resolution_date=exp)
            other = _bin_market(2, "Zephyrs win the championship?", "football", 0.60, volume_24h=vol_other, resolution_date=exp)
            arr = [other, pref] if rev else [pref, other]
            ranked = _rerank_search_futures(arr, expanded, resolved_sport_category="hockey", raw_query="zephyrs")
            assert ranked[0].id == 1
            cards = [_card_from_market(m) for m in ranked]
            out = promote_market({"query": "zephyrs", "futures": cards, "pagination": {"page": 1, "per_page": 25}})
            assert out["futures"][0]["id"] == 1

    # 18 contested-vs-decided cases: hockey 60/40 with ___ vs hockey in 3 decided bands.
    for p_dec in (0.955, 0.97, 0.99):
        for rev in (False, True):
            for vol_other in (10_000.0, 50_000.0, 100_000.0):
                pref = _bin_market(1, "Zephyrs win above ___ goals?", "hockey", 0.60, volume_24h=50_000.0, resolution_date=exp)
                dec = _bin_market(2, "Zephyrs make the playoffs?", "hockey", p_dec, volume_24h=vol_other, resolution_date=exp)
                arr = [dec, pref] if rev else [pref, dec]
                ranked = _rerank_search_futures(arr, expanded, resolved_sport_category="hockey", raw_query="zephyrs")
                assert ranked[0].id == 1
                cards = [_card_from_market(m) for m in ranked]
                out = promote_market({"query": "zephyrs", "futures": cards, "pagination": {"page": 1, "per_page": 25}})
                assert out["futures"][0]["id"] == 1

    # 12 same-sport contested cases: clean title wins over blank title on promote_market
    # (prioritize_window leaves non-alias windows in exact master order).
    for rev in (False, True):
        for vol_blank in (10_000.0, 50_000.0, 100_000.0):
            blank = _bin_market(1, "Zephyrs win above ___ goals?", "hockey", 0.60, volume_24h=vol_blank, resolution_date=exp)
            clean = _bin_market(2, "Zephyrs win Stanley Cup?", "hockey", 0.60, volume_24h=50_000.0, resolution_date=exp)
            arr = [clean, blank] if rev else [blank, clean]
            ranked = _rerank_search_futures(arr, expanded, resolved_sport_category="hockey", raw_query="zephyrs")
            cards = [_card_from_market(m) for m in ranked]
            out = promote_market({"query": "zephyrs", "futures": cards, "pagination": {"page": 1, "per_page": 25}})
            assert out["futures"][0]["id"] == 2

    # 72 controls: blank on other, both, or neither keeps preferred market first.
    for blank_mode in ("other", "both", "neither"):
        for case_kind in ("football", 0.955, 0.97, 0.99):
            for rev in (False, True):
                for vol_other in (10_000.0, 50_000.0, 100_000.0):
                    p_name = "Zephyrs win above ___ goals?" if blank_mode == "both" else "Zephyrs win the title?"
                    o_name = "Zephyrs win above ___ games?" if blank_mode in ("other", "both") else "Zephyrs win the cup?"
                    pref = _bin_market(1, p_name, "hockey", 0.60, volume_24h=50_000.0, resolution_date=exp)
                    other = _bin_market(
                        2,
                        o_name,
                        "football" if case_kind == "football" else "hockey",
                        0.60 if case_kind == "football" else float(case_kind),
                        volume_24h=vol_other,
                        resolution_date=exp,
                    )
                    arr = [other, pref] if rev else [pref, other]
                    ranked = _rerank_search_futures(arr, expanded, resolved_sport_category="hockey", raw_query="zephyrs")
                    assert ranked[0].id == 1


def test_checker_264_eleven_market_window_keeps_preferred_first() -> None:
    """Checker 8023603209: preferred hockey 60/40 with ___ stays #1 across all 264 cases."""
    from app.routes.events import _rerank_search_futures

    exp = datetime.now(UTC) + timedelta(days=30)
    expanded = [("zephyrs", None)]
    count = 0
    for mode in ("football", 0.955, 0.97, 0.99):
        for comp_rev in (False, True):
            for vol_other in (10_000.0, 50_000.0, 100_000.0):
                for pos in range(11):
                    pref = _bin_market(999, "Zephyrs score above ___ ?", "hockey", 0.60, volume_24h=50_000.0, resolution_date=exp)
                    comps = [
                        _bin_market(
                            100 + i,
                            f"Zephyrs market {i}",
                            "football" if mode == "football" else "hockey",
                            0.60 if mode == "football" else float(mode),
                            volume_24h=vol_other,
                            resolution_date=exp,
                        )
                        for i in range(10)
                    ]
                    if comp_rev:
                        comps.reverse()
                    arr = comps[:pos] + [pref] + comps[pos:]
                    ranked = _rerank_search_futures(arr, expanded, resolved_sport_category="hockey", raw_query="zephyrs")
                    assert [m.id for m in ranked[:10]][0] == 999
                    count += 1
    assert count == 264


def test_cloud_b_36_mixed_eleven_market_lists_retain_top10_and_lead_clean() -> None:
    """Cloud B 8024025992: 36 mixed 11-market layouts x 22 orders retain top 10 and lead clean."""
    from app.routes.events import _rerank_search_futures

    exp = datetime.now(UTC) + timedelta(days=30)
    expanded = [("zephyrs", None)]

    # Build 22 deterministic arrival orders (11 positions for leader x 2 competitor orders).
    layouts = 0
    runs = 0
    for mode in ("football", 0.955, 0.97, 0.99):
        for k_clean_hockey in range(1, 10):
            n_mid = 10 - k_clean_hockey
            leader = _bin_market(
                999, "Zephyrs score above ___ ?", "hockey", 0.60, volume_24h=900_000.0, resolution_date=exp
            )
            mid_comps = [
                _bin_market(
                    200 + i,
                    f"Zephyrs mid market {i}",
                    "football" if mode == "football" else "hockey",
                    0.60 if mode == "football" else float(mode),
                    volume_24h=500_000.0 - i * 1_000.0,
                    resolution_date=exp,
                )
                for i in range(n_mid)
            ]
            clean_hockey = [
                _bin_market(
                    100 + i,
                    f"Zephyrs clean hockey {i}",
                    "hockey",
                    0.60,
                    volume_24h=100_000.0 - i * 1_000.0,
                    resolution_date=exp,
                )
                for i in range(k_clean_hockey)
            ]
            comps_base = mid_comps + clean_hockey
            clean_hockey_ids = {m.id for m in clean_hockey}
            for comp_rev in (False, True):
                comps = list(reversed(comps_base)) if comp_rev else list(comps_base)
                for pos in range(11):
                    arr = comps[:pos] + [leader] + comps[pos:]
                    ranked = _rerank_search_futures(
                        arr, expanded, resolved_sport_category="hockey", raw_query="zephyrs"
                    )
                    # Build exact master baseline (non-alias prioritize_window is identity).
                    expected_top10 = {m.id for m in ranked[:10]}
                    # Verify the highest-volume blank 60/40 hockey market stays inside top 10
                    # and that promote_market preserves exact top-10 membership while leading clean.
                    assert 999 in expected_top10
                    top10_cards = [_card_from_market(m) for m in ranked[:10]]
                    out = promote_market(
                        {"query": "zephyrs", "futures": top10_cards, "pagination": {"page": 1, "per_page": 10}}
                    )
                    assert {c["id"] for c in out["futures"]} == expected_top10
                    assert out["futures"][0]["id"] in clean_hockey_ids
                    runs += 1
            layouts += 1
    assert layouts == 36
    assert runs == 792

    # 4/4 controls with zero clean contested hockey alternatives: blank leader stays #1.
    for mode in ("football", 0.955, 0.97, 0.99):
        leader = _bin_market(
            999, "Zephyrs score above ___ ?", "hockey", 0.60, volume_24h=900_000.0, resolution_date=exp
        )
        comps = [
            _bin_market(
                300 + i,
                f"Zephyrs other {i}",
                "football" if mode == "football" else "hockey",
                0.60 if mode == "football" else float(mode),
                volume_24h=500_000.0 - i * 1_000.0,
                resolution_date=exp,
            )
            for i in range(10)
        ]
        ranked = _rerank_search_futures(
            [leader, *comps], expanded, resolved_sport_category="hockey", raw_query="zephyrs"
        )
        top10_cards = [_card_from_market(m) for m in ranked[:10]]
        out = promote_market(
            {"query": "zephyrs", "futures": top10_cards, "pagination": {"page": 1, "per_page": 10}}
        )
        assert out["futures"][0]["id"] == 999


def test_title_match_stays_first_over_option_only_matches_132() -> None:
    """Coordinator 07:19:50Z / Checker 8024781285: sole blank title match stays #1 over option-only hits."""
    from app.routes.events import _rerank_search_futures

    exp = datetime.now(UTC) + timedelta(days=30)
    expanded = [("zephyrs", None)]
    runs = 0
    for base_vol in (20_000.0, 50_000.0):
        for rel in (0.5, 1.0, 2.0):
            pref_vol = base_vol * rel
            pref = _bin_market(
                999, "Zephyrs win total above ___ ?", "hockey", 0.60,
                tier=2, volume_24h=pref_vol, resolution_date=exp,
            )
            comps_base = []
            for i in range(10):
                m = _bin_market(
                    100 + i, f"NHL Championship Board {i}", "hockey", 0.60,
                    tier=2, volume_24h=base_vol, resolution_date=exp,
                )
                m.outcomes = [
                    SimpleNamespace(id=m.id * 10 + 1, name="Zephyrs", current_probability=0.60, is_winner=None, resolution_source=None),
                    SimpleNamespace(id=m.id * 10 + 2, name="Comets", current_probability=0.40, is_winner=None, resolution_source=None),
                ]
                comps_base.append(m)
            for comp_rev in (False, True):
                comps = list(reversed(comps_base)) if comp_rev else list(comps_base)
                for pos in range(11):
                    arr = comps[:pos] + [pref] + comps[pos:]
                    ranked = _rerank_search_futures(
                        arr, expanded, resolved_sport_category="hockey", raw_query="zephyrs"
                    )
                    assert ranked[0].id == 999
                    cards = [_card_from_market(m) for m in ranked[:10]]
                    out = promote_market(
                        {"query": "zephyrs", "futures": cards, "pagination": {"page": 1, "per_page": 10}}
                    )
                    assert out["futures"][0]["id"] == 999
                    runs += 1
    assert runs == 132

    # Control: clean version without blank also stays #1.
    pref_clean = _bin_market(999, "Zephyrs win total", "hockey", 0.60, tier=2, volume_24h=50_000.0, resolution_date=exp)
    ranked_ctrl = _rerank_search_futures([*comps_base, pref_clean], expanded, resolved_sport_category="hockey", raw_query="zephyrs")
    out_ctrl = promote_market(
        {"query": "zephyrs", "futures": [_card_from_market(m) for m in ranked_ctrl[:10]], "pagination": {"page": 1, "per_page": 10}}
    )
    assert out_ctrl["futures"][0]["id"] == 999


def test_scope_and_league_priority_preserved_through_promote_market() -> None:
    """Cloud B 8024838844 & Checker 07:29:41Z: 30 two-market, 198 scope, 132 bball, 66 cfb, 22 equiv."""
    from app.routes.events import _rerank_search_futures

    exp = datetime.now(UTC) + timedelta(days=30)

    # 1. 198 season/scope eleven-market cases: regular season blank stays #1 vs preseason/division/conference.
    scope_runs = 0
    for scope_word in ("preseason", "division", "conference"):
        for rel in (0.5, 1.0, 2.0):
            pref = _bin_market(
                999, "Zephyrs regular season wins above ___ ?", "basketball", 0.60,
                volume_24h=50_000.0 * rel, resolution_date=exp,
            )
            comps_base = [
                _bin_market(
                    200 + i, f"Zephyrs {scope_word} winner {i}", "basketball", 0.60,
                    volume_24h=50_000.0, resolution_date=exp,
                )
                for i in range(10)
            ]
            for comp_rev in (False, True):
                comps = list(reversed(comps_base)) if comp_rev else list(comps_base)
                for pos in range(11):
                    arr = comps[:pos] + [pref] + comps[pos:]
                    ranked = _rerank_search_futures(
                        arr, [("zephyrs", None)], resolved_sport_category="basketball", raw_query="zephyrs"
                    )
                    assert ranked[0].id == 999
                    cards = [_card_from_market(m) for m in ranked[:10]]
                    out = promote_market(
                        {"query": "zephyrs", "futures": cards, "pagination": {"page": 1, "per_page": 10}}
                    )
                    assert out["futures"][0]["id"] == 999
                    scope_runs += 1
    assert scope_runs == 198

    # 2. 132 basketball league (NBA vs WNBA + Women's Pro Basketball, NCAAB vs WNCAAB) + 66 CFB (NCAAF vs WNCAAF).
    league_cases = [
        ("nba", "NBA", "WNBA", "basketball", "KXWNBA-26"),
        ("ncaab", "NCAAB", "WNCAAB", "basketball", "KXWNCAAB-26"),
        ("ncaaf", "NCAAF", "WNCAAF", "football", "KXWNCAAF-26"),
    ]
    league_runs = 0
    for q_tok, good_lbl, bad_lbl, sport_cat, bad_ticker in league_cases:
        for rel in (0.5, 1.0, 2.0):
            pref = _bin_market(
                999, f"{good_lbl} champion wins above ___ ?", sport_cat, 0.60,
                volume_24h=50_000.0 * rel, resolution_date=exp,
            )
            comps_base = []
            for i in range(10):
                label = "Women's Pro Basketball" if (q_tok == "nba" and i % 2 == 1) else bad_lbl
                cm = _bin_market(
                    300 + i, f"{label} champion {i}", sport_cat, 0.60,
                    volume_24h=50_000.0, resolution_date=exp,
                )
                cm.external_id = f"{bad_ticker}-{i}"
                comps_base.append(cm)
            for comp_rev in (False, True):
                comps = list(reversed(comps_base)) if comp_rev else list(comps_base)
                for pos in range(11):
                    arr = comps[:pos] + [pref] + comps[pos:]
                    ranked = _rerank_search_futures(
                        arr, [(q_tok, None)], resolved_sport_category=sport_cat, raw_query=q_tok
                    )
                    assert ranked[0].id == 999
                    cards = [_card_from_market(m) for m in ranked[:10]]
                    out = promote_market(
                        {"query": q_tok, "futures": cards, "pagination": {"page": 1, "per_page": 10}}
                    )
                    assert out["futures"][0]["id"] == 999
                    league_runs += 1
    assert league_runs == 198

    # 3. 30 two-market comparisons (3 scopes + 2 basketball league pairs) x 2 orders x 3 activity levels.
    two_runs = 0
    for q_tok, pref_name, comp_name, sport_cat in [
        ("zephyrs", "Zephyrs regular season wins above ___ ?", "Zephyrs preseason winner", "basketball"),
        ("zephyrs", "Zephyrs regular season wins above ___ ?", "Zephyrs division winner", "basketball"),
        ("zephyrs", "Zephyrs regular season wins above ___ ?", "Zephyrs conference winner", "basketball"),
        ("nba", "NBA champion wins above ___ ?", "WNBA champion", "basketball"),
        ("ncaab", "NCAAB champion wins above ___ ?", "WNCAAB champion", "basketball"),
    ]:
        for rel in (0.5, 1.0, 2.0):
            pref = _bin_market(999, pref_name, sport_cat, 0.60, volume_24h=50_000.0 * rel, resolution_date=exp)
            comp = _bin_market(200, comp_name, sport_cat, 0.60, volume_24h=50_000.0, resolution_date=exp)
            for arr in ([pref, comp], [comp, pref]):
                ranked = _rerank_search_futures(arr, [(q_tok, None)], resolved_sport_category=sport_cat, raw_query=q_tok)
                assert ranked[0].id == 999
                out = promote_market(
                    {"query": q_tok, "futures": [_card_from_market(m) for m in ranked], "pagination": {"page": 1, "per_page": 10}}
                )
                assert out["futures"][0]["id"] == 999
                two_runs += 1
    assert two_runs == 30

    # 4. 22 equivalent-scope, equivalent-league controls: clean titles still move ahead of leading blank.
    equiv_runs = 0
    pref_blank = _bin_market(999, "NBA regular season wins above ___ ?", "basketball", 0.60, volume_24h=90_000.0, resolution_date=exp)
    equiv_base = [
        _bin_market(400 + i, f"NBA regular season winner {i}", "basketball", 0.60, volume_24h=50_000.0, resolution_date=exp)
        for i in range(10)
    ]
    for comp_rev in (False, True):
        comps = list(reversed(equiv_base)) if comp_rev else list(equiv_base)
        for pos in range(11):
            arr = comps[:pos] + [pref_blank] + comps[pos:]
            ranked = _rerank_search_futures(arr, [("nba", None)], resolved_sport_category="basketball", raw_query="nba")
            out = promote_market(
                {"query": "nba", "futures": [_card_from_market(m) for m in ranked[:10]], "pagination": {"page": 1, "per_page": 10}}
            )
            assert out["futures"][0]["id"] != 999
            equiv_runs += 1
    assert equiv_runs == 22
