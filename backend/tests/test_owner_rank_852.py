"""Private shortlist learning. Invented data only."""

from dataclasses import replace
from itertools import count, islice
import importlib.util
from pathlib import Path
import sys

import pytest

file = Path(__file__).resolve().parents[2] / "tools/exceptional/owner_rank.py"
spec = importlib.util.spec_from_file_location("exceptional_ranking", file)
m = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = m
spec.loader.exec_module(m)


def keys(n):
    return list(
        islice((k for i in count() if m.practice(k := f"fun:sample:birch{i}")), n)
    )


def sample(n=26):
    return {
        k: m.Market(
            k,
            f"Will kite {i} reach the bay?",
            str(i),
            {"surprise": i % 2, "novelty": i % 2},
            ("bay", "marsh"),
            0.02 + i / 200,
        )
        for i, k in enumerate(keys(n))
    }


def answer(a, b, pick="left", **kw):
    return {
        **dict(
            item_key="abc", kind="market", answer=pick, left_keys=[a], right_keys=[b]
        ),
        **kw,
    }


def _single_votes():
    from app.utils.outside_test_set import KEEP_FIX_DROP_CHOICES
    from app.utils.unified_labeling import (
        SURFACE_LABEL_TRIAGE,
        decode_label_grade,
        encode_label_grade,
    )

    values = [choice["value"] for choice in KEEP_FIX_DROP_CHOICES]
    assert set(values) == {"great", "keep", "fix", "dull", "drop"}
    grades = {}
    for key, answer in zip(keys(100), values * 20, strict=True):
        stored = encode_label_grade(SURFACE_LABEL_TRIAGE, answer)
        grades[key] = decode_label_grade(SURFACE_LABEL_TRIAGE, stored)
        assert grades[key] == answer
    return grades


def test_all_exported_single_choices_reach_training_and_the_scoreboard():
    grades = _single_votes()
    model = m.fit(sample(100), grades, variant="text")
    assert all("key:" + key in model.seen for key in grades)
    totals = m.totals(list(grades), grades, {})
    assert totals == dict(
        judgments=100, great=20, great_20=4, great_or_keep_20=8, subjects_20=0
    )
    invalid = {**grades, next(iter(grades)): "neither"}
    with pytest.raises(ValueError):
        m.fit(sample(100), invalid, variant="text")
    with pytest.raises(ValueError):
        m.totals(list(grades), invalid, {})


def test_finder_denominator_includes_every_exported_single_choice():
    from scripts.exceptional_inbox_852 import history

    rows = [dict(key=k, source="code", answer=v) for k, v in _single_votes().items()]
    assert history(rows)["code"] == (20, 100)
    with pytest.raises(ValueError):
        history([dict(rows[0], answer="neither")])


def test_train_order_and_previously_seen():
    catalog = sample(50)
    grades = {k: "great" if i % 2 else "keep" for i, k in enumerate(keys(28))}
    model = m.fit(catalog, grades, variant="traits")
    assert model == m.fit(
        catalog, dict(reversed(list(grades.items()))), variant="traits"
    )
    a, b = keys(2)
    assert model.score(catalog[b]) > model.score(catalog[a])
    assert "surprise+novelty" in model.weights
    with pytest.raises(ValueError):
        model.order(catalog.values())
    new = list(catalog.values())[28:]
    assert len(model.order(new)) == len(new)
    with pytest.raises(ValueError):
        model.order([replace(new[0], title=catalog[a].title.upper())])
    with pytest.raises(ValueError):
        model.order(new + new)
    with pytest.raises(ValueError):
        m.fit(catalog, {a: "unclear"})
    with pytest.raises(ValueError):
        m.fit(catalog, {}, variant="text")
    with pytest.raises(ValueError):
        m.fit(catalog, {a: "great"}, [answer(a, "fun:sample:missing")])
    for bad in (False, -1, 2):
        with pytest.raises(ValueError):
            replace(new[0], traits={"surprise": bad})
    reserved = next(k for i in count() if not m.practice(k := f"fun:sample:shade{i}"))
    with pytest.raises(ValueError):
        replace(new[0], key=reserved)
    with pytest.raises(ValueError):
        m.preferences([answer(a, reserved)])


def test_pair_only_decisive_first_answers_influence_single_scores():
    catalog = sample()
    a, b, c = keys(3)
    grades = {k: "keep" for k in catalog}
    old = m.fit(catalog, grades)
    assert m.fit(catalog, grades, [answer(a, b, "neither")]) == old
    assert m.fit(catalog, grades, [answer(a, b, "both")]) == old
    assert m.fit(catalog, grades, [answer(a, b, repeat_of="other")]) == old
    assert m.fit(catalog, grades, [answer(a, b)]).score(catalog[a]) > old.score(
        catalog[a]
    )
    assert m.fit(catalog, grades, [answer(a, b, "right")]) == m.fit(
        catalog, grades, [answer(b, a)]
    )
    with pytest.raises(ValueError):
        m.preferences([answer(a, b)] * 2)
    row = answer(a, b, kind="presentation", left_keys=[a, b, c], comparison_omit=2)
    assert m.fit(catalog, grades, [row]) == old
    assert m.preferences([row])[1][0]["omitted"] == b
    assert m.format_counts([row], dict.fromkeys([a, b, c], "launches"))[
        "launches"
    ] == dict(attempts=1, group=1, with_omission=1)
    for x in [0, True, 4, 2.0]:
        with pytest.raises(ValueError):
            m.preferences([{**row, "comparison_omit": x}])


def test_price_separation_and_context():
    catalog = sample()
    grades = {k: "great" if i > 12 else "dull" for i, k in enumerate(catalog)}
    r = next(iter(catalog.values()))
    assert r.vector("context", list(r.traits)) == replace(r, chance=0.8).vector(
        "context", list(r.traits)
    )
    assert r.vector("context", list(r.traits)) != replace(
        r, outcomes=("plain",)
    ).vector("context", list(r.traits))
    model = m.fit(catalog, grades, variant="chance")
    assert model.score(replace(r, chance=0.8)) > model.score(r)
    with pytest.raises(ValueError):
        model.score(replace(r, chance=None))
    assert len(m.embedding("Icy bridge")) > 2
    assert m.embedding("Icy bridge") == m.embedding("Icy bridge?")


def test_quota_recommendation_and_margin():
    catalog = sample()
    grades = {k: "great" if i % 4 == 1 else "keep" for i, k in enumerate(catalog)}
    model = m.fit(catalog, grades)
    pairs = m.uncertain(model, catalog.values(), 10)
    assert len(pairs) == 10 and len({k for pair in pairs for k in pair}) == 20
    assert pairs == m.uncertain(model, reversed(list(catalog.values())), 10)
    ids = keys(100)
    old = m.totals(
        ids,
        dict.fromkeys(ids, "keep")
        | {ids[0]: "great", ids[80]: "great", ids[81]: "great"},
        {k: k for k in ids},
    )
    assert old["great_20"] == 1 and old["subjects_20"] == 20
    winner = {**old, "great_20": 3}
    assert m.wins(old, winner)
    for changes in [
        dict(great_20=2),
        dict(subjects_20=19),
        dict(great_or_keep_20=19),
        dict(judgments=99),
    ]:
        assert not m.wins(old, {**winner, **changes})
    with pytest.raises(ValueError):
        m.totals(ids[:-1], dict.fromkeys(ids, "keep"), {})


@pytest.fixture
def planner(monkeypatch):
    # Load both local modules by path. No dependency on a global package.
    monkeypatch.setitem(sys.modules, "owner_rank", m)
    script = importlib.util.spec_from_file_location(
        "inbox_nightly", file.with_name("nightly.py")
    )
    n = importlib.util.module_from_spec(script)
    script.loader.exec_module(n)
    return n


def test_night_frozen_and_previously_unused(planner):
    from datetime import datetime, timezone, timedelta
    from dataclasses import asdict

    n = planner
    now = datetime(2024, 8, 10, tzinfo=timezone.utc)
    rows = list(sample(140).values())

    def receipt(x, days):
        return dict(
            item_key=x.key,
            answer="great" if int(x.subject) % 2 else "keep",
            time=(now + timedelta(days=days)).isoformat(),
        )

    data = dict(
        day=now.date().isoformat(),
        answers=[receipt(x, -1) for x in rows[:30]],
        training=list(map(asdict, rows[:30])),
        candidates=list(map(asdict, rows[30:])),
        variant="joint",
        comparisons=dict(count=0, rows=[]),
    )
    base, choices = n.plan(data, None, now)
    assert len(choices["pairs"]) == 15 and choices["day"] == data["day"]
    earlier = n.serialize(
        n.r.fit({x.key: x for x in rows[:30]}, {x.key: "keep" for x in rows[:30]})
    )
    new, p = n.plan(data, earlier, now)
    assert new["old"] != new["new"] and len(new["new"]) == 110
    pin = m.fingerprint(n.canonical(new))
    labels = [receipt(x, 1) for x in rows[30:]]
    outcome, selected = n.decide(new, labels, pin)
    assert outcome["before"]["judgments"] == 110
    assert selected == (new["candidate"] if outcome["promote"] else earlier)
    for bad in [labels[:-1], labels + labels[:1], [receipt(rows[30], -1), *labels[1:]]]:
        with pytest.raises(ValueError):
            n.decide(new, bad, pin)
    with pytest.raises(ValueError):
        n.decide({**new, "margin": 1}, labels, pin)
    with pytest.raises(ValueError):
        n.plan(data, earlier, now, new["used"])
    with pytest.raises(ValueError):
        n.plan({**data, "answers": [receipt(x, 1) for x in rows[:30]]}, earlier, now)
    # The incumbent might have seen a candidate before the current training set.
    overlap = m.fit({rows[30].key: rows[30]}, {rows[30].key: "great"})
    with pytest.raises(ValueError):
        n.plan(data, n.serialize(overlap), now)


@pytest.mark.parametrize("reverse", [False, True], ids=["right", "left"])
@pytest.mark.parametrize(
    "kind", ["left", "right", "both", "neither", "repeat", "lineup", "omitted"]
)
def test_every_displayed_market_is_prior_exposure(planner, kind, reverse):
    from dataclasses import asdict
    from datetime import datetime, timezone

    now = datetime(2025, 1, 8, tzinfo=timezone.utc)
    before = "2025-01-07T02:00:00Z"
    catalog = sample(4)
    a, b, c, fresh = catalog
    history = [a, b, c]

    def plan(member):
        row = answer(a, member, time=before)
        if kind in ("lineup", "omitted"):
            row.update(kind="presentation", right_keys=[a, member, b])
            if kind == "omitted":
                row["comparison_omit"] = 2
        elif kind == "repeat":
            row["repeat_of"] = "earlier"
        else:
            row["answer"] = kind
        if reverse:
            row["left_keys"], row["right_keys"] = row["right_keys"], row["left_keys"]
        packet = dict(
            day=now.date().isoformat(),
            training=[asdict(catalog[k]) for k in history],
            answers=[dict(item_key=k, answer="keep", time=before) for k in history],
            comparisons=dict(count=1, rows=[row]),
            candidates=[asdict(catalog[fresh])],
            variant="text",
        )
        frozen, _ = planner.plan(packet, None, now)
        return frozen["new"]

    assert plan(c) == [fresh]
    with pytest.raises(ValueError, match="Comparison outside training"):
        plan(fresh)


@pytest.mark.parametrize(
    ("extra", "distinct"),
    [
        ("", 15),
        (" ", 15),
        (" \t\u2003", 15),
        ("id0", 15),
        ("  id0\n", 15),
        ("id1\u00a0", 15),
        ("ID0", 15),
        ("Ｉｄ０", 15),
        ("\u200b", 15),
        ("id0\u200b", 15),
        ("\ufeffid0", 15),
        ("i\u2060D0", 15),
        ("Maple  Hill", 15),
        ("Maple\tHill", 15),
        ("Maple\nHill", 15),
        (" id15 ", 16),
        ("\u200bＩＤ１５ ", 16),
    ],
)
def test_promotion_counts_normalized_distinct_subjects(extra, distinct):
    ids = keys(100)
    subjects = {k: f"id{i}" for i, k in enumerate(ids[:15])}
    subjects[ids[14]] = "Maple Hill"
    subjects[ids[15]] = extra
    votes = dict.fromkeys(ids, "keep") | dict.fromkeys(ids[:3], "great")
    totals = m.totals(ids, votes, subjects)
    assert totals["subjects_20"] == distinct
    prior = dict(totals, subjects_20=15, great_20=1)
    assert m.wins(prior, totals) == (distinct == 16)


@pytest.mark.parametrize(
    "second", ["comet vale ", "Comet Vale ", "\ufeffComet Vale", "COMET\t VALE"]
)
def test_pairing_uses_the_same_nonblank_subject_as_the_scoreboard(second):
    catalog = sample(2)
    model = m.fit(catalog, dict.fromkeys(catalog, "keep"))
    a, b = catalog.values()

    def pair(x, y):
        return m.uncertain(model, [replace(a, subject=x), replace(b, subject=y)])

    assert pair("Comet Vale", second) == []
    assert len(pair("Comet Vale", "Ridge Town")) == 1
    assert len(pair("", " \u200b")) == 1


@pytest.mark.parametrize(
    "invisible",
    [
        "\u034f",
        "\u115f",
        "\u1160",
        "\u3164",
        "\uffa0",
        "\u2800",
        "\ufe0f",
        "\u17b4",
        "\u180b",
        "\u2065",
        "\ufff4",
        "\U000e0100",
        "\U000e0fff",
    ],
)
def test_default_ignorables_cannot_buy_variety_or_pairs(invisible):
    ids = keys(100)
    grades = dict.fromkeys(ids, "keep") | dict.fromkeys(ids[:3], "great")
    base = {k: f"river{i}" for i, k in enumerate(ids[:15])}
    catalog = sample(2)
    model = m.fit(catalog, dict.fromkeys(catalog, "keep"))
    a, b = catalog.values()
    for extra in (
        invisible,
        invisible + "river0",
        "river0" + invisible,
        "ri" + invisible + "ver0",
    ):
        totals = m.totals(ids, grades, base | {ids[15]: extra})
        assert totals["subjects_20"] == 15
        assert not m.wins(dict(totals, great_20=1), totals)
        if extra != invisible:
            assert (
                m.uncertain(
                    model, [replace(a, subject="river0"), replace(b, subject=extra)]
                )
                == []
            )
    assert m._subject_key("E" + invisible + "\u0301mile") == m._subject_key("Émile")


def test_subjects_keep_meaningful_marks():
    assert m._subject_key("Nino") != m._subject_key("Niño")
    assert m._subject_key("Zoe") != m._subject_key("Zoe\u0308")
    assert m._subject_key("Zoe\u0308") == m._subject_key("Zoë")
    assert m._subject_key("  \u0301  ") == ""
    assert m._subject_key("東京") != m._subject_key("京都")


def test_next_night_replaces_answered_pairs_before_committing_partners(planner):
    from datetime import datetime, timezone
    from dataclasses import asdict

    n = planner

    now = datetime(2025, 1, 8, tzinfo=timezone.utc)
    before = "2025-01-07T02:00:00Z"
    markets = list(sample(22).values())
    packet = dict(
        day=now.date().isoformat(),
        training=[asdict(market) for market in markets[:-2]],
        answers=[
            dict(item_key=market.key, answer="keep", time=before)
            for market in markets[:-2]
        ],
        candidates=[asdict(market) for market in markets[-2:]],
        variant="text",
    )

    def staged(answers, previous):
        _, order = n.plan(
            dict(packet, comparisons=dict(count=len(answers), rows=answers)),
            previous,
            now,
        )
        return order["pairs"]

    previous = n.serialize(
        n.r.fit(
            {x.key: x for x in markets[:-2]},
            {x.key: "keep" for x in markets[:-2]},
            variant="text",
        )
    )
    first = staged([], previous)
    a, b = first[0]
    presentation = answer(a, b, kind="presentation", right_keys=[a, b], time=before)
    assert staged([presentation], previous) == first
    for pick in ("both", "neither", "left", "right"):
        rows = [
            answer(y, x, pick, time=before, item_key=str(i))
            for i, (x, y) in enumerate(first)
        ]
        second = staged(rows, previous)
        assert len(second) >= 9
        assert len({k for pair in second for k in pair}) == 2 * len(second)
        assert not set(map(frozenset, first)) & set(map(frozenset, second))
        assert staged(rows[::-1], previous) == second


def test_several_nights_of_history_do_not_hide_the_next_available_neighbor():
    catalog = sample(12)
    model = m.fit(catalog, dict.fromkeys(catalog, "keep"), variant="traits")
    ordered = sorted(catalog.values(), key=lambda r: (model.score(r), r.key))
    a, b = ordered[0], ordered[-1]
    blocked = {x.key: set(catalog) - {x.key} for x in ordered}
    blocked[a.key].remove(b.key)
    blocked[b.key].remove(a.key)
    assert m.uncertain(model, ordered, answered=blocked) == [[a.key, b.key]]
    blocked[a.key].add(b.key)
    blocked[b.key].add(a.key)
    assert m.uncertain(model, ordered, answered=blocked) == []


@pytest.mark.parametrize("reason", ["subject", "title", "event"])
def test_invalid_neighbors_cannot_hide_the_only_fresh_comparison(reason):
    model = m.Model("text", (), {"intercept": 0.0}, frozenset())
    rows = sorted(sample(12).values(), key=lambda row: row.key)
    first, last = rows[0], rows[-1]
    common = {
        "subject": dict(subject=first.subject),
        "title": dict(title=first.title),
        "event": dict(family="parade"),
    }[reason]
    # All intervening rows have already met the last market. They cannot
    # face the first one or each other, even though their scores are tied.
    before = [replace(row, **common) for row in rows[:-1]]
    blocked = {row.key: {last.key} for row in before[1:]}
    blocked[last.key] = {row.key for row in before[1:]}
    tied = [*before, last]
    assert m.uncertain(model, reversed(tied), answered=blocked) == [
        [first.key, last.key]
    ]
    blocked[first.key] = {last.key}
    blocked[last.key].add(first.key)
    assert m.uncertain(model, tied, answered=blocked) == []
