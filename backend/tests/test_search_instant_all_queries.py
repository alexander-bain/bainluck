"""Tests for generalized all-query Search and typeahead relevance ranking (#14073)."""

from copy import deepcopy
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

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
    contributing_sources: list[str] | None = None,
    resolution_date: str | None = None,
) -> dict:
    return {
        "id": market_id,
        "name": name,
        "status": "open",
        "market_tier": tier,
        "volume_24h": volume_24h,
        "top_outcomes": top_outcomes or [],
        "contributing_sources": contributing_sources or ["kalshi"],
        "resolution_date": resolution_date or _future_iso(),
    }


def test_trump_ranks_title_owned_markets_above_outcome_passenger() -> None:
    nobel = _card(
        1,
        "Nobel Peace Prize Winner",
        tier=1,
        volume_24h=500000,
        top_outcomes=[{"name": "Donald Trump"}, {"name": "Greta Thunberg"}],
    )
    out_pres = _card(
        2,
        "Donald Trump out as President?",
        tier=2,
        volume_24h=120000,
    )
    impeach = _card(
        3,
        "Will the House impeach Trump?",
        tier=None,
        volume_24h=90000,
    )
    payload = {
        "query": "trump",
        "futures": [nobel, impeach, out_pres],
        "pagination": {"page": 1, "per_page": 25},
    }
    out = promote_market(payload)
    assert [c["id"] for c in out["futures"]] == [2, 3, 1]
    assert headline("trump", [nobel, impeach, out_pres]) is out_pres


def test_openai_demotes_template_stems_below_clean_markets() -> None:
    stem_by = _card(1, "OpenAI IPO by...?", tier=1, volume_24h=400000)
    stem_blank = _card(
        2, "OpenAI IPO closing market cap above ___ ?", tier=1, volume_24h=350000
    )
    clean_val = _card(3, "What will OpenAI's IPO valuation be?", tier=2, volume_24h=90000)
    clean_ipo = _card(4, "Will OpenAI complete an IPO?", tier=1, volume_24h=150000)

    out = promote_market(
        {
            "query": "openai",
            "futures": [stem_by, stem_blank, clean_val, clean_ipo],
            "pagination": {"page": 1, "per_page": 25},
        }
    )
    assert [c["id"] for c in out["futures"][:2]] == [4, 3]
    assert {c["id"] for c in out["futures"][2:]} == {1, 2}


def test_fed_rate_handles_synonyms_and_demotes_by_ellipsis() -> None:
    stem = _card(1, "Fed rate cut by...?", tier=1, volume_24h=250000)
    clean = _card(
        2,
        "Federal Reserve interest rate decision",
        tier=1,
        volume_24h=120000,
    )
    out = promote_market(
        {
            "query": "fed rate",
            "futures": [stem, clean],
            "pagination": {"page": 1, "per_page": 25},
        }
    )
    assert out["futures"][0] is clean
    assert out["futures"][1] is stem


def test_lakers_filters_college_namesakes_and_demotes_single_game_futures() -> None:
    teams = [
        {"id": 10, "name": "Mercyhurst Lakers", "sport_key": "basketball_ncaab"},
        {"id": 11, "name": "Los Angeles Lakers", "sport_key": "basketball_nba"},
        {"id": 12, "name": "Wright State-Lake Lakers", "sport_key": "basketball_ncaab"},
    ]
    game_nuggets = _card(1, "Nuggets vs. Lakers", tier=1, volume_24h=300000)
    game_sixers = _card(2, "76ers vs. Lakers", tier=1, volume_24h=200000)
    playoffs = _card(3, "Los Angeles Lakers make Playoffs", tier=2, volume_24h=80000)
    champ = _card(
        4,
        "NBA Champion",
        tier=1,
        volume_24h=150000,
        top_outcomes=[{"name": "Los Angeles Lakers"}],
    )
    out = promote_market(
        {
            "query": "lakers",
            "teams": teams,
            "futures": [game_nuggets, game_sixers, champ, playoffs],
            "pagination": {"page": 1, "per_page": 25},
        }
    )
    assert [t["name"] for t in out["teams"]] == ["Los Angeles Lakers"]
    assert [c["id"] for c in out["futures"][:2]] == [3, 4]
    assert [c["id"] for c in out["futures"][2:]] == [1, 2]

    # Typing the full college name keeps the college team intact.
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


def test_stanford_demotes_spread_game_line_and_dropdown_skips_game_only() -> None:
    spread = _card(1, "Stanford vs Oregon St.: Spread", tier=1, volume_24h=50000)
    tourney = _card(2, "Stanford March Madness winner", tier=2, volume_24h=10000)
    out = promote_market(
        {
            "query": "stanford",
            "futures": [spread, tourney],
            "pagination": {"page": 1, "per_page": 25},
        }
    )
    assert out["futures"][0] is tourney
    assert (
        headline(
            "stanford",
            [
                {
                    "market_id": 1,
                    "text": "Stanford vs Oregon St.: Spread",
                    "status": "open",
                    "market_tier": 1,
                }
            ],
            dropdown=True,
        )
        is None
    )


def test_prioritize_window_reorders_without_lazy_loading() -> None:
    future_dt = datetime.now(UTC) + timedelta(days=45)
    m_nobel = SimpleNamespace(
        id=1,
        name="Nobel Peace Prize Winner",
        status="open",
        market_tier=1,
        resolution_date=future_dt,
        volume_24h=500000,
        source="polymarket",
        outcomes=[SimpleNamespace(name="Donald Trump")],
    )
    m_trump = SimpleNamespace(
        id=2,
        name="Donald Trump approval rating above 45%?",
        status="open",
        market_tier=2,
        resolution_date=future_dt,
        volume_24h=100000,
        source="kalshi",
        outcomes=[SimpleNamespace(name="Yes"), SimpleNamespace(name="No")],
    )
    m_stem = SimpleNamespace(
        id=3,
        name="Trump pardon by...?",
        status="open",
        market_tier=1,
        resolution_date=future_dt,
        volume_24h=200000,
        source="kalshi",
        outcomes=[SimpleNamespace(name="Yes")],
    )
    ordered = prioritize_window([m_nobel, m_stem, m_trump], [("trump", None)])
    assert [m.id for m in ordered] == [2, 1, 3]


def test_promote_market_is_idempotent_and_preserves_cache() -> None:
    payload = {
        "query": "openai",
        "futures": [
            _card(1, "OpenAI IPO by...?", tier=1),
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
