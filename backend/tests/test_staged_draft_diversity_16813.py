"""Synthetic, in-memory controls for Wave 3 and the four practice envelopes."""

from __future__ import annotations

import json
import stat
from collections import Counter
from copy import deepcopy
from itertools import combinations

import pytest
from app.services import private_card_drafts

from scripts import derived_cu_parity as parity
from scripts import inspect_staged_draft_diversity as audit
from scripts import stage_wave_three_derived_cu as stage
from scripts import staged_draft_reopen as replay
from scripts import wave_three_fixtures as wave


@pytest.fixture(scope="module")
def original():
    return audit.rehearsals()


@pytest.fixture
def sample(original):
    return deepcopy(original)


async def test_all_four_reopen_with_no_inbox_writes_or_impressions(original, monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("unexpected inbox access")

    for name in ("import_batch", "listing", "detail"):
        monkeypatch.setattr(private_card_drafts, name, forbidden)
    report = await audit.inspect_batches(*original)
    assert report["reopened"] == {"Wave 1": 30, "Wave 2": 30, "Wave 3": 30, "Flagships": 4}
    assert report["snapshot_rows"] == 20
    assert report["formats"]["Wave 3"] == {"duels": 15, "facts": 6, "ranges": 9}
    assert report["distinct_claims"] == 145
    assert report["distinct_duel_pairs"] == 35
    assert report["distinct_entity_sets"] == 81
    assert report["distinct_competitions"] == 129
    assert report["largest_series"] == 13
    assert report["faults"] == {}
    positions = Counter(i for slots in report["wave_three_positions"].values() for i in slots)
    assert positions == {
        i: 2 if c["card_kind"] == audit.review.DUEL else 1
        for i, c in enumerate(original[1][2], 1)
    }
    for counts in report["wave_three_by_topic"].values():
        assert counts["duels"] == 6
        assert counts.get("facts", 0) + counts.get("ranges", 0) == 3


def test_duels_have_cited_bridges_across_all_ten_world_combinations(original):
    bodies, evidence = original
    catalog = {e["seed_id"]: e for e in audit.staging.load_catalog().values()}
    worlds, entrants, winners = set(), set(), Counter()
    for draft, candidate in zip(bodies[2]["drafts"], evidence[2], strict=True):
        assert draft["draft_id"].startswith("practice:")
        assert not audit._FOOTBALL.search(json.dumps(draft["card"]))
        assert draft["card"]["date_line"] == wave.STAMP
        if candidate["card_kind"] != audit.review.DUEL:
            continue
        worlds.add(frozenset(candidate["worlds"]))
        a, b = candidate["side_a"], candidate["side_b"]
        assert 3 <= abs(a["percent"] - b["percent"]) <= 25
        winners[a["percent"] > b["percent"]] += 1
        assert catalog[a["seed_id"]]["domain"] != catalog[b["seed_id"]]["domain"]
        for side in (a, b):
            entrants.add(side["seed_id"])
            fact = catalog[side["seed_id"]]["verified_facts"][candidate["fact_key"]]
            assert side["citation"] == fact
            assert fact["value"] == candidate["fact_value"]
    assert worlds == {frozenset(pair) for pair in combinations(audit._TOPICS, 2)}
    assert len(entrants) == 30
    assert min(winners.values()) >= 6 and len(winners) == 2


def test_rodeo_partitions_and_disjoint_count_bands(original):
    _, evidence = original
    rows = {c["market_id"]: c for c in evidence[2] if c["card_kind"] != audit.review.DUEL}
    for i, (_, quotes) in enumerate(wave.GROUPS):
        group = rows[9_275_000 + i]
        assert group["unknown_mass"] == 0
        formula = group["formula"]
        assert formula["unknown_share"] == 0
        assert len(formula["matched_outcome_ids"]) == 2
        assert group["answer_rp"] == sum(quotes[:2])
    for i, field in enumerate(wave.COUNTS):
        card = rows[9_290_000 + i]
        slots = (2, 3) if field.at_least_two else (0, 1)
        assert card["formula"]["outcome_ids"] == [card["market_id"] * 10 + n for n in slots]
        assert card["answer_rp"] == sum(field.quotes[n] for n in slots)


async def test_different_side_contests_can_still_overload_one_series(sample):
    bodies, evidence = sample
    for i, candidate in enumerate(evidence[2][:2]):
        _, *others = candidate["competitions"]
        candidate["competitions"] = (f"PGA opener synthetic round {i}", *others)
    with pytest.raises(ValueError, match="series_dominance"):
        await audit.inspect_batches(bodies, evidence)


@pytest.mark.parametrize("case", ["reversed", "event", "twin", "prior", "uncited", "same_world"])
async def test_relabeling_a_repeat_or_losing_evidence_fails_closed(sample, case):
    bodies, evidence = sample
    a, b = [c for c in evidence[2] if c["card_kind"] == audit.review.DUEL][:2]
    if case == "reversed":
        b["side_a"], b["side_b"] = a["side_b"], a["side_a"]
        b.update({k: a[k] for k in ("fact_value", "gap_rp")})
        reason = "duplicate_pair"
    elif case == "event":
        b["competitions"] = (a["competitions"][0].upper() + " 2030 winner", b["competitions"][1])
        reason = "competition_repeat"
    elif case == "twin":
        b["side_a"]["market_id"] = a["side_b"]["market_id"]
        reason = "preview_drift"
    elif case == "prior":
        bodies[2]["drafts"][0]["card"]["prompt_text"] = bodies[0]["drafts"][0]["card"]["prompt_text"]
        reason = "duplicate_claim"
    elif case == "uncited":
        b["side_a"]["citation"]["value"] = "unverified"
        reason = "duel_evidence"
    else:
        b["worlds"] = ("tech", "tech")
        reason = "duel_evidence"
    with pytest.raises(ValueError, match=reason):
        await audit.inspect_batches(bodies, evidence)


@pytest.mark.parametrize(
    "text,code",
    [
        ("The forecast pegs this at 64%.", "spoiler"),
        ("A trader on Kalshi set the odds.", "banned_language"),
        ("The gap_rp is stored beside the answer.", "price_or_formula"),
        ("The Super Bowl winner receives a trophy.", "excluded_competition"),
        ("A hurricane makes landfall.", "off_brand"),
    ],
)
def test_final_visible_lines_are_screened(sample, text, code):
    bodies, evidence = sample
    i = next(i for i, c in enumerate(evidence[2]) if c["card_kind"] == audit.review.DUEL)
    card = bodies[2]["drafts"][i]["card"]
    card["preview_rows"][1]["label"] = text
    assert code in audit._screen(card, evidence[2][i], third=True)


@pytest.mark.parametrize("case", ["percent", "formula", "display", "snapshot", "sealed", "edited_id", "metadata"])
async def test_protected_fields_never_reach_a_gradeable_batch(sample, case):
    bodies, evidence = sample
    draft = next(d for d in bodies[2]["drafts"] if d["card"].get("preview_rows"))
    if case == "percent":
        draft["card"]["preview_rows"][0]["percent"] = 60
    elif case == "formula":
        draft["card"]["formula"] = {"answer": 60}
    elif case == "display":
        draft["card"]["preview_rows"][0]["display_value"] = "60%"
    elif case == "snapshot":
        bodies[3]["drafts"][1]["card"]["preview_rows"][0]["percent"] += 1
    elif case == "sealed":
        bodies[2]["research"] = True
    elif case == "metadata":
        bodies[2]["formula"] = {"answer": 60}
    else:
        bodies[2]["batch_id"] += "-other"
    with pytest.raises(ValueError):
        await audit.inspect_batches(bodies, evidence)


@pytest.mark.parametrize("corruption", ["order", "lost", "snapshot", "display", "repeat"])
async def test_combined_reopen_detects_partial_or_silent_drift(sample, monkeypatch, corruption):
    bodies, _ = sample
    real_reopen = replay._reopen
    real_payload = parity.labels.build_batch_payload

    def damaged(batches):
        result = real_reopen(batches)
        if corruption == "lost":
            result.pop(bodies[1]["batch_id"])
        elif corruption == "order":
            result[bodies[2]["batch_id"]].reverse()
        return result

    def client(*args, **kwargs):
        result = real_payload(*args, **kwargs)
        if corruption == "snapshot" and result["batch_id"] == bodies[-1]["batch_id"]:
            result["items"][0]["card"]["preview_rows"][0]["percent"] = 0
        return result

    monkeypatch.setattr(replay, "_reopen", damaged)
    monkeypatch.setattr(parity.labels, "build_batch_payload", client)
    if corruption == "display":
        bodies[2]["drafts"][1]["card"]["sub_text"] += " "
    elif corruption == "repeat":
        bodies[2]["drafts"][0]["draft_id"] = bodies[1]["drafts"][0]["draft_id"]
    with pytest.raises(ValueError):
        await replay.verify_reopen(bodies)


def test_private_export_and_read_only_inspection(tmp_path, original, monkeypatch, capsys):
    bodies, _ = original
    monkeypatch.setattr(audit, "rehearsals", lambda: deepcopy(original))
    files = [tmp_path / f"sample-{i}.json" for i in range(4)]
    for i in (0, 1, 3):
        files[i].write_text(json.dumps(bodies[i]))
    stage.main(["--output", str(files[2])])
    assert json.loads(files[2].read_text()) == bodies[2]
    assert stat.S_IMODE(files[2].stat().st_mode) == 0o600
    before = [(p.read_bytes(), p.stat().st_mtime_ns) for p in files]
    with pytest.raises(SystemExit):
        stage.main(["--output", str(files[2])])
    table = capsys.readouterr().out
    assert "94/94" in table and "Geography and weather" in table
    args = ["--json", "--batches", *map(str, files)]
    audit.main(args)
    output = capsys.readouterr().out
    assert json.loads(output)["faults"] == {}
    assert before == [(p.read_bytes(), p.stat().st_mtime_ns) for p in files]
    for body in bodies:
        for item in body["drafts"]:
            assert item["draft_id"] not in output + table
            assert item["card"]["prompt_text"] not in output + table
    files[2].write_text('{"drafts": [], "drafts": []}')
    with pytest.raises(SystemExit) as stop:
        audit.main(args)
    assert stop.value.code == 2
    assert not capsys.readouterr().out
