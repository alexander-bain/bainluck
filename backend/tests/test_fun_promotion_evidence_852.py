"""Fictional slates for the nightly inbox decision. No catalog or saved votes."""

import importlib
import sys
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from itertools import count, islice
from pathlib import Path

import pytest


@pytest.fixture
def nightly(monkeypatch):
    monkeypatch.syspath_prepend(
        str(Path(__file__).resolve().parents[2] / "tools/exceptional")
    )
    return importlib.import_module("nightly")


def slate(n, size, old_hits, new_hits, shared_hits=0):
    now = datetime(2025, 1, 1, tzinfo=timezone.utc)
    keys = list(
        islice((x for i in count() if n.r.practice(x := f"fun:paper:harbor-{i}")), 101)
    )
    items = [
        n.r.Market(k, f"Will ferry {i} return?", f"boat {i}", {})
        for i, k in enumerate(keys)
    ]
    previous = n.serialize(
        n.r.fit({keys[-1]: items[-1]}, {keys[-1]: "keep"}, variant="text")
    )
    data = dict(
        training=[asdict(items[-1])],
        answers=[
            dict(
                item_key=keys[-1],
                answer="great",
                time=(now - timedelta(hours=1)).isoformat(),
            )
        ],
        day=(now + timedelta(days=1)).date().isoformat(),
        comparisons={"count": 0, "rows": []},
        candidates=[asdict(item) for item in items[:-1]],
        variant="text",
    )
    plan, _ = n.plan(data, previous, now)
    # Exactly size exclusive slots per side. The rest of the slate is shared.
    keys = keys[:-1]
    plan["old"] = keys
    plan["new"] = keys[size : 20 + size] + keys[:size] + keys[20 + size :]
    hits = keys[:old_hits] + keys[size : size + shared_hits] + keys[20 : 20 + new_hits]
    votes = [
        dict(
            item_key=k,
            answer="great" if k in hits else "keep",
            time=(now + timedelta(hours=2)).isoformat(),
        )
        for k in keys
    ]
    return plan, votes


def decide(n, plan, votes):
    return n.decide(plan, votes, n.r.fingerprint(n.canonical(plan)))


def test_standalone_cannot_select_a_model_from_unbound_votes(
    nightly, tmp_path, monkeypatch, capsys
):
    plan, rows = slate(nightly, 3, 0, 3)
    for row in rows:
        row.update(
            grader="user:2" if row["answer"] == "great" else "user:1",
            set="other" if row["answer"] == "great" else "test",
            saved_title_sha256=nightly.r.fingerprint("Changed wording"),
        )
    # The arithmetic alone would replace the incumbent.
    assert decide(nightly, plan, rows)[0]["promote"]
    day = tmp_path / "day"
    day.mkdir(mode=0o700)
    pin = nightly.lock(day / "freeze.json", plan)
    path = tmp_path / "votes.json"
    nightly.lock(path, dict(batch_id="test", count=len(rows), rows=rows))
    monkeypatch.setattr(
        sys, "argv", ["nightly", "score", str(day), str(path), "--freeze", pin]
    )
    monkeypatch.setattr(nightly, "read", lambda _: pytest.fail("opened a file"))
    with pytest.raises(SystemExit) as exc:
        nightly.main()
    assert exc.value.code == 2
    assert "cycle.py" in capsys.readouterr().err
    assert {f.name for f in day.iterdir()} == {"freeze.json"}


def test_standalone_still_builds_a_reference(nightly, tmp_path, monkeypatch, capsys):
    keys = list(
        islice(
            (k for i in count() if nightly.r.practice(k := f"fun:paper:pier-{i}")), 3
        )
    )
    markets = [
        asdict(nightly.r.Market(k, f"Will pier {i} close?", f"pier {i}", {}))
        for i, k in enumerate(keys)
    ]
    source = tmp_path / "input.json"
    nightly.lock(
        source,
        dict(
            day="2025-01-02",
            training=markets[:1],
            answers=[
                dict(item_key=keys[0], answer="keep", time="2025-01-01T00:00:00Z")
            ],
            comparisons=dict(count=0, rows=[]),
            candidates=markets[1:],
            variant="text",
        ),
    )
    folder = tmp_path / "reference"
    monkeypatch.setattr(sys, "argv", ["nightly", "prepare", str(folder), str(source)])
    monkeypatch.setattr(nightly.os, "umask", lambda _: None)
    nightly.main()
    day = folder / "2025-01-02"
    frozen = nightly.read(day / "freeze.json")
    assert (
        nightly.r.fingerprint(nightly.canonical(frozen))
        == capsys.readouterr().out.strip()
    )
    assert nightly.read(day / "reference.json") == frozen["candidate"]
    assert {p.name for p in day.iterdir()} == {
        "freeze.json",
        "reference.json",
        "pairs.json",
    }


def test_a_nominal_win_can_be_too_weak_to_switch(nightly):
    plan, rows = slate(nightly, 20, 1, 5)
    result, model = decide(nightly, plan, rows)
    assert nightly.r.wins(result["before"], result["after"])
    assert not result["promote"] and model == plan["incumbent"]


@pytest.mark.parametrize("shared_hits", [0, 17])
def test_shared_grades_cancel_and_exact_boundary_counts(nightly, shared_hits):
    # Three of three vs zero of three. One allocation in twenty clears the bar.
    plan, rows = slate(nightly, 3, 0, 3, shared_hits)
    result, model = decide(nightly, plan, rows[::-1])
    assert result["evidence"] == dict(exclusive_per_side=3, favorable=1, possible=20)
    assert result["promote"] and model == plan["candidate"]
    # Same difference, one more unused slot per side: 4 out of 56.
    plan, rows = slate(nightly, 4, 0, 3)
    result, model = decide(nightly, plan, rows)
    assert result["evidence"] == dict(exclusive_per_side=4, favorable=4, possible=56)
    assert not result["promote"] and model == plan["incumbent"]


def test_identical_and_losing_orders_never_switch(nightly):
    for size, old, new in [(0, 0, 0), (20, 19, 0), (20, 20, 20), (18, 18, 17)]:
        plan, rows = slate(nightly, size, old, new)
        result, model = decide(nightly, plan, rows)
        assert not result["promote"] and model == plan["incumbent"]


def test_a_clear_win_still_needs_breadth_and_useful_alternatives(nightly):
    plan, rows = slate(nightly, 20, 0, 12)
    assert decide(nightly, plan, rows)[0]["promote"]
    rows[39]["answer"] = "dull"
    assert not decide(nightly, plan, rows)[0]["promote"]
    rows[39]["answer"] = "keep"
    plan["subjects"][rows[39]["item_key"]] = ""
    assert not decide(nightly, plan, rows)[0]["promote"]


def test_pin_protects_policy_and_old_frozen_results_still_replay(nightly):
    plan, rows = slate(nightly, 20, 1, 5)
    pin = nightly.r.fingerprint(nightly.canonical(plan))
    del plan["promotion_test"]
    with pytest.raises(ValueError, match="Wrong freeze"):
        nightly.decide(plan, rows, pin)
    legacy, model = decide(nightly, plan, rows)
    assert legacy["promote"] and model == plan["candidate"] and "evidence" not in legacy
    for field in (None, True, "unsupported"):
        with pytest.raises(ValueError):
            decide(nightly, {**plan, "promotion_test": field}, rows)
