"""Private discovery rules, all examples fictional."""

from datetime import date, timedelta
from itertools import product
import pytest
from app.utils.originals_engine.originals import Engine, instant, readable
from app.utils.originals_engine.patterns import calendar_patterns
from app.utils.originals_engine.originals_shelves import shelves
from app.utils.originals_engine.visible_sets import visible_sets
from app.utils.originals_engine.source_checks import screen

NOW = instant("2026-04-20T13:00:00Z")
START = date(2026, 5, 1)


def final(n, x, y, **overrides):
    row = dict(
        id=n,
        ref=f"e{n}",
        type="event",
        name=f"Ash {n} vs River {n}",
        sides=[f"Ash {n}", f"River {n}"],
        category="hockey",
        league="harbor",
        league_label="Harbor Cup",
        scores=[x, y],
        winner="home" if x > y else "away" if x < y else "draw",
        status="completed",
        start="2026-04-01T13:00:00Z",
        at="2026-04-01T22:00:00Z",
        options=[],
        verdicts=(
            ["Won", "Lost"] if x > y else ["Lost", "Won"] if y > x else ["Draw", "Draw"]
        ),
    )
    return dict(row, **overrides)


def calculate(rows, links=None):
    return Engine(NOW).generate(
        rows, links or {r["ref"]: dict(subject=None, options={}) for r in rows}
    )


def comparisons(rows):
    return [
        r
        for r in calculate(rows)
        if r["kind"].startswith(("reversal.", "balance.", "clock."))
    ]


@pytest.mark.parametrize(
    "first,second,tag,answer",
    [
        ((8, 6), (4, 3), "balance.equal_scale", "2 times"),
        ((9, 6), (4, 3), "reversal.loser_outscored_winner", "2 goals"),
        ((7, 5), (5, 2), "reversal.same_score", "5 goals"),
        ((8, 5), (7, 1), "reversal.smaller_win", "3 goals"),
        ((10, 2), (7, 5), "balance.same_total", "3 goals"),
        ((5, 3), (5, 3), "clock.same_final", "90 minutes"),
        ((9, 3), (3, 1), "balance.equal_scale", "3 times"),
    ],
)
def test_numbers_are_invariant_to_home_and_away(first, second, tag, answer):
    for signs in product((1, -1), repeat=2):
        a, b = final(1, *first[:: signs[0]]), final(
            2, *second[:: signs[1]], start="2026-04-01T07:30:00-07:00"
        )
        pairs = comparisons([a, b])
        assert pairs == comparisons([b, a])
        assert [(r["kind"], r["number"]) for r in pairs] == [(tag, answer)]
        assert (
            pairs[0]["refs"] == ["e1", "e2"]
            and pairs[0]["rule"]
            and pairs[0]["working"]
        )


@pytest.mark.parametrize(
    "change",
    [
        dict(league="hill"),
        dict(league_label="Hill"),
        dict(league_label=""),
        dict(category="soccer"),
        dict(status="suspended"),
        dict(start="2026-04-01T06:00:00Z"),
        dict(at="2026-04-02"),
        dict(verdicts=["Lost", "Won"]),
        dict(sides=["Ash-1", "Marsh"]),
        dict(scores=[7, -1]),
    ],
)
def test_no_cross_league_repeats_or_disputed_scores(change):
    assert not comparisons([final(1, 8, 6), final(2, 4, 3, **change)])


def test_no_rounded_intervals_no_zero_denominators_no_draws():
    assert not comparisons(
        [final(1, 6, 2), final(2, 6, 2, start="2026-04-01T15:00:01Z")]
    )
    assert not comparisons([final(1, 6, 0), final(2, 3, 0)])
    assert not comparisons([final(1, 7, 7), final(2, 3, 0)])
    assert not comparisons([final(1, 4, 3), final(2, 6, 5), final(3, 5, 4)])


def day(n, when, tag):
    record = dict(id=n, ref=f"m{n}", name=f"Harbor Medal {n}", category=tag)
    claim = dict(
        entity=f"Q{n}",
        property="birth_year",
        value=str(when.year),
        day=when.isoformat(),
        source=f"https://www.wikidata.org/wiki/Q{n}#P569",
        key=str(when.year),
    )
    subject = dict(
        qid=f"Q{n}",
        kind="person",
        label=f"Alder Ash {n}",
        role="title",
        basis="screened seed surface",
        facts=[claim],
    )
    return record, subject


def connect(*pairs):
    engine = Engine(NOW)
    calendar_patterns(engine, pairs, readable)
    return list(engine.results.values())


@pytest.mark.parametrize("days,value", [(2000, "2000 days"), (2100, "300 weeks")])
def test_exact_cross_topic_interval_requires_two_full_citations(days, value):
    d = date(1980, 1, 1)
    a, b = day(1, d, "arts"), day(2, d + timedelta(days=days), "tech")
    rows = connect(a, b)
    assert rows == connect(b, a)
    assert [x["number"] for x in rows] == [value]
    assert len(rows[0]["facts"]) == 2
    assert screen(rows, NOW, None)[0] == []
    assert not connect(a, day(2, d + timedelta(days=days + 1), "tech"))
    assert not connect(a, day(2, d + timedelta(days=days), "arts"))
    assert not connect(a, (b[0], dict(b[1], role="option")))
    assert not connect(a, (b[0], dict(b[1], basis="exact typed label")))
    b[1]["facts"][0].pop("day")
    assert not connect(a, b)


def works(n=3, names=("Ash Tree", "Harbor Gate")):
    rows = []
    links = {}
    for work, name in enumerate(names, 1):
        for i in range(n):
            rid = 10 * work + i
            row = dict(
                ref=f"m{rid}",
                id=rid,
                type="market",
                category="entertainment",
                status="open",
                end="2026-06-01T12:00:00Z",
                options=[],
                name=f'Will "{name}" be nominated for Best Craft {i} at the 29th River Awards?',
            )
            rows.append(row)
            links[row["ref"]] = dict(
                subject=dict(
                    label=name,
                    kind="creative_work",
                    qid=f"Q{work}",
                    basis="screened seed surface",
                    role="title",
                    facts=[],
                ),
                options={},
            )
    return rows, links


def test_each_category_on_one_board_has_both_of_its_sources():
    rows, links = works(6)
    pool = calculate(rows, links)
    assert pool == calculate(rows[::-1], links)
    assert len(pool) == 1
    group = visible_sets(pool)[0]
    assert group["kind"] == "set.nomination"
    assert group["number"] == "5 categories"
    assert "First five" in group["working"]
    assert len(group["items"]) == 5
    assert all(
        len(r["refs"]) == len(r["market_ids"]) == len(r["times"]) == 2
        for r in group["items"]
    )
    assert {k for r in group["items"] for k in r["refs"]} == set(pool[0]["refs"])
    trays = shelves(pool, {}, START, set())
    assert trays["collections"] == [group] and not trays["search"]
    assert not any(d["primary"] for d in trays["game"].values())
    assert not shelves(pool, {}, START, {11})["collections"]


@pytest.mark.parametrize(
    "mode",
    [
        "other edition",
        "no edition",
        "same subject",
        "unconfirmed",
        "other role",
        "resolved",
        "settled choice",
        "expired",
        "duplicate pair",
        "different spelling",
        "other award",
    ],
)
def test_edition_actor_and_scope_guards(mode):
    rows, links = works()
    assert len(visible_sets(calculate(rows, links))) == 1
    row = rows[0]
    person = links[row["ref"]]["subject"]
    if mode == "other edition":
        row["name"] = row["name"].replace("29th", "28th")
    if mode == "other award":
        row["name"] = row["name"].replace("River", "Bridge")
    if mode == "no edition":
        for r in rows:
            r["name"] = r["name"].replace("29th ", "")
    if mode == "unconfirmed":
        person["basis"] = "exact typed label"
    if mode == "other role":
        person["kind"] = "person"
    if mode == "same subject":
        person["qid"] = "Q2"
    if mode == "different spelling":
        person["label"] = "Alder Tree"
    if mode == "resolved":
        row["status"] = "resolved"
    if mode == "settled choice":
        row["options"] = [dict(name="Yes", state="settled")]
    if mode == "expired":
        row["end"] = "2026-03-31T20:00:00Z"
    if mode == "duplicate pair":
        rows.append(dict(row, id=199, ref="m199"))
        links["m199"] = links["m10"]
    # The other work may stand alone. It must never rescue the broken pair.
    pool = calculate(rows, links)
    assert all(r["kind"] == "nomination.one_work" for r in pool)
    assert all(len(r["subjects"]) == 1 for r in visible_sets(pool))


def test_keep_subject_first_on_each_date_in_a_reversal():
    x = final(1, 1, 4)
    y = final(
        2,
        3,
        5,
        start="2026-04-02T13:00:00Z",
        at="2026-04-02T22:00:00Z",
        sides=["Harbor 2", "Ash 1"],
    )
    ids = {
        r["ref"]: dict(
            subject=None, options={"Ash 1": dict(label="Ash 1", qid="Q3", facts=[])}
        )
        for r in (x, y)
    }
    story = next(
        r for r in calculate([x, y], ids) if r["kind"] == "turnaround.loss_to_win"
    )
    assert "Ash 1 1, River 1 4." in story["working"]
    assert "Ash 1 5, Harbor 2 3." in story["working"]
    assert story["number"] == "5 goals"


def test_the_same_two_categories_connect_three_distinct_works():
    rows, links = works(2, ["Ridge Peak", "Ash Tree", "Harbor Gate"])
    pool = calculate(rows, links)
    assert pool == calculate(rows[::-1], links)
    assert [r["kind"] for r in pool] == ["nomination.shared_works"]
    group = visible_sets(pool)[0]
    assert group["number"] == "3 works"
    assert [x["statement"] for x in group["items"]] == [
        "Ash Tree",
        "Harbor Gate",
        "Ridge Peak",
    ]
    assert all(
        len(x["refs"]) == len(x["market_ids"]) == len(x["times"]) == 2
        for x in group["items"]
    )
    assert len({k for x in group["items"] for k in x["refs"]}) == 6
    assert not shelves(pool, {}, START, {21})["collections"]
    assert not shelves(pool, {}, START, set(), dict(seen=[], game=["q:Q1"]))[
        "collections"
    ]
    rows[-1]["name"] = rows[-1]["name"].replace("29th", "30th")
    assert not calculate(rows, links)


def test_partial_homonym_and_duplicate_evidence_do_not_complete_a_board():
    rows, links = works(2, ["Ridge Peak", "Ash Tree", "Harbor Gate", "ASH TREE"])
    assert not calculate(rows[:-1], links)
    assert not calculate(
        rows[:6] + [dict(rows[1], ref="m40", id=40)], dict(links, m40=links["m11"])
    )


def test_a_work_cannot_be_used_in_several_collections():
    rows, links = works(4, ["Ridge Peak", "Ash Tree", "Harbor Gate"])
    assert len(visible_sets(calculate(rows, links))) == 1


def test_single_work_keeps_whole_small_set_or_disappears():
    rows, links = works(4, ["Alder Peak"])
    pool = calculate(rows, links)
    item = visible_sets(pool)[0]
    assert item["number"] == "4 categories"
    assert len(item["items"]) == len(item["market_ids"]) == 4
    assert all(
        len(x["refs"]) == len(x["times"]) == len(x["market_ids"]) == 1
        for x in item["items"]
    )
    assert not shelves(pool, {}, START, {10})["collections"]
    assert not calculate(rows[:2], links)
    assert not calculate(*works(6, ["Alder Peak"]))
    rows.append(dict(rows[0], ref="m100", id=100))
    assert not calculate(rows, dict(links, m100=links["m10"]))


@pytest.mark.parametrize(
    "condition", [" or Best Sound", " and Best Sound", " if released", " except a tie"]
)
def test_exclude_conditional_and_multiple_category_claims(condition):
    rows, links = works(3, ["Alder Peak"])
    rows[0]["name"] = rows[0]["name"].replace(" at the", condition + " at the")
    assert not calculate(rows, links)


def test_different_day_and_shifted_clock_never_change_elapsed_minutes():
    a = final(1, 5, 4, start="2026-11-01T01:15:00-07:00", at="2026-11-01T21:00:00Z")
    b = final(2, 5, 4, start="2026-11-01T01:15:00-08:00", at="2026-11-01T21:00:00Z")
    engine = Engine(instant("2026-11-02T18:00:00Z"))
    rows = engine.generate(
        [a, b], {r["ref"]: dict(subject=None, options={}) for r in [a, b]}
    )
    assert [r["number"] for r in rows if r["kind"] == "clock.same_final"] == [
        "60 minutes"
    ]
    assert not comparisons(
        [final(1, 5, 4), final(2, 5, 4, start="2026-04-01T06:59:00Z")]
    )


def partial_field(total=50):
    row = dict(
        ref="m1",
        id=1,
        type="market",
        category="arts",
        name="Port City Medal",
        status="open",
        end="2026-07-01T12:00:00Z",
        total=total,
        options=[
            dict(id=i, name=name)
            for i, name in enumerate(["Mara Quill", "Theo Dune", "Rae Flint"], 1)
        ],
    )
    members = []
    for opt in row["options"][:2]:
        qid = f"Q{opt['id']}"
        subject = dict(
            label=opt["name"],
            role="option",
            kind="person",
            qid=qid,
            facts=[
                dict(
                    entity=qid,
                    property="occupation",
                    key="Q40",
                    value="composer",
                    source=f"https://www.wikidata.org/wiki/{qid}#P106",
                )
            ],
        )
        members.append((opt, subject))
    return row, members


def counts_only(row, members):
    engine = Engine(NOW)
    engine.compare_facts(row, members, unique_title=True)
    return [
        r for r in engine.results.values() if r["kind"] == "lineup.common_occupation"
    ]


@pytest.mark.parametrize("total", [3, 50])
def test_linked_count_declares_visible_and_linked_counts(total):
    row, linked = partial_field(total)
    [item] = counts_only(row, linked)
    assert item["number"] == "2"
    assert f"3 of {total} choices shown" in item["statement"]
    assert "of the 2 linked choices" in item["statement"]
    assert item["detail"]["linked_choices"] == ["Mara Quill", "Theo Dune"]
    assert item["detail"]["labels"] == item["detail"]["linked_choices"]
    assert "Rae Flint" not in item["working"]
    assert screen([item], NOW, None)[0] == []
    assert not shelves([item], {}, START, set())["search"]


@pytest.mark.parametrize("total", [None, 0, 2, False, 3.0, "3"])
def test_linked_count_requires_known_denominator(total):
    assert not counts_only(*partial_field(total))


def test_scope_holds_duplicated_option_and_preserves_unmatched_names():
    row, linked = partial_field()
    third = row["options"][-1]
    linked.append(
        (
            third,
            dict(qid="Q3", label=third["name"], role="option", kind="person", facts=[]),
        )
    )
    [r] = counts_only(row, linked)
    assert r["detail"]["linked_count"] == 3 and r["number"] == "2"
    assert len(r["detail"]["labels"]) == 2
    assert "Rae Flint" in r["working"].split("Recorded matches")[0]
    assert "Rae Flint" not in r["working"].split("Recorded matches")[1]
    third["id"] = 1
    assert counts_only(row, linked) == []


@pytest.mark.parametrize("month", [4, 8, 10])
def test_month_phrasing_never_reopens_a_held_method(month):
    from app.utils.originals_engine.contrasts import contrasts
    from app.utils.originals_engine.finals import show

    engine = Engine(NOW)
    left = day(1, date(1980, month, 2), "arts")
    right = day(2, date(1995, month, 2), "tech")
    contrasts(engine, [left, right], readable, show)
    [item] = engine.results.values()
    assert "share a birthday on" in item["statement"]
    assert screen([item], NOW, None)[0] == []


def test_different_slice_sizes_never_disambiguate_the_same_market_name():
    a, entries = partial_field(15)
    b = dict(a, id=2, ref="m2", total=50, name="PORT-CITY MEDAL?")
    links = {
        x["ref"]: dict(
            subject=None, options={o["name"]: person for o, person in entries}
        )
        for x in (a, b)
    }
    assert any(x["kind"] == "lineup.common_occupation" for x in calculate([a], links))
    for rows in ([a, b], [b, a]):
        assert not any(
            x["kind"].startswith("lineup.common_") for x in calculate(rows, links)
        )
