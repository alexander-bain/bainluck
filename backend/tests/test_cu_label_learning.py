"""Synthetic only. Product claims must come from checked, later, disjoint work."""

import json
from copy import deepcopy
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.services import cu_label_inbox as service
from app.utils import cu_label_inbox as inbox, cu_label_learning as learn
from tests.test_cu_label_inbox import START, UID, play, submit, task


def example(i, kind="search", **other):
    return inbox.Exercise.model_validate(dict(task(i, kind).model_dump(), **other))


def respond(book, tasks, when, vote):
    inbox.assign(book, UID, tasks, when, reserved=set())
    for p, r in enumerate(book["active"]["items"], 1):
        choice = vote if isinstance(vote, str) else vote[p - 1]
        if choice in ("text", "date", "rows", "bars"):
            choice = "ab"[int(choice in ("date", "bars")) ^ r["flip"]]
        submit(book, p, choice, when + timedelta(seconds=p * 2))


def checked_rows(book, kind, ids, day, vote, **opts):
    # Isolate evaluator from credit tests. Only qualified replies participate.
    for i in ids:
        t = example(i, kind, **opts)
        row = t.model_dump()
        row.update(
            day=(START.date() + timedelta(days=day)).isoformat(),
            sequence=i,
            binding=t.binding(),
            evidence=t.evidence(),
            vote=vote,
            status="reviewed",
            rushed=False,
        )
        book["signals"][t.canonical_id()] = row


def test_scheduling_repeats_stays_blind_and_checks_are_distinct():
    book = inbox.new_book()
    pool = [task(i) for i in range(1, 11)]
    respond(book, pool, START, "text")
    first = [r["flip"] for r in book["active"]["items"]]
    checks = [task(i, "fact") for i in range(11, 16)]
    later = START + timedelta(minutes=1)
    assert not inbox.followup(book, pool, later, reserved=set())
    assert not inbox.followup(
        book, checks, later, reserved=set(), allowed=["economics"]
    )
    assert len(inbox.followup(book, checks, later, reserved={11})) == 4
    respond(book, checks, later, "true")
    eligible = inbox.followup(book, pool + checks, later, reserved=set())
    assert {t.refs[0] for t in eligible} == set(range(1, 6))
    with pytest.raises(ValueError):
        inbox.assign(
            book,
            UID,
            [example(1, panels=list(reversed(task(1).panels)))],
            later,
            reserved=set(),
        )
    with pytest.raises(ValueError):
        inbox.assign(
            book, UID, [example(1, methods=["date", "text"])], later, reserved=set()
        )
    respond(book, eligible, START + timedelta(minutes=2), "text")
    for r in book["active"]["items"]:
        assert first[r["task"]["refs"][0] - 1] != r["flip"]
    assert len(learn.work(book)) == 10
    assert not book["credits"]
    assert len(book["repeats"]) == 5


def test_no_skip_credit_or_accidental_wrong_check_and_no_key_in_ids():
    b = inbox.new_book()
    other = inbox.new_book()
    respond(b, [task(1, "fact")], START, "skip")
    respond(other, [example(1, "fact", expected="false")], START, "skip")
    assert b["active"]["batch"] == other["active"]["batch"]
    assert not b["signals"] and not b["credits"]
    assert inbox.progress(b, UID, "Test", START.date())["facts"] == {
        "correct": 0,
        "total": 0,
    }
    assert not inbox.followup(
        b, [example(1, "fact", claim="Different")], START, reserved=set()
    )
    with pytest.raises(ValueError):
        example(1, methods=["tie", "date"])
    with pytest.raises(ValueError):
        example(1, "fact", refs=[1, 2])
    with pytest.raises(ValueError):
        inbox.assign(
            b,
            UID,
            [example(2, aliases=["x"]), example(3, aliases=["x"])],
            START,
            reserved=set(),
        )


@pytest.mark.parametrize("choice", ["true", "false", "skip"])
@pytest.mark.parametrize(
    "first_aliases,next_aliases",
    [(["m2"], []), ([], ["m1"]), (["same-source"], ["same-source"])],
)
def test_fact_sources_are_independent_across_sets(choice, first_aliases, next_aliases):
    b = inbox.new_book()
    respond(b, [example(1, "fact", aliases=first_aliases)], START, choice)
    later = START + timedelta(days=1)
    duplicate = example(2, "fact", aliases=next_aliases)
    fresh = task(3, "fact")
    before = deepcopy(b)
    assert inbox.followup(b, [duplicate, fresh], later, reserved=set()) == [fresh]
    with pytest.raises(ValueError, match="Repeated fact source"):
        inbox.assign(b, UID, [duplicate], later, reserved=set())
    assert b == before
    respond(b, [fresh], later, "true")
    assert inbox.progress(b, UID, "Test", later.date())["facts"] == dict(
        correct=1 + int(choice == "true"), total=1 + int(choice != "skip")
    )


def test_legacy_check_key_also_protects_its_alias():
    b = inbox.new_book()
    b["checks"]["7"] = False
    duplicate = example(9, "fact", aliases=["m7"])
    assert inbox.followup(b, [duplicate], START, reserved=set()) == []
    with pytest.raises(ValueError, match="Repeated fact source"):
        inbox.assign(b, UID, [duplicate], START, reserved=set())


def test_previously_shown_market_is_not_a_blind_fact_check():
    b = inbox.new_book()
    respond(b, [example(1, "group", aliases=["earlier"])], START, "keep")
    check = example(2, "fact", aliases=["earlier"])
    later = START + timedelta(days=1)
    assert not inbox.followup(b, [check], later, reserved=set())
    with pytest.raises(ValueError, match="Repeated fact source"):
        inbox.assign(b, UID, [check], later, reserved=set())
    assert not b["checks"]


def test_failed_check_blocks_downstream_and_rushed_original_cannot_repeat():
    assert learn.work(play(miss=True)) == []
    b = inbox.new_book()
    inbox.assign(b, UID, [task(1)], START, reserved=set())
    submit(b, 1, "a", START + timedelta(seconds=2), ms=100)
    b["seen"].extend(str(i) for i in range(11))
    assert not inbox.repeat_ready(b, task(1))
    assert not learn.work(b) and not b["effects"]


def test_routes_by_exact_version_no_individual_publication():
    b = inbox.new_book()
    for i, (kind, vote) in enumerate(
        [
            ("group", "keep"),
            ("group", "fix"),
            ("group", "dull"),
            ("group", "drop"),
            ("identity", "false"),
            ("identity", "cant_tell"),
            ("search", "neither"),
            ("visual", "tie"),
            ("words", "typed"),
        ],
        1,
    ):
        checked_rows(b, kind, [i], 0, vote)
    work = learn.work(b)
    assert [x["action"] for x in work] == [
        "weekly_review",
        "edit",
        "review_interest",
        "hold_version",
        "review_namesake",
        "missing_evidence",
        "review_both",
        "no_change",
        "replay_query",
    ]
    assert all(len(x["binding"]) == 64 for x in work)
    assert not learn.propose(b, START.date())


@pytest.mark.parametrize("kind,votes", [("visual", "bars"), ("search", "date")])
def test_bounded_preference_needs_two_later_nights_and_no_repeat_effect(kind, votes):
    b = inbox.new_book()
    checked_rows(b, kind, range(1, 5), 0, votes)
    assert not learn.propose(b, START.date())
    checked_rows(b, kind, [5], 0, "tie")
    (key,) = learn.propose(b, START.date())
    assert b["trials"][key]["spec"]["step"] == 1
    assert not learn.propose(b, START.date())
    checked_rows(b, kind, range(6, 26), 1, votes)
    assert learn.verdict(b, key)["decision"] == "not enough votes"
    checked_rows(b, kind, [26], 2, "rows" if kind == "visual" else "text")
    checked_rows(b, kind, [27], 2, "neither")
    result = learn.verdict(b, key)
    assert (result["before"], result["after"], result["total"]) == (1, 20, 22)
    assert result["decision"] == "keep"
    assert learn.verdict(b, key) == result and len(b["effects"]) == 5
    assert len(inbox.progress(b, UID, "Test", START.date())["effects"]) == 1
    assert not b["credits"]


def test_training_denominator_includes_neither_and_ties():
    b = inbox.new_book()
    checked_rows(b, "visual", range(1, 5), 0, "bars")
    checked_rows(b, "visual", range(5, 7), 0, "tie")
    checked_rows(b, "visual", [7], 0, "neither")
    assert not learn.propose(b, START.date())
    checked_rows(b, "visual", [8, 9, 10], 0, "bars", aliases=["same-person"])
    assert not learn.propose(b, START.date())


def test_personal_trial_counts_are_per_test_read_only_and_independent_of_credit():
    book = inbox.new_book()

    def progress(**kw):
        return inbox.progress(book, UID, "Tester", START.date(), **kw)

    assert "trial_counts" not in progress()
    for i, family in enumerate(["forest", "cloud", "mist", "fog"]):
        checked_rows(
            book, "visual", range(10 * i + 1, 10 * i + 6), 0, "bars", family=family
        )
    trials = learn.propose(book, START.date())
    assert len(trials) == 4
    assert progress()["trial_counts"] == dict(
        waiting=4, kept=0, discarded=0, excluded=0
    )
    checked_rows(book, "visual", [41], 1, "bars", family="mist", aliases=["m1"])
    for day in [1, 2]:
        first = 100 * day
        checked_rows(
            book, "visual", range(first, first + 10), day, "bars", family="forest"
        )
        checked_rows(
            book, "visual", range(first + 10, first + 20), day, "rows", family="cloud"
        )
    for key in trials:
        learn.verdict(book, key)
    before = deepcopy(book)
    for _ in range(2):
        summary = progress()
        assert summary["trial_counts"] == dict(
            waiting=1, kept=1, discarded=1, excluded=1
        )
        assert summary["earnings"] is None and not book["credits"]
        assert not any(key in json.dumps(summary) for key in trials)
        assert "trial_counts" not in progress(can_record=True)
    assert before == book
    book["trials"][trials[0]]["spec"]["step"] = 25
    assert "trial_counts" not in progress()


@pytest.mark.parametrize("kind, preference", [("search", "date"), ("visual", "bars")])
def test_discarded_preferences_leave_the_waiting_list(kind, preference):
    b = inbox.new_book()
    respond(b, [task(i, kind) for i in range(1, 11)], START, preference)
    respond(
        b, [task(i, "fact") for i in range(11, 21)], START + timedelta(hours=1), "true"
    )
    respond(
        b, [task(i, kind) for i in range(1, 4)], START + timedelta(hours=2), preference
    )
    (key,) = learn.propose(b, START.date())
    assert inbox.progress(b, UID, "Test", START.date())["effects"]
    checked_rows(b, kind, [30], 1, "tie", aliases=["m1"])
    assert learn.verdict(b, key)["reason"] == "reused source or alias"
    before = deepcopy(b)
    report = inbox.progress(b, UID, "Test", START.date())
    assert report["trial_counts"]["excluded"] == 1
    assert report["effects"] == []
    assert b == before
    # If a new trial actually reopens the preference it can be pending again.
    checked_rows(b, kind, [31, 32], 2, preference)
    later = START.date() + timedelta(days=2)
    assert learn.propose(b, later)
    assert inbox.progress(b, UID, "Test", later)["effects"]


def test_failed_ranking_test_keeps_independent_editorial_work():
    b = inbox.new_book()
    checked_rows(b, "visual", range(1, 5), 0, "bars")
    checked_rows(b, "visual", [5], 0, "neither")
    checked_rows(b, "group", range(6, 11), 0, "keep")
    for cid, signal in b["signals"].items():
        b["effects"].append(dict(id=cid, stage="proposed", text=signal["vote"]))
    trials = learn.propose(b, START.date())
    assert len(trials) == 2
    for day in [1, 2]:
        checked_rows(b, "visual", range(100 * day, 100 * day + 10), day, "rows")
    checked_rows(
        b, "group", [11], 1, "keep", slate="old", rank=1, slate_size=1, aliases=["m6"]
    )
    for trial in trials:
        assert learn.verdict(b, trial)["decision"] == "discard"
    for owner in [True, False]:
        report = inbox.progress(b, UID, "Test", START.date(), can_record=owner)
        assert {e["text"] for e in report["effects"]} == {"neither", "keep"}


def test_no_reuse_or_changed_policy():
    b = inbox.new_book()
    checked_rows(b, "visual", range(1, 6), 0, "bars")
    (key,) = learn.propose(b, START.date())
    checked_rows(b, "visual", [6], 1, "bars", aliases=["m1"])
    assert learn.verdict(b, key)["decision"] == "discard"
    assert b["effects"] == []
    b["trials"][key]["spec"]["step"] = 9
    with pytest.raises(ValueError):
        learn.verdict(b, key)


@pytest.mark.parametrize(
    "lose,missing,expected",
    [
        (False, False, "keep"),
        (True, False, "discard"),
        (False, True, "incomplete slate"),
    ],
)
def test_group_comparison_never_loses_a_top_three_keep(lose, missing, expected):
    b = inbox.new_book()
    checked_rows(b, "group", range(1, 6), 0, "keep")
    (key,) = learn.propose(b, START.date())
    for day in (1, 2):
        for pos in range(1, 21):
            if missing and pos == 15:
                continue
            favored = pos % 2 == 0
            if lose and pos <= 4:
                favored = pos == 4
            good = not favored if lose and pos in (3, 4) else pos % 2 == 0
            checked_rows(
                b,
                "group",
                [day * 100 + pos],
                day,
                "keep" if good else "drop",
                family="general" if favored else "alternate",
                slate=str(day),
                rank=pos,
                slate_size=20,
            )
    r = learn.verdict(b, key)
    assert r["decision"] == expected
    if not missing:
        assert r["after"] > r["before"] and r["lost_top"] == lose
    assert bool(b["effects"]) == (expected == "keep")


def group_slate(book, day, votes, favored):
    for rank, vote in enumerate(votes, 1):
        checked_rows(
            book,
            "group",
            [day * 100 + rank],
            day,
            vote,
            family="general" if rank in favored else "alternate",
            slate=str(day),
            rank=rank,
            slate_size=len(votes),
        )


def test_unanimous_slates_cannot_inflate_evidence_for_a_ranking_change():
    book = inbox.new_book()
    checked_rows(book, "group", range(1, 6), 0, "keep")
    (key,) = learn.propose(book, START.date())
    for day in (1, 2):
        group_slate(book, day, ["drop", "keep"], {2})
    group_slate(book, 3, ["keep"] * 20, set())
    group_slate(book, 4, ["drop"] * 20, set())
    assert learn.verdict(book, key) == {"decision": "not enough votes"}
    assert not book["effects"] and "result" not in book["trials"][key]


def test_no_top_keep_can_be_lost_even_on_a_slate_without_drops():
    book = inbox.new_book()
    checked_rows(book, "group", range(1, 6), 0, "keep")
    (key,) = learn.propose(book, START.date())
    for day in (1, 2):
        group_slate(book, day, ["drop", "keep"] * 10, set(range(2, 21, 2)))
    group_slate(book, 3, ["fix", "fix", "keep", "fix"], {4})
    result = learn.verdict(book, key)
    assert result["after"] > result["before"]
    assert result["decision"] == "discard" and result["lost_top"]
    assert not book["effects"]


@pytest.mark.asyncio
async def test_replay_joins_only_the_checked_private_row(monkeypatch):
    from tests.test_daily_real_card_label_set_14562 import (
        _setup_db,
        _AsyncSessionAdapter,
    )
    from app.models.models import RankingGrade

    db, _, one, two = _setup_db()
    adapter = _AsyncSessionAdapter(db)
    book = inbox.new_book()
    checked_rows(book, "words", [8], 0, "typed")
    (row,) = book["signals"].values()
    row.update(key="private", batch="b", position=1)
    for actor, key, word in [
        (two.id, "private", "wrong reviewer"),
        (one.id, "private", "drizzle"),
        (one.id, "other", "wrong item"),
    ]:
        db.add(
            RankingGrade(
                expert=False,
                item_key=key,
                grader=f"user:{actor}",
                note=word,
                grade="shareable",
                surface=inbox.SURFACE,
                position=1,
                slate_id="b",
            )
        )
    db.commit()
    monkeypatch.setattr(service, "load", AsyncMock(return_value=(book, 1)))
    monkeypatch.setattr(service, "save", AsyncMock())

    def first(query, category):
        assert query == "drizzle" and category == "weather"
        return 8

    try:
        result = await service.review(adapter, one.id, offline_first=first)
        assert result["searches"] == dict(first=1, tested=1)
        assert "drizzle" not in json.dumps(result)
        assert "drizzle" not in json.dumps(book["effects"])
        assert (await service.review(adapter, one.id, offline_first=first))["searches"][
            "tested"
        ] == 0
        service.save.assert_awaited_once()
    finally:
        db.close()


@pytest.mark.asyncio
async def test_no_private_parameters_logged_on_failed_cas(caplog):
    from app.services.durable_snapshots import publish_cas_snapshot_in_txn
    from app.utils.durable_state import DurableEnvelope

    doc = DurableEnvelope.build(
        identity="private-subject",
        schema_version="v1",
        source="labeling",
        generated_at=START,
        generation=1,
        payload={"x": "hidden-note"},
    )
    db = SimpleNamespace(execute=AsyncMock(side_effect=RuntimeError("hidden-note")))
    result = await publish_cas_snapshot_in_txn(db, doc, expected_generation=None)
    assert result["status"] == "error"
    assert "hidden-note" not in caplog.text + result["error"]
    assert "private-subject" not in caplog.text


def test_reviewing_signals_for_training_never_posts_a_balance():
    b = inbox.new_book()
    respond(b, [task(i) for i in range(1, 11)], START, "text")
    checks = inbox.followup(
        b, [task(i, "fact") for i in range(11, 21)], START, reserved=set()
    )
    assert len(checks) == 10
    respond(b, checks, START + timedelta(minutes=1), "true")
    repeats = inbox.followup(b, [task(i) for i in range(1, 11)], START, reserved=set())
    assert len(repeats) == 3
    respond(b, repeats, START + timedelta(minutes=2), "text")
    assert all(learn.qualified(row) for row in b["signals"].values())
    assert not b["credits"]
