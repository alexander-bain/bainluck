"""#1798: two rows for one game, listed the other way round, merge without trading clubs.

The hourly merge matches a pair in either orientation, then copied the losing row's
``home_team_id`` onto the keeper's home side as it was. Every such merge linked both
clubs to each other's page, badge and follow, which is the reciprocal-pair fingerprint
of the issue (Red Sox to Twins and Twins to Red Sox). Stored prices and scores moved
across the same way.

This drives the real merge and reads the statements it issues.
"""

from __future__ import annotations

import pytest

from app.tasks.sports import _merge_duplicate_events_impl
from app.utils.event_child_repoint import sided_child_tables
from app.utils.event_merge_invariant import sides_are_swapped
from tests.test_twin_drain_punctuation_and_survival_7021_7191 import (
    _CandidateRow,
    _drive,
    _event,
    _Result,
    _Session,
)

GULLS, OWLS = 41, 42


class _Rows(_Result):
    def first(self):
        return self._rows[0] if self._rows else None


class _Drain(_Session):
    """``history``: {event id: table that holds a row of it}. Keeps what was absorbed."""

    def __init__(self, pairs, live, history=None):
        super().__init__(pairs, live)
        self.history = history or {}
        self.absorbed: dict[int, dict] = {}

    async def execute(self, stmt, params=None):
        sql = str(stmt)
        if sql.startswith("SELECT 1 FROM "):
            held = self.history.get(params["orphan_id"]) == sql.split()[3]
            return _Rows([(1,)] if held else [])
        if "COALESCE(" in sql and sql.strip().upper().startswith("UPDATE EVENTS SET"):
            fields = [
                part.split(" = ")[0].strip()
                for part in sql.split("SET ", 1)[1].split(" WHERE")[0].split("), ")
            ]
            self.absorbed[params["kid"]] = {
                field: params[f"v{i}"] for i, field in enumerate(fields)
            }
        return await super().execute(stmt, params)


def _pair(keep_id, *, swapped):
    """The keeper has no club links yet. The other row has them, Gulls and Owls."""
    keep = _event(
        id=keep_id,
        external_id=f"odds-{keep_id}",
        statpal_fixture_id=f"sp-{keep_id}",
        home="Gulls",
        away="Owls",
    )
    home, away = ("Owls", "Gulls") if swapped else ("Gulls", "Owls")
    other = _event(
        id=keep_id + 1,
        espn_id=f"espn-{keep_id}",
        statpal_fixture_id=f"sp-{keep_id}",
        home=home,
        away=away,
    )
    row = _CandidateRow(keep, other)
    ids = {"Gulls": GULLS, "Owls": OWLS}
    row.htid_b, row.atid_b = ids[home], ids[away]
    return row, keep, other


def _run(monkeypatch, pairs, history=None):
    session = _Drain([p[0] for p in pairs], [r for p in pairs for r in p[1:]], history)
    _drive(monkeypatch, session)
    return session


@pytest.mark.asyncio
@pytest.mark.parametrize("swapped", [True, False])
async def test_each_side_gets_its_own_club(monkeypatch, swapped):
    session = _run(monkeypatch, [_pair(10, swapped=swapped)])

    result = await _merge_duplicate_events_impl(dry_run=False)

    assert result["deleted"] == 1
    got = session.absorbed[10]
    assert (got["home_team_id"], got["away_team_id"]) == (GULLS, OWLS)
    assert got["espn_id"] == "espn-10"


@pytest.mark.asyncio
@pytest.mark.parametrize("table", ["odds_snapshots", "win_prob_snapshots"])
async def test_a_swapped_row_with_its_own_history_is_left_alone(monkeypatch, table):
    """Its home prices are the other club's. Both rows stay, and the next pair merges."""
    session = _run(
        monkeypatch,
        [_pair(10, swapped=True), _pair(20, swapped=True)],
        history={11: table},
    )

    result = await _merge_duplicate_events_impl(dry_run=False)

    assert result["refused_uncorroborated"] == 1
    assert [d["orphan"] for d in session.deletes] == [21]
    assert list(session.absorbed) == [20]


@pytest.mark.asyncio
async def test_history_moves_as_before_when_the_sides_agree(monkeypatch):
    _run(monkeypatch, [_pair(10, swapped=False)], history={11: "odds_snapshots"})

    result = await _merge_duplicate_events_impl(dry_run=False)

    assert (result["deleted"], result["refused_uncorroborated"]) == (1, 0)


def test_every_table_with_a_home_or_an_away_value_is_asked():
    """A new one joins by itself. Market links name their clubs, so they may move."""
    assert set(sided_child_tables()) == {
        "espn_snapshots",
        "event_participants",
        "game_moments",
        "odds_aggregated",
        "odds_snapshots",
        "score_snapshots",
        "scoring_plays",
        "win_prob_snapshots",
    }


@pytest.mark.parametrize(
    "a,b,swapped",
    [
        (("Gulls", "Owls"), ("Owls", "Gulls"), True),
        (("St.Louis Cardinals", "Owls"), ("Owls", "St. Louis Cardinals"), True),
        (("Gulls", "Owls"), ("Gulls", "Owls"), False),
        (("Gulls", "Owls"), ("Owls", "Herons"), False),
        (("Gulls", "Gulls"), ("Gulls", "Gulls"), False),
        (("Gulls", "Owls"), (None, "Gulls"), False),
    ],
)
def test_swapped_means_the_same_two_clubs_the_other_way_round(a, b, swapped):
    left = _event(id=1, home=a[0], away=a[1])
    right = _event(id=2, home=b[0], away=b[1])
    assert sides_are_swapped(left, right) is swapped
