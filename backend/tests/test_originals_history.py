"""Fictional review histories. Never contact the product or open a schedule."""

from copy import deepcopy
from datetime import date
import json
import sys

import pytest

from app.utils.originals_engine.nightly import _blind_history, main, nightly
from app.utils.originals_engine.originals_identity import Registry
from app.utils.originals_engine.originals_shelves import (
    exposure_keys,
    prompt_key,
    shelves,
)

START = date(2032, 2, 17)
EMPTY = {"game": [], "seen": []}


def candidate(n: int, statement: str, link: str) -> dict:
    return dict(
        id=f"{n:022x}",
        market_ids=[n],
        refs=[f"m{n}"],
        linked=[link],
        kind="comparison.one_against_two",
        category="arts",
        statement=statement,
        stakes="",
        facts=[],
        detail={},
    )


def draw(rows: list[dict], embargo: dict) -> tuple[list[dict], dict]:
    out = shelves(rows, {}, START, set(), embargo)
    return [r for d in out["game"].values() for s in d.values() for r in s], out


def test_review_excludes_old_and_current_aliases_including_options() -> None:
    entries = {
        "m2": {"subject": {"qid": "Q22"}, "options": {"Ash": {"qid": "Q23"}}},
        "m3": {"subject": {"qid": "Q23"}, "options": {"Dune": {"qid": "Q30"}}},
    }
    old = {"seen": ["q:Q11"], "game": ["m2"]}
    before = deepcopy(old)
    history = _blind_history(old, ["q:Q20", "e9"], entries)
    assert old == before
    assert set(history["game"]) == {"m2", "q:Q22", "q:Q23"}
    assert set(history["seen"]) == {"q:Q11", "m2", "q:Q22", "q:Q23", "q:Q20", "e9"}
    rows = [
        candidate(i, f"How many crossed at Pier {i}?", f"q:Q{i}")
        for i in (11, 20, 22, 23, 30)
    ]
    picked, shelves_out = draw(rows, history)
    assert picked == [rows[-1]]
    assert shelves_out["preview"] == shelves_out["search"] == rows[:2]


def test_changed_id_and_source_do_not_restore_reviewed_copy() -> None:
    prior = candidate(1, "Port Cup · How many won?", "q:Q1")
    changed = candidate(2, "PORT cup — how many WON?", "q:Q2")
    other = candidate(3, "Port Cup · How many lost?", "q:Q3")
    reviewed = sorted(exposure_keys(prior))
    assert "m1" in reviewed and prior["id"] in reviewed and "q:Q1" in reviewed
    assert prompt_key(prior["statement"]) == prompt_key(changed["statement"])
    assert "Port" not in str(reviewed)
    selected, out = draw([changed, other], _blind_history(EMPTY, reviewed, {}))
    assert selected == [other] and out["preview"] == [changed]
    private = _blind_history({"seen": [], "game": reviewed}, [], {})
    selected, out = draw([changed, other], private)
    assert selected == [other] and out["preview"] == out["search"] == []


@pytest.mark.parametrize("key", ["q:Q2", "m2", f"{2:022x}"])
def test_single_review_key_is_sufficient(key: str) -> None:
    x = candidate(2, "How far did the ship sail?", "q:Q2")
    assert not draw([x], _blind_history(EMPTY, [key], {}))[0]
    assert draw([x], _blind_history(EMPTY, [], {}))[0] == [x]


@pytest.mark.parametrize(
    "bad", [[" "], [7], ["m0"], ["x14"], ["Q12"], ["prompt:" + "f" * 63], "m1", {}]
)
def test_malformed_review_history_refused(bad: object) -> None:
    with pytest.raises(ValueError):
        _blind_history(EMPTY, bad, {})


def test_bad_history_and_unidentified_copy_refused() -> None:
    with pytest.raises(ValueError):
        _blind_history(None, [], {})
    with pytest.raises(ValueError):
        _blind_history({"game": ["q:Q"], "seen": []}, [], {})
    with pytest.raises(ValueError):
        prompt_key("  ... ")


def test_null_review_file_cannot_silently_disable_protection(
    tmp_path, monkeypatch
) -> None:
    data = tmp_path / "history.json"
    data.write_text("null")
    monkeypatch.setattr(
        sys,
        "argv",
        ["nightly", *(["unused"] * 5), "--reviewed", str(data), "--start", str(START)],
    )
    with pytest.raises(SystemExit) as stop:
        main()
    assert stop.value.code == 2


def test_one_batch_different_panels_no_new_public_exposure() -> None:
    rows = [
        dict(
            id=n,
            ref=f"e{n}",
            type="event",
            name=f"Cloud {n} vs Ash {n}",
            sides=[f"Cloud {n}", f"Ash {n}"],
            category="hockey",
            league="harbor",
            league_label="Harbor Cup",
            scores=[hi, lo],
            winner="home",
            status="completed",
            start="2032-02-10T13:00:00Z",
            at="2032-02-10T22:00:00Z",
            options=[],
            verdicts=["Won", "Lost"],
        )
        for n, hi, lo in [(1, 7, 5), (2, 6, 2)]
    ]
    args = (
        {"as_of": "2032-02-11T12:00:00Z", "rows": rows},
        Registry([], []),
        {},
        START,
        set(),
    )
    old = {"seen": [], "game": ["e1"]}
    normal = nightly(*args, embargo=old)
    blind = nightly(*args, embargo=old, reviewed=[])
    review = nightly(*args, embargo=EMPTY, reviewed=["e2", "e1"])
    assert review == nightly(*args, embargo=EMPTY, reviewed=["e1", "e2", "e1"])
    assert "blind_history" not in normal["receipt"]
    assert normal["pool"] == blind["pool"] == review["pool"]
    assert any(d["primary"] for d in normal["game"].values())
    assert not any(d["primary"] or d["spares"] for d in blind["game"].values())
    assert blind["game"] == review["game"]
    assert not blind["preview"] and not blind["search"] and not blind["collections"]
    assert review["preview"] and review["search"]
    assert not blind["receipt"]["publish"]
    assert blind["receipt"]["blind_history"] != review["receipt"]["blind_history"]
    assert "Cloud" not in json.dumps(review["receipt"])
