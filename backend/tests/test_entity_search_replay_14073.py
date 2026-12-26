"""The Search replay's own rules: what it may open, what it never reads, how it counts (#14073)."""

from __future__ import annotations

import csv
import json
import os
import shlex
from types import SimpleNamespace

import pytest

from scripts.evals import entity_search_replay as replay

ANOTHER_DATABASE = "postgresql+asyncpg://u@db.example.com/live"


@pytest.fixture(autouse=True)
def a_shell_that_names_another_database(monkeypatch):
    """Also puts the variable back: ``main`` sets it for the whole process."""
    monkeypatch.setenv("DATABASE_URL", ANOTHER_DATABASE)


@pytest.mark.parametrize(
    "url",
    [
        "postgresql+asyncpg://u@db.example.com/bl_replay",
        "postgresql+asyncpg://u@127.0.0.1/bainluck",
        "postgresql+asyncpg://u@localhost.example.com/bl_replay",
    ],
)
def test_it_opens_only_a_throwaway_database_on_this_machine(url):
    """``load`` drops every table it finds."""
    with pytest.raises(SystemExit, match="REFUSED"):
        replay.main(["run", "--database", url, "--catalog", "none"])


def test_the_app_is_pointed_at_the_same_database_even_if_the_shell_names_another(monkeypatch):
    seen = []

    async def fake(args):
        seen.append(os.environ["DATABASE_URL"])
        return {"totals": {}}

    monkeypatch.setattr(replay, "replay", fake)
    mine = "postgresql+asyncpg://u@127.0.0.1/bl_replay"
    assert replay.main(["run", "--database", mine, "--catalog", "none"]) == 0
    assert seen == [mine]


def test_the_commands_in_its_own_help_are_ones_it_accepts():
    """The load example once named an option that only run has, and stopped there."""
    text = replay.__doc__.replace("\\\n", " ")
    commands = [shlex.split(line) for line in text.splitlines() if "python3 scripts/" in line]
    assert [c[2] for c in commands] == ["load", "run"]
    for command in commands:
        args = replay.build_parser().parse_args(command[2:])
        assert args.database == "URL"


def write_lines(path, rows) -> str:
    path.write_text("".join(json.dumps(r) + "\n" for r in rows))
    return str(path)


@pytest.fixture
def snapshot(tmp_path):
    holders = tmp_path / "holders.csv"
    with holders.open("w", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            [
                "entity_id",
                "kind",
                "canonical_name",
                "sport_key",
                "external_ref",
                "loaded_by",
                "alias_norm",
            ]
        )
        writer.writerow([1, "person", "Avery Stone", "golf", "q:1", "t", "avery stone"])
        writer.writerow([2, "team", "Riverton Rovers", "nba", "", "", "riverton rovers"])
    return SimpleNamespace(
        markets=[
            write_lines(tmp_path / "m", [{"market_id": i, "name": f"m{i}"} for i in (1, 2, 3)])
        ],
        links=write_lines(
            tmp_path / "l",
            [
                {"market_id": 1, "kind": "person", "ref": "q:1", "role": "title"},
                {"market_id": 2, "kind": "team", "ref": "q:2", "role": "option"},
                {"market_id": 2, "kind": "place", "ref": "q:3", "role": "option"},
                {"market_id": 3, "kind": "person", "ref": "q:1", "role": "option"},
            ],
        ),
        holders=str(holders),
        leave_out=[str(tmp_path / "out.json")],
        promote=[],
        more_catalog=[],
        tmp=tmp_path,
    )


def test_a_market_left_out_is_dropped_with_its_ties(snapshot):
    (snapshot.tmp / "out.json").write_text("[3]")
    loaded = replay.load_snapshot(snapshot)
    assert set(loaded["markets"]) == {1, 2}
    assert loaded["ties"] == {1: {"title": {1}, "options": set()}}


def test_it_refuses_to_run_when_it_cannot_tell_which_markets_to_leave_out(snapshot):
    (snapshot.tmp / "out.json").write_text("[]")
    with pytest.raises(SystemExit, match="REFUSED"):
        replay.load_snapshot(snapshot)
    with pytest.raises(SystemExit):
        replay.main(["load", "--database", "postgresql://u@127.0.0.1/bl_x", "--markets", "m"])


def test_later_names_and_ids_bring_their_waiting_ties(snapshot):
    (snapshot.tmp / "out.json").write_text("[9]")
    snapshot.promote = [
        write_lines(snapshot.tmp / "p", [{"entity_id": 2, "kind": "team", "public_ref": "q:2"}])
    ]
    snapshot.more_catalog = [
        write_lines(
            snapshot.tmp / "c", [{"kind": "place", "ref": "q:3", "name": "N", "names": ["N"]}]
        )
    ]
    loaded = replay.load_snapshot(snapshot)
    ((added_id, _row),) = loaded["added"]
    assert loaded["refs"][2] == "q:2"
    assert loaded["ties"][2] == {"title": set(), "options": {2, added_id}}


def test_the_draw_is_by_hash_so_the_order_of_the_files_does_not_matter():
    names = [f"name {i}" for i in range(50)]
    first = replay.draw(names, 7, key=lambda n: n)
    assert first == replay.draw(reversed(names), 7, key=lambda n: n)
    assert first != names[:7] and len(first) == 7


def test_the_topic_is_the_rarest_real_word_of_the_title():
    seen = {"harbor": 9, "winner": 90, "regatta": 1, "2030": 1, "the": 5, "avery": 1}
    words = ["the", "harbor", "regatta", "winner", "2030", "avery"]
    assert replay.topic_word(words, seen, {"avery"}) == "regatta"
    assert replay.topic_word(["the", "2030"], seen, set()) is None


def result(before: list[int], after: list[int], right: set[int]) -> dict:
    return {
        "before": replay.score(before, right),
        "after": replay.score(after, right),
        "kept": replay.kept_in_place(before, after),
        "state": "found",
        "ms": 4.0,
    }


def test_the_totals_say_what_was_gained_and_what_was_lost():
    totals = replay.tally(
        [
            result([], [5, 6], {5}),  # an empty page now has its market first
            result([1, 2], [1, 2, 5], {5}),  # found, behind what the page had
            result([5, 1], [1, 5], {5}),  # an old row moved and the right one lost first place
        ]
    )
    assert totals["before"]["found_a_right_market"] == 1
    assert totals["after"]["found_a_right_market"] == 3
    assert (totals["before"]["right_market_first"], totals["after"]["right_market_first"]) == (1, 1)
    assert (totals["before"]["empty_page"], totals["after"]["empty_page"]) == (1, 0)
    assert totals["pages_where_an_old_row_moved"] == 1
    assert totals["after_is"].startswith("candidates, before the route drops")
    assert totals["right_first_lost"] == 1


def test_a_moved_row_fails_the_run(monkeypatch):
    async def moved(args):
        return {"totals": {"name": {"pages_where_an_old_row_moved": 1}}}

    monkeypatch.setattr(replay, "replay", moved)
    mine = "postgresql+asyncpg://u@127.0.0.1/bl_replay"
    assert replay.main(["run", "--database", mine, "--catalog", "none"]) == 1
