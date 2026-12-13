"""#14218 — Follow search returns one league-keyed row per women's team while keeping men's and women's separate."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.routes import events as events_route
from app.routes import user as user_route
from app.utils.team_search_dedupe import dedupe_generic_womens_team_rows


def _team_row(
    team_id: int,
    name: str,
    sport_key: str,
    *,
    logo_url: str | None = None,
    espn_id: str | None = None,
    sport_id: int = 1,
):
    return SimpleNamespace(
        id=team_id,
        sport_id=sport_id,
        name=name,
        slug=f"{name.lower().replace(' ', '-')}-{team_id}",
        abbreviation="BNR",
        location="Bainbridge",
        logo_url=logo_url,
        logo_url_small=logo_url,
        espn_id=espn_id,
        current_record=None,
        sport_key=sport_key,
        alternate_names=[],
    )


def test_dedupe_drops_generic_other_womens_duplicate_when_league_logo_row_exists():
    league_row = _team_row(
        9001,
        "Bainbridge Owls",
        "basketball_wncaab",
        logo_url="https://example.com/owls.png",
        espn_id="9001",
    )
    generic_row = _team_row(
        9002,
        "Bainbridge Owls (W)",
        "basketball_other",
        logo_url=None,
    )
    cards = [
        card
        for _k, card in events_route._team_card_keyed(
            [generic_row, league_row], "Bainbridge"
        )
    ]
    assert [c["id"] for c in cards] == [9001]
    assert cards[0]["sport_key"] == "basketball_wncaab"
    assert cards[0]["logo"] == "https://example.com/owls.png"


def test_dedupe_preserves_orphan_generic_womens_row_without_league_row():
    generic_only = _team_row(
        9003,
        "Solo Harbor Club (W)",
        "basketball_other",
        logo_url=None,
    )
    kept = dedupe_generic_womens_team_rows(
        [generic_only],
        get_name=lambda r: r.name,
        get_sport_key=lambda r: r.sport_key,
        get_logo=lambda r: r.logo_url_small or r.logo_url,
    )
    assert [r.id for r in kept] == [9003]


@pytest.mark.asyncio
async def test_follow_search_keeps_mens_and_womens_rows_while_dropping_other_duplicate():
    mens_team = _team_row(
        9101,
        "Bainbridge Owls",
        "basketball_ncaab",
        logo_url="https://example.com/owls-m.png",
        espn_id="m-9101",
        sport_id=10,
    )
    womens_team = _team_row(
        9102,
        "Bainbridge Owls",
        "basketball_wncaab",
        logo_url="https://example.com/owls-w.png",
        espn_id="w-9102",
        sport_id=11,
    )
    generic_womens = _team_row(
        9103,
        "Bainbridge Owls (W)",
        "basketball_other",
        logo_url=None,
        espn_id=None,
        sport_id=12,
    )
    fake_rows = [
        (mens_team, "basketball_ncaab", "NCAAB"),
        (womens_team, "basketball_wncaab", "WNCAAB"),
        (generic_womens, "basketball_other", "Basketball"),
    ]
    mock_result = MagicMock()
    mock_result.all.return_value = fake_rows
    mock_db = AsyncMock()
    mock_db.execute.return_value = mock_result

    with (
        patch.object(user_route, "onboarding_venue_aliases", return_value=MagicMock(prefix=lambda _w: set(), exact=lambda _ws: set())),
        patch.object(user_route, "_fold_onboarding_season_clubs", AsyncMock(return_value=fake_rows)),
        patch.object(user_route, "_verified_onboarding_clubs", AsyncMock(return_value=fake_rows)),
    ):
        results = await user_route.search_teams(q="Bainbridge", db=mock_db)

    assert [(r.id, r.sport_key) for r in results] == [
        (9101, "basketball_ncaab"),
        (9102, "basketball_wncaab"),
    ]
