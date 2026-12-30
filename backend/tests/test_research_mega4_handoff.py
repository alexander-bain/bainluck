import json
import sys
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from tools.research_loop import blind_trial as trial
from tools.research_loop import production_handoff as h

BATCH = "label-drafts-synthetic"
START = "2020-01-01T00:00:00Z"
END = "2020-01-01T12:00:00Z"


def evidence(batch, forecast, pin):
    pairs = {}
    legs = {}
    for r in forecast:
        pairs[r["key"]] = {
            "members": list(r["members"]),
            "display_hash": r["display_hash"],
            "pair_clear": True,
        }
        for k, probability in zip(r["members"], (0.25, 0.45), strict=True):
            legs[k] = {
                "component": k,
                "story": k,
                "probability": probability,
                "eligible": True,
                "unseen": True,
                "reserved": False,
                "active_game": False,
                "visible": True,
                "retired": False,
            }
    return {
        "batch_id": batch,
        "manifest_sha256": pin,
        "snapshot_id": "fixture",
        "history_complete": True,
        "active_roster_complete": True,
        "first_offer_pending": True,
        "checker_pass": True,
        "checked_at": START,
        "expires": END,
        "pairs": pairs,
        "legs": legs,
    }


def example():
    seed = 7
    snapshot = h.sha256_json("fixture")
    forecast = []
    for j in range(7):
        for i in range(25):
            k = f"f{j}-{i}"
            forecast.append(
                {
                    "key": k,
                    "bridge_family": "sample",
                    "topic": "sample",
                    "control": False,
                    "chance": 0.25 if i < 20 else 0.65,
                    "audience": h.sha256_json("test"),
                    "draw_commitment": h.sha256_json([seed, START, 7]),
                    "members": [k + "a", k + "b"],
                    "panel": j,
                    "verified": True,
                    "display_hash": h.sha256_json({"sample": k}),
                    "max_e1": 0.48 if i < 15 else 0.42 if i < 20 else 0.22,
                    "residual": 0.48 if i < 15 else 0.22 if i < 20 else 0.42,
                    "frozen": START,
                    "expires": END,
                }
            )
    indexed = {row["key"]: row for row in forecast}
    design = trial._design([indexed[k] for k in sorted(indexed)], snapshot, seed, 7)
    blind = [
        {"draft_id": token, "card": {"sample": k}}
        for token, k in design["mapping"].items()
    ]
    manifest = {
        **design,
        "forecast": forecast,
        "seed": seed,
        "input_sha256": snapshot,
        "member_facts": {
            k: {"story": k, "probability": p}
            for r in forecast
            for k, p in zip(r["members"], (0.25, 0.45), strict=True)
        },
        "stamp": START,
        "blind_sha256": h.sha256_json(blind),
        "audit": {"cards": 175, "forecast_sha256": h.sha256_json(indexed)},
        "certified": True,
    }
    pin = h.sha256_json(manifest)
    return blind, manifest, evidence(BATCH, forecast, pin)


def compile_example(blind, m, r):
    return h.seal_body(
        BATCH,
        blind,
        m,
        r,
        manifest_pin=h.sha256_json(m),
        receipt_pin=h.sha256_json(r),
        at=START,
    )


def test_seal_contract():
    b, m, r = example()
    body = compile_example(b, m, r)
    assert set(body) == {
        "snapshot_id",
        "is_historical_backfill",
        "items",
        "manifest_sha256",
    }
    assert body["is_historical_backfill"] is False
    assert len(body["items"]) == 90
    assert h.Counter(i["arm"] for i in body["items"].values()) == {
        "baseline": 35,
        "challenger": 35,
        "common": 20,
    }
    digest = body.pop("manifest_sha256")
    raw = json.dumps({"batch_id": BATCH, **body}, sort_keys=True, separators=(",", ":"))
    assert sha256(raw.encode()).hexdigest() == digest


def test_handoff_replays_after_private_json_round_trip():
    b, m, r = example()
    expected = compile_example(b, m, r)
    # Object order and tuple representation change on disk. Card order stays fixed.
    assert (
        compile_example(*json.loads(json.dumps([b, m, r], sort_keys=True))) == expected
    )


@pytest.mark.parametrize(
    "defect",
    [
        "short",
        "scores",
        "arm",
        "match",
        "common",
        "order",
        "weight",
        "tickets",
        "seed",
        "commitment",
        "digest",
        "audience",
        "missing",
    ],
)
def test_handoff_replays_rankings_and_draw_after_repinning(defect):
    b, m, r = example()
    records = {row["key"]: row for row in m["forecast"]}
    panel = m["panels"][0]
    a, c = panel["changes"][0]
    if defect == "short":
        # Declared 35 changes per arm, actual 25. All 90 faces still agree.
        for cell, n in zip(m["panels"], (4, 4, 4, 4, 3, 3, 3), strict=True):
            for pair in cell["changes"][n:]:
                for key in pair:
                    records[key]["residual"] = records[key]["max_e1"]
    if defect == "scores":
        # Preserve the counts, strata and power by exchanging both score vectors.
        for field in ("residual", "max_e1", "chance"):
            records[a][field], records[c][field] = records[c][field], records[a][field]
    if defect == "arm":
        panel["changes"][0] = (c, a)
    if defect == "match":
        u, v = panel["changes"][1]
        panel["changes"][:2] = [(a, v), (u, c)]
    if defect == "common":
        old = panel["draw"][0]
        new = next(k for k in panel["shared"] if k not in panel["draw"])
        panel["draw"] = [new, *panel["draw"][1:]]
        face = next(x for x in b if m["mapping"][x["draft_id"]] == old)
        del m["mapping"][face["draft_id"]]
        token = h.sha256_json([m["input_sha256"], m["seed"], new])[:24]
        m["mapping"][token] = new
        face.update(draft_id=token, card={"sample": new})
    if defect == "order":
        b.reverse()
    if defect == "weight":
        panel["conditional_weight"] = [1, 1]
    if defect == "tickets":
        m["tickets"]["two"] += 1
    if defect == "seed":
        m["seed"] += 1
    if defect == "commitment":
        records["f0-14"]["draw_commitment"] = h.sha256_json("different")
    if defect == "audience":
        records["f0-14"]["audience"] = h.sha256_json("another")
    if defect == "missing":
        del m["input_sha256"]
    if defect != "digest":
        m["audit"]["forecast_sha256"] = h.sha256_json(records)
    else:
        records["f0-14"]["residual"] -= 0.001
    m["blind_sha256"] = h.sha256_json(b)
    r["manifest_sha256"] = h.sha256_json(m)
    with pytest.raises(ValueError, match="handoff evidence"):
        compile_example(b, m, r)


def test_live_seal_item_key_is_the_blind_draft_id():
    b, m, r = example()
    items = compile_example(b, m, r)["items"]
    assert set(items) == {row["draft_id"] for row in b}
    assert set(items).isdisjoint(m["mapping"].values())
    by_key = {row["key"]: row for row in m["forecast"]}
    for token, item in items.items():
        assert item["item_key"] == token
        forecast = by_key[m["mapping"][token]]
        assert item["atom_ids"] == forecast["members"]
        assert item["frozen_scores"]["display_sha256"] == forecast["display_hash"]


@pytest.mark.parametrize("slot", ["f0-0", "f0-14", "f2-15", "f6-21"])
@pytest.mark.parametrize("stage", ["freeze", "offer"])
@pytest.mark.parametrize(
    "value", [None, True, "0.45", -0.01, 0.29, 0.32999, 0.55001, 1.01, float("nan")]
)
def test_competitive_evidence_required_across_union(slot, stage, value):
    b, m, r = example()
    facts = m["member_facts"] if stage == "freeze" else r["legs"]
    facts[slot + "b"]["probability"] = value
    r["manifest_sha256"] = h.sha256_json(m)
    with pytest.raises(ValueError, match="handoff evidence"):
        compile_example(b, m, r)


@pytest.mark.parametrize("prices", [(0.25, 0.33), (0.55, 0.25)])
def test_competitive_reprice_at_boundary_stays_blind(prices):
    b, m, r = example()
    for k, price in zip(("f0-0a", "f0-0b"), prices, strict=True):
        r["legs"][k]["probability"] = price
    body = compile_example(b, m, r)
    assert len(body["items"]) == 90
    assert "probability" not in json.dumps(body)


@pytest.mark.parametrize("defect", ["legacy", "missing", "substitute", "swap", "twin"])
def test_frozen_members_even_outside_draw(defect):
    b, m, r = example()
    assert "f0-14" not in m["mapping"].values()
    if defect == "legacy":
        del m["member_facts"]
    if defect == "missing":
        del r["legs"]["f0-14a"]["probability"]
    if defect == "substitute":
        m["member_facts"]["other"] = m["member_facts"].pop("f0-14b")
    if defect == "swap":
        a, c = r["legs"]["f0-14a"], r["legs"]["f0-14b"]
        a["story"], c["story"] = c["story"], a["story"]
    if defect == "twin":
        m["forecast"][14]["bridge_family"] = "EQUAL_ODDS_CALIBRATION_TWIN"
    r["manifest_sha256"] = h.sha256_json(m)
    with pytest.raises(ValueError, match="handoff evidence"):
        compile_example(b, m, r)


def test_seven_panel_compiler_to_seal():
    from .test_research_blind_trial_compiler import compile_seven, seven, six

    data = seven()
    # An extra calibration candidate would win on weight, but cannot
    # displace an eligible competitive pair in the same panel.
    data["forecasts"].append(
        {
            **data["forecasts"][0],
            "key": "calibration",
            "weight": 1000,
            "bridge_family": "equal_odds_calibration_twin",
        }
    )
    # A competitive label cannot rescue a close spread either.
    atoms = {a["key"]: a for a in data["market_atoms"]}
    first = data["forecasts"][0]
    atoms["m400"]["price"] = atoms[first["members"][0]]["price"] + 0.02
    data["forecasts"].append(
        {
            **first,
            "members": [first["members"][0], "m400"],
            "key": "tight",
            "weight": 999,
        }
    )
    b, m, pin = compile_seven(data)
    assert all(row["key"] not in {"calibration", "tight"} for row in m["forecast"])
    assert len(m["member_facts"]) == 350
    r = evidence(BATCH, m["forecast"], pin)
    for k, leg in r["legs"].items():
        assert m["member_facts"][k] == {
            "story": atoms[k]["story"],
            "probability": atoms[k]["price"],
        }
        leg.update(story=atoms[k]["story"], probability=atoms[k]["price"])
    r["checked_at"] = six.stamp(3)
    body = h.seal_body(
        BATCH, b, m, r, manifest_pin=pin, receipt_pin=h.sha256_json(r), at=six.stamp(3)
    )
    assert len(body["items"]) == 90
    assert "member_facts" not in json.dumps([b, body])
    data["forecasts"].remove(first)
    with pytest.raises(ValueError, match="short supply"):
        compile_seven(data)


@pytest.mark.parametrize(
    "defect",
    [
        "late",
        "expired",
        "face",
        "repeat",
        "alias",
        "omitted",
        "history",
        "atom",
        "leg",
        "prior",
        "pin",
    ],
)
def test_bad_receipts_even_outside_draw(defect):
    b, m, r = example()
    if defect == "late":
        r["checked_at"] = END
    if defect == "expired":
        r["expires"] = START
    if defect == "face":
        b[0]["card"]["sample"] = "changed"
    if defect == "repeat":
        r["legs"]["f0-14b"]["story"] = "f0-0a"
    if defect == "alias":
        r["legs"]["f0-14b"]["component"] = "F0-0A"
    if defect == "omitted":
        r["pairs"]["f0-14"]["pair_clear"] = False
    if defect == "history":
        r["history_complete"] = False
    if defect == "atom":
        r["pairs"]["f0-14"]["members"].reverse()
    if defect == "leg":
        r["legs"]["f0-14a"]["active_game"] = True
    if defect == "prior":
        r["first_offer_pending"] = False
    if defect == "pin":
        r["manifest_sha256"] = "0" * 64
    with pytest.raises(ValueError):
        compile_example(b, m, r)


def test_daily_split():
    days = list(range(8))
    rows = []
    for i in range(30):
        legs = [
            {
                "active_game": False,
                "current": True,
                "eligible": True,
                "component": f"s{i}-{j}",
                "probability": 0.5 - 0.2 * j,
            }
            for j in range(1 + (i >= 15))
        ]
        rows.append(
            {
                "legs": legs,
                "brief_clear": True,
                "approved_copy": True,
                "exposure_clear": True,
                "eligible_days": days,
                "pair_clear": True,
                "structural": True,
                "monotone": False,
            }
        )
    assert h.reserve_daily(rows, days=days, blocked=set()) == rows
    with pytest.raises(ValueError):
        h.reserve_daily(rows, days=days, blocked={"s4-0"})
    rows[-1]["monotone"] = True
    with pytest.raises(ValueError):
        h.reserve_daily(rows, days=days, blocked=set())


class Links:
    def __init__(self):
        self.parent = {}

    def find(self, k):
        while self.parent.setdefault(k, k) != k:
            k = self.parent[k]
        return k

    def join(self, keys):
        roots = {self.find(k) for k in keys}
        for r in roots:
            self.parent[r] = min(roots)

    def add(self, x):
        self.find(("atom", x["atom_id"]))


@pytest.mark.parametrize("subject", ["sem__primary_entity", "sem__secondary_entity"])
@pytest.mark.parametrize(
    "field",
    [
        "alias_subject_id",
        "primary_entity",
        "normalized_subject_key",
        "entity_key",
        "entity_key_struct",
    ],
)
@pytest.mark.parametrize("reserved", [True, False])
def test_exposure_connectors(subject, field, reserved):
    block = {("atom", "a")}
    a = SimpleNamespace(
        atoms={"a": {"atom_id": "a", subject: "Alpha Beta"}},
        groups=Links(),
        extra=SimpleNamespace(choices=set()),
        seen=set() if reserved else block,
        reserved=block if reserved else set(),
    )
    for alias in ("Alpha Beta", "ALPHA-BETA", "ent_will_alpha_beta"):
        rows = [{"atom_id": "b", field: alias}, {"atom_id": "c", field: "other"}]
        for _ in range(2):
            rows.reverse()

            def files(path, rows=rows):
                if path.endswith(".jsonl"):
                    return []
                return {
                    "markets": [
                        {
                            **v,
                            "source": "synthetic",
                            "external_id": v["atom_id"],
                            "volume_24h": 1,
                            "p_market": 0.3,
                            "resolution_date": END,
                        }
                        for v in rows
                    ]
                }

            r = h.pool_counts(a, files, through=START)
            assert r["outside_known"] == r["window_groups"] == 1 and r["certified"] == 0


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("resolved", [False, True])
@pytest.mark.parametrize("kind", [None, "binary_market", "field_market"])
def test_comparison_first_seen_in_later_catalog(reverse, resolved, kind):
    from tools.research_loop.exposure import choice_identity

    key = choice_identity("fun:example:late")
    binding = SimpleNamespace(choices={key}, resolved={key} if resolved else set())
    a = SimpleNamespace(
        atoms={},
        groups=Links(),
        seen=set(),
        reserved=set(),
        extra=binding,
    )

    def row(k, source, external, **kw):
        return {
            "source": source,
            "external_id": external,
            "atom_id": k,
            "volume_24h": 1,
            "p_market": 0.3,
            "resolution_date": END,
            **kw,
        }

    shown = row("a", "example", "late", sem__secondary_entity="Alpha Beta")
    if resolved:
        # An unavailable connector still excludes its related candidate.
        shown["volume_24h"] = 0
    if kind is not None:
        shown["atom_kind"] = kind
    rows = [
        shown,
        row("b", "example", "other", primary_entity="ALPHA-BETA"),
        row("c", "another", "late"),
        row("d", "example", "different"),
    ]
    if reverse:
        rows.reverse()

    def files(path):
        return [] if path.endswith(".jsonl") else {"markets": rows}

    counts = h.pool_counts(a, files, through=START)
    assert counts["raw"] == 4
    assert counts["outside_known"] == counts["components"] == 2
    assert counts["window"] == counts["window_groups"] == 2
    assert counts["certified"] == 0
    assert binding.choices == {key}
    assert binding.resolved == ({key} if resolved else set())
    assert not a.groups.parent and not a.seen and not a.reserved


@pytest.mark.parametrize("bindings", [None, {"fun:example:raw"}, "unknown"])
def test_absent_or_malformed_exposure_index_is_not_empty_history(bindings):
    a = SimpleNamespace(
        atoms={},
        groups=Links(),
        seen=set(),
        reserved=set(),
        extra=SimpleNamespace(choices=bindings),
    )

    def files(path):
        return [] if path.endswith(".jsonl") else {"markets": []}

    with pytest.raises(ValueError, match="handoff evidence"):
        h.pool_counts(a, files, through=START)


@pytest.mark.parametrize("archived", [False, True])
@pytest.mark.parametrize(
    "left,right,remaining",
    [
        ("unknown", "UNKNOWN", 1),
        ("ent_unknown", "unknown", 1),
        ("Unknown Artist", "ent_unknown_artist", 0),
        ("First Subject", "ent_will_first_subject", 0),
    ],
)
def test_missing_subject_is_not_an_alias(archived, left, right, remaining):
    graph = Links()
    prior = {"atom_id": "a"}
    candidate = {
        "atom_id": "b",
        "source": "example",
        "external_id": "second",
        "volume_24h": 1,
        "p_market": 0.4,
        "resolution_date": END,
    }
    if archived:
        # Only the graph retained the earlier subject fields.
        graph.join([("atom", "a"), ("entity", left)])
        graph.join([("atom", "b"), ("entity", right)])
    else:
        prior["sem__secondary_entity"] = left
        candidate["entity_key"] = right
    a = SimpleNamespace(
        atoms={"a": prior},
        groups=graph,
        extra=SimpleNamespace(choices=set()),
        seen={("atom", "a")},
        reserved=set(),
    )

    def files(path):
        return [] if path.endswith(".jsonl") else {"markets": [candidate]}

    result = h.pool_counts(a, files, through=START)
    assert result["outside_known"] == result["window_groups"] == remaining
    assert result["certified"] == 0
