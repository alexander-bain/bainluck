"""#14100: a category level a person set is there on the next visit, and after the next change.

The website reads every level, changes one and sends them all back. A level the server
stored but did not serve read "Not set" and was gone after the next change.
"""

from __future__ import annotations

import pytest
from sqlalchemy import select

from app.models.models import User, UserPreference
from app.routes.user import (
    OnboardingRequest,
    UpdateSportAffinitiesRequest,
    get_preferences,
    submit_onboarding,
    update_sport_affinities,
)
from app.utils.personalization import PersonalizationContext, is_sport_hidden
from tests.test_onboarding_additive_13779 import _make_session

#: The rows of the website's Preferences page (frontend/app/preferences/page.tsx).
ROWS = (
    "nfl",
    "college_football",
    "nba",
    "college_basketball",
    "baseball",
    "hockey",
    "soccer",
    "golf",
    "tennis",
    "mma",
    "boxing",
    "motorsports",
    "cricket",
    "rugby",
    "esports",
    "lacrosse",
    "politics",
    "entertainment",
    "economics",
    "tech",
    "weather",
    "geopolitics",
    "culture",
    "chess",
)
HIDE, LESS, NORMAL, MORE = -1.0, 0.1, 0.3, 1.0


class _Reader:
    def __init__(self) -> None:
        self.sync, self.db = _make_session()
        self.user = self.sync.get(User, 1)

    async def levels(self) -> dict[str, float]:
        return (await get_preferences(user=self.user, db=self.db)).sport_affinities

    async def tap(self, row: str, level: float) -> None:
        """What the page does: every level it was served, with one changed."""
        sent = {**await self.levels(), row: level}
        await update_sport_affinities(
            body=UpdateSportAffinitiesRequest(sport_affinities=sent),
            user=self.user,
            db=self.db,
        )
        await self.db.commit()

    def stored(self) -> dict[str, float]:
        return self.sync.execute(
            select(UserPreference.sport_affinities).where(UserPreference.user_id == 1)
        ).scalar_one()


@pytest.mark.asyncio
@pytest.mark.parametrize("row", ROWS)
async def test_a_set_level_is_served_back_and_survives_the_next_change(row):
    reader = _Reader()
    await reader.tap(row, HIDE)
    assert (await reader.levels())[row] == HIDE

    other = "politics" if row != "politics" else "nba"
    await reader.tap(other, MORE)
    levels = await reader.levels()
    assert (levels[row], levels[other]) == (HIDE, MORE)

    await reader.tap(row, LESS)
    assert (await reader.levels())[row] == LESS


@pytest.mark.asyncio
async def test_tours_set_apart_are_not_folded_into_one_golf_level():
    """The checklist can like one tour. Golf then has no single level, and a change to
    another row leaves the tours as they are."""
    reader = _Reader()
    for tour, level in (
        ("golf_pga", MORE),
        ("golf_dp_world", NORMAL),
        ("golf_lpga", NORMAL),
        ("golf_liv", HIDE),
    ):
        await reader.tap(tour, level)
    await reader.tap("tennis", MORE)
    levels = await reader.levels()
    assert "golf" not in levels
    assert (levels["golf_pga"], levels["golf_liv"]) == (MORE, HIDE)

    await reader.tap("golf", LESS)
    levels = await reader.levels()
    assert {levels[key] for key in levels if key.startswith("golf")} == {LESS}


@pytest.mark.asyncio
async def test_a_level_the_page_has_no_name_for_is_not_erased():
    """A thumb on a card stores its own category name. No client is told about it."""
    reader = _Reader()
    await reader.tap("olympics", MORE)
    assert "olympics" not in await reader.levels()
    await reader.tap("nba", LESS)
    assert reader.stored()["olympics"] == MORE

    await submit_onboarding(
        body=OnboardingRequest(sport_affinities=await reader.levels(), replace=True),
        user=reader.user,
        db=reader.db,
    )
    assert reader.stored()["olympics"] == MORE
    assert (await reader.levels())["nba"] == LESS


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("row", "league"),
    [("motorsports", "motorsport_f1"), ("lacrosse", "lacrosse_pll")],
)
async def test_hide_reaches_the_games_of_that_sport(row, league):
    reader = _Reader()
    await reader.tap(row, HIDE)
    hidden = PersonalizationContext(
        sport_affinities=reader.stored(), is_authenticated=True
    )
    assert is_sport_hidden(hidden, sport_key=league)
    assert is_sport_hidden(hidden, sport_category=row)
    assert not is_sport_hidden(hidden, sport_key="basketball_nba")
