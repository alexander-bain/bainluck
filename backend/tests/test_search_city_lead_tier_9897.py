"""#9897 & #13992 (ruling 479: B) — bare-city lead tier helper contracts.

`chicago` on production 2026-09-30: the card (Blackhawks, Bulls, Cubs, Sky, White
Sox) carried the alias `Chicago` on every row and the Bears carried only `Bears`,
so the lead tier was five sports and Jets @ Bears this Sunday sat under Bulls
games in late October.

Why changed for #13992 (ruling 479: B): even with NFL in the lead tier, small-college
live games (`Boston Terriers @ Bryant`, `Chicago State`, `Loyola Chicago`) still beat
a city's upcoming Celtics/Bruins/Blackhawks/Bulls slate inside 48 hours because
`status_order` sorted every live game above every scheduled game. `_city_lead_tier_order_key`
promotes marquee lead-tier games within 48h above non-lead live on bare-city searches
while keeping explicit schools and `texas` unchanged. The route arm is
`tests/integration/test_search_city_lead_tier_pg_9897.py`. These pin the helpers.
"""

from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy.dialects import postgresql

from app.routes.events import (
    _alias_restates_name_prefix,
    _city_lead_tier_order_key,
    _team_card_lead_sport_keys,
)
from app.utils.event_rails import live_scheduled_settled_order


def _team(tid, name, sport_key, aliases, team_rank=0.2):
    return SimpleNamespace(
        id=tid, name=name, slug=None, abbreviation=None, logo_url_small=None,
        current_record=None, sport_key=sport_key, alternate_names=aliases,
        standings_updated_at=None, team_rank=team_rank,
    )


# Production's rows (db-query 2026-09-30), in the window's arrival order: the
# city-aliased rows out-rank the Bears on `ts_rank_cd`.
CHICAGO = [
    _team(576, "Chicago Blackhawks", "icehockey_nhl", ["Blackhawks", "Chicago"]),
    _team(36, "Chicago Bulls", "basketball_nba", ["Bulls", "Chicago"]),
    _team(10714, "Chicago Cubs", "baseball_mlb", ["Cubs", "cubbies", "Chicago"]),
    _team(13467, "Chicago Sky", "basketball_wnba", ["Chicago", "Sky"]),
    _team(10734, "Chicago White Sox", "baseball_mlb", ["White Sox", "Chicago"]),
    _team(16, "Chicago Fire", "soccer_usa_mls", ["Chicago", "Chicago Fire FC"]),
    _team(561, "Chicago Bears", "americanfootball_nfl", ["Bears"], 0.1),
]

LOS_ANGELES = [
    _team(64, "Los Angeles Kings", "icehockey_nhl",
          ["Los Angeles Kings", "Los Angeles", "Kings"]),
    _team(10712, "Los Angeles Angels", "baseball_mlb", ["Los Angeles", "Angels", "halos"]),
    _team(10707, "Los Angeles Dodgers", "baseball_mlb", ["Los Angeles", "Dodgers"]),
    _team(49, "Los Angeles Lakers", "basketball_nba", ["Los Angeles", "Lakers"]),
    _team(537, "Los Angeles Clippers", "basketball_nba",
          ["LA", "Clippers", "LA Clippers", "Los Angeles C"]),
    _team(544, "Los Angeles Rams", "americanfootball_nfl", ["Rams"], 0.1),
    _team(556, "Los Angeles Chargers", "americanfootball_nfl", ["Chargers"], 0.1),
]


@pytest.mark.parametrize("rows,query", [(CHICAGO, "chicago"), (LOS_ANGELES, "los angeles")])
def test_a_city_query_no_longer_sinks_the_nfl_club(rows, query):
    """NFL joins the lead tier, or every club ties and the key disarms (None —
    the games list is then time-ordered). Either way no Bears/Rams game sorts
    under a basketball game because of the key."""
    keys = _team_card_lead_sport_keys(rows, query)
    assert keys is None or "americanfootball_nfl" in keys, keys


def test_a_less_prominent_club_still_sinks_under_a_city():
    """Still a key, not a disarm: MLS (and the teamless Nueva Chicago) sort after
    the prominent leagues' games, as before."""
    keys = _team_card_lead_sport_keys(CHICAGO, "chicago")
    assert "soccer_usa_mls" not in keys


# #9941 moved the card too: a bare city now cards one club per major league,
# NFL included. Its pins (and the strawman this file used to hold as
# `test_the_card_does_not_move`) are `tests/test_search_city_teams_card_9941.py`.


def test_a_nickname_query_keeps_its_one_club():
    """`bulls` names the Bulls; nothing about a city alias reaches it."""
    assert _team_card_lead_sport_keys(CHICAGO, "bulls") == frozenset({"basketball_nba"})


def test_a_school_named_like_its_state_still_leads_alone():
    """`texas`: the Rangers lead (MLB is prominent, NCAAF is not), so the key the
    #9040 fix reads is still the Rangers' sport."""
    rows = [
        _team(10742, "Texas Rangers", "baseball_mlb", ["Rangers", "Texas"]),
        _team(834, "Texas Longhorns", "americanfootball_ncaaf", ["Longhorns", "Texas"]),
        _team(14125, "Texas Tech Red Raiders", "americanfootball_ncaaf", ["Red Raiders"]),
    ]
    assert _team_card_lead_sport_keys(rows, "texas") == frozenset({"baseball_mlb"})


@pytest.mark.parametrize("alias,name,expected", [
    ("Chicago", "Chicago Bulls", True),
    ("Los Angeles", "Los Angeles Kings", True),
    ("new york", "New York Knicks", True),
    ("Bulls", "Chicago Bulls", False),            # a nickname is a suffix
    ("Los Angeles Kings", "Los Angeles Kings", False),  # the name itself
    ("Los Angeles C", "Los Angeles Clippers", False),   # not whole words
    ("Chicago Fire FC", "Chicago Fire", False),   # longer than the name
    ("LA", "Los Angeles Clippers", False),
    ("", "Chicago Bulls", False),
])
def test_what_counts_as_restating_the_name(alias, name, expected):
    assert _alias_restates_name_prefix(alias, name) is expected


BOSTON_WITH_SCHOOLS = [
    _team(1, "Boston Celtics", "basketball_nba", ["Celtics", "Boston"]),
    _team(2, "Boston Bruins", "icehockey_nhl", ["Bruins", "Boston"]),
    _team(3, "Boston Red Sox", "baseball_mlb", ["Red Sox", "Boston"]),
    _team(4, "Boston College Eagles", "americanfootball_ncaaf", ["Boston College"]),
    _team(5, "Boston University Terriers", "basketball_wncaab", ["Boston", "Boston U"]),
]

BOSTON_PRO_ONLY = BOSTON_WITH_SCHOOLS[:3]

TEXAS_ROWS = [
    _team(10742, "Texas Rangers", "baseball_mlb", ["Rangers", "Texas"]),
    _team(834, "Texas Longhorns", "americanfootball_ncaaf", ["Longhorns", "Texas"]),
    _team(14125, "Texas Tech Red Raiders", "americanfootball_ncaaf", ["Red Raiders"]),
]

GIANTS_ROWS = [
    _team(200, "New York Giants", "americanfootball_nfl", ["Giants", "NY Giants"]),
    _team(201, "San Francisco Giants", "baseball_mlb", ["Giants", "SF Giants"]),
]

TWO_SCHOOLS_NO_PRO_ROWS = [
    _team(300, "Albany Great Danes", "basketball_ncaab", ["Great Danes", "Albany"]),
    _team(301, "Albany State Golden Rams", "basketball_wncaab", ["Golden Rams", "Albany"]),
]

CHICAGO_WITH_SCHOOLS = [
    *CHICAGO,
    _team(900, "Chicago State Cougars", "basketball_wncaab", ["Chicago State"]),
    _team(901, "Loyola Chicago Ramblers", "basketball_wncaab", ["Loyola Chicago"]),
]


def _compile_pg(expr) -> str:
    return str(
        expr.compile(
            dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}
        )
    )


@pytest.mark.parametrize(
    "rows,query,expected_sports",
    [
        (BOSTON_WITH_SCHOOLS, "boston", ("baseball_mlb", "basketball_nba", "icehockey_nhl")),
        # Even if no small-college row appears in the early `teams` window,
        # bare city searches must still arm the 48h major-league tier.
        (BOSTON_PRO_ONLY, "boston", ("baseball_mlb", "basketball_nba", "icehockey_nhl")),
        (CHICAGO_WITH_SCHOOLS, "chicago", ("americanfootball_nfl", "baseball_mlb", "basketball_nba", "basketball_wnba", "icehockey_nhl")),
        (LOS_ANGELES, "los angeles", ("americanfootball_nfl", "baseball_mlb", "basketball_nba", "icehockey_nhl")),
    ],
)
def test_city_lead_48h_key_arms_for_bare_cities(rows, query, expected_sports):
    """Ruling 483: A (#13992): bare city queries arm the 4-bucket 48h CASE with CFB/MBB live in group 0."""
    fixed_now = datetime(2025, 1, 15, 21, 0, tzinfo=timezone.utc)
    expr = _city_lead_tier_order_key(
        rows, query, live_scheduled_settled_order(fixed_now), fixed_now
    )
    assert expr is not None
    sql = _compile_pg(expr)
    for sport_key in (*expected_sports, "americanfootball_ncaaf", "basketball_ncaab"):
        assert sport_key in sql, sql
    assert "2025-01-17 21:00:00" in sql
    for bucket in ("THEN 0", "THEN 1", "THEN 2", "ELSE 3"):
        assert bucket in sql, sql
    assert "THEN 3" not in sql and "ELSE 4" not in sql


@pytest.mark.parametrize(
    "rows,query",
    [
        (BOSTON_WITH_SCHOOLS, "boston college"),
        (BOSTON_WITH_SCHOOLS, "boston university"),
        (CHICAGO_WITH_SCHOOLS, "chicago state"),
        (CHICAGO_WITH_SCHOOLS, "bulls"),
        (TEXAS_ROWS, "texas"),
        (GIANTS_ROWS, "giants"),
        (TWO_SCHOOLS_NO_PRO_ROWS, "albany"),
        (BOSTON_WITH_SCHOOLS, "bos"),
    ],
)
def test_city_lead_48h_key_disarms_for_schools_clubs_and_texas(rows, query):
    """Explicit schools, two-school towns without major-league clubs (C8), single
    clubs, shared nicknames, partial tokens, and `texas` (#9897) keep today's
    status-first ordering untouched (`None`)."""
    fixed_now = datetime(2025, 1, 15, 21, 0, tzinfo=timezone.utc)
    expr = _city_lead_tier_order_key(
        rows, query, live_scheduled_settled_order(fixed_now), fixed_now
    )
    assert expr is None, (query, expr)
