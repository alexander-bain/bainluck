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
    clean = _card(2, "Federal Reserve interest rate decision", tier=1, volume_24h=120000)
    out = promote_market(
        {
            "query": "fed rate",
            "futures": [stem, clean],
            "pagination": {"page": 1, "per_page": 25},
        }
    )
    assert [c["id"] for c in out["futures"]] == [2, 1]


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
    assert [
        m.id for m in prioritize_window([m_game, m_stem, m_season], [("eagles", None)])
    ] == [81001, 81002, 81003]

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
