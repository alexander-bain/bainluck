"""#2978: an upcoming game follows ESPN's changed start time, days ahead.

The daily ESPN pass follows a changed time only for games on today's board, and the
nightly sweep that asks about every anchored game could only report one. So a kickoff
ESPN had moved stayed wrong on our page until game day.

The sweep may now write that one kind of change itself, and each way it could be a
different game, or a worse time, is refused here. Invented teams, dates in 2020.
"""

import importlib
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine, text

from app.tasks import reconcile_anchor_schedule as rail
from app.utils.anchor_schedule import (
    AUTHORITY_MOVES_US,
    AnchoredRow,
    is_midnight_placeholder_move,
    is_same_game_time_change,
    schedule_decision,
)
from app.utils.authority_id_collisions import AuthorityRecord

# The package exports the scheduled task under this name; the module is what we test.
sentinel = importlib.import_module("app.tasks.anchor_schedule_sentinel")

KICKOFF = datetime(2020, 1, 5, 21, 0, tzinfo=timezone.utc)  # Sunday 4 PM Eastern
MIDNIGHT = datetime(2020, 1, 5, 5, 0, tzinfo=timezone.utc)  # Sunday 12 AM Eastern
NFL, NBA, SOCCER, MLB = (
    "americanfootball_nfl",
    "basketball_nba",
    "soccer_epl",
    "baseball_mlb",
)


def _decide(
    sport=NFL, hours=-4.0, *, ours=KICKOFF, reversed_sides=False, event_id=1, **row
):
    """Our row, and ESPN's start for its own game ``hours`` away from it."""
    fields = {
        "event_id": event_id,
        "sport_key": sport,
        "home_team_name": "Harbor Gulls",
        "away_team_name": "Ridge Otters",
        "espn_id": f"40{event_id}",
        "commence_time": ours,
        "status": "scheduled",
        "completed_at": None,
        "commence_time_source": "espn",
    }
    home, away = "harbor gulls", "ridge otters"
    if reversed_sides:
        home, away = away, home
    fields.update(row)
    anchored = AnchoredRow(**fields)
    record = AuthorityRecord(
        authority_id=anchored.espn_id,
        home_names=frozenset({home}),
        away_names=frozenset({away}),
        starts_at=ours + timedelta(hours=hours),
        label="Harbor Gulls v Ridge Otters",
    )
    return anchored, record, schedule_decision(anchored, record)


@pytest.mark.parametrize(
    "sport, hours, ours",
    [
        (NFL, -4, KICKOFF),
        # A stand-in at midnight, played the evening before: Chiefs at Chargers' shape.
        (NFL, -4, MIDNIGHT),
        (NFL, 24, KICKOFF),
        (SOCCER, 21.75, KICKOFF),  # Saturday's match moved to Sunday
        (NBA, 2, KICKOFF),
        (MLB, -3, KICKOFF),
    ],
)
def test_a_changed_time_of_the_same_game_is_followed(sport, hours, ours):
    _, _, decision = _decide(sport, hours, ours=ours)
    assert decision.verdict == AUTHORITY_MOVES_US
    assert is_same_game_time_change(decision)


@pytest.mark.parametrize(
    "why, case",
    [
        ("the next night's game of the same pair", {"sport": NBA, "hours": 22}),
        ("another day of a series", {"sport": MLB, "hours": 24}),
        ("three days on, even in soccer", {"sport": SOCCER, "hours": 72}),
        ("the sides are reversed", {"reversed_sides": True}),
        ("the game is finished", {"status": "completed"}),
        ("the game has an end time", {"completed_at": KICKOFF}),
        ("the game is under way", {"status": "live"}),
        (
            "a stronger source set our time",
            {"commence_time_source": "mlb_schedule_repair"},
        ),
        ("ESPN has only its own stand-in", {"hours": 8}),  # midnight Eastern
        ("the id names other teams", {"home_team_name": "Delta Foxes"}),
    ],
)
def test_anything_else_waits_for_a_person(why, case):
    _, _, decision = _decide(**case)
    assert not is_same_game_time_change(decision), why
    assert not sentinel._automatic_moves()(decision), why


def test_one_run_follows_a_limited_number():
    admit = sentinel._automatic_moves()
    changed = _decide()[2]
    asked = [admit(changed) for _ in range(sentinel.MAX_TIME_CHANGES_PER_RUN + 3)]
    assert asked.count(True) == sentinel.MAX_TIME_CHANGES_PER_RUN
    assert asked[-3:] == [False, False, False]
    # A stand-in whose time is announced the same day is not counted against it.
    announced = _decide(hours=16, ours=MIDNIGHT)[2]
    assert is_midnight_placeholder_move(announced) and admit(announced)
    # The next run starts fresh.
    assert sentinel._automatic_moves()(changed)


class _Session:
    def __init__(self):
        self.updates = []

    async def execute(self, statement):
        self.updates.append(statement)
        return type("R", (), {"rowcount": 1})()

    async def commit(self):
        pass

    async def rollback(self):
        pass


@pytest.mark.asyncio
async def test_the_sweeps_page_writes_the_football_move_with_its_undo(monkeypatch):
    """Through the real writer: one row written, the basketball row only reported."""
    pages = [_decide(NFL, -4, event_id=11), _decide(NBA, 22, event_id=12)]
    records = {anchored.espn_id: record for anchored, record, _ in pages}
    undo = []

    async def _rows(session, **_kw):
        return [anchored for anchored, _, _ in pages]

    async def _count(session, **_kw):
        return len(pages)

    async def _record(service, sport_keys, authority_id):
        return records[authority_id]

    async def _save(identity, payload):
        undo.append(("before", [r["event_id"] for r in payload["rows_planned"]]))
        return True, "ok"

    async def _seal(session, identity, payload):
        undo.append(("after", payload["rows"]))
        return True, "ok"

    monkeypatch.setattr(rail, "_load_rows", _rows)
    monkeypatch.setattr(rail, "_count_eligible", _count)
    monkeypatch.setattr(
        "app.tasks.repair_authority_id_collisions._fetch_record", _record
    )
    monkeypatch.setattr("app.services.espn_api.get_espn_service", lambda: object())
    monkeypatch.setattr(rail, "_save_undo", _save)
    monkeypatch.setattr(rail, "_save_undo_co_commit", _seal)

    session = _Session()
    page = await rail.reconcile(
        session,
        apply=True,
        apply_only=sentinel._automatic_moves(),
        write_guard=sentinel._automatic_write_guard,
    )

    assert page["moved_event_ids"] == [11] and len(session.updates) == 1
    assert {move["event_id"] for move in page["moves"]} == {11, 12}
    assert "--identity" in page["undo_command"]
    # The record is on disk before the write, and says what stood there.
    assert undo[0] == ("before", [11])
    kept = undo[1][1][0]
    assert kept["before"]["commence_time"] == KICKOFF.isoformat()
    assert kept["after"]["commence_time"] == (KICKOFF - timedelta(hours=4)).isoformat()


class TestNoOtherRowStandsAtTheNewTime:
    """The fence inside the UPDATE, run as a statement and not read as one."""

    COLUMNS = (
        "id, sport_id, espn_id, commence_time, commence_time_source, status, "
        "home_team_id, away_team_id, home_team_name, away_team_name"
    )

    def _moved(
        self,
        *others,
        decision=None,
        guard=rail.no_other_row_at_the_new_time,
        our_teams=(31, 32),
    ):
        decision = decision or _decide()[2]
        engine = create_engine("sqlite://")
        with engine.begin() as db:
            db.execute(text(f"CREATE TABLE events ({self.COLUMNS}, updated_at)"))
            ours = (
                1,
                7,
                decision.espn_id,
                decision.ours,
                "scheduled",
                *our_teams,
                "Gulls",
                "Otters",
            )
            for row in (ours, *others):
                id_, sport, espn_id, start, status, home, away, home_name, away_name = (
                    row
                )
                values = (
                    id_,
                    sport,
                    espn_id,
                    f"{start:%Y-%m-%d %H:%M:%S}.000000",
                    "espn",
                    status,
                    home,
                    away,
                    home_name,
                    away_name,
                )
                marks = ",".join(f":v{i}" for i in range(len(values)))
                db.execute(
                    text(f"INSERT INTO events ({self.COLUMNS}) VALUES ({marks})"),
                    {f"v{i}": v for i, v in enumerate(values)},
                )

            class _Async:
                async def execute(self, statement):
                    return db.execute(statement)

            import asyncio

            return asyncio.run(rail._apply_move(_Async(), decision, guard))

    NEW = KICKOFF - timedelta(hours=4)

    def test_nothing_there_the_game_moves(self):
        assert self._moved()

    @pytest.mark.parametrize(
        "other",
        [
            # A second row for the game, or the pair's other game, by team.
            (2, 7, None, NEW, "scheduled", 31, 32, "Harbor", "Ridge"),
            (
                2,
                7,
                None,
                NEW + timedelta(minutes=5),
                "scheduled",
                32,
                31,
                "Ridge",
                "Harbor",
            ),
            # The same, on a row no team is linked to yet.
            (2, 7, None, NEW, "live", None, None, "Gulls", "Otters"),
        ],
    )
    def test_the_same_pair_is_there_so_a_person_looks(self, other):
        assert not self._moved(other)

    @pytest.mark.parametrize(
        "other",
        [
            (2, 7, None, NEW, "scheduled", 41, 42, "Foxes", "Hares"),  # another pair
            (
                2,
                7,
                None,
                NEW + timedelta(hours=3),
                "scheduled",
                31,
                32,
                "Gulls",
                "Otters",
            ),
            (2, 9, None, NEW, "scheduled", 31, 32, "Gulls", "Otters"),  # another league
            (2, 7, None, NEW, "voided", 31, 32, "Gulls", "Otters"),
        ],
    )
    def test_an_unrelated_row_does_not_hold_it_back(self, other):
        assert self._moved(other)

    def test_an_announced_time_still_joins_its_twin(self):
        """#3023's class keeps doing what it was built for: two cards become one."""
        announced = _decide(hours=16, ours=MIDNIGHT)[2]
        twin = (2, 7, None, announced.theirs, "scheduled", 31, 32, "Gulls", "Otters")
        assert self._moved(
            twin, decision=announced, guard=sentinel._automatic_write_guard
        )

    # -- Either order of the two names, asked with the guard the nightly run uses --

    def _moved_by_itself(self, other, **kw):
        return self._moved(other, guard=sentinel._automatic_write_guard, **kw)

    @pytest.mark.parametrize("names", [("Gulls", "Otters"), ("Otters", "Gulls")])
    @pytest.mark.parametrize("status", ["scheduled", "live"])
    @pytest.mark.parametrize("minutes", [-30, -5, 0, 5, 30])
    def test_a_row_with_only_the_two_names_blocks_the_move_in_either_order(
        self, minutes, status, names
    ):
        start = self.NEW + timedelta(minutes=minutes)
        other = (2, 7, None, start, status, None, None, *names)
        assert not self._moved_by_itself(other)

    @pytest.mark.parametrize(
        "theirs, ours",
        [
            ((31, None), (31, 32)),
            ((None, 31), (31, 32)),
            ((None, None), (31, None)),
            ((32, 31), (None, 32)),
            ((32, None), (None, 32)),
            ((None, None), (None, None)),
        ],
    )
    @pytest.mark.parametrize("names", [("Gulls", "Otters"), ("Otters", "Gulls")])
    def test_a_missing_team_id_on_either_row_does_not_hide_the_pair(
        self, names, theirs, ours
    ):
        other = (2, 7, None, self.NEW, "scheduled", *theirs, *names)
        assert not self._moved_by_itself(other, our_teams=ours)

    @pytest.mark.parametrize("status", ["scheduled", "live"])
    @pytest.mark.parametrize(
        "minutes, names",
        [
            (31, ("Otters", "Gulls")),  # past the same-game distance
            (-31, ("Otters", "Gulls")),
            (0, ("Otters", "Foxes")),  # one of the two teams, and another
            (0, ("Foxes", "Gulls")),
            (0, ("Gulls", "Gulls")),
        ],
    )
    def test_a_later_row_or_another_pair_still_lets_the_game_move(
        self, minutes, names, status
    ):
        start = self.NEW + timedelta(minutes=minutes)
        assert self._moved_by_itself((2, 7, None, start, status, None, None, *names))

    def test_reversed_names_in_another_league_or_a_voided_row_do_not_count(self):
        names = (None, None, "Otters", "Gulls")
        assert self._moved_by_itself((2, 9, None, self.NEW, "scheduled", *names))
        assert self._moved_by_itself((2, 7, None, self.NEW, "voided", *names))

    def test_an_announced_time_joins_a_twin_with_its_names_reversed_too(self):
        """#3023's exception does not look at other rows at all, and still does not."""
        announced = _decide(hours=16, ours=MIDNIGHT)[2]
        twin = (2, 7, None, announced.theirs, "live", None, None, "Otters", "Gulls")
        assert self._moved_by_itself(twin, decision=announced)

    def test_a_persons_own_repair_is_not_fenced_by_this(self):
        """A person who has looked at both rows may still move one of them."""
        other = (2, 7, None, self.NEW, "scheduled", None, None, "Otters", "Gulls")
        assert self._moved(other, guard=None)
