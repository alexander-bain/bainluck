"""Call 483 regression using only the original invented cycle fixture."""

import importlib
import sys
from copy import deepcopy
from datetime import timedelta
from itertools import permutations
from pathlib import Path

import pytest
from app.services import fun_choices as service

from tests.test_fun_cycle_852 import NOW, example

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tools.research_loop import practice_replay as guard
from tools.research_loop.schema import sha256_json


@pytest.fixture
def c(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "tools/exceptional"))
    return importlib.import_module("cycle")


def inputs(c, extra):
    doc, _ = example(c)
    size = 60 + extra
    doc["training"] = doc["training"][:size]
    doc["answers"] = doc["answers"][:size]
    for row in doc["answers"][60:]:
        row["set"] = "extra"
    old = c.n.markets(doc["training"])
    for row in doc["answers"]:
        row.update(surface="label_triage", shown_title=old[row["item_key"]].title)
    previous = c.n.serialize(
        c.r.fit(
            {k: old[k] for k in list(old)[:60]},
            {r["item_key"]: r["answer"] for r in doc["answers"][:60]},
            variant="text",
        )
    )
    eligible = set(list(old)[:60])
    packet = {
        "training": doc["training"],
        "answers": doc["answers"],
        "comparisons": doc["comparisons"],
        "variant": "text",
        "day": (NOW.astimezone(c.PT).date() + timedelta(days=1)).isoformat(),
        "candidates": [
            {
                "key": r["key"],
                "title": r["title"],
                "subject": r["subject"],
                "traits": {},
                "chance": r["chance"],
            }
            for r in doc["snapshot"]["markets"]
            if c.practice_key(r["key"])
        ],
    }
    trial, refs = c.n.plan(packet, previous, NOW, pair_keys=eligible)
    assert len(refs["pairs"]) == 30
    at = NOW - timedelta(hours=1)
    date = at.astimezone(c.PT).date().isoformat()
    versions = []
    for i in (0, 1):
        dealt = refs["pairs"][3 * i : 3 * i + 3]
        members = [
            r for r in doc["training"] if any(r["key"] in pair for pair in dealt)
        ]
        choices = [
            c.fun_choices._choice(
                date,
                *(c.fun_choices.Market(k, old[k].title, "", "") for k in pair),
                presentation=False,
            )
            for pair in dealt
        ]
        versions.append(
            {
                "grader": "sample",
                "opened_at": (at + timedelta(minutes=i)).isoformat(),
                "manifest": service.DailyDeck(date, {}, choices, []).manifest(),
                "members": deepcopy(members),
            }
        )
    pins = list(map(sha256_json, versions))
    review = {
        "complete": True,
        "inputs_sha256": guard._inputs_sha256(packet, previous),
        "grader": "sample",
        "through": NOW.isoformat(),
        "versions": pins,
        "accepted": {date: pins[-1]},
        "equivalents": [],
        "saves_sha256": sha256_json([]),
    }
    return (
        packet,
        previous,
        {
            "owner": "sample",
            "review": review,
            "review_sha256": sha256_json(review),
            "versions": versions,
            "saves": [],
        },
        trial,
    )


def answer(packet, history, order):
    manifest = history["versions"][1]["manifest"]
    saves, rows = [], []
    for idx, pos in enumerate(order):
        row = manifest["rows"][pos]
        evidence = {k: v for k, v in row.items() if k not in ("key", "prompts")}
        shared = {
            "item_key": row["key"],
            "time": (NOW - timedelta(minutes=10)).isoformat(),
        }
        rows.append(dict(**shared, **evidence, answer="both"))
        saves.append(
            dict(
                **shared,
                row_id=idx + 1,
                grader="sample",
                surface="label_fun_choice",
                version=sha256_json(history["versions"][1]),
                evidence=evidence,
                raw_grade="neither",
            )
        )
    packet["comparisons"] = {"count": len(rows), "rows": rows}
    history["saves"] = saves[::-1]
    history["review"]["saves_sha256"] = sha256_json(saves)
    history["review_sha256"] = sha256_json(history["review"])


@pytest.mark.parametrize("extra", [39, 40])
def test_replay_all_save_orders_and_every_manifest(c, extra, monkeypatch):
    packet, previous, history, trial = inputs(c, extra)
    expected = sha256_json([trial["old"], trial["new"]])
    original = c.fun_choices.deck
    past = {k for v in history["versions"] for k in v["manifest"]["titles"]}
    allowed = {r["item_key"] for r in packet["answers"][:60]} - past
    observed = []

    def inspect(day, candidates, seen, nominated, *args, **kwargs):
        assert {item.key for item in candidates} == allowed
        assert {key for pair in nominated for key in pair} == allowed
        cards = original(day, candidates, seen, nominated, *args, **kwargs)
        primary = [pair for pair in cards if not pair.repeat_of]
        assert len(primary) == 45
        assert not past.intersection(
            k for pair in primary for k in pair.left.keys() + pair.right.keys()
        )
        observed.append(len(primary))
        return cards

    monkeypatch.setattr(c.fun_choices, "deck", inspect)
    for length in range(4):
        for order in permutations(range(3), length):
            answer(packet, history, order)
            result = guard.replay(c, packet, previous, NOW, **history)
            assert result == {
                "versions": 2,
                "accepted_saves": length,
                "excluded_members": 12,
                "nominations": 24,
                "ranking_sha256": expected,
                "cards": 50,
                "reversals": 5,
            }
            other = {**history, "versions": history["versions"][::-1]}
            assert result == guard.replay(c, packet, previous, NOW, **other)
    assert sum(observed) == 2 * 720


@pytest.mark.parametrize("extra", [39, 40])
def test_incomplete_or_relabelled_history_never_fits(c, extra, monkeypatch):
    packet, previous, history, _ = inputs(c, extra)
    monkeypatch.setattr(c.n, "plan", lambda *a, **kw: pytest.fail("fit reached"))
    rejected = 0
    for length in range(4):
        for order in permutations(range(3), length):
            answer(packet, history, order)
            for mutation in range(8):
                broken = deepcopy(history)
                versions, review = broken["versions"], broken["review"]
                first = versions[0]
                if mutation == 0:
                    versions.pop(0)
                elif mutation == 1:
                    review["versions"].pop(0)
                elif mutation == 2:
                    prefix = first["manifest"]
                    last = prefix["rows"].pop()
                    prefix["count"] -= 1
                    for key in last["left_keys"] + last["right_keys"]:
                        del prefix["titles"][key]
                    first["members"] = [
                        m for m in first["members"] if m["key"] in prefix["titles"]
                    ]
                elif mutation == 3:
                    first["manifest"]["rows"].reverse()
                elif mutation == 4:
                    first["opened_at"] = (NOW - timedelta(minutes=2)).isoformat()
                elif mutation == 5:
                    first["grader"] = "different"
                elif mutation == 6:
                    review["complete"] = False
                else:
                    versions.clear()
                    review["versions"].clear()
                with pytest.raises(ValueError):
                    guard.replay(c, packet, previous, NOW, **broken)
                rejected += 1
    assert rejected == 128


@pytest.mark.parametrize("extra", [39, 40])
def test_repeated_members_reach_the_fallback_dealer(c, extra, monkeypatch):
    """A correct nomination list alone leaves old members in the fallback."""
    packet, previous, history, _ = inputs(c, extra)
    previous_deal, latest = history["versions"]
    past = set(previous_deal["manifest"]["titles"]) | set(latest["manifest"]["titles"])
    eligible = {r["item_key"] for r in packet["answers"][:60]}
    partial = eligible - set(latest["manifest"]["titles"])
    full = eligible - past
    real = c.fun_choices.deck
    repeats = []

    def count(*args, **kwargs):
        cards = real(*args, **kwargs)
        primary = [card for card in cards if not card.repeat_of]
        assert len(primary) == 45
        repeats.append(
            sum(
                len(past.intersection(card.left.keys() + card.right.keys()))
                for card in primary
            )
        )
        return cards

    monkeypatch.setattr(c.fun_choices, "deck", count)
    training = c.n.markets(packet["training"])
    for length in range(4):
        for order in permutations(range(3), length):
            answer(packet, history, order)
            for nominations, fallback in (
                (partial, partial),
                (full, partial),
                (full, full),
            ):
                _, pairs = c.n.plan(packet, previous, NOW, pair_keys=nominations)
                c.comparison_supply(packet, training, pairs, fallback)
    assert repeats == [11, 10, 0] * 16


def test_review_binds_training_candidates_model_and_complete_inventory(c, monkeypatch):
    packet, previous, history, _ = inputs(c, 40)
    answer(packet, history, (0, 1))
    monkeypatch.setattr(c.n, "plan", lambda *a, **kw: pytest.fail("fit reached"))
    for mutation in range(7):
        p, h, model = deepcopy((packet, history, previous))
        if mutation == 0:
            p["day"] = (NOW.date() + timedelta(days=2)).isoformat()
        elif mutation == 1:
            p["answers"][0]["answer"] = "great"
        elif mutation == 2:
            p["candidates"].reverse()
        elif mutation == 3:
            model["seen"].pop()
        elif mutation == 4:
            # Self-consistent partial history cannot replace the external pin.
            h["versions"].pop(0)
            h["review"]["versions"].pop(0)
        elif mutation == 5:
            p["comparisons"]["rows"].reverse()
        else:
            p["comparisons"]["rows"][0]["answer"] = "neither"
        with pytest.raises(ValueError):
            guard.replay(c, p, model, NOW, **h)


def test_even_reviewed_data_must_match_original_sides_and_grader(c, monkeypatch):
    packet, previous, history, _ = inputs(c, 40)
    answer(packet, history, (0, 1))
    monkeypatch.setattr(c.n, "plan", lambda *a, **kw: pytest.fail("fit reached"))
    for mutation in range(13):
        p, h = deepcopy((packet, history))
        single = p["answers"][0]
        save = h["saves"][-1]
        review = h["review"]
        if mutation == 0:
            single["grader"] = "another"
        elif mutation == 1:
            single["surface"] = "label_claim"
        elif mutation == 2:
            single["time"] = NOW.isoformat()
        elif mutation == 3:
            single["shown_title"] += " changed"
        elif mutation == 4:
            save["grader"] = "another"
        elif mutation == 5:
            save["surface"] = "label_claim"
        elif mutation == 6:
            save["time"] = (NOW - timedelta(hours=2)).isoformat()
        elif mutation == 7:
            save["version"] = review["versions"][0]
        elif mutation == 8:
            save["raw_grade"] = "dull"
        elif mutation == 9:
            evidence = save["evidence"]
            evidence["left_keys"], evidence["right_keys"] = (
                evidence["right_keys"],
                evidence["left_keys"],
            )
            p["comparisons"]["rows"][0].update(evidence)
        elif mutation == 10:
            key = save["evidence"]["left_keys"][0]
            next(r for r in p["training"] if r["key"] == key)["title"] += " changed"
            next(r for r in p["answers"] if r["item_key"] == key)["shown_title"] += (
                " changed"
            )
        elif mutation == 11:
            review["complete"] = False
        else:
            save["row_id"] = h["saves"][0]["row_id"]
        review["inputs_sha256"] = guard._inputs_sha256(p, previous)
        review["saves_sha256"] = sha256_json(h["saves"][::-1])
        h["review_sha256"] = sha256_json(review)
        with pytest.raises(ValueError):
            guard.replay(c, p, previous, NOW, **h)


def test_exposure_transitively_follows_generated_names_wording_family_and_equal_ids(c):
    from itertools import count

    source = (f"fun:paper:old-{i}" for i in count())
    keys = {letter: next(k for k in source if c.practice_key(k)) for letter in "abcdef"}

    def market(key, name, title, family=""):
        return c.r.Market(keys[key], title, name, {}, family=family)

    exposed = market("a", "ent_will_hazel_field", "First")
    pool = [
        market("b", "Hazel Field", "Second"),
        market("c", "Other", " SECOND ", "event"),
        market("d", "New", "Third", "event"),
        market("e", "Fourth", "Fourth"),
        market("f", "Different", "Fifth"),
    ]
    assert guard._blocked(c, [exposed], pool, [(keys["d"], keys["e"])]) == {
        keys[x] for x in "abcde"
    }
