"""Guard the evidence and exposure boundaries with fictional records."""

from datetime import date
from itertools import chain
import pytest
from app.utils.originals_engine.originals import Engine, instant
from app.utils.originals_engine.originals_identity import Registry, evidence
from app.utils.originals_engine.originals_shelves import shelves, tokens
from app.utils.originals_engine.contrasts import contrasts
from app.utils.originals_engine.finals import unique_fixtures
from app.utils.originals_engine.nightly import nightly
from app.utils.originals_engine.visible_sets import visible_sets
from app.utils.originals_engine.originals import readable, show

NOW = "2026-05-05T20:30:00Z"
START = date(2026, 5, 8)


def person(n, day, prec=11):
    return dict(
        wikidata_id="Q" + str(n),
        kind="person",
        label=f"Alder River {n}",
        link_confidence="sure",
        recorded="2026-04-01",
        facts={
            "date_of_birth": dict(value=day, pid="P569", precision=prec),
            "occupation": [dict(label="ice hockey player", id="Q90", pid="P106")],
        },
    )


def record(n, category="hockey"):
    return dict(
        id=n,
        ref="m" + str(n),
        type="market",
        name=f"Will Alder River {n} record 5 goals?",
        category=category,
        status="open",
        end="2026-06-01T00:00:00Z",
        options=[],
        total=0,
    )


def pair(n, d, cat="hockey", prec=11):
    e = person(n, d, prec)
    return record(n, cat), dict(
        qid=e["wikidata_id"],
        facts=evidence(e),
        kind="person",
        role="title",
        label=e["label"],
    )


def build(people):
    engine = Engine(instant(NOW))
    contrasts(engine, people, readable, show)
    return list(engine.results.values())


def game(n, x, y):
    return dict(
        id=n,
        ref="e" + str(n),
        type="event",
        name=f"Lake {n} vs Rock {n}",
        category="basketball",
        sides=[f"Lake {n}", f"Rock {n}"],
        options=[],
        status="completed",
        league="lake",
        league_label="Lake tournament",
        start="2026-05-01T18:00:00Z",
        at="2026-05-01T21:00:00Z",
        winner="home" if x > y else "away" if y > x else "draw",
        scores=[x, y],
        verdicts=(
            ["Won", "Lost"] if x > y else ["Lost", "Won"] if y > x else ["Draw", "Draw"]
        ),
    )


def play(games):
    book = Registry([], [])
    rows = {r["ref"]: book.identify(r) for r in games}
    engine = Engine(instant(NOW))
    return engine.generate(games, rows), engine.held


def test_same_day_and_month_requires_two_day_precision_records():
    x = pair(1, "1993-03-09")
    y = pair(2, "1990-03-09")
    z = build([x, y])
    assert [(r["kind"], r["number"]) for r in z] == [
        ("birthday.birthday.birth_year", "3 years")
    ]
    assert {f["day"] for f in z[0]["facts"]} == {"1993-03-09", "1990-03-09"}
    assert not build([x, pair(2, "1990-03-09", prec=9)])
    assert not build([x, pair(2, "1990-03-09", prec=10)])
    assert not build([x, pair(2, "1990-02-31")])
    assert not build([x, pair(2, "2028-03-09")])
    assert not build([x, pair(2, "1993-03-09")])
    assert not build([x, (x[0], y[1])])
    assert build([y, x, x]) == z


def test_leap_and_new_year_elapsed_days():
    a = build([pair(1, "2000-02-28"), pair(2, "2000-03-01", "football")])
    assert len(a) == 1 and a[0]["number"] == "2 days"
    b = build([pair(1, "1999-12-31"), pair(2, "2000-01-01", "soccer")])
    assert b[0]["number"] == "1 day"


def test_only_direct_location_evidence_and_no_citizenship_inference():
    p = person(1, "1989")
    p["facts"].update(
        birthplace_city={"pid": "P131", "id": "Q9", "label": "River County"},
        birthplace={"pid": "P19", "id": "Q8", "label": "Quarry Bay"},
        country=[{"pid": "P27", "id": "Q2", "label": "Lake Republic"}],
    )
    props = [f["property"] for f in evidence(p)]
    assert "birthplace" in props
    assert not {"birthplace_city", "citizenship"}.intersection(props)


@pytest.mark.parametrize(
    "kind,category",
    [
        ("person", "legal"),
        ("person", "politics"),
        ("person", "geopolitics"),
        ("creative_work", "entertainment"),
    ],
)
def test_unverified_candidate_and_recording_aliases_rejected(kind, category):
    r = record(1, category)
    e = person(1, "2001-11-30")
    e["kind"] = kind
    r["options"] = [dict(name="Alder River")]
    screened = dict(
        status="sure",
        market_id=1,
        market_name=r["name"],
        role="option",
        surfaces=["Alder River"],
        wikidata_id="Q1",
    )
    assert not Registry([e], [screened]).identify(r)["options"]
    if kind == "person":
        r["options"][0]["name"] = e["label"]
        screened["surfaces"] = [e["label"]]
        assert not Registry([e], [screened]).identify(r)["options"]


def test_sport_and_type_required_without_a_legacy_link():
    p = person(1, "1993-01-01")
    assert Registry([p], []).identify(record(1))["subject"]["qid"] == "Q1"
    assert not Registry([p], []).identify(record(1, "soccer"))["subject"]
    assert not Registry([dict(p, link_confidence="unsure")], []).identify(record(1))[
        "subject"
    ]
    assert not Registry([p, dict(p, wikidata_id="Q2")], []).identify(record(1))[
        "subject"
    ]


def test_do_not_assign_a_person_to_a_contest_or_treat_numeric_levels_as_people():
    r = record(1, "politics")
    r.update(
        name="Quarry District election winner",
        options=[dict(name=x) for x in ("Oak", "Elm")],
    )
    assert (
        Registry([], []).identify(r)["reason"]
        == "office contest without a named protagonist"
    )
    r.update(
        category="tech",
        name="Price at the end of May",
        options=[dict(name=str(x)) for x in (5, 8, 11)],
    )
    assert Registry([], []).identify(r)["reason"] == "unresolved"


def test_two_ids_for_one_fixture_are_withheld_even_with_changed_completion_and_zone():
    row = game(1, 4, 1)
    duplicate = dict(
        row,
        ref="e2",
        id=2,
        at="2026-05-01T21:05:00Z",
        start="2026-05-01T11:00:00-07:00",
    )
    for clone in (
        duplicate,
        dict(duplicate, sides=row["sides"][::-1]),
        dict(duplicate, scores=[5, 1]),
    ):
        rows, held = play([row, clone, game(3, 6, 2)])
        assert not rows
        assert held["duplicate fixture rows"] == 2
    assert (
        len(unique_fixtures([row, dict(duplicate, league="other")], instant, {})) == 2
    )


def test_one_beats_two_and_the_margin_calculation_need_all_four_games():
    games = [game(1, 4, 3), game(2, 6, 4), game(3, 8, 5), game(4, 22, 4)]
    rows, held = play(games)
    assert not held["duplicate fixture rows"]
    grouped = {x["kind"]: x for x in rows if x["kind"].startswith("comparison.")}
    assert grouped["comparison.one_against_three"]["number"] == "12 points"
    assert grouped["comparison.one_against_two"]["number"] == "15 points"
    assert len(grouped["comparison.one_against_three"]["refs"]) == 4
    games[-1]["verdicts"] = ["Lost", "Won"]
    other, _ = play(games)
    assert not any("e4" in r["refs"] for r in other)


def test_the_set_shows_all_scores_and_only_their_sum():
    rows, _ = play([game(1, 13, 12), game(2, 11, 9), game(3, 6, 5)])
    collection = visible_sets(rows)
    assert len(collection) == 1
    item = collection[0]
    assert item["number"] == "4 points"
    assert len(item["items"]) == 3
    assert {v["statement"] for v in item["items"]} == {
        "Lake 1 13, Rock 1 12",
        "Lake 2 11, Rock 2 9",
        "Lake 3 6, Rock 3 5",
    }
    assert sum(int(v["number"].split()[-1]) for v in item["items"]) == 4


def test_birthday_collection_includes_the_visible_years_and_exact_range():
    rows = build([pair(1, "1990-04-02"), pair(2, "1995-04-02"), pair(3, "2001-04-02")])
    c = visible_sets(rows)[0]
    assert c["number"] == "11 years" and len(c["items"]) == 3
    assert all("Apr 2" in r["number"] for r in c["items"])


def test_previous_exposure_is_directional_and_disjoint():
    x = build([pair(1, "1990-04-02"), pair(2, "1995-04-02")])
    y = build([pair(3, "1990-08-02"), pair(4, "1995-08-02")])
    s = shelves(x + y, {}, START, set(), {"seen": ["q:Q2"], "game": ["q:Q3"]})
    cards = list(
        chain.from_iterable(part for day in s["game"].values() for part in day.values())
    )
    assert [r["id"] for r in cards] == [y[0]["id"]]
    assert s["preview"] == x
    assert set.union(*(tokens(r) for r in cards)).isdisjoint(tokens(x[0]))
    with pytest.raises(ValueError, match="exposure"):
        nightly(
            {"as_of": NOW, "rows": [game(1, 7, 2), game(2, 3, 4), game(3, 8, 6)]},
            Registry([], []),
            {},
            START,
            set(),
            embargo={"seen": []},
        )
