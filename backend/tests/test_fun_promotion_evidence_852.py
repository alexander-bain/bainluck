"""Fictional slates for the nightly inbox decision. No catalog or saved votes."""

import importlib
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
