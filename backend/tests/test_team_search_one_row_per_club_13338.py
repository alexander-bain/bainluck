"""#13338: team search lists a club once, not once more for every cup it plays in."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.routes import user as user_route
from app.utils import team_search_dedupe

EPL = "soccer_epl"
CHAMPIONSHIP = "soccer_efl_champ"
EFL_CUP = "soccer_england_efl_cup"
FA_CUP = "soccer_fa_cup"
LA_LIGA = "soccer_spain_la_liga"
COPA_DEL_REY = "soccer_spain_copa_del_rey"
LIGUE_1 = "soccer_france_ligue_one"
BUNDESLIGA = "soccer_germany_bundesliga"
MLS = "soccer_usa_mls"
LEAGUES_CUP = "soccer_concacaf_leagues_cup"
UCL = "soccer_uefa_champs_league"
UCL_WOMEN = "soccer_uefa_champs_league_women"
EUROPA = "soccer_uefa_europa_league"
FRIENDLIES = "soccer_club_friendlies"


def _row(team_id, name, sport_key, espn_id=None):
    team = SimpleNamespace(
        id=team_id,
        sport_id=1,
        name=name,
        abbreviation=None,
        location=None,
        logo_url=f"https://example.com/{team_id}.png",
        logo_url_small=None,
        espn_id=espn_id,
    )
    return (team, sport_key, sport_key)


async def _search(rows, q):
    answer = MagicMock()
    answer.all.return_value = rows
    db = AsyncMock()
    db.execute.return_value = answer
    aliases = MagicMock(prefix=lambda _w: set(), exact=lambda _ws: set())
    with (
        patch.object(user_route, "onboarding_venue_aliases", return_value=aliases),
        patch.object(
            user_route, "_fold_onboarding_season_clubs", AsyncMock(return_value=rows)
        ),
        patch.object(
            user_route, "_verified_onboarding_clubs", AsyncMock(return_value=rows)
        ),
    ):
        return await user_route.search_teams(q=q, db=db)


def _shown(results):
    return [(row.id, row.name, row.sport_key) for row in results]


@pytest.mark.asyncio
async def test_a_club_with_cup_rows_is_one_result_and_its_neighbour_stays():
    """The three clubs named on the issue, each with cup rows that carry no ESPN id."""
    rows = [
        _row(10, "Manchester City", EPL, "382"),
        _row(20, "Manchester United", EPL, "360"),
        _row(11, "Manchester City", EFL_CUP),
        _row(12, "Manchester City", FA_CUP),
        _row(21, "Manchester United", FA_CUP),
        _row(13, "Manchester City", UCL),
    ]
    results = await _search(rows, "Manchester")
    assert _shown(results) == [
        (10, "Manchester City", EPL),
        (20, "Manchester United", EPL),
    ]
    # One line in the app as well: it opens `sports` into a line per entry.
    assert [row.sports for row in results] == [[], []]


@pytest.mark.asyncio
async def test_without_the_fold_each_cup_is_its_own_result():
    """The control: the same rows list one club four times when the rule is off."""
    rows = [
        _row(10, "Arsenal", EPL, "359"),
        _row(11, "Arsenal", EFL_CUP),
        _row(12, "Arsenal", FA_CUP),
        _row(13, "Arsenal", UCL),
    ]
    with patch.object(
        user_route, "fold_club_cup_rows", lambda clubs, **_kwargs: list(clubs)
    ):
        assert len(await _search(rows, "Arsenal")) == 4
    assert _shown(await _search(rows, "Arsenal")) == [(10, "Arsenal", EPL)]


@pytest.mark.asyncio
async def test_rows_that_share_an_espn_id_keep_their_listed_competitions():
    """That grouping was already one result; this rule does not touch it."""
    rows = [
        _row(10, "Real Madrid", LA_LIGA, "86"),
        _row(11, "Real Madrid", UCL, "86"),
        _row(12, "Real Madrid", COPA_DEL_REY, "86"),
        _row(13, "Real Madrid", UCL_WOMEN, "22758"),
    ]
    results = await _search(rows, "Real Madrid")
    assert _shown(results) == [
        (10, "Real Madrid", LA_LIGA),
        (13, "Real Madrid (Women)", UCL_WOMEN),
    ]
    assert [variant.id for variant in results[0].sports] == [10, 11, 12]


@pytest.mark.asyncio
async def test_the_league_row_leads_when_a_cup_row_was_ranked_above_it():
    """Search ranks a row with an ESPN id first. A follow must save the league row."""
    rows = [
        _row(12, "Newcastle United", FA_CUP, "361"),
        _row(30, "Newcastle Jets", "soccer_australia_aleague"),
        _row(10, "Newcastle United", EPL),
        _row(11, "Newcastle United", EFL_CUP),
    ]
    assert _shown(await _search(rows, "Newcastle")) == [
        (10, "Newcastle United", EPL),
        (30, "Newcastle Jets", "soccer_australia_aleague"),
    ]


def _fold(*rows):
    kept = team_search_dedupe.fold_club_cup_rows(
        rows,
        get_name=lambda item: item[0].name,
        get_sport_key=lambda item: item[1],
        get_espn_id=lambda item: item[0].espn_id,
    )
    return [item[0].id for item in kept]


@pytest.mark.parametrize(
    "league, cup",
    [
        (_row(1, "Brentford", EPL, "337"), _row(2, "Brentford", EFL_CUP)),
        (_row(1, "Wrexham", CHAMPIONSHIP), _row(2, "Wrexham", FA_CUP)),
        (_row(1, "Atlético Madrid", LA_LIGA, "1068"), _row(2, "Atletico Madrid", COPA_DEL_REY)),
        (_row(1, "Atlético Madrid", LA_LIGA, "1068"), _row(2, "Atletico Madrid", UCL, "1068")),
        (_row(1, "Lazio", "soccer_italy_serie_a"), _row(2, "Lazio", "soccer_italy_coppa_italia", "112")),
        (_row(1, "Freiburg", BUNDESLIGA), _row(2, "Freiburg", "soccer_germany_dfb_pokal")),
        (_row(1, "Nice", LIGUE_1), _row(2, "Nice", EUROPA)),
        (_row(1, "Seattle Sounders FC", MLS), _row(2, "Seattle Sounders FC", LEAGUES_CUP)),
        (_row(1, "Toluca", "soccer_mexico_ligamx"), _row(2, "Toluca", LEAGUES_CUP)),
    ],
)
def test_one_club_in_its_league_and_a_cup_is_one_row(league, cup):
    assert _fold(league, cup) == [1]


@pytest.mark.parametrize(
    "why, rows",
    [
        ("a longer name is another club", [_row(1, "Lille", LIGUE_1), _row(2, "Lillestrom", EUROPA)]),
        ("two Paris clubs", [_row(1, "Paris FC", LIGUE_1), _row(2, "Paris Saint-Germain", UCL)]),
        ("a youth side", [_row(1, "Tottenham Hotspur", EPL), _row(2, "Tottenham Hotspur U21", EFL_CUP)]),
        ("a development side in the trophy", [_row(1, "Arsenal", EPL), _row(2, "Arsenal", "soccer_england_efl_trophy")]),
        ("the women's team", [_row(1, "Arsenal", EPL, "359"), _row(2, "Arsenal", UCL_WOMEN)]),
        ("another country's cup", [_row(1, "Arsenal", EPL), _row(2, "Arsenal", COPA_DEL_REY)]),
        ("two different ESPN ids", [_row(1, "Rovers", EPL, "1"), _row(2, "Rovers", FA_CUP, "2")]),
        (
            "cups that name two clubs and a league row that names neither",
            [_row(1, "Rovers", EPL), _row(2, "Rovers", FA_CUP, "1"), _row(3, "Rovers", EFL_CUP, "2")],
        ),
        (
            "two divisions with no proof they are one club",
            [_row(1, "Rovers", EPL, "1"), _row(2, "Rovers", CHAMPIONSHIP), _row(3, "Rovers", FA_CUP)],
        ),
        (
            "a European cup when two countries list the name",
            [_row(1, "Rovers", EPL), _row(2, "Rovers", BUNDESLIGA), _row(3, "Rovers", UCL)],
        ),
        (
            "a European cup when an unlisted league has the name too",
            [_row(1, "Nacional", LA_LIGA), _row(2, "Nacional", "soccer_portugal_primeira_liga"), _row(3, "Nacional", EUROPA)],
        ),
        ("a cup with no league row to stand for it", [_row(1, "Rovers", FA_CUP), _row(2, "Rovers", EFL_CUP)]),
        ("another sport", [_row(1, "Rangers", "icehockey_nhl"), _row(2, "Rangers", EUROPA)]),
    ],
)
def test_anything_less_certain_keeps_its_own_line(why, rows):
    assert _fold(*rows) == [item[0].id for item in rows], why


def test_a_domestic_cup_still_folds_when_another_country_has_the_name():
    rows = [
        _row(1, "Rovers", EPL),
        _row(2, "Rovers", BUNDESLIGA),
        _row(3, "Rovers", FA_CUP),
        _row(4, "Rovers", UCL),
    ]
    assert _fold(*rows) == [1, 2, 4]


def test_two_divisions_that_share_an_espn_id_are_one_club_for_its_cup():
    rows = [
        _row(1, "Rovers", EPL, "9"),
        _row(2, "Rovers", CHAMPIONSHIP, "9"),
        _row(3, "Rovers", FA_CUP),
    ]
    assert _fold(*rows) == [1, 2]


def test_a_friendly_says_nothing_about_the_country():
    rows = [
        _row(1, "Arsenal", EPL, "359"),
        _row(2, "Arsenal", FRIENDLIES, "359"),
        _row(3, "Arsenal", UCL),
    ]
    assert _fold(*rows) == [1, 2]


def test_the_cold_search_the_hosted_check_pins_is_unchanged():
    """Wrong-league copies seen before the league check is built stay listed."""
    rows = [
        _row(1040, "Tottenham Hotspur", EPL, "367"),
        _row(1041, "Tottenham Hotspur", UCL, "367"),
        _row(1093, "Tottenham Hotspur", BUNDESLIGA),
        _row(1095, "Tottenham Hotspur", MLS),
    ]
    assert _fold(*rows) == [1040, 1041, 1093, 1095]
