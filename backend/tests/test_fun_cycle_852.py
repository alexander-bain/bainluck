"""Two private nights using invented facts and votes. No production requests."""

import importlib
from collections import Counter
from copy import deepcopy
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from itertools import count, islice
from pathlib import Path
import pytest

NOW = datetime(2025, 3, 9, 3, tzinfo=timezone.utc)


@pytest.fixture
def c(monkeypatch):
    monkeypatch.syspath_prepend(
        str(Path(__file__).resolve().parents[2] / "tools/exceptional")
    )
    return importlib.import_module("cycle")


def example(c, size=460, venue="paper"):
    keys = list(
        islice((k for i in count() if c.practice_key(k := f"fun:paper:old-{i}")), 140)
    )
    old = {
        k: c.r.Market(k, f"Will ferry {i} return?", f"ferry{i}", {})
        for i, k in enumerate(keys)
    }
    grades = {k: "great" if i % 3 else "keep" for i, k in enumerate(keys)}
    previous = c.n.serialize(c.r.fit(old, grades, variant="text"))
    when = (NOW - timedelta(hours=2)).isoformat()
    answers = [
        dict(item_key=k, answer=a, time=when, grader="sample", set=c.FUN_SINGLES)
        for k, a in grades.items()
    ]
    markets = []
    features = {}
    opened = []
    for i in range(size):
        k = f"fun:{venue}:new-{i}"
        topic, title = [
            ("film", f"Will Orchid {i} be delayed by March?"),
            ("art", f"Will potter {i} break a record?"),
            ("politics", f"Will village {i} approve the plan?"),
            ("music", f"Will Lark {i} host a concert?"),
            ("travel", f"Will train {i} reach the hill?"),
            ("arts", f"Will studio {i} launch?"),
            ("films", f"Will prize {i} reach the bay?"),
        ][i % 7]
        price = [0.71 if i % 3 == 0 else 0.20, 0.20, 0.22, 0.23, 0.19, 0.17, 0.22][
            i % 7
        ]
        row = dict(
            key=k,
            market_id=i + 1,
            title=title,
            topic=topic,
            subject=f"case{i}",
            chance=price,
            observed=when,
            deadline=(NOW + timedelta(days=5)).isoformat(),
            proposition=True,
            familiar=True,
            person=i % 7 == 3,
        )
        markets.append(row)
        opened.append(
            dict(
                key=k,
                market_id=i + 1,
                title=title,
                status="open",
                observed=when,
                resolution_date=row["deadline"],
            )
        )
        if c.practice_key(k):
            features[k] = dict(title_hash=c.r.fingerprint(title), traits={})
    snap = dict(
        as_of=when,
        markets=markets,
        daily=[x["key"] for x in markets[::4]],
        code=[x["key"] for x in markets[::3]],
        previous=[],
        history=[],
        slots=170,
    )
    return (
        dict(
            snapshot=snap,
            open_records=opened,
            features=features,
            training=[asdict(m) for m in old.values()],
            answers=answers,
            owner="sample",
            comparisons={"count": 0, "rows": []},
            batch_id="invented-set",
        ),
        previous,
    )


def opening(frozen):
    from zoneinfo import ZoneInfo

    return datetime.fromisoformat(frozen["trial"]["day"]).replace(
        tzinfo=ZoneInfo("America/Los_Angeles")
    )


def votes(frozen):
    titles = {m["key"]: m["title"].strip() for m in frozen["training_next"]}
    rows = [
        dict(
            item_key=k,
            saved_title_sha256=sha256(titles[k].encode()).hexdigest(),
            answer="keep" if i % 3 else "great",
            time=(opening(frozen) + timedelta(hours=1)).isoformat(),
            set=frozen["batch_id"],
            grader="sample",
        )
        for i, k in enumerate(frozen["trial"]["new"])
    ]
    return dict(rows=rows, count=len(rows), batch_id=frozen["batch_id"])


def test_winning_votes_require_the_titles_that_were_graded(c):
    doc, inc = example(c)
    frozen, _, _ = c.prepare(doc, NOW, inc)
    # Give the challenger three exclusive winners among twenty. All other
    # grades are Keep, so this clears both the margin and exact test.
    frozen["baseline"] = False
    trial = frozen["trial"]
    old = trial["old"]
    new = old[:17] + old[20:23] + old[17:20] + old[23:]
    trial["new"] = new
    frozen["new_catalog"] = new + frozen["old_catalog"][len(new) :]
    winner = new[17]
    entry = next(m for m in frozen["training_next"] if m["key"] == winner)
    entry["title"] = "  " + entry["title"] + "  "
    export = votes(frozen)
    for row in export["rows"]:
        row["answer"] = "great" if row["item_key"] in new[17:20] else "keep"
    pin = c.fingerprint(frozen)
    now = NOW + timedelta(hours=10)
    result, _, history = c.score(frozen, export, pin, now)
    assert result["promote"]
    assert result["before"]["great_20"] == 0 and result["after"]["great_20"] == 3
    assert result["evidence"] == dict(exclusive_per_side=3, favorable=1, possible=20)
    assert "saved_title_sha256" not in c.n.canonical(result)
    for index in (17, 99):
        for invalid in (None, "missing", sha256(b"Different subject").hexdigest()):
            bad = deepcopy(export)
            row = bad["rows"][index]
            if invalid == "missing":
                del row["saved_title_sha256"]
            else:
                row["saved_title_sha256"] = invalid
            with pytest.raises(ValueError, match="title"):
                c.score(frozen, bad, pin, now)
    assert history[17]["saved_title_sha256"] == export["rows"][17]["saved_title_sha256"]


def test_every_source_in_the_blind_set_and_one_selected_model(c):
    doc, inc = example(c)
    frozen, ids, pairs = c.prepare(doc, NOW, inc)
    assert (frozen, ids, pairs) == c.prepare(doc, NOW, inc)
    assert frozen["comparison_supply"] == dict(cards=50, reversals=5)
    assert len(ids) == 170 and all(len(row) == 3 and row[0] == "paper" for row in ids)
    assert set(c.SOURCES) <= set(frozen["all_sources"])
    assert frozen["all_sources"]["random"] >= 17
    assert pairs["day"] == "2025-03-09" and len(pairs["pairs"]) >= 50
    assert set(frozen["attribution"]) == {
        "fun:" + v + ":" + k for v, k, _ in ids if c.practice_key("fun:" + v + ":" + k)
    }
    assert 100 <= len(frozen["attribution"]) < len(ids)
    assert len(frozen["old_catalog"]) > len(frozen["trial"]["old"])
    assert set(frozen["new_catalog"]) == set(frozen["old_catalog"])
    export = votes(frozen)
    result, model, history = c.score(
        frozen, export, c.fingerprint(frozen), NOW + timedelta(hours=10)
    )
    assert not result["promote"] and model == inc
    assert (
        sum(a["judgments"] for a in result["sources"].values())
        == len(history)
        == export["count"]
    )
    assert (
        sum(a["great"] for a in result["sources"].values()) == result["after"]["great"]
    )
    assert "fun:paper:" not in c.n.canonical(result)
    assert set(pairs) == {"day", "pairs"}
    doc["snapshot"]["history"] = [x for x in history if x["source"] != "evaluation"]
    for row in doc["answers"]:
        row["time"] = (NOW - timedelta(hours=1)).isoformat()
    next_trial, _, _ = c.prepare(
        doc, NOW + timedelta(days=1), model, frozen["trial"]["used"]
    )
    assert not (set(frozen["attribution"]) & set(next_trial["attribution"]))


def test_no_missing_or_mismatched_input_can_become_a_score(c):
    doc, inc = example(c)
    frozen, ids, _ = c.prepare(doc, NOW, inc)
    pin = c.fingerprint(frozen)
    valid = votes(frozen)
    hidden = next(
        "fun:" + v + ":" + k
        for v, k, _ in ids
        if not c.practice_key("fun:" + v + ":" + k)
    )
    for delta in [
        dict(grader="other"),
        dict(set="other"),
        dict(item_key=hidden),
        dict(time=NOW.isoformat()),
        dict(time=(NOW + timedelta(days=3)).isoformat()),
    ]:
        changed = deepcopy(valid)
        changed["rows"][0].update(delta)
        with pytest.raises(ValueError):
            c.score(frozen, changed, pin, NOW + timedelta(hours=10))
    for bad in [
        dict(valid, count=0),
        dict(valid, rows=valid["rows"][:-1], count=len(valid["rows"]) - 1),
        dict(valid, batch_id="changed"),
    ]:
        with pytest.raises(ValueError):
            c.score(frozen, bad, pin, NOW + timedelta(hours=10))
    frozen["trial"]["margin"] = 0
    with pytest.raises(ValueError):
        c.score(frozen, valid, pin, NOW + timedelta(hours=10))


def test_filter_before_allocating_and_refuse_an_underfilled_set(c):
    doc, inc = example(c)
    verified = doc["open_records"]
    verified[0]["status"] = "closed"
    verified[1]["title"] = "Changed"
    verified[2]["market_id"] += 500
    verified[3]["observed"] = None
    doc["snapshot"]["markets"][4]["observed"] = None
    doc["snapshot"]["markets"][5]["deadline"] = (NOW + timedelta(minutes=1)).isoformat()
    verified[6]["title"] = None
    doc["snapshot"]["markets"][7]["deadline"] = None
    frozen, ids, _ = c.prepare(doc, NOW, inc)
    assert not set(range(1, 9)) & {i for _, _, i in ids}
    assert not {x["key"] for x in verified[:8]} & set(frozen["old_catalog"])
    doc["snapshot"]["slots"] = 100
    with pytest.raises(ValueError, match="practice coverage"):
        c.prepare(doc, NOW, inc)
    doc["snapshot"]["slots"] = 170
    doc["answers"][0]["grader"] = "other"
    with pytest.raises(ValueError, match="owner"):
        c.prepare(doc, NOW, inc)


def test_two_nights_carry_votes_and_block_all_prior_slots(c, tmp_path):
    doc, model = example(c)
    frozen, ids, pairs = c.prepare(doc, NOW, model)
    outcome, chosen, feedback = c.score(
        frozen, votes(frozen), c.fingerprint(frozen), NOW + timedelta(hours=11)
    )
    root = tmp_path / "2025-03-09"
    root.mkdir()
    for name, data in [
        ("cycle", frozen),
        ("history", feedback),
        ("selected", chosen),
        ("ids", ids),
        ("pairs", pairs),
        ("totals", outcome),
    ]:
        c.n.lock(root / (name + ".json"), data)
    # The original pool exhausted one finder. Refuse to silently drop it.
    depleted = dict(deepcopy(doc), batch_id="depleted-set")
    previous, used = c.previous_cycles(tmp_path, depleted, None)
    with pytest.raises(ValueError, match="No distinct proposal"):
        c.prepare(depleted, NOW + timedelta(days=1), previous, used)
    # Fresh nominations include old entries, which must never be seen twice.
    tomorrow, _ = example(c, size=1050)
    tomorrow["batch_id"] = "second-set"
    next_doc = deepcopy(tomorrow)
    previous, used = c.previous_cycles(tmp_path, next_doc, None)
    assert c.n.canonical(previous) == c.n.canonical(chosen)
    assert len(next_doc["answers"]) == len(doc["answers"]) + len(feedback)
    assert next_doc["snapshot"]["history"] == [
        x for x in feedback if x["source"] != "evaluation"
    ]
    assert all(c.practice_key(r["item_key"]) for r in next_doc["answers"])
    plan, proposed, order = c.prepare(next_doc, NOW + timedelta(days=1), previous, used)
    assert not set(map(tuple, ids)) & set(map(tuple, proposed))
    assert plan["trial"]["candidate"]["seen"] != frozen["trial"]["candidate"]["seen"]
    assert all(
        k in {x["item_key"] for x in doc["answers"]}
        for pair in order["pairs"]
        for k in pair
    )
    assert sum(plan["all_sources"].values()) == 170
    # New candidates affect tomorrow's model, but the live comparison
    # picker only knows the original markets. Never strand its supply.
    assert len(order["pairs"]) == len(doc["answers"]) // 2
    with pytest.raises(ValueError, match="Wrong owner"):
        c.previous_cycles(tmp_path, dict(tomorrow, owner="other"), None)
    with pytest.raises(ValueError, match="reused set"):
        c.previous_cycles(tmp_path, doc, None)
    path = root / "history.json"
    path.chmod(0o600)
    path.write_text("[]")
    with pytest.raises(ValueError, match="earlier cycle"):
        c.previous_cycles(tmp_path, tomorrow, None)
    # Even internally consistent local files must still match the original titles.
    feedback[0]["saved_title_sha256"] = feedback[1]["saved_title_sha256"]
    outcome["feedback"] = c.fingerprint(feedback)
    path.write_text(c.n.canonical(feedback))
    totals_path = root / "totals.json"
    totals_path.chmod(0o600)
    totals_path.write_text(c.n.canonical(outcome))
    with pytest.raises(ValueError, match="title"):
        c.previous_cycles(tmp_path, deepcopy(tomorrow), None)


def test_complete_baseline_and_finder_learning(c):
    doc, incumbent = example(c, size=1050)
    initial, _, _ = c.prepare(doc, NOW, incumbent)
    export = votes(initial)
    for row in export["rows"]:
        source = initial["attribution"][row["item_key"]]
        row["answer"] = "great" if source == "decisions" else "dull"
    totals, model, history = c.score(
        initial, export, c.fingerprint(initial), NOW + timedelta(hours=10)
    )
    assert totals["after"]["great"] == totals["sources"]["decisions"]["judgments"] > 0
    assert len(history) == len(initial["attribution"])
    next_doc, _ = example(c, size=2100)
    next_doc["batch_id"] = "second"
    next_doc["snapshot"]["previous"] = list(initial["attribution"])
    tomorrow = NOW + timedelta(days=1)
    plain, _, _ = c.prepare(next_doc, tomorrow, model, initial["trial"]["used"])
    next_doc["snapshot"]["history"] = [
        x for x in history if x["source"] != "evaluation"
    ]
    learned, _, _ = c.prepare(next_doc, tomorrow, model, initial["trial"]["used"])
    assert learned["all_sources"]["decisions"] > plain["all_sources"]["decisions"]
    assert learned["all_sources"]["random"] >= 17
    assert set(c.SOURCES) <= set(learned["all_sources"])
    assert all(learned["all_sources"].values())


def test_thin_export_closes_without_a_score(c):
    doc, incumbent = example(c)
    plan, _, _ = c.prepare(doc, NOW, incumbent)
    export = votes(plan)
    export.update(rows=export["rows"][:93], count=93)
    with pytest.raises(ValueError, match="Not enough judgments"):
        c.score(plan, export, c.fingerprint(plan), NOW + timedelta(hours=11))


def test_comparison_inventory_respects_the_training_boundary(c):
    doc, incumbent = example(c)
    row = doc["answers"][0]
    k = row["item_key"]
    doc["comparisons"] = dict(
        count=1,
        rows=[
            dict(
                item_key="invented-comparison",
                time=row["time"],
                kind="market",
                left_keys=[k],
                right_keys=[doc["answers"][1]["item_key"]],
                answer="neither",
            )
        ],
    )
    c.prepare(doc, NOW, incumbent)
    doc["comparisons"]["rows"][0]["right_keys"] = [next(iter(doc["features"]))]
    with pytest.raises(ValueError, match="outside training"):
        c.prepare(doc, NOW, incumbent)


def test_pairs_are_only_evidence_after_the_inbox_can_fill(c):
    doc, incumbent = example(c)
    for a in doc["answers"][8:]:
        a["set"] = "later-private-set"
    with pytest.raises(ValueError, match="Not enough comparisons"):
        c.prepare(doc, NOW, incumbent)


def test_private_screen_precedes_both_rankings_and_preserves_pairs(c, tmp_path):
    doc, incumbent = example(c)
    path = tmp_path / "screen.json"
    path.write_text('[["grove", "violet"]]')
    path.chmod(0o644)
    with pytest.raises(ValueError):
        c.read_rules(path)
    path.chmod(0o600)
    sample = doc["snapshot"]["markets"][0]
    sample.update(title="Will violet-grove bloom?")
    doc["snapshot"]["markets"][1].update(title="Will the grove bloom?")
    doc["snapshot"]["markets"][2].update(title="Will a violet bloom?")
    prior = deepcopy(doc)
    filtered = c.screened(doc, c.read_rules(path))
    assert doc == prior
    assert filtered["comparisons"] == prior["comparisons"]
    assert filtered["snapshot"]["markets"] == prior["snapshot"]["markets"][1:]
    assert sample["key"] not in filtered["snapshot"]["daily"]
    assert sample["key"] not in filtered["snapshot"]["code"]
    frozen, ids, _ = c.prepare(filtered, NOW, incumbent)
    for order in ("old_catalog", "new_catalog"):
        assert sample["key"] not in frozen[order]
    assert sample["market_id"] not in {item[-1] for item in ids}


def test_cli_rehearses_both_nights_without_reopening_answers(
    c, tmp_path, monkeypatch, capsys
):
    import sys

    class Clock(datetime):
        current = NOW

        @classmethod
        def now(cls, tz):
            return cls.current.astimezone(tz)

    def run(*args):
        monkeypatch.setattr(sys, "argv", ["cycle", *map(str, args)])
        c.main()
        return capsys.readouterr().out.strip()

    monkeypatch.setattr(c, "datetime", Clock)
    screen = tmp_path / "screen.json"
    screen.write_text('[["unassigned grove"]]')
    screen.chmod(0o600)
    original, inc = example(c, venue="kalshi")
    root = tmp_path / "nights"
    start = tmp_path / "start.json"
    c.n.lock(start, inc)
    for i in range(2):
        Clock.current = NOW + timedelta(days=i)
        if i:
            original, _ = example(c, size=1050, venue="kalshi")
            original["batch_id"] = "next"
        request = tmp_path / f"request{i}.json"
        c.n.lock(request, original)
        pin = run(
            "prepare",
            root,
            request,
            "--single-screen",
            screen,
            *([] if i else ["--reference", start]),
        )
        day = root / ("2025-03-10" if i else "2025-03-09")
        frozen = c.n.read(day / "cycle.json")
        assert frozen["baseline"] is (i == 0)
        assert c.fingerprint(frozen) == pin
        assert len(c.n.read(day / "ids.json")) == 170
        [manifest] = day.glob(f"{day.name}-*.json")
        assert c.n.read(manifest) == c.n.read(day / "ids.json")
        assert len(c.n.read(day / "pairs.json")["pairs"]) == 70
        assert frozen["comparison_supply"] == {"cards": 50, "reversals": 5}
        export = votes(frozen)
        Clock.current += timedelta(hours=10)
        for row in export["rows"]:
            row["time"] = Clock.current.isoformat()
        votes_path = tmp_path / f"votes{i}.json"
        c.n.lock(votes_path, export)
        with pytest.raises(ValueError, match="Check the plan"):
            run("score", day, tmp_path / "absent", "--pin", "wrong")
        printed = run("score", day, votes_path, "--pin", pin)
        assert "fun:paper" not in printed
        assert all(f.stat().st_mode & 0o377 == 0 for f in day.iterdir())
        assert c.n.read(day / "totals.json")["after"]["judgments"] == len(
            export["rows"]
        )
        with pytest.raises(ValueError, match="Already scored"):
            run("score", day, votes_path, "--pin", pin)


def test_first_complete_batch_sets_reference_even_if_the_challenger_would_win(c):
    doc, model = example(c)
    plan, _, _ = c.prepare(doc, NOW, model)
    # Invent two disjoint leading twenties with a decisive win.
    trial = plan["trial"]
    trial["new"] = trial["old"][20:] + trial["old"][:20]
    plan["new_catalog"] = trial["new"] + [
        k for k in plan["new_catalog"] if k not in trial["new"]
    ]
    result = votes(plan)
    for i, row in enumerate(result["rows"]):
        row["answer"] = "great" if i < 10 else "keep"
    now = NOW + timedelta(hours=10)
    first, _, _ = c.score(plan, result, c.fingerprint(plan), now)
    assert first["baseline"] and first["after"]["great_20"] == 10
    assert first["before"]["great_20"] == 0 and not first["promote"]
    plan["baseline"] = False
    later, _, _ = c.score(plan, result, c.fingerprint(plan), now)
    assert later["promote"]


def test_measure_both_catalog_leaders_even_when_the_deal_would_hide_them(
    c, monkeypatch
):
    doc, inc = example(c, size=1050)
    original = c.allocate
    deals = []

    def observe(*args):
        draw = original(*args)
        deals.append(draw.copy())
        return draw

    monkeypatch.setattr(c, "allocate", observe)
    # Make the two models disagree on this invented catalog.
    inc["weights"] = {k: -v for k, v in inc["weights"].items()}
    frozen, ids, _ = c.prepare(doc, NOW, inc)
    required = set(frozen["old_catalog"][:20] + frozen["new_catalog"][:20])
    before = dict(deals[0])
    assert len(required) > 20 and required - before.keys()
    for order in ("old", "new"):
        assert frozen["trial"][order][:20] == frozen[order + "_catalog"][:20]
    after = {"fun:" + v + ":" + key for v, key, _ in ids}
    assert len(after) == len(ids) == len(before)
    assert after - before.keys() == required - before.keys()
    assert all(
        k in after for k, s in before.items() if s == "random" or not c.practice_key(k)
    )
    assert all(frozen["all_sources"][s] >= 1 for s in c.SOURCES)
    export = votes(frozen)
    result, _, history = c.score(
        frozen, export, c.fingerprint(frozen), NOW + timedelta(hours=12)
    )
    added = after - before.keys()
    evaluation = {x["key"] for x in history if x["source"] == "evaluation"}
    assert added <= evaluation <= required
    assert result["sources"]["evaluation"]["judgments"] == len(evaluation)
    assert all(
        x["source"] == before[x["key"]] for x in history if x["key"] not in evaluation
    )


def test_refuse_an_incomplete_top_twenty_even_under_a_new_pin(c):
    doc, inc = example(c, size=1050)
    frozen, _, _ = c.prepare(doc, NOW, inc)
    frozen["baseline"] = False
    for model in ("old_catalog", "new_catalog"):
        bad = deepcopy(frozen)
        bad[model][0], bad[model][-1] = bad[model][-1], bad[model][0]
        with pytest.raises(ValueError, match="top 20"):
            c.score(bad, votes(bad), c.fingerprint(bad), NOW + timedelta(hours=12))


def test_wrong_pacific_day_does_not_score_even_when_after_freeze(c):
    doc, inc = example(c)
    frozen, _, _ = c.prepare(doc, NOW, inc)
    pin = c.fingerprint(frozen)
    # The clock advances that Sunday. The Pacific day lasts 23 hours.
    start = datetime(2025, 3, 9, 8, tzinfo=timezone.utc)
    end = start + timedelta(hours=23)
    export = votes(frozen)
    for row in export["rows"]:
        row["time"] = start.isoformat()
    for stamp in (start - timedelta(microseconds=1), end):
        export["rows"][0]["time"] = stamp.isoformat()
        with pytest.raises(ValueError, match="Pacific day"):
            c.score(frozen, export, pin, end + timedelta(hours=1))
    export["rows"][0]["time"] = (end - timedelta(microseconds=1)).isoformat()
    c.score(frozen, export, pin, end + timedelta(hours=1))


def test_fill_practice_random_slots_only_with_unused_eligible_keys(c):
    keys = list(
        islice((k for i in count() if c.practice_key(k := f"fun:paper:p-{i}")), 25)
    )
    reserved = next(k for i in count() if not c.practice_key(k := f"fun:paper:q-{i}"))
    draw = [(k, "daily") for k in keys[:18]] + [
        (keys[18], "code"),
        (keys[19], "random"),
        (reserved, "random"),
    ]
    leaders = {keys[0], keys[20]}
    queue = [reserved, keys[19], keys[2], keys[20], keys[21], keys[22]]
    original = deepcopy(draw)
    assert c.random_shortfall(Counter(daily=19, random=1)) == 1
    assert c.random_shortfall(Counter(daily=19, random=2)) == 1
    assert c.random_shortfall(Counter(daily=18, random=1, exploration=1)) == 0
    result = c.include_leaders(draw, leaders, "test", random_queue=queue)
    after = dict(result)
    assert len(after) == len(result) == len(draw)
    assert after[keys[18]] == "code" and after[reserved] == after[keys[19]] == "random"
    assert after[keys[20]] == "evaluation" and after[keys[21]] == "exploration"
    assert set(after) - dict(draw).keys() == {keys[20], keys[21]}
    assert leaders <= after.keys() and draw == original
    assert c.include_leaders(draw[::-1], leaders, "test", random_queue=queue) == result
    assert result == [
        (k, "exploration" if k == keys[21] else s)
        for k, s in c.include_leaders(draw, leaders | {keys[21]}, "test")
    ]
    # Too little eligible supply, or too little space, keeps the original draw.
    assert c.include_leaders(
        draw, leaders, "test", random_queue=queue[:4]
    ) == c.include_leaders(draw, leaders, "test")
    assert c.include_leaders(draw, set(keys[:20]), "test", random_queue=queue) == draw


def test_exploration_uses_queue_order_even_when_identifiers_sort_differently(c):
    keys = sorted(
        islice((k for i in count() if c.practice_key(k := f"fun:paper:q-{i}")), 36)
    )
    draw = [(k, "daily") for k in keys[:29]] + [(keys[29], "random")]
    leaders = {keys[0], keys[30]}
    queue = [keys[29], keys[30], keys[35], keys[34], keys[31], keys[32]]
    filled = c.include_leaders(draw, leaders, "test", random_queue=queue)
    assert {k for k, source in filled if source == "exploration"} == {
        keys[35],
        keys[34],
    }
    assert dict(filled)[keys[30]] == "evaluation"


def test_partial_supply_keeps_ordinary_draw_and_reports_entire_gap(c, monkeypatch):
    doc, inc = example(c, 750)
    original = c.allocate
    draws = []

    def seeded(queues, history, slots, day):
        queues["random"].sort(key=lambda key: c.digest("2", key))
        chosen = original(queues, history, slots, day)
        draws.append((chosen, day))
        return chosen

    monkeypatch.setattr(c, "allocate", seeded)
    full, _, _ = c.prepare(doc, NOW, inc)
    leaders = set(full["old_catalog"][:20] + full["new_catalog"][:20])
    draw, day = draws[0]
    extras = [k for k, s in full["attribution"].items() if s == "exploration"]
    assert len(extras) == 3
    ordinary = c.include_leaders(draw, leaders, day)

    def limited(queues, history, slots, day):
        chosen = seeded(queues, history, slots, day)
        # Only one of three needed extras remains available after allocation.
        queues["random"] = extras[:1]
        return chosen

    monkeypatch.setattr(c, "allocate", limited)
    frozen, ids, _ = c.prepare(doc, NOW, inc)
    assert draws[0] == draws[1]
    assert [f"fun:{v}:{k}" for v, k, _ in ids] == [k for k, _ in ordinary]
    assert frozen["attribution"] == {k: s for k, s in ordinary if c.practice_key(k)}
    assert frozen["practice_random_shortfall"] == 3


@pytest.mark.parametrize("seed,extra", [("0", 0), ("2", 3)])
def test_practice_exploration_survives_scoring_without_finder_credit(
    c, monkeypatch, tmp_path, seed, extra
):
    doc, inc = example(c, 750)
    earlier = []
    original = c.allocate

    def seeded(queues, history, slots, day):
        queues["random"].sort(key=lambda key: c.digest(seed, key))
        chosen = original(queues, history, slots, day)
        earlier.append(dict(chosen))
        return chosen

    monkeypatch.setattr(c, "allocate", seeded)
    frozen, ids, pairs = c.prepare(doc, NOW, inc)
    assignment = frozen["attribution"]
    assert frozen["practice_random_shortfall"] == 0
    initial = earlier[0]
    extra_keys = {k for k, s in assignment.items() if s == "exploration"}
    assert len(extra_keys) == extra and not extra_keys.intersection(initial)
    assert not extra_keys.intersection(
        frozen["old_catalog"][:20] + frozen["new_catalog"][:20]
    )
    assert 10 * sum(s in ("random", "exploration") for s in assignment.values()) >= len(
        assignment
    )
    assert {k for k, s in initial.items() if s == "random" and c.practice_key(k)} == {
        k for k, s in assignment.items() if s == "random"
    }
    assert {k for k in initial if not c.practice_key(k)} == {
        f"fun:{v}:{k}" for v, k, _ in ids if not c.practice_key(f"fun:{v}:{k}")
    }
    assert all(
        frozen["trial"][name][:20] == frozen[name + "_catalog"][:20]
        for name in ("old", "new")
    )
    answer = votes(frozen)
    for row in answer["rows"]:
        row["answer"] = "great" if row["item_key"] in extra_keys else "keep"
    outcome, chosen, feedback = c.score(
        frozen, answer, c.fingerprint(frozen), NOW + timedelta(hours=11)
    )
    assert outcome["after"]["great"] == extra
    assert sum(outcome["sources"][name]["great"] for name in c.SOURCES) == 0
    assert outcome["sources"].get("exploration", {}).get("great", 0) == extra
    folder = tmp_path / frozen["trial"]["day"]
    folder.mkdir()
    for name, data in [
        ("cycle", frozen),
        ("ids", ids),
        ("pairs", pairs),
        ("selected", chosen),
        ("totals", outcome),
        ("history", feedback),
    ]:
        c.n.lock(folder / (name + ".json"), data)
    tomorrow = dict(deepcopy(doc), batch_id="next")
    c.previous_cycles(tmp_path, tomorrow, None)
    assert extra_keys <= {r["item_key"] for r in tomorrow["answers"]}
    assert not extra_keys.intersection(
        r["key"] for r in tomorrow["snapshot"]["history"]
    )
    assert all(r["source"] in c.SOURCES for r in tomorrow["snapshot"]["history"])


def test_never_spend_random_reserved_or_last_finder_slot_on_leaders(c):
    doc, _ = example(c)
    first, second, third, fourth = list(doc["features"])[:4]
    reserved = next(
        row["key"] for row in doc["open_records"] if not c.practice_key(row["key"])
    )
    draw = [(first, "random"), (second, "daily"), (reserved, "daily")]
    assert c.include_leaders(draw, {first}, "day") == draw
    with pytest.raises(ValueError, match="both top 20"):
        c.include_leaders(draw, {third}, "day")
    covered = c.include_leaders(draw + [(fourth, "daily")], {third}, "day")
    assert dict(covered)[third] == "evaluation"
    assert dict(covered)[first] == "random"
    assert dict(covered)[reserved] == "daily"
    assert sum(k in dict(covered) for k in (second, fourth)) == 1


def test_favored_finder_gets_no_extra_credit_for_leaders(c):
    # Each finder originally drew 15 practice cards, four Great. The two
    # models favor the first finder and agree on fewer of the others' Greats.
    keys = list(
        islice((k for i in count() if c.practice_key(k := f"fun:paper:vote-{i}")), 400)
    )
    sources = c.SOURCES[:-1]
    draw = [(key, sources[i // 15]) for i, key in enumerate(keys[:120])]
    great = {k for i, (k, _) in enumerate(draw) if i % 15 < 4}
    known = {k for i, (k, _) in enumerate(draw) if i % 15 < (4 if i < 15 else 1)}
    leaders = known | set(keys[120 : 120 + 40 - len(known)])
    judgments = Counter()
    wins = Counter()
    for night in range(300):
        result = dict(c.include_leaders(draw, leaders, f"day-{night}"))
        assert len(result) == 120 and leaders <= result.keys()
        for k, source in result.items():
            if source != "evaluation":
                judgments[source] += 1
                wins[source] += k in great
    for source in sources:
        assert abs(wins[source] / judgments[source] - 4 / 15) < 0.015


@pytest.mark.parametrize(
    "before,hours",
    [
        (datetime(2025, 3, 9, 3, tzinfo=timezone.utc), 23),
        (datetime(2025, 11, 2, 3, tzinfo=timezone.utc), 25),
        (datetime(2025, 11, 9, 3, tzinfo=timezone.utc), 24),
    ],
)
def test_both_deadlines_cover_every_instant_of_the_pacific_grading_day(
    c, before, hours
):
    doc, model = example(c)
    opens = (before.astimezone(c.PT) + timedelta(days=1)).replace(
        hour=0, minute=0, second=0, microsecond=0
    )
    close = opens.astimezone(timezone.utc) + timedelta(hours=hours)
    too_soon = (close - timedelta(microseconds=1)).isoformat()
    snap = doc["snapshot"]
    snap["as_of"] = before.isoformat()
    for source, check in zip(snap["markets"], doc["open_records"], strict=True):
        source["observed"] = check["observed"] = before.isoformat()
        source["deadline"] = close.isoformat()
        check["resolution_date"] = close.astimezone(c.PT).isoformat()
    doc["open_records"][0]["resolution_date"] = too_soon
    snap["markets"][1]["deadline"] = too_soon
    doc["open_records"][2].pop("resolution_date")
    doc["open_records"][3]["resolution_date"] = None
    snap["markets"][4]["deadline"] = (opens + timedelta(hours=15)).isoformat()
    verified, audit = c.catalog(doc, before, {})
    expected = {row["key"] for row in snap["markets"][5:]}
    assert set(verified) == expected
    assert set().union(*audit["queues"].values()) <= expected
    frozen, ids, _ = c.prepare(doc, before, model)
    assert len(ids) == 170 and all(mid > 5 for _, _, mid in ids)
    assert set(frozen["old_catalog"]) | set(frozen["new_catalog"]) <= expected


def test_incomplete_independent_times_cannot_make_a_draw(c):
    doc, model = example(c)
    for record in doc["open_records"]:
        record.pop("resolution_date")
    with pytest.raises(ValueError, match="nightly pool"):
        c.prepare(doc, NOW, model)


def with_presentations(c, root, *, scored=True, venue="paper"):
    first, ref = example(c)
    frozen, ids, pairs = c.prepare(first, NOW, ref)
    doc, _ = example(c, size=1050, venue=venue)
    doc["batch_id"] = "next"
    candidates = doc["snapshot"]["markets"]
    spots = [
        i for i in range(460, len(candidates)) if c.practice_key(candidates[i]["key"])
    ]
    first_key, second, third, alias, invisible, event, theme = spots[:7]
    reserved = next(i for i in range(460, len(candidates)) if i not in spots)
    members = [
        {k: candidates[i][k] for k in ("key", "title", "subject", "topic")}
        for i in (first_key, second, third)
    ]
    members[2]["family"] = "fictional-event"
    anchor = doc["training"][0]
    members.append(
        dict(
            key=anchor["key"],
            title=anchor["title"],
            subject=anchor["subject"],
            topic="boats",
        )
    )
    for i, title in [
        (alias, members[0]["title"].upper().replace("?", "!")),
        (invisible, members[1]["title"].replace("Will", "Wi\u200bll").rstrip("?")),
    ]:
        candidates[i]["title"] = doc["open_records"][i]["title"] = title
        doc["features"][candidates[i]["key"]]["title_hash"] = c.r.fingerprint(title)
    candidates[reserved]["subject"] = "  " + members[2]["subject"].upper()
    doc["features"][candidates[event]["key"]]["event"] = members[2]["family"]
    candidates[theme]["family"] = members[2]["family"]

    choices = c.fun_choices
    day = frozen["trial"]["day"]
    lineup = tuple(
        choices.Market(m["key"], m["title"], m["topic"], "") for m in members
    )
    group = choices.Choice(
        "presentation",
        choices.Side("Single?", lineup[-1:]),
        choices.Side("Which?", lineup),
    )
    sides = [
        choices.Side("", (choices.Market(m["key"], m["title"], "boats", ""),))
        for m in doc["training"]
    ]
    deck = [group] + [
        choices.Choice("market", sides[i], sides[i + 1]) for i in range(0, 88, 2)
    ]
    deck += [
        pair.swap(pair.item(day, i)["item_key"]) for i, pair in enumerate(deck[:5], 1)
    ]
    offers = c.formats.offers(day, deck, captured=NOW)
    receipt = dict(offers=offers, members=members, filename="fictional.json")
    frozen["lineups"] = c.fingerprint(receipt)
    pin = c.fingerprint(frozen)
    folder = root / day
    folder.mkdir()
    for name, value in [
        ("ids", ids),
        ("pairs", pairs),
        ("cycle", frozen),
        ("lineups", dict(receipt, cycle=pin)),
    ]:
        c.n.lock(folder / (name + ".json"), value)
    if scored:
        result, chosen, feedback = c.score(
            frozen, votes(frozen), pin, NOW + timedelta(hours=11)
        )
        for name, value in [
            ("history", feedback),
            ("selected", chosen),
            ("totals", result),
        ]:
            c.n.lock(folder / (name + ".json"), value)
    group, direct, swap = c.formats._evidence([offers[0], offers[1], offers[45]])
    at = (opening(frozen) + timedelta(hours=1)).isoformat()
    doc["comparisons"] = dict(
        count=3,
        rows=[
            dict(group, time=at, answer="both", comparison_omit=2),
            dict(direct, time=at, answer="right"),
            dict(swap, time=at, answer="both"),
        ],
        consistency=dict(compared=1, matched=1),
    )
    blocked = {candidates[i]["key"] for i in (*spots[:6], reserved)}
    return doc, frozen, folder, blocked, candidates[theme]["key"]


def test_full_presentation_exposure_even_without_a_vote(c, tmp_path, monkeypatch):
    doc, _, _, blocked, theme = with_presentations(c, tmp_path)
    tomorrow = NOW + timedelta(days=1)
    original = deepcopy(doc)
    model, used = c.previous_cycles(tmp_path, doc, None)
    prior = c.n.markets(doc["training"])
    verified, audit = c.catalog(doc, tomorrow, prior)
    assert blocked.isdisjoint(verified) and theme in verified
    assert all(blocked.isdisjoint(queue) for queue in audit["queues"].values())
    groups = set()
    dealer = c.fun_choices.deck

    def capture(day, choices, seen, pairs, previous_sets):
        groups.update(previous_sets)
        return dealer(day, choices, seen, pairs, previous_sets)

    monkeypatch.setattr(c.fun_choices, "deck", capture)
    frozen, ids, pairs = c.prepare(doc, tomorrow, model, used)
    assert frozen["inputs"] == c.fingerprint(doc)
    assert groups == {tuple(sorted(doc["comparisons"]["rows"][0]["right_keys"]))}
    assert blocked.isdisjoint("fun:" + v + ":" + k for v, k, _ in ids)
    assert blocked.isdisjoint(frozen["new_catalog"])
    assert blocked.isdisjoint(frozen["old_catalog"])
    assert blocked.isdisjoint(k for pair in pairs["pairs"] for k in pair)
    direct = doc["comparisons"]["rows"][1]
    learned = c.r.fit(
        prior,
        {a["item_key"]: a["answer"] for a in doc["answers"]},
        [direct],
        variant="text",
    )
    assert frozen["trial"]["candidate"] == c.n.serialize(learned)
    for rows in [[direct], []]:
        packet = dict(deepcopy(original), comparisons=dict(count=len(rows), rows=rows))
        previous, consumed = c.previous_cycles(tmp_path, packet, None)
        partial, handoff, _ = c.prepare(packet, tomorrow, previous, consumed)
        assert blocked.isdisjoint("fun:" + v + ":" + k for v, k, _ in handoff)
        assert partial["old_catalog"] == frozen["old_catalog"]
        assert partial["inputs"] != frozen["inputs"]
        if rows:
            assert partial["trial"] == frozen["trial"]


def test_lineup_history_requires_identifiable_candidates_and_checks_word_breaks(
    c, tmp_path
):
    doc, _, folder, _, _ = with_presentations(c, tmp_path)
    tomorrow = NOW + timedelta(days=1)
    members = c.n.read(folder / "lineups.json")["members"]
    candidates = doc["snapshot"]["markets"]
    # These are fresh IDs outside the first draw, with no shared event.
    unknown = candidates[-6:-1]
    for row, value in zip(
        unknown, ("", " UNKNOWN ", "n/a", "unverified", "none"), strict=True
    ):
        row["subject"] = value
    # A zero-width space between words is a separator in normalized text
    # but disappears in visible text. Only the title token can match this.
    title = members[0]["title"]
    alias = title.replace(" ", "\u200b", 1)
    assert c.r.normalized(alias) == c.r.normalized(title)
    assert c.r.normalized(c.r._visible_text(alias)) != c.r.normalized(title)
    candidates[-1]["title"] = doc["open_records"][-1]["title"] = alias
    keys = {row["key"] for row in candidates[-6:]}
    c.previous_cycles(tmp_path, doc, None)
    training = c.n.markets(doc["training"])
    without = {k: v for k, v in doc.items() if k != "_decks"}
    before, earlier = c.catalog(without, tomorrow, training)
    assert keys <= before.keys()
    assert {m["key"] for m in unknown[1:]} <= set(earlier["queues"]["random"])
    after, audit = c.catalog(doc, tomorrow, training)
    assert keys.isdisjoint(after)
    assert all(keys.isdisjoint(queue) for queue in audit["queues"].values())


def test_later_export_must_keep_committed_comparison_rows(c, tmp_path):
    doc, _, _, _, _ = with_presentations(c, tmp_path)
    rows = doc["comparisons"]["rows"]
    # The second freeze sees only two originals. The swap can arrive later.
    doc["comparisons"] = dict(count=2, rows=rows[:2])
    model, used = c.previous_cycles(tmp_path, doc, None)
    tomorrow = NOW + timedelta(days=1)
    frozen, ids, pairs = c.prepare(doc, tomorrow, model, used)
    assert frozen["comparison_history"] == dict(count=2, prefix=c.fingerprint(rows[:2]))
    result, chosen, feedback = c.score(
        frozen, votes(frozen), c.fingerprint(frozen), tomorrow + timedelta(hours=11)
    )
    folder = tmp_path / frozen["trial"]["day"]
    folder.mkdir()
    for name, value in [
        ("cycle", frozen),
        ("history", feedback),
        ("selected", chosen),
        ("ids", ids),
        ("pairs", pairs),
        ("totals", result),
    ]:
        c.n.lock(folder / (name + ".json"), value)

    def replay(export):
        later, _ = example(c)
        later["batch_id"] = "third"
        later["comparisons"] = dict(count=len(export), rows=export)
        return c.previous_cycles(tmp_path, later, None)

    assert replay(rows)[0] == chosen
    for changed in [rows[:1], [rows[0], dict(rows[1], answer="left"), rows[2]]]:
        with pytest.raises(ValueError, match="Missing or changed comparison history"):
            replay(changed)


def test_cycle_requires_its_own_lineup_file_before_reading_votes(
    c, tmp_path, monkeypatch
):
    import sys

    _, frozen, folder, _, _ = with_presentations(c, tmp_path, scored=False)
    sidecar = folder / "lineups.json"
    original = c.n.read(sidecar)
    pin = c.fingerprint(frozen)
    monkeypatch.setattr(
        sys,
        "argv",
        ["cycle", "score", str(folder), str(tmp_path / "absent"), "--pin", pin],
    )
    with pytest.raises(ValueError, match="Unpinned"):
        c._locked_deck(folder, {k: v for k, v in frozen.items() if k != "lineups"})
    for field in ("title", "subject", "family"):
        altered = deepcopy(original)
        altered["members"][0][field] = "different"
        sidecar.chmod(0o600)
        sidecar.write_text(c.n.canonical(altered))
        with pytest.raises(ValueError, match="Changed lineup"):
            c.main()
    sidecar.unlink()
    with pytest.raises(ValueError, match="Missing lineup"):
        c.main()
    assert not (folder / "totals.json").exists()


def test_previous_cycles_rejects_altered_deck_even_with_empty_export(c, tmp_path):
    doc, _, folder, _, _ = with_presentations(c, tmp_path)
    doc["comparisons"] = dict(rows=[], count=0)
    sidecar = folder / "lineups.json"
    original = c.n.read(sidecar)
    sidecar.chmod(0o600)
    for bad in [
        dict(original, cycle="other"),
        dict(original, members=original["members"][:-1]),
    ]:
        sidecar.write_text(c.n.canonical(bad))
        with pytest.raises(ValueError, match="Changed lineup"):
            c.previous_cycles(tmp_path, deepcopy(doc), None)
    sidecar.unlink()
    with pytest.raises(ValueError, match="Missing lineup"):
        c.previous_cycles(tmp_path, deepcopy(doc), None)
    c.n.lock(sidecar, original)
    (folder / "cycle.json").unlink()
    with pytest.raises(ValueError, match="missing its cycle"):
        c.previous_cycles(tmp_path, deepcopy(doc), None)


def test_deck_replays_all_positions_swaps_and_original_titles(c, tmp_path):
    doc, frozen, folder, _, _ = with_presentations(c, tmp_path)
    deck = c.n.read(folder / "lineups.json")
    trial = frozen["trial"]
    members, offers = deck["members"], deck["offers"]
    extra = dict(members[0], key=doc["training"][2]["key"])
    for bad in [
        members[:-1],
        members + members[:1],
        members + [extra],
        *[
            [dict(members[0], **fields), *members[1:]]
            for fields in [
                dict(subject="\u200b"),
                dict(subject="Unknown"),
                dict(title="A changed title"),
                dict(family=False),
                dict(answer="keep"),
            ]
        ],
    ]:
        with pytest.raises(ValueError):
            c._verify_deck(dict(deck, members=bad), trial)
    for bad in [
        offers[:-1],
        offers[:-1] + offers[:1],
        *[
            [dict(offers[0], receipt=dict(offers[0]["receipt"], **fields)), *offers[1:]]
            for fields in [
                dict(position=2),
                dict(day="another"),
                dict(captured=opening(frozen).isoformat()),
            ]
        ],
    ]:
        with pytest.raises(ValueError):
            c._verify_deck(dict(deck, offers=bad), trial)


def test_no_inline_history_or_vote_outside_the_frozen_deal(c, tmp_path):
    doc, _, _, _, _ = with_presentations(c, tmp_path)
    tomorrow = NOW + timedelta(days=1)
    prior, used = c.previous_cycles(tmp_path, doc, None)
    for injected in [dict(_decks={}), dict(presentation_history=[])]:
        with pytest.raises(ValueError, match="lineup"):
            c.prepare(dict(doc, **injected), tomorrow, prior, used)
    export = doc["comparisons"]
    group, direct, swap = export["rows"]
    extra = group["right_keys"][:1]
    for invalid in [
        dict(export, count=4),
        dict(export, consistency=dict(compared=1, matched=0)),
        *[
            dict(export, rows=[group, direct, dict(swap, **fields)])
            for fields in [
                dict(time=tomorrow.isoformat()),
                dict(time="2025-03-09T09:00:00"),
                dict(item_key=group["item_key"]),
                dict(repeat_of="choice-" + "d" * 64),
                dict(left_keys=list(reversed(swap["left_keys"]))),
                dict(comparison_omit=0),
                dict(answer="great"),
            ]
        ],
        *[
            dict(
                export,
                rows=[group, dict(direct, right_keys=extra, answer=answer), swap],
            )
            for answer in ("left", "right", "both", "neither")
        ],
        dict(count=1, rows=[dict(group, time=NOW.isoformat())]),
    ]:
        with pytest.raises(ValueError):
            c.prepare(dict(doc, comparisons=invalid), tomorrow, prior, used)


def test_lineup_receipt_lower_bound_is_inclusive(c, tmp_path):
    _, frozen, folder, _, _ = with_presentations(c, tmp_path, scored=False)
    deck = c.n.read(folder / "lineups.json")
    trial = frozen["trial"]
    at = c.n.instant(trial["frozen_at"])
    receipt = deck["offers"][-1]["receipt"]
    assert c.n.instant(receipt["captured"]) == at
    assert c._verify_deck(deck, trial)["offers"] == c.formats._evidence(deck["offers"])
    receipt["captured"] = (at - timedelta(seconds=1)).isoformat()
    with pytest.raises(ValueError, match="Lineup receipt outside the freeze"):
        c._verify_deck(deck, trial)


def test_lineup_requires_five_distinct_swapped_originals(c, tmp_path):
    doc, frozen, folder, _, _ = with_presentations(c, tmp_path, scored=False)
    deck = c.n.read(folder / "lineups.json")
    trial = frozen["trial"]
    day = trial["day"]
    choices = c.fun_choices

    def pair(index):
        sides = [
            choices.Side("", (choices.Market(m["key"], m["title"], "boats", ""),))
            for m in doc["training"][index : index + 2]
        ]
        return choices.Choice("market", *sides)

    # Keep all 50 positions and generate valid item IDs for each replacement.
    # The first ordinary pair has already been reversed at position 47.
    offers = deck["offers"]
    first = offers[1]["item_key"]
    assert first == pair(0).item(day, 2)["item_key"] == offers[46]["repeat_of"]
    for replacement in (pair(90), pair(0).swap(first)):
        offers[-1] = c.formats._offer(day, 50, replacement, NOW)
        with pytest.raises(ValueError, match="Wrong swaps"):
            c._verify_deck(deck, trial)


def test_lineup_rejects_placeholder_or_padded_member_event(c, tmp_path):
    _, frozen, folder, _, _ = with_presentations(c, tmp_path, scored=False)
    deck = c.n.read(folder / "lineups.json")
    for event in ("unknown", " fictional-event", "fictional-event "):
        deck["members"][2]["family"] = event
        with pytest.raises(ValueError, match="Missing presentation identity"):
            c._verify_deck(deck, frozen["trial"])


@pytest.mark.parametrize("venue", ["kalshi", "kalshi:CHART"])
def test_prior_ticker_excludes_both_spellings_before_either_ranking(c, venue):
    doc, incumbent = example(c, size=750, venue=venue)
    first, ids, _ = c.prepare(deepcopy(doc), NOW, incumbent)
    picked = {f"fun:{v}:{k}" for v, k, _ in ids}

    def other(k):
        bare = k.rsplit(":", 1)[1]
        return f"fun:kalshi:CHART:{bare}" if venue == "kalshi" else f"fun:kalshi:{bare}"

    # Include prior reserved contracts that would otherwise enter practice.
    assert any(c.practice_key(k) and not c.practice_key(other(k)) for k in picked)
    packet = doc["snapshot"]
    packet["previous"] = [other(k) for k in sorted(picked)]
    fresh, next_ids, _ = c.prepare(deepcopy(doc), NOW, incumbent)
    assert len(ids) == len(next_ids) == 170
    assert picked.isdisjoint(f"fun:{v}:{k}" for v, k, _ in next_ids)
    for order in ("new", "old"):
        assert picked.isdisjoint(fresh[order + "_catalog"])
        assert fresh["trial"][order][:20] == fresh[order + "_catalog"][:20]

    # Cross-venue matches and sibling tickers must leave the draw unchanged.
    packet["previous"] = [
        alt
        for k in picked
        for alt in (other(k).replace(":kalshi:", ":other:"), other(k) + "-2")
    ]
    control, controls, _ = c.prepare(doc, NOW, incumbent)
    assert controls == ids
    assert first["attribution"] == control["attribution"]


def test_history_training_and_current_aliases_block_every_finder(c):
    doc, _ = example(c, venue="kalshi")
    packet = doc["snapshot"]
    prior = {"fun:kalshi:CHART:new-0": object()}
    offered = next(
        f"fun:kalshi:CHART:new-{i}"
        for i in range(1, 100)
        if c.practice_key(f"fun:kalshi:CHART:new-{i}")
    )
    packet["history"].append(dict(key=offered, source="random", answer="keep"))
    alias = "fun:kalshi:CHART:new-100"
    for rows in (packet["markets"], doc["open_records"]):
        rows.append(dict(rows[100], market_id=800, key=alias))
    blocked = {
        "fun:kalshi:new-0",
        offered.replace("CHART:", ""),
        "fun:kalshi:new-100",
        alias,
    }
    for _ in range(2):
        verified, audit = c.catalog(doc, NOW, prior)
        assert blocked.isdisjoint(verified)
        assert all(blocked.isdisjoint(q) for q in audit["queues"].values())
        assert "fun:kalshi:new-101" in verified
        packet["markets"].reverse()


def test_unanswered_presentation_blocks_reworded_bare_leg(c, tmp_path):
    doc, _, _, _, _ = with_presentations(c, tmp_path, venue="kalshi:CHART")
    doc["comparisons"] = {"count": 0, "rows": []}
    c.previous_cycles(tmp_path, doc, None)
    prior = c.n.markets(doc["training"])
    shown = next(iter(doc["_decks"].values()))["members"][0]["key"]
    bare = shown.replace("CHART:", "")
    # A fresh title and subject would evade all checks but exact contract identity.
    packet = doc["snapshot"]
    for rows in (packet["markets"], doc["open_records"]):
        rows.append(
            dict(
                rows[0],
                key=bare,
                market_id=2000,
                title="New wording?",
                subject="distinct",
            )
        )
    packet["markets"] = [m for m in packet["markets"] if m["key"] != shown]
    verified, audit = c.catalog(doc, NOW + timedelta(days=1), prior)
    assert bare not in verified
    assert all(bare not in q for q in audit["queues"].values())
