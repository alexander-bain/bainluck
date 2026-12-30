"""Guard: the live list serves one card for a game two venues spell differently (#11400).

THE REPORT. The integrator read `GET /api/events/live` on production twice in the
first three quarters of an hour of a Copa Sudamericana game, Montevideo City
Torque against Atlético Mineiro, and both reads listed the game twice. Both rows
were `live` and both held the same 22:00Z kickoff:

    15329611  Clube Atlético Mineiro   external_id 040b0ac2…   live, 0-0
    15327041  CA Mineiro               Polymarket, no id       live, no score

The game's own page already read the two rows as one game (its fold revision
named both ids). The list did not. When the report was written this route served
every `live` row exactly as stored, so the Polymarket row drew a second, blank
live card beside the real one.

WHAT MASTER DOES, AND WHY THIS FILE CHANGES NO PRODUCT CODE. The route now sends
its page through the shared game read (#13508) and asks it for the in-page fold.
The fold's soccer name rule already reads the two spellings as one club: `CA` is
a club-form word, so `CA Mineiro` reduces to `mineiro`, which is a subset of
`clube atletico mineiro`. No change was ever tied to the report, and no test put
these two spellings on the live list, so a later check from outside could not
tell whether the blank row was still served. This file puts them there. It
passes on master as it stands.

WHAT THE REPORT DOES NOT SAY, and how the rows below treat it:

* which side is at home: both orientations run, the same one on both rows,
  because the fold keeps home to home in soccer;
* which league key the Polymarket row is filed under: the competition's own key
  and the `soccer_other` catch-all both run;
* how each row spells the opponent: the one spelling the report prints is used
  on both rows. A row that spelled Torque some way the name rule cannot reach
  is not covered here;
* the Polymarket reading: 0.31 is a stand-in. Only its arrival on the served
  card is checked, never the number.

The kickoff is the reported minute moved to 2020, so no date in this file is
near any clock.

REAL `Event` ROWS, NOT MOCKS, as in `test_events_list_twin_fold_4100.py`. The
route formats whole rows, and an auto-attribute mock would hand the blank row a
score and an id it does not have, which are the first things the fold elects on.

WHAT EACH TEST DEFENDS:

* the ship: one live card for the game, and it is the row with the score;
* the card keeps the Polymarket reading of the row it absorbed (a filter that
  merely hid the blank row would drop it);
* the other way round: América Mineiro, whose name also holds the word
  `mineiro`, live at the same minute against another club, keeps its own card;
* the reason: the name rule reads the two spellings as one club, in both
  directions;
* the fold is what removes the blank card: with the in-page fold switched off,
  the same two rows come back as the two cards the report describes.
"""

from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.models.models import Event, Sport
from app.routes import events as events_route
from app.routes.events import list_live_events
from app.utils import unified_game_read
from app.utils.soccer_team_matching import soccer_team_matches

SUDAMERICANA = Sport(
    id=901,
    key="soccer_conmebol_copa_sudamericana",
    name="Copa Sudamericana",
    group="Soccer",
    active=True,
)
SOCCER_OTHER = Sport(
    id=902, key="soccer_other", name="Soccer", group="Soccer", active=True
)

# The reported 22:00Z kickoff, moved to 2020 (see the module docstring).
KICKOFF = datetime(2020, 10, 21, 22, 0, tzinfo=timezone.utc)

# The two production rows, by id.
SCORED_ID = 15329611
BLANK_ID = 15327041

TORQUE = "Montevideo City Torque"
LONG_SPELLING = "Clube Atlético Mineiro"
SHORT_SPELLING = "CA Mineiro"


def _live_row(id, home, away, *, sport=SUDAMERICANA, **fields):
    row = Event(
        id=id,
        sport_id=sport.id,
        home_team_name=home,
        away_team_name=away,
        commence_time=KICKOFF,
        status="live",
        **fields,
    )
    row.sport = sport
    return row


def _the_reported_pair(*, torque_at_home=True, polymarket_sport=SUDAMERICANA):
    """Both rows as the report describes them: the scored row, then the blank one."""

    def sides(mineiro):
        return (TORQUE, mineiro) if torque_at_home else (mineiro, TORQUE)

    scored = _live_row(
        SCORED_ID,
        *sides(LONG_SPELLING),
        # The report prints the first eight characters of this id and no more.
        external_id="040b0ac2",
        home_score=0,
        away_score=0,
    )
    blank = _live_row(
        BLANK_ID,
        *sides(SHORT_SPELLING),
        sport=polymarket_sport,
        win_probability_sources={"polymarket": {"value": 0.31}},
    )
    return scored, blank


def _live_table(rows):
    """A session holding `rows`, answering the route's page read and nothing else.

    The page read is the one that asks `events` for a status. It gets the rows
    that hold a status the statement itself asks for, in kickoff order as the
    route orders them. Every other read (twins outside the page, tagged
    duplicates, sportsbook snapshots) finds nothing, which is a page with no
    other row to fold and no sportsbook price.
    """

    def answer(found):
        result = MagicMock()
        result.scalars.return_value.all.return_value = found
        result.all.return_value = []
        result.fetchall.return_value = []
        return result

    async def execute(statement, *args, **kwargs):
        sql = " ".join(str(statement).split())
        if "FROM events" in sql and "events.status = " in sql:
            asked_for = [
                value
                for value in statement.compile().params.values()
                if isinstance(value, str)
            ]
            page = [row for row in rows if row.status in asked_for]
            return answer(sorted(page, key=lambda row: row.commence_time))
        return answer([])

    db = AsyncMock()
    db.execute = AsyncMock(side_effect=execute)
    return db


async def _live_list(rows):
    """What `GET /api/events/live` answers when the table holds `rows`."""
    with patch(
        "app.routes.events._load_gei_percentiles", new=AsyncMock(return_value={})
    ):
        return await list_live_events(db=_live_table(rows))


def _sources(card):
    """The venues a served card reads. A card with none carries no such key."""
    return card.get("win_probability_sources") or {}


class TestTheLiveListServesTheGameOnce:
    @pytest.mark.parametrize(
        "torque_at_home", [True, False], ids=["torque-home", "torque-away"]
    )
    @pytest.mark.parametrize(
        "polymarket_sport",
        [SUDAMERICANA, SOCCER_OTHER],
        ids=["same-league", "catch-all"],
    )
    @pytest.mark.parametrize(
        "blank_first", [False, True], ids=["scored-row-first", "blank-row-first"]
    )
    @pytest.mark.asyncio
    async def test_one_live_card_and_it_is_the_row_with_the_score(
        self, torque_at_home, polymarket_sport, blank_first
    ):
        scored, blank = _the_reported_pair(
            torque_at_home=torque_at_home, polymarket_sport=polymarket_sport
        )
        payload = await _live_list([blank, scored] if blank_first else [scored, blank])

        served = [card["id"] for card in payload["events"]]
        assert served == [SCORED_ID], (
            "the live list must serve this game once, as the row with the score, "
            f"and never the blank Polymarket row beside it; it served {served}"
        )
        card = payload["events"][0]
        assert card["status"] == "live"
        assert (card["home_score"], card["away_score"]) == (0, 0)
        assert payload["count"] == 1, "`count` must be the length of the list"

    @pytest.mark.asyncio
    async def test_the_card_keeps_the_reading_of_the_row_it_absorbed(self):
        """Hiding the blank row is half of it. The row held Polymarket's reading
        and the scored row held none, so the one card must arrive with it."""
        payload = await _live_list(list(_the_reported_pair()))

        assert len(payload["events"]) == 1, "nothing was folded, so nothing merged"
        assert "polymarket" in _sources(payload["events"][0])


class TestItNeverFoldsADifferentGame:
    @pytest.mark.asyncio
    async def test_america_mineiro_at_the_same_minute_keeps_its_own_card(self):
        """`CA Mineiro` reduces to the one word `mineiro`, and América Mineiro's
        name holds that word too, so the club name alone cannot tell the two
        clubs apart. The opponent does. This second game is invented: the same
        competition, the same minute, another club at home."""
        scored, blank = _the_reported_pair()
        invented_id = 1
        invented = _live_row(
            invented_id,
            "Lanús",
            "América Mineiro",
            external_id="invented-second-game",
            home_score=1,
            away_score=0,
        )

        payload = await _live_list([invented, blank, scored])

        cards = {card["id"]: card for card in payload["events"]}
        assert set(cards) == {SCORED_ID, invented_id}
        assert payload["count"] == 2
        other_card = cards[invented_id]
        assert (other_card["home_score"], other_card["away_score"]) == (1, 0)
        assert "polymarket" in _sources(cards[SCORED_ID])
        wrong_card = "the blank row's reading landed on a different game's card"
        assert "polymarket" not in _sources(other_card), wrong_card


class TestTheFoldIsWhatRemovesTheBlankCard:
    @pytest.mark.parametrize(
        "one,other",
        [(LONG_SPELLING, SHORT_SPELLING), (SHORT_SPELLING, LONG_SPELLING)],
        ids=["long-then-short", "short-then-long"],
    )
    def test_the_two_spellings_are_one_club_to_the_name_rule(self, one, other):
        assert soccer_team_matches(one, other)

    @pytest.mark.asyncio
    async def test_with_the_in_page_fold_off_both_rows_are_served(self, monkeypatch):
        """Non-vacuity, and the reported page itself. The live route asks the
        shared read for the in-page fold; take that one request away and the
        same two rows come back as two live cards, the second with no score."""
        real_read = unified_game_read.load_unified_game_reads

        async def read_without_the_fold(db, events, **options):
            asked = options.get("collapse_in_page", True)
            assert asked is True, "the live route no longer asks for the in-page fold"
            return await real_read(db, events, **{**options, "collapse_in_page": False})

        monkeypatch.setattr(
            unified_game_read, "load_unified_game_reads", read_without_the_fold
        )
        # The route imports the read inside its body today. Should it ever hold
        # the name at module level instead, this second patch is the one it reads.
        monkeypatch.setattr(
            events_route,
            "load_unified_game_reads",
            read_without_the_fold,
            raising=False,
        )

        payload = await _live_list(list(_the_reported_pair()))

        assert [card["id"] for card in payload["events"]] == [SCORED_ID, BLANK_ID]
        assert payload["count"] == 2
        blank_card = payload["events"][1]
        assert (blank_card["home_score"], blank_card["away_score"]) == (None, None)
