"""Made-up cases only. No database, schedule, or network."""

from datetime import date
from copy import deepcopy
import json

import pytest

from app.utils.originals_engine.nightly import nightly, write_batch
from app.utils.originals_engine.originals import Engine, fresh, instant
from app.utils.originals_engine.originals_identity import Registry, evidence
from app.utils.originals_engine.originals_shelves import learn, shelves, SIGNALS, tokens

AT = "2026-01-03T18:00:00+00:00"
DAY = date(2026, 1, 5)
NAMES = ["Mara Quill", "Theo Dune", "Rae Flint"]


def field():
    return {
        "id": 11,
        "ref": "m11",
        "type": "market",
        "name": "Port City Medal",
        "status": "open",
        "end": "2026-02-01T00:00:00Z",
        "category": "arts",
        "options": [
            dict(id=i, name=name, value=p, at=AT, state="single")
            for i, (name, p) in enumerate(
                zip(NAMES, (0.44, 0.35, 0.21), strict=True), 1
            )
        ],
        "exclusive": True,
        "total": 3,
    }


def person(i, name, year):
    return {
        "wikidata_id": f"Q{i}",
        "kind": "person",
        "label": name,
        "link_confidence": "sure",
        "facts": {
            "date_of_birth": {"value": str(year), "pid": "P569", "precision": 9},
            "educated_at": [{"label": "Quarry College", "id": "Q201", "pid": "P69"}],
        },
    }


def index():
    return Registry(
        [
            person(i, name, year)
            for i, (name, year) in enumerate(
                zip(NAMES, [1990, 1992, 1977], strict=True), 1
            )
        ],
        [
            dict(
                market_id=11,
                market_name=field()["name"],
                role="option",
                surfaces=[name],
                wikidata_id=f"Q{i}",
                status="sure",
            )
            for i, name in enumerate(NAMES, 1)
        ],
    )


def run(rows, prior=None):
    eng = Engine(instant(AT))
    reg = index()
    return eng.generate(rows, {r["ref"]: reg.identify(r) for r in rows}, prior)


def test_full_board_adds_only_disjoint_groups():
    rows = run([field()])
    assert [r["number"] for r in rows if r["kind"] == "field.except_first"] == ["56%"]
    assert {r["number"] for r in rows if r["kind"] == "field.pair"} == {"79%", "65%"}
    assert [r["number"] for r in rows if r["kind"] == "field.under_age"] == ["79%"]
    assert all(r["refs"] == ["m11"] and r["working"] and r["rule"] for r in rows)
    assert any(
        r["kind"] == "lineup.distance_birth_year" and r["number"] == "15" for r in rows
    )


@pytest.mark.parametrize(
    "mode",
    [
        "partial",
        "over",
        "under",
        "unknown",
        "independent",
        "missing",
        "closed",
        "duplicate",
        "stale",
        "unsupported",
        "expired",
    ],
)
def test_unsafe_field_has_no_joint_probability(mode):
    row = field()
    a = row["options"][0]
    if mode == "partial":
        row["total"] = 4
    if mode == "over":
        a["value"] = 0.45
    if mode == "under":
        a["value"] = 0.43
    if mode == "unknown":
        row["exclusive"] = None
    if mode == "independent":
        row["independent"] = True
    if mode == "missing":
        a["value"] = None
    if mode == "closed":
        row["status"] = "closed"
    if mode == "duplicate":
        a["name"] = NAMES[1]
    if mode == "stale":
        a["at"] = "2025-01-01T00:00:00Z"
    if mode == "unsupported":
        a["state"] = "none"
    if mode == "expired":
        row["end"] = AT
    assert not [r for r in run([row]) if r["kind"].startswith("field.")]


def test_tied_first_has_no_complement():
    row = field()
    for o, p in zip(row["options"], (0.4, 0.4, 0.2), strict=True):
        o["value"] = p
    assert not any(r["kind"] == "field.except_first" for r in run([row]))


@pytest.mark.parametrize("v", [True, "NaN", "Infinity", "-1", 0, 1, 1.2, None])
def test_bad_probability(v):
    assert fresh({"state": "single", "at": AT, "value": v}, instant(AT)) is None


def test_freshness_and_precision():
    o = field()["options"][0]
    for t, accepted in [
        ("2026-01-01T18:00:00Z", True),
        ("2026-01-01T17:59:59Z", False),
        ("2026-01-03T18:00:01Z", False),
        (None, False),
        ("2026-01-03", False),
    ]:
        o["at"] = t
        assert (fresh(o, instant(AT)) is not None) == accepted


def test_movement_requires_the_same_choice_and_two_actual_times():
    r = field()
    old = deepcopy(r)
    old["captured_at"] = old["options"][0]["at"] = "2026-01-02T18:00:00Z"
    old["options"][0]["value"] = 0.30
    assert [
        x["number"] for x in run([r], {"m11": old}) if x["kind"] == "movement.rise"
    ] == ["14 points"]
    old["options"][0]["id"] = 100
    assert not any(x["kind"].startswith("movement.") for x in run([r], {"m11": old}))


def test_no_date_inference_or_ambiguous_matching():
    person1 = person(8, NAMES[0], 1990)
    person1["facts"]["date_of_birth"]["precision"] = 8
    assert not any(f["property"] == "birth_year" for f in evidence(person1))
    reg = Registry([person1, person(9, NAMES[0], 1990)], [])
    assert (
        reg.find(
            {"id": 11, "name": "Medal", "allow_exact": True},
            NAMES[0],
            "title",
            "person",
        )
        is None
    )
    assert index().find(field(), NAMES[0], "title", "team") is None
    assert index().find(field(), "Quill", "option") is None


def test_stale_alias_and_bad_sport_rejected():
    r = field()
    assert len(index().identify(r)["options"]) == 3
    r["name"] = "A different field"
    assert not index().identify(r)["options"]
    r = field()
    r["category"] = "basketball"
    assert not index().identify(r)["options"]


def game(i, a, b):
    return {
        "ref": f"e{i}",
        "type": "event",
        "id": i,
        "name": f"Comets {i} vs Herons",
        "sides": [f"Comets {i}", "Herons"],
        "category": "basketball",
        "league": "hoops",
        "league_label": "Hoops",
        "scores": [a, b],
        "start": "2026-01-02T18:30:00Z",
        "at": "2026-01-02T21:00:00Z",
        "winner": "home",
        "verdicts": ["Won", "Lost"],
        "status": "completed",
        "options": [],
    }


def test_result_groups_require_final_and_consistent_evidence():
    games = [game(1, 18, 5), game(2, 9, 7), game(3, 11, 8), game(4, 20, 18)]
    rows = run(games)
    assert any(r["kind"] == "result.range_total" and r["number"] == "22" for r in rows)
    assert any(r["kind"] == "result.mode_margin" and r["number"] == "2" for r in rows)
    games[0]["winner"] = "away"
    games[1]["status"] = "suspended"
    assert run(games) == []


def test_rating_offsets_need_support():
    c = {k: 0 for k in SIGNALS}
    c.update(card_up=100, card_down=1, topic="Sports")
    assert learn({"2026-01-02": [c]})["Sports"]["points"] == 0
    d = dict(c, topic="Stars", card_up=20, card_down=20)
    c["card_down"] = 10
    assert 0 < learn({"2026-01-02": [c, d]})["Sports"]["points"] <= 2


def test_frozen_batch_repeatable_and_never_replaced(tmp_path):
    args = ({"as_of": AT, "rows": [field()]}, index(), {}, DAY, set())
    result = nightly(*args)
    assert result == nightly(*args)
    assert result["receipt"]["publish"] is False
    write_batch(tmp_path / "draft", result)
    with pytest.raises(FileExistsError):
        write_batch(tmp_path / "draft", result)
    assert json.loads((tmp_path / "draft" / "manifest.json").read_bytes()).keys() == {
        k + ".json" for k in result
    }


def test_reserved_sources_and_game_subjects_do_not_reach_preview():
    r = run([field()])
    assert not shelves(r, {}, DAY, {11})["preview"]
    s = shelves(r, {}, DAY, set())
    private = set().union(
        *(
            tokens(v)
            for day in s["game"].values()
            for section in day.values()
            for v in section
        )
    )
    assert private
    assert all(private.isdisjoint(tokens(v)) for v in s["preview"] + s["search"])


def test_duplicate_market_rejected():
    with pytest.raises(ValueError, match="duplicate"):
        run([field(), field()])


def test_empty_or_unordered_batches_fail():
    with pytest.raises(ValueError):
        nightly({"as_of": AT, "rows": []}, index(), {}, DAY, set())
    with pytest.raises(ValueError):
        nightly(
            {"as_of": AT, "rows": [field()]},
            index(),
            {},
            DAY,
            set(),
            {"as_of": AT, "rows": []},
        )


def test_single_subject_scoped_to_the_seed_and_supported_role():
    row = field()
    row["name"] = "Will Mara Quill release an album?"
    row["category"] = "entertainment"
    ref = person(1, NAMES[0], 1990)
    link = dict(
        market_id=11,
        market_name=row["name"],
        role="title",
        surfaces=[NAMES[0]],
        wikidata_id="Q1",
        status="sure",
    )
    reg = Registry([ref], [link])
    assert reg.identify(row)["subject"]["qid"] == "Q1"
    assert not reg.identify(dict(row, id=12))["subject"]
    assert not Registry([ref], [dict(link, status="unsure")]).identify(row)["subject"]


def test_discovery_needs_common_and_distinguishing_properties():
    eng = Engine(instant(AT))
    appearances = []
    for i, year in enumerate([1992, 1992, 1993, 1994], 1):
        name = f"Port Author {i}"
        link = person(i, name, year)
        appearances.append(
            (
                dict(field(), ref=f"m{i}", id=i),
                {
                    "qid": link["wikidata_id"],
                    "label": name,
                    "kind": "person",
                    "facts": evidence(link),
                },
            )
        )
    eng.discover(appearances)
    assert [(x["kind"], x["number"]) for x in eng.results.values()] == [
        ("connection.educated_at.birth_year", "3")
    ]
    eng = Engine(instant(AT))
    eng.discover(appearances[1:] + appearances[1:])
    assert not eng.results


def test_second_week_uses_the_same_signal_rules():
    eng = Engine(instant(AT))
    sides = ["Lake Stars", "Hill Rovers"]
    event = dict(game(1, 9, 1), sides=sides, league="summer")
    scheduled = dict(
        event, ref="e2", id=2, start="2026-01-05T12:00:00Z", status="scheduled", at=None
    )
    ids = {
        v["ref"]: {"options": {"Lake Stars": {"qid": "Q1", "label": "Lake Stars"}}}
        for v in (event, scheduled)
    }
    eng.stakes([event, scheduled], ids)
    assert [v["number"] for v in eng.results.values()] == ["2"]
    eng = Engine(instant(AT))
    eng.stakes([dict(event, winner=None, verdicts=["Lost", "Won"]), scheduled], ids)
    assert not eng.results


def test_no_mixed_date_result_or_bad_field_labels():
    rows = [
        game(1, 20, 1),
        game(2, 13, 2),
        dict(game(3, 8, 1), at="2032-01-01T18:00:00Z"),
    ]
    assert run(rows) == []
    r = field()
    r["options"][2]["name"] = "..."
    assert not any(x for x in run([r]) if x["kind"].startswith("field."))


def test_age_boundary_abstains_on_missing_day():
    r = field()
    book = index()
    rec = book.identify(r)
    for fact in rec["options"][NAMES[0]]["facts"]:
        if fact["property"] == "birth_year":
            fact["value"] = "1986"
    eng = Engine(instant(AT))
    eng.field(r, rec)
    assert not any(v["kind"] == "field.under_age" for v in eng.results.values())


def test_different_answers_to_same_visible_question_are_withheld():
    eng = Engine(instant(AT))
    for a in (2, 3, 2):
        eng.emit(
            "count",
            "How many crossed?",
            str(a),
            "Recorded crossings",
            [field()],
            "distinct",
        )
    assert not eng.results


def test_option_alias_is_blocked_even_without_a_property_in_the_question():
    rows = run([field()])
    row = next(r for r in rows if r["kind"] == "field.pair")
    assert "q:Q1" in tokens(row)
    other = dict(
        row,
        id="alias",
        refs=["m12"],
        market_ids=[12],
        linked=["q:Q1"],
        kind="lineup.count",
    )
    projected = shelves([row, other], {}, DAY, {11})
    assert not projected["preview"] and not projected["search"]
    assert not any(d["primary"] for d in projected["game"].values())


def test_incomplete_pacific_day_is_held_at_utc_midnight():
    with pytest.raises(ValueError, match="voting day"):
        nightly(
            {"as_of": "2026-01-04T00:00:00Z", "rows": [field()]},
            index(),
            {"2026-01-03": []},
            DAY,
            set(),
        )


def test_impossible_settlement_time_does_not_support_a_conditional_win():
    eng = Engine(instant(AT))
    settled = dict(game(1, 5, 0), at="2026-01-01T00:00:00Z")
    upcoming = dict(
        settled,
        ref="e2",
        id=2,
        start="2026-02-01T00:00:00Z",
        status="scheduled",
        at=None,
    )
    ids = {
        r["ref"]: {"options": {r["sides"][0]: {"qid": "Q1"}}}
        for r in (settled, upcoming)
    }
    eng.stakes([settled, upcoming], ids)
    assert not eng.results


def test_fill_the_week_before_giving_one_day_spares():
    original = next(x for x in run([field()]) if x["kind"] == "field.pair")
    candidates = [
        dict(
            original,
            kind="catalog.count",
            id=str(i),
            refs=[f"m{i}"],
            market_ids=[i],
            linked=[],
            facts=[],
        )
        for i in range(1, 8)
    ]
    result = shelves(candidates, {}, DAY, set())
    assert all(
        len(d["primary"]) == 1 and not d["spares"] for d in result["game"].values()
    )


def test_conflicting_answers_hidden_across_case_spacing_and_punctuation():
    engine = Engine(instant(AT))
    for n, prompt in enumerate(
        [
            "Port Cup · How many won?",
            "PORT cup - how many won?",
            "Port   Cup how many WON?",
        ],
        1,
    ):
        engine.emit("fact", prompt, str(n), "Verified wins", [field()], "count")
    assert not engine.results
    assert engine.held["ambiguous question"] == 1


def test_equivalent_question_only_counts_once_when_answers_agree():
    engine = Engine(instant(AT))
    for prompt in ["Lake Trophy · How many won?", "Lake trophy, how many won?"]:
        engine.emit("fact", prompt, "4", "Four winners", [field()], "count")
    assert len(engine.results) == 1
