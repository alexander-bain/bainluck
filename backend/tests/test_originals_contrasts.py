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


def test_each_winning_side_is_named_before_the_answer():
    games = [game(1, 3, 4), game(2, 6, 4), game(3, 5, 8), game(4, 22, 4)]
    rows, _ = play(games)
    row = next(r for r in rows if r["kind"] == "comparison.one_against_three")
    assert all(
        team in row["statement"] for team in ["Rock 1", "Lake 2", "Rock 3", "Lake 4"]
    )
    assert "other three" not in row["statement"]
    assert row["number"] == "12 points"


def test_the_gap_names_the_measure_and_uses_exact_singular_units():
    r = dict(
        game(8, 1, 0),
        status="scheduled",
        start="2026-05-09T20:30:00Z",
        options=[
            dict(name=name, at=NOW, state="blend", value=v)
            for name, v in [("Lake 8", "0.5050"), ("Rock 8", "0.4950")]
        ],
    )
    rows, _ = play([r])
    assert len(rows) == 1
    assert "percentage points" in rows[0]["statement"]
    assert "win chances" in rows[0]["statement"]
    assert rows[0]["number"] == "1 percentage point"


def test_single_year_and_single_occurrence():
    people = []
    for i, year in [(1, 1999), (2, 2000)]:
        r, p = pair(i, str(year), prec=9)
        p["facts"].append(
            dict(
                entity=p["qid"],
                property="educated_at",
                key="Q99",
                value="Quarry College",
                source="Q99#P69",
            )
        )
        people.append((r, p))
    engine = Engine(instant(NOW))
    engine.bridges(people)
    assert any(r["number"] == "1 year" for r in engine.results.values())
    rows, _ = play([game(1, 3, 2), game(2, 4, 3), game(3, 6, 1)])
    mode = next(v for v in rows if v["kind"] == "result.mode_margin")
    assert "1 time." in mode["working"]
    assert "1 times" not in mode["working"]


def test_team_start_alone_cannot_prove_shared_active_roles():
    e = person(1, "1996-01-01")
    e["facts"]["current_team"] = [
        dict(id="Q11", pid="P54", start="2020-03-12", label="Alder Hawks")
    ]
    assert not any(f["property"] == "current_team" for f in evidence(e))


def test_a_rare_hidden_count_does_not_displace_a_complete_comparison():
    from app.utils.originals_engine.originals_shelves import diverse

    rows, _ = play([game(1, 4, 3), game(2, 6, 4), game(3, 8, 5), game(4, 22, 4)])
    complete = next(x for x in rows if x["kind"] == "comparison.one_against_two")
    obscure = next(x for x in rows if x["kind"] == "result.home_close")
    copies = [
        dict(complete, id=str(i), detail=dict(complete["detail"], focus=f"e{i+100}"))
        for i in range(250)
    ]
    assert diverse(copies + [obscure], {})[-1] == obscure


@pytest.mark.parametrize("same_record", [True, False])
def test_distinct_schools_printed_the_same_never_form_a_shared_fact(same_record):
    a = person(1, "1990-04-01")
    b = person(2, "1996-07-01")
    c = person(3, "1995-02-01")
    school = dict(id="Q501", label="Harbor Gate College", pid="P69")
    other = dict(school, id="Q502", label="HARBOR-GATE College")
    a["facts"]["educated_at"] = [school]
    b["facts"]["educated_at"] = [dict(school)]
    (a if same_record else c)["facts"].setdefault("educated_at", []).append(other)
    a["facts"]["birthplace"] = dict(id="Q503", label="Harbor Gate College", pid="P19")
    for order in ([a, b, c], [c, b, a]):
        book = Registry(order, [])
        assert not any(
            f["property"] == "educated_at"
            for facts in book.facts.values()
            for f in facts
        )
        assert {f["property"] for f in book.facts["Q1"]} >= {"birth_year", "birthplace"}
        rows = [record(1), record(2)]
        output = Engine(instant(NOW)).generate(
            rows, {r["ref"]: book.identify(r) for r in rows}
        )
        assert not any("educated_at" in x["kind"] for x in output)


def test_distinct_subjects_with_the_same_unambiguous_school_can_still_be_compared():
    a, b = person(1, "1990-04-01"), person(2, "1996-07-01")
    for p in [a, b]:
        p["facts"]["educated_at"] = [
            dict(id="Q501", label="Harbor Gate College", pid="P69")
        ]
    book = Registry([a, b], [])
    rows = [record(1), record(2)]
    output = Engine(instant(NOW)).generate(
        rows, {r["ref"]: book.identify(r) for r in rows}
    )
    assert any(
        x["kind"] == "connection.educated_at.birth_year" and x["number"] == "6 years"
        for x in output
    )


@pytest.mark.parametrize(
    "prop,pid",
    [
        ("headquarters", "P159"),
        ("headquarters_state", "P131"),
        ("country", "P17"),
        ("country", "P27"),
        ("current_league", "P118"),
        ("league", "P118"),
        ("in_city", "P131"),
        ("in_state", "P131"),
    ],
)
def test_flattened_attachments_cannot_prove_a_current_location_or_affiliation(
    prop, pid
):
    ent = dict(person(1, "2000-05-05"), kind="team", facts={})
    ent["facts"][prop] = [dict(id="Q321", label="Quarry Bay", pid=pid)]
    assert evidence(ent) == []


@pytest.mark.parametrize(
    "invalid",
    [
        {"rank": "deprecated"},
        {"deprecated": True},
        {"end": "2014-10-30"},
        {"pid": "P159"},
    ],
)
def test_only_supported_birthplaces_are_used(invalid):
    ent = person(1, "1992-04-01")
    place = dict(label="Harbor Creek", id="Q91", pid="P19")
    ent["facts"]["birthplace"] = [dict(place, **invalid), dict(place, rank="preferred")]
    assert [f["key"] for f in evidence(ent) if f["property"] == "birthplace"] == ["Q91"]


def test_same_name_and_occupation_can_match_a_retired_player():
    r = record(1)
    r["options"] = [dict(name="Alder River 1")]
    match = dict(
        status="sure",
        market_id=1,
        market_name=r["name"],
        role="option",
        surfaces=["Alder River 1"],
        wikidata_id="Q1",
    )
    old = Registry([person(1, "1960-01-04")], [match]).identify(r)
    assert not old["subject"] and not old["options"]
    active = Registry([person(1, "1999-01-04")], [match]).identify(r)
    assert active["subject"]["qid"] == active["options"]["Alder River 1"]["qid"] == "Q1"


def test_neutral_question_cannot_surface_a_sensitive_source():
    left = record(1)
    right = record(2)
    book = Registry([person(1, "1994-03-01"), person(2, "1997-03-01")], [])

    def generate(r):
        idx = {x["ref"]: book.identify(x) for x in [r, right]}
        assert idx[r["ref"]]["subject"]
        return Engine(instant(NOW)).generate([r, right], idx)

    assert any(v["kind"].startswith("birthday.") for v in generate(left))
    assert not generate(
        dict(left, name="Will Alder River 1 be charged with an offense after 5 goals?")
    )


@pytest.mark.parametrize(
    "before,after,kind,n",
    [
        ((4, 1), (1, 4), "mirror", 3),
        ((4, 1), (4, 6), "same_attack", 5),
        ((4, 2), (1, 2), "same_defense", 3),
        ((4, 3), (7, 9), "more_in_defeat", 3),
        ((4, 3), (0, 2), "less_allowed", 1),
        ((3, 0), (5, 0), "two_shutouts", 8),
        ((3, 1), (5, 3), "same_margin", 4),
        ((6, 2), (5, 3), "same_total", 2),
        ((7, 6), (4, 2), "narrower", 3),
        ((3, 0), (8, 4), "one_shutout", 4),
        ((2, 2), (2, 1), "draw_to_win", 1),
        ((2, 2), (4, 2), "level_defense", 2),
        ((4, 1), (4, 4), "win_to_draw", 3),
    ],
)
def test_detect_shared_constraints_from_the_team_side(before, after, kind, n):
    from app.utils.originals_engine.finals import score_story

    left, right = game(1, *before), game(2, *after[::-1])
    tag, _, answer, proof, why = score_story(left, right, 0, 1)
    assert tag == kind and answer == f"{n} point" + ("s" if n != 1 else "")
    assert proof.endswith(f"= {n}.") and why
    assert score_story(left, dict(right, category="hockey"), 0, 1) is None


def test_history_needs_one_identity_unambiguous_dates_and_final_scores():
    def stories(days, rename=False):
        games = []
        index = {}
        for i, day in enumerate(days):
            r = game(i + 1, 5, 0)
            if i:
                r.update(scores=[6, 7], winner="away", verdicts=["Lost", "Won"])
            r["sides"][0] = "Quarry" if not rename or i == 0 else "Quarry II"
            r["start"] = f"2026-05-0{day}T18:00:00Z"
            r["at"] = f"2026-05-0{day}T21:00:00Z"
            games.append(r)
            index[r["ref"]] = dict(
                subject=None,
                options={r["sides"][0]: dict(label="Quarry", qid="Q55", facts=[])},
            )
        engine = Engine(instant(NOW))
        engine.results_by_day(games, index)
        return [
            x for x in engine.results.values() if x["kind"].startswith("turnaround.")
        ]

    assert [x["number"] for x in stories([1, 3])] == ["1 point"]
    assert not stories([1, 2, 2])
    assert not stories([1, 2], True)


@pytest.mark.parametrize(
    "title",
    [
        "Will Quarry Works’ revenue grow?",
        "Will Quarry Works's market cap rise?",
        "When will Quarry Works launch its next product?",
    ],
)
def test_business_subject_still_requires_an_exact_screened_role(title):
    r = dict(record(1, "tech"), name=title)
    e = dict(
        person(1, "1996-01-01"), label="Quarry Works", kind="organisation", facts={}
    )
    binding = dict(
        status="sure",
        market_id=1,
        market_name=title,
        role="title",
        surfaces=[e["label"]],
        wikidata_id="Q1",
    )
    assert Registry([e], [binding]).identify(r)["subject"]["qid"] == "Q1"
    assert not Registry([e], []).identify(r)["subject"]
    assert not Registry([e], [dict(binding, role="option")]).identify(r)["subject"]


def source_sample():
    from app.utils.originals_engine.originals import digest

    entries = [
        person(1, "1992-01-01"),
        person(2, "1997-04-01"),
        person(3, "2006-03-02"),
        person(4, "1994-01-01"),
    ]
    for n, entry in enumerate(entries):
        entry["facts"].update(
            birthplace=dict(pid="P19", id="Q91", label="Quarry Bay"),
            educated_at=[dict(pid="P69", id="Q501", label="Harbor College")],
            height_cm=dict(pid="P2048", value=140 + 25 * n),
        )
    rows = [record(n) for n in range(1, 5)] + [
        game(5, 5, 4),
        game(6, 8, 6),
        game(7, 9, 6),
    ]
    book = Registry(entries, [])
    raw = Engine(instant(NOW)).generate(
        rows, {r["ref"]: book.identify(r) for r in rows}
    )
    return (
        rows,
        book,
        raw,
        dict(
            batch=digest(raw),
            rejected=[],
            blocked=[],
            claims={
                digest(f): dict(
                    entity=f["entity"],
                    property=f["source"].split("#")[-1],
                    revision=9,
                    modified="2026-02-01T12:30:00Z",
                    read=NOW,
                    sha256="b" * 64,
                    citation="a" * 40,
                )
                for r in raw
                for f in r["facts"]
            },
        ),
    )


def test_unreviewed_facts_withheld_before_ranking_and_dependent_sets():
    rows, book, raw, checks = source_sample()
    args = (dict(as_of=NOW, rows=rows), book, {}, START, set())
    initial = nightly(*args)
    assert initial["receipt"]["source_review"]["batch"] == checks["batch"]
    assert initial["pool"] and not any(x["facts"] for x in initial["pool"])
    assert any(x["kind"].startswith("birthday.") for x in raw)
    assert any(x["kind"].endswith(".height_cm") for x in raw)
    assert any(x["kind"].startswith("catalog.distinct_") for x in raw)
    screened = nightly(*args, checks=checks)
    audit = screened["receipt"]["source_review"]
    assert (
        audit["before"]
        == len(raw)
        == sum(audit["removed"].values()) + len(screened["pool"])
    )
    assert audit["removed"]["held property"] > 0
    assert audit["removed"]["rejected kind"] > 0
    assert any(x["facts"] for x in screened["pool"])
    assert any(g["kind"].startswith("set.finals.") for g in screened["collections"])
    for x in chain(
        screened["pool"],
        screened["preview"],
        screened["search"],
        screened["collections"],
        (
            r
            for pack in screened["game"].values()
            for group in pack.values()
            for r in group
        ),
        (r for g in screened["collections"] for r in g["items"]),
    ):
        assert "birthday" not in x["kind"]
        assert all(
            f["property"] not in {"height_cm", "educated_at"}
            and f["proof"]["revision"] == 9
            for f in x["facts"]
        )
    assert not screened["receipt"]["publish"]


def test_whole_candidate_requires_all_facts_and_disputed_aliases_stay_out():
    from app.utils.originals_engine.originals import digest
    from app.utils.originals_engine.source_checks import screen

    _, _, pool, checks = source_sample()
    kept, _ = screen(pool, instant(NOW), checks)
    sample = next(x for x in kept if x["kind"] == "catalog.distinct_birthplace")
    original = next(x for x in pool if x["id"] == sample["id"])
    assert len(original["facts"]) == 4
    incomplete = dict(checks, claims=dict(checks["claims"]))
    del incomplete["claims"][digest(original["facts"][0])]
    reduced, report = screen(pool, instant(NOW), incomplete)
    assert report["removed"]["missing cited evidence"] > 0
    assert all(x["id"] != sample["id"] for x in reduced)
    for tag in ("m1", "q:Q1"):
        safe, audit = screen(pool, instant(NOW), dict(checks, blocked=[tag]))
        assert audit["removed"]["disputed source or identity"] > 0
        assert all(tag not in tokens(x) for x in safe)
    kind = "catalog.distinct_birthplace"
    safe, audit = screen(pool, instant(NOW), dict(checks, rejected=[kind]))
    assert all(x["kind"] != kind for x in safe)
    assert digest(pool) == checks["batch"]


@pytest.mark.parametrize(
    "change",
    [
        dict(revision=True),
        dict(property="P999"),
        dict(entity="Q919"),
        dict(read="2026-01-01T00:00:00Z"),
        dict(modified="2026-05-06T00:00:00Z", read="2026-05-07T00:00:00Z"),
        dict(citation=""),
        dict(sha256="bad"),
    ],
)
def test_source_evidence_is_bound_to_a_dated_record(change):
    from app.utils.originals_engine.source_checks import screen

    _, _, pool, checks = source_sample()
    next(iter(checks["claims"].values())).update(change)
    with pytest.raises(ValueError, match="source proof"):
        screen(pool, instant(NOW), checks)


def test_reject_foreign_proof_or_stale_batch():
    from app.utils.originals_engine.source_checks import screen

    _, _, pool, checks = source_sample()
    for change in (
        dict(batch="a" * 64),
        dict(rejected=["unknown"]),
        dict(blocked=["m98765"]),
        dict(claims={"x": {}}),
    ):
        with pytest.raises(ValueError):
            screen(pool, instant(NOW), dict(checks, **change))
    pool[0]["number"] = "changed"
    with pytest.raises(ValueError, match="source batch"):
        screen(pool, instant(NOW), checks)
