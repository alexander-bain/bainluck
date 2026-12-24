"""#15445, first promise: "containers are made by the machine". Its number has to be readable.

The nightly proposer wrote its counts into a log line only. The read that every other job has
said ``no_data`` for it, so nobody saw that proposals were made each night and reached no reader
(#15410). These tests run the real nightly pass on made-up markets and read the job record.
"""

from __future__ import annotations

import json

import pytest

from app.tasks import container_proposer, redis_state
from tests.test_container_proposer_12221 import REF_NOW, _bin

TASK = "propose_uncovered_containers"


class Store:
    """The two calls the proposer makes on Redis."""

    def __init__(self):
        self.kept: dict[str, str] = {}

    def get(self, key):
        return self.kept.get(key)

    def set(self, key, value, ex=None):
        self.kept[key] = value


@pytest.fixture
def record(monkeypatch):
    """What `_tracked_run` writes into the job record, instead of writing it."""
    calls: list[tuple] = []
    monkeypatch.setattr(redis_state, "touch_worker_liveness", lambda: None)
    monkeypatch.setattr(redis_state, "record_task_label", lambda *a, **k: None)
    for name in ("started", "success", "incomplete", "failure"):
        monkeypatch.setattr(
            redis_state, f"record_task_{name}", lambda *a, _n=name, **k: calls.append((_n, a, k))
        )
    monkeypatch.setattr(redis_state, "get_redis_client", lambda *a, **k: Store())
    return calls


def _markets(monkeypatch, markets, now=None, session=None):
    """Give the real nightly pass made-up markets in place of the database.

    With a ``session`` the pass reads the owner's answers from it; without one there are none.
    """
    real = container_proposer.run_nightly_container_proposer
    answers = {} if session else {"answered_keys": (), "kept_keys": ()}

    async def run(*, max_proposals, redis_client):
        return await real(
            session=session, markets=markets, covered_ids={1, 2}, covered_public_set_names=(),
            max_proposals=max_proposals, redis_client=redis_client, now=now, **answers,
        )

    monkeypatch.setattr(container_proposer, "run_nightly_container_proposer", run)


class Answers:
    """The database of the owner's answers. ``broken`` names the reads that fail.

    The "answered" read asks for one column, the "kept" read for two.
    """

    def __init__(self, broken=(), rows=()):
        self.broken, self.rows, self.rollbacks = broken, rows, 0

    async def execute(self, stmt):
        name = "kept_proposals" if len(stmt.selected_columns) == 2 else "answered_proposals"
        if name in self.broken:
            raise RuntimeError("the database is away")
        width = len(stmt.selected_columns)
        return type("Rows", (), {"all": lambda _self: [row[:width] for row in self.rows]})()

    async def rollback(self):
        self.rollbacks += 1


LIVE = container_proposer.CONTAINER_LIVE_COLLECTIONS_REDIS_KEY


def _seven_films():
    return [
        {
            **_bin(2000 + i, name, chance, category="entertainment", series="KXMOVIE", vol=90000 - 5000 * i,
                   move=move, res_days=days, sources_count=2),
            "event_title": "Autumn Cinema Box Office",
        }
        for i, (name, chance, move, days) in enumerate([
            ("Autumn blockbuster opens above 90M Before Nov 28 2026", 30, 0.14, 10),
            ("Autumn blockbuster opens above 90M Before Dec 15 2026", 62, 0.12, 21),
            ("Lead actor tour sells out week one", 76, 0.08, 18),
            ("Studio trailer breaks 24h record", 44, 0.07, 12),
            ("Original score hits streaming top ten", 18, 0.05, 80),
            ("Surprise cameo confirmed in credits", 8, 0.03, 120),
            ("Director cut theatrical run announced", 5, 0.02, 130),
        ])
    ]


@pytest.fixture
def store(monkeypatch):
    """A store in which readers can already open two collections."""
    kept = Store()
    kept.set(LIVE, json.dumps({"status": "live", "count": 2, "collections": [{"slug": "a"}, {"slug": "b"}]}))
    monkeypatch.setattr(redis_state, "get_redis_client", lambda *a, **k: kept)
    return kept


def test_a_nightly_run_leaves_its_counts(monkeypatch, record):
    _markets(monkeypatch, [])
    returned = container_proposer.propose_uncovered_containers(max_proposals=5)

    assert [name for name, *_ in record] == ["started", "success"]
    assert {args[0] for _name, args, _kw in record} == {TASK}
    summary = record[-1][1][2]
    assert summary == returned
    assert summary["proposed_count"] == 0 and summary["live_collections_count"] == 0
    assert summary["covered_ids_count"] == 2 and summary["status"] == "complete"
    json.dumps(summary)  # the record is stored as JSON


@pytest.mark.parametrize(
    "broken", [("answered_proposals",), ("kept_proposals",), ("answered_proposals", "kept_proposals")]
)
def test_a_read_that_failed_is_in_the_record(monkeypatch, record, store, broken):
    """The read itself fails, inside the real pass, over markets that give it something to do."""
    before = store.kept[LIVE]
    _markets(monkeypatch, _seven_films(), now=REF_NOW, session=Answers(broken))
    container_proposer.propose_uncovered_containers()
    summary = record[-1][1][2]

    assert summary["status"] == "partial_coverage"
    assert summary["failed_reads"] == list(broken)
    assert summary["coverage_failed_reads"] == [], "the coverage reads were fine"
    if "kept_proposals" in broken:
        assert store.kept[LIVE] == before, "readers keep the two collections of last night"
        assert summary["live_collections_refresh"] == "skipped"
        assert summary["live_collections_stored"] == 2
    else:
        assert summary["live_collections_refresh"] == "written"


def test_nothing_kept_is_not_the_same_as_could_not_look(monkeypatch, record, store):
    """All reads work and nothing is kept: the refresh is written, and it is empty."""
    _markets(monkeypatch, _seven_films(), now=REF_NOW, session=Answers())
    container_proposer.propose_uncovered_containers()
    summary = record[-1][1][2]

    assert (summary["status"], summary["failed_reads"]) == ("complete", [])
    assert summary["live_collections_refresh"] == "written"
    assert summary["live_collections_count"] == summary["live_collections_stored"] == 0
    assert json.loads(store.kept[LIVE])["collections"] == []


def test_a_night_without_markets_leaves_what_readers_have(monkeypatch, record, store):
    _markets(monkeypatch, [], session=Answers())
    container_proposer.propose_uncovered_containers()
    summary = record[-1][1][2]

    assert summary["live_collections_refresh"] == "skipped"
    assert summary["live_collections_stored"] == 2


def test_the_record_holds_counts_and_never_a_page_or_a_title(monkeypatch, record):
    """Seven made-up markets of one family: the real pass proposes a collection of them."""
    _markets(monkeypatch, _seven_films(), now=REF_NOW)
    summary = container_proposer.propose_uncovered_containers()

    assert summary["proposed_count"] >= 1, "nothing was proposed, so this test would prove nothing"
    text = json.dumps(record[-1][1][2]).lower()
    assert not [word for word in ("autumn", "cinema", "actor", "blockbuster", "kxmovie") if word in text]


def test_a_run_that_breaks_is_a_failure_in_the_record(monkeypatch, record):
    async def run(**_kw):
        raise RuntimeError("the database is away")

    monkeypatch.setattr(container_proposer, "run_nightly_container_proposer", run)
    with pytest.raises(RuntimeError):
        container_proposer.propose_uncovered_containers()
    assert [name for name, *_ in record] == ["started", "failure"]
