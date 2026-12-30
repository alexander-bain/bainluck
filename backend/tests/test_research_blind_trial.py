"""Planted panel, independent power calculation and fail-closed mutations."""

import json
import random
import sys
from math import comb
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tools.research_loop import blind_trial as trial
from tools.research_loop import wave_integrity as audit
from tools.research_loop.schema import sha256_json


def stamp(n):
    return f"2020-01-01T0{n}:00:00Z"


def fixture():
    data = audit.self_fixture()
    for i in range(1, 11):
        if i != 7:
            data["offers"].append(
                {
                    "version": f"w{i}",
                    "stories": ["s0"],
                    "answered": False,
                    "offer": f"extra{i}",
                }
            )
    for i, a in enumerate(data["market_atoms"]):
        a.update(
            predicate="outcome",
            domain="culture",
            price=0.375 if i % 2 else 0.175,
            event=f"event{i}",
            proposition=f"prop{i}",
            deadline_family=f"deadline{i}",
            label=f"Outcome {i}",
            eligible=True,
        )
    atoms = {a["key"]: a for a in data["market_atoms"]}
    data["forecasts"] = []
    for i in range(150):
        j = i % 25
        r = {
            "key": f"slot{i}",
            "members": [f"m{10 + 2 * i}", f"m{11 + 2 * i}"],
            "control": False,
            "max_e1": 0.48 if j < 15 else 0.42 if j < 20 else 0.22,
            "residual": 0.48 if j < 15 else 0.22 if j < 20 else 0.42,
            "panel": i // 25,
            "draw_commitment": sha256_json([472, stamp(2)]),
            "chance": 0.25 if j < 20 else 0.65,
            "category": "Culture",
            "frozen": stamp(1),
            "expires": stamp(8),
            "audience": sha256_json("fixture"),
            "weight": 10,
            "verified": True,
        }
        r["display_hash"] = sha256_json(trial.face(r, atoms))
        data["forecasts"].append(r)
    return data


def compile_fixture(data):
    pytest.importorskip("scipy.optimize")
    return trial.compile_trial(data, audit.commitment(data), seed=472, stamp=stamp(2))


def reference(n):
    win = 0.65 * 0.75
    loss = 0.35 * 0.25
    return sum(
        comb(n, d) * comb(d, k) * win**k * loss ** (d - k) * (1 - win - loss) ** (n - d)
        for d in range(n + 1)
        for k in range(d // 2 + 1, d + 1)
        if 40 * sum(comb(d, x) for x in range(k, d + 1)) <= 2**d
    )


def test_exact_power_and_replay():
    data = fixture()
    blind, m, pin = compile_fixture(data)
    assert len(blind) == 90 and m["audit"]["cards"] == 150
    assert m["power"] == pytest.approx(reference(30))
    assert max(reference(x * 5) for x in range(1, 6)) < 0.80 <= m["power"]
    assert m["proof"]["path"] == "scipy.optimize.milp"
    assert all(set(card) == {"draft_id", "card"} for card in blind)
    assert len(m["tickets"]) == 3003
    for slot in range(15):
        assert sum(w for t, w in m["tickets"] if slot in t) == 1001
    for rows in data.values():
        random.Random(472).shuffle(rows)
    assert compile_fixture(data) == (blind, m, pin)
    assert pin == sha256_json(json.loads(json.dumps(m)))


def answers(blind, m):
    return [
        {
            "draft_id": c["draft_id"],
            "audience": sha256_json("fixture"),
            "offered": stamp(3),
            "graded": stamp(4),
            "display_hash": sha256_json(c["card"]),
            "grade": "great"
            if int(m["mapping"][c["draft_id"]][4:]) % 25 >= 20
            else "keep",
        }
        for c in blind
    ]


def test_score_matches_full_contrast_and_rejects_tampering():
    blind, m, pin = compile_fixture(fixture())
    saves = answers(blind, m)
    report = trial.score(blind, m, pin, saves, first_saves=receipts(pin, saves))
    assert report["delta_great20"] == 5
    assert report["matched_p"] == 2 / 2**30
    assert report["ht_per20"][1]["great"] == 5
    assert report["ht_per20"][0]["keep"] == 20
    for bad in [
        saves[:-1],
        saves + saves[:1],
        *[
            [{**saves[0], k: v}] + saves[1:]
            for k, v in (
                ("audience", "other"),
                ("offered", stamp(0)),
                ("display_hash", "other"),
                ("grade", "both"),
            )
        ],
    ]:
        with pytest.raises(ValueError):
            trial.score(blind, m, pin, bad, first_saves=receipts(pin, saves))
    with pytest.raises(ValueError):
        trial.score(blind[::-1], m, pin, saves, first_saves=receipts(pin, saves))
    for field in ("proof", "tickets", "forecast", "mapping", "power"):
        with pytest.raises(ValueError):
            trial.score(
                blind, {**m, field: None}, pin, saves, first_saves=receipts(pin, saves)
            )


@pytest.mark.parametrize(
    "case",
    [
        "history",
        "secondary",
        "active",
        "deadline",
        "stale",
        "copy",
        "audience",
        "chance",
        "control",
        "unmatched",
        "short",
    ],
)
def test_even_repinned_defects_fail(case):
    data = fixture()
    r = data["forecasts"][0]
    if case == "history":
        data["offers"].pop()
    elif case == "secondary":
        data["market_atoms"][10]["secondary"].append("t3")
    elif case == "active":
        data["market_atoms"][10]["active_game"] = True
    elif case == "deadline":
        data["market_atoms"][10]["deadline_family"] = "deadline11"
    elif case == "stale":
        r["expires"] = stamp(2)
    elif case == "copy":
        data["market_atoms"][10]["label"] = "Other result"
    elif case == "audience":
        r["audience"] = sha256_json("other")
    elif case == "chance":
        data["forecasts"][24]["chance"] = 0.25
    elif case == "control":
        data["forecasts"][24]["control"] = True
    elif case == "unmatched":
        data["forecasts"][24]["max_e1"] = 0.42
        data["forecasts"][24]["residual"] = 0.1
    else:
        data["forecasts"].pop()
    with pytest.raises(ValueError):
        compile_fixture(data)


def test_low_power_even_at_target():
    data = fixture()
    rows = data["forecasts"]
    panels, _ = trial._panels(rows)
    by_key = {r["key"]: r for r in rows}
    # The same +2 mean with three deterministic wins, a deterministic
    # loss and one fair contest per panel produces only 65.97% power.
    for cell in panels:
        for i, (a, b) in enumerate(cell["changes"]):
            by_key[a]["chance"], by_key[b]["chance"] = (
                (0, 1) if i < 3 else (1, 0) if i == 3 else (0.5, 0.5)
            )
    with pytest.raises(ValueError, match="power"):
        trial._panels(rows)


def test_cannot_redraw_or_shift_registration():
    data = fixture()
    for seed, hour in ((471, 2), (472, 3)):
        with pytest.raises(ValueError, match="preregistered"):
            trial.compile_trial(
                data, audit.commitment(data), seed=seed, stamp=stamp(hour)
            )


def test_missing_inventory_and_daily():
    assert trial.readiness([0] * 6, []) == {
        "certified": False,
        "missing_history": 11,
        "missing_union": 150,
        "missing_draw": 90,
    }
    days = tuple(range(5))

    def row(i):
        return {
            "id": i,
            "q": f"Sample Orchestra {i}",
            "cat": "Culture",
            "t": "Culture",
            "label": f"Musician {i}",
            "eligible_days": days,
            "active_game": False,
            "exposure_clear": True,
            "brief_clear": True,
            "price": 0.2 * i,
        }

    a, b = row(1), row(2)
    out = trial.daily_counts([a, b], days=days)
    assert out == {"days": 5, "eligible_markets": 2, "suggestions": 1}
    for mutation in (
        {"cat": "Esports"},
        {"brief_clear": False},
        {"active_game": True},
        {"price": 0.97},
        {"label": "Wins the election"},
        {"eligible_days": [1, 2]},
        {"exposure_clear": False},
    ):
        assert trial.daily_counts([a, {**b, **mutation}], days=days)["suggestions"] == 0


def test_lossy_label_blocked_before_fingerprint():
    data = fixture()
    a = {r["key"]: r for r in data["market_atoms"]}
    r = data["forecasts"][0]
    a[r["members"][1]]["label"] = (
        "A very long description of the venue for the festival orchestra performing a new work before June"
    )
    with pytest.raises(ValueError, match="blind face"):
        trial.face(r, a)


def test_revision_only_cannot_replace_first_saves():
    blind, m, pin = compile_fixture(fixture())
    first = answers(blind, m)
    revised = [
        {**r, "grade": "great" if r["grade"] == "keep" else "keep", "graded": stamp(6)}
        for r in first
    ]
    with pytest.raises(ValueError, match="first saves"):
        trial.score(blind, m, pin, revised, first_saves=receipts(pin, first))
    with pytest.raises(ValueError, match="first saves"):
        trial.score(blind, m, pin, first, first_saves={})
    stable = trial.score(blind, m, pin, first[::-1], first_saves=receipts(pin, first))
    assert stable["discordant_swaps"] == 30
    same = {k for cell in m["panels"] for k in cell["changes"][0]}
    for r in first:
        r["grade"] = "great" if m["mapping"][r["draft_id"]] in same else "keep"
    concordant = trial.score(blind, m, pin, first, first_saves=receipts(pin, first))
    assert concordant["variable_panels"] == 6
    assert concordant["matched_p"] == 1 and concordant["discordant_swaps"] == 0


def receipts(pin, rows):
    return {r["draft_id"]: sha256_json([pin, r]) for r in rows}
