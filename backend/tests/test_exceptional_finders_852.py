"""Private discovery and assignment, invented markets."""

from datetime import datetime, timedelta, timezone
from collections import Counter
from dataclasses import replace

import pytest

from app.utils.exceptional_finders import Candidate, competing, allocate, theme, SOURCES

NOW = datetime(2025, 4, 10, tzinfo=timezone.utc)


def make(i, p=0.31, topic="entertainment", title=None, **kw):
    return Candidate(
        str(i),
        title or f"Will Picture {i} be delayed?",
        topic,
        f"s{i}",
        p,
        NOW,
        NOW + timedelta(days=i + 1),
        True,
        **kw,
    )


def test_group_shared_idea_different_deadlines_and_rules():
    items = [make(i, i / 10, rules=f"Venue decision {i}") for i in range(1, 10)]
    items.extend(
        [
            make(10, 0.81, topic="politics"),
            replace(make(11), subject="s1"),
            make(12, 0.91, title="Will a museum open?"),
        ]
    )
    sources, formats = competing(items, NOW, [], [])
    g = next(x for x in formats if x.kind == "release_delays")
    assert len(g.members) == 4
    assert len({m.subject for m in items if m.key in g.members}) == 4
    assert all(k not in g.members for k in ("10", "12"))
    assert set(g.members) <= set(sources["comparisons"])
    assert "highest chance" in g.prompt and "first" not in g.prompt
    assert (sources, formats) == competing(reversed(items), NOW, [], [])
    assert not competing([make(n) for n in range(20)], NOW, [], [])[1]


def test_subjects_and_non_equivalent_math_rules():
    assert (
        theme(make(2, topic="tech", title="Will AI prove the Blossom conjecture?"))
        == "ai_math"
    )
    assert (
        theme(
            make(2, topic="tech", title="Will the Kite theorem be proven without AI?")
        )
        == "math"
    )
    assert (
        theme(make(2, topic="tech", title="Will the Kite conjecture be solved?"))
        == "math"
    )
    assert theme(make(2, title="Do Rowan and Hazel get engaged?")) == "engagements"
    assert not theme(make(1, topic="geopolitics", title="Will states engage in talks?"))
    assert not theme(make(1, topic="politics", title="Will the vote be delayed?"))


def test_candidates_stay_disjoint_from_seen_ineligible_and_ambiguous_rows():
    rows = [
        make(1, None),
        make(2, 0),
        make(3, 1),
        make(4, float("nan")),
        replace(make(5), observed=NOW + timedelta(seconds=1)),
        replace(make(6), observed=NOW - timedelta(hours=49)),
        replace(make(7), deadline=NOW),
        replace(make(8), proposition=False),
        make(9),
        make(10, title="Point spread at Oak Park"),
        make(11),
    ]
    pools, _ = competing(rows, NOW, ["9", "10"], ["11", "1"], previous=["9"])
    assert set().union(*pools.values()) == {"11"}
    with pytest.raises(ValueError):
        competing([make(1), make(1)], NOW, [], [])


def test_six_specialists_look_for_different_evidence():
    rows = [make(n, 0.1) for n in range(10)]
    rows += [
        make(
            12, 0.78, title="Will Iris host the festival?", familiar=True, person=True
        ),
        make(13, 0.77, "sports", title="Will Oak qualify?"),
        make(14, 0.15, "sports", "Will Oak break the record?"),
        make(15, 0.6, "civics", "Will the court strike down the ordinance?"),
        make(16, 0.5, title="Will the red troupe reunite?", familiar=True),
    ]
    pools, groups = competing(rows, NOW, ["12"], ["14"])
    assert all(pools.values())
    assert "12" in pools["culture"] and set(pools["unexpected"]) == {"12"}
    assert "12" in pools["surprise"] and "14" in pools["milestone"]
    assert "15" in pools["decisions"]
    assert any(set(x.members) == {"12", "13"} for x in groups)


def test_crowded_cross_topic_buckets_keep_finding_unused_partners():
    rows = [make(i, 0.35, "arts", familiar=True) for i in range(100)]
    rows += [make(i, 0.36, "science") for i in range(100, 200)]
    pools, formats = competing(rows, NOW, [], [])
    assert len(formats) == 100
    assert {k for card in formats for k in card.members} == {r.key for r in rows}
    assert len(pools["comparisons"]) == 200
    assert all(card.kind == "cross_topic" for card in formats)
    assert (pools, formats) == competing(reversed(rows), NOW, [], [])


def test_familiar_partners_are_available_beyond_unclear_choices():
    rows = [make(i, 0.51, "film") for i in range(50)]
    rows += [make(i, 0.53, "science", familiar=i >= 90) for i in range(50, 100)]
    _, formats = competing(rows, NOW, [], [])
    assert len(formats) == 10
    assert all(any(int(k) >= 90 for k in card.members) for card in formats)


def test_cross_topic_pairing_keeps_subject_familiarity_and_price_limits():
    anchor = make(1, 0.05, "music")
    peers = [
        replace(make(2, 0.06, "science", familiar=True), subject=anchor.subject),
        make(3, 0.04, "science", familiar=True),
        make(4, 0.05, "science", familiar=True),
        make(5, 0.09, "science", familiar=True),
        make(6, 0.07, "science"),
        make(7, 0.08, "music", familiar=True),
    ]
    for peer in peers:
        assert not competing([anchor, peer], NOW, [], [])[1]
    peer = make(8, 0.08, "science", familiar=True)
    assert len(competing([anchor, peer], NOW, [], [])[1]) == 1
    assert not competing([anchor, peer], NOW, [], [], previous=["8"])[1]


def test_cross_topic_pairs_use_the_closest_gap_across_the_whole_pool():
    rows = [
        make(1, 0.32, "science"),
        make(2, 0.35, "music", familiar=True),
        make(3, 0.36, "arts"),
    ]
    _, cards = competing(rows, NOW, [], [])
    assert len(cards) == 1 and set(cards[0].members) == {"2", "3"}


def test_two_familiar_anchors_can_support_two_comparisons():
    rows = [
        make(1, 0.52, "arts", familiar=True),
        make(2, 0.53, "music", familiar=True),
        make(3, 0.54, "music"),
        make(4, 0.55, "arts"),
    ]
    _, cards = competing(rows, NOW, [], [])
    assert {tuple(sorted(x.members)) for x in cards} == {("1", "3"), ("2", "4")}
    # Two familiar subjects can pair when neither has a less familiar partner.
    assert len(competing(rows[:2], NOW, [], [])[1]) == 1


def test_equal_gap_favors_a_subject_that_does_not_already_have_a_pair():
    rows = [
        make(1, 0.50, "music", familiar=True),
        make(2, 0.51, "science"),
        make(3, 0.60, "music", familiar=True),
        replace(make(4, 0.61, "science"), subject="s2"),
        make(5, 0.59, "science"),
    ]
    _, cards = competing(rows, NOW, [], [])
    assert {k for card in cards for k in card.members} == {"1", "2", "3", "5"}


def test_feedback_reallocates_and_never_hides_a_source():
    pools = {s: [s + str(i) for i in range(200)] for s in SOURCES}
    previous = {"daily": (20, 30), "code": (0, 30)}
    for n in (10, 11, 40, 100, 171):
        picks = allocate(pools, previous, n, "d")
        assert len(dict(picks)) == len(picks) == n
        assert picks == allocate(pools, previous, n, "d")
        c = Counter(name for k, name in picks)
        assert set(c) == set(SOURCES)
        assert c["random"] * 10 >= n
        if n >= 40:
            assert c["daily"] > c["code"]
    for invalid in ({"daily": (3, 2)}, {"daily": (1, -1)}):
        with pytest.raises(ValueError):
            allocate(pools, invalid, 20, "d")
    with pytest.raises(ValueError):
        allocate(dict(pools, random=[]), {}, 20, "d")
    with pytest.raises(ValueError):
        allocate(dict(pools, daily=[]), {}, 20, "d")


def test_scarce_ids_and_random_floor_are_joint_constraints():
    queues = {s: [s] for s in SOURCES}
    queues["culture"].append("extra")
    # A matching exists only if the first queue moves off the shared key.
    queues.update(
        code=["a", "b"], daily=["c", "b"], surprise=["c", "a", "d"], random=["a", "e"]
    )
    out = dict(allocate(queues, {}, 11, "sample"))
    assert (
        out["a"] == "random"
        and out["b"] == "code"
        and out["c"] == "daily"
        and out["d"] == "surprise"
    )
    assert len(out) == 11 and set(out.values()) == set(SOURCES)
    with pytest.raises(ValueError):
        allocate(dict(queues, code=["a"]), {}, 11, "sample")
    with pytest.raises(ValueError):
        allocate(dict(queues, code=[""]), {}, 11, "sample")
    with pytest.raises(ValueError):
        allocate(queues, {"other": (1, 1)}, 10, "sample")


def test_no_tie_is_presented_as_a_winner_and_no_chance_in_prompt():
    items = [make(i, p) for i, p in enumerate((0.56, 0.56, 0.3, 0.2))]
    _, cards = competing(items, NOW, [], [])
    g = cards[0]
    assert len(g.members) == 3 and "%" not in g.prompt
    assert len(set(g.members) & {"0", "1"}) == 1


def test_nominations_and_private_provenance_do_not_mix():
    from scripts.exceptional_inbox_852 import inventory, history
    from dataclasses import asdict
    from app.utils.fun_label_batch import FUN_SINGLES, fun_reserved

    fixtures = [make(i, 0.09 + 0.01 * i) for i in range(18)]
    fixtures += [
        make(20, 0.71, title="Will Elm host a concert?", familiar=True, person=True),
        make(21, 0.33, title="Will Cedar break a record?"),
        make(22, 0.6, "politics", "Will the court repeal the ordinance?"),
        make(23, 0.7, "art", "Can Fir hang an exhibit?"),
    ]
    fixtures.append(make(24, 0.74, title="Will the play return?"))
    markets = [
        dict(
            asdict(x),
            key="fun:sample:" + x.key,
            market_id=j + 1,
            observed=x.observed.isoformat(),
            deadline=x.deadline.isoformat(),
        )
        for j, x in enumerate(fixtures)
    ]
    doc = dict(
        as_of=NOW.isoformat(),
        markets=markets,
        code=["fun:sample:4"],
        daily=["fun:sample:5"],
        previous=[],
        history=[],
        slots=10,
    )
    evidence, ids = inventory(doc, assign=True)
    assert len(ids) == 10 and len(evidence["attribution"]) == 10
    assert all(len(row) == 3 and row[0] == "sample" for row in ids)
    assert set(evidence["attribution"].values()) == set(SOURCES)
    for row in markets:
        row["observed"] = None
    evidence, ids = inventory(doc, assign=False)
    assert not ids and evidence["inventory"]["unknown_observation"] == len(markets)
    with pytest.raises(ValueError):
        inventory(doc, assign=True)
    key = next(row["key"] for row in markets if fun_reserved(FUN_SINGLES, row["key"]))
    with pytest.raises(ValueError):
        history([dict(key=key, source="random", answer="great")])
    key = next(
        row["key"] for row in markets if not fun_reserved(FUN_SINGLES, row["key"])
    )
    row = dict(key=key, source="code", answer="great")
    assert history([row])["code"] == (1, 1)
    with pytest.raises(ValueError):
        history([row, row])


@pytest.mark.parametrize("title", ["TBD", "N / A", "&lt;blank&gt;", "\u200b…"])
def test_no_placeholder_can_fill_a_source_minimum(title):
    rows = [make(i, 0.09 + 0.01 * i) for i in range(18)] + [
        make(20, 0.71, title="Will Elm host a concert?", familiar=True, person=True),
        make(21, 0.33, title="Will Cedar break a record?"),
        make(22, 0.6, "politics", "Will the court repeal the ordinance?"),
        make(23, 0.7, "art", "Can Fir hang an exhibit?"),
        make(24, 0.74, title="Will the play return?"),
        make(25, title=title),
    ]
    pools, groups = competing(rows, NOW, ["25"], ["4"])
    with pytest.raises(ValueError, match="daily"):
        allocate(pools, {}, 20, "day")
    assert all("25" not in pool for pool in pools.values())
    assert all("25" not in group.members for group in groups)
    pools, _ = competing(rows, NOW, ["25", "5"], ["4"])
    picks = dict(allocate(pools, {}, 20, "day"))
    assert len(picks) == 20 and picks["5"] == "daily" and "25" not in picks
    assert set(picks.values()) == set(SOURCES)


@pytest.mark.parametrize(
    "title",
    [
        "Is the Copper Lake conjecture solved by April?",
        "Will someone prove the Violet Steps theorem?",
        "Will the first human trial begin next spring?",
        "First clinical trial starts by June?",
        "Will the new record label's song debut in the top 10 on a chart?",
        "Will Bluebird debut in the top 3 of the regional leaderboard?",
        "Will the station reach 2 million listeners?",
        "Will Elm cross 10,000,000 subscribers?",
    ],
)
def test_rare_achievements_can_supply_the_milestone_finder(title):
    pools, _ = competing([make(1, 0.2, title=title)], NOW, [], [])
    assert pools["milestone"] == ["1"]


@pytest.mark.parametrize(
    "title",
    [
        "Will the first trial date be announced?",
        "Will the first clinical trial be delayed?",
        "Will the Copper Lake conjecture remain unsolved?",
        "Will anyone fail to prove the Triangle theorem?",
        "Will the New Moon team not reach 2 million subscribers?",
        "Will Dune debut in the top 10 on a calendar?",
        "Will the first cancer trial announcement appear in May?",
        "Will Bluebird debut outside the top 10?",
        "Will Bluebird debut in the top 5 of the leaderboard or drop out?",
        "Will Bluebird debut in the top 1000 by March?",
        "Will the station fall below 2 million listeners?",
        "Will Elm lose 10,000,000 subscribers?",
        "Will Elm reach 10 subscribers?",
        "Will Elm reach 10 million in revenue?",
        "Will the Lynx record two goals in a match?",
        "Will a song called First Light be released?",
    ],
)
def test_milestone_requires_an_achievement_not_just_a_number_or_a_name(title):
    pools, _ = competing([make(1, 0.2, title=title)], NOW, [], [])
    assert not pools["milestone"]


def test_new_milestones_respect_probability_history_and_one_place_per_subject():
    base = make(1, 0.19, title="Will the troupe reach 1 million listeners?")
    rows = [
        base,
        replace(
            base,
            key="2",
            chance=0.22,
            title="Will the troupe reach 2 million listeners?",
        ),
        make(3, 0.029, title="Will Fir reach 3 million views?"),
        make(4, 0.4, title="Will Bay reach 4 million views?"),
        make(5, 0.15, title="Will Elm reach 5 million views?"),
        make(6, 0.03, title="Will Oak reach 6 million views?"),
    ]
    pools, _ = competing(rows, NOW, [], [], previous=["5"])
    assert pools["milestone"] == ["1", "6"]
    assert competing(reversed(rows), NOW, [], [], previous=["5"])[0] == pools


@pytest.mark.parametrize(
    "title",
    [
        "Will Juniper be unable to prove the Orchard theorem?",
        "Will anyone report the Quartz conjecture solved?",
        "Will a team give up trying to solve the Blue Leaf conjecture?",
        "Will the museum announce a plan to hit 3 million followers?",
        "Will the band abandon its goal to reach 2 million streams?",
        "Will the label predict a debut in the top 10 on a chart?",
        "Will Bluebird be unlikely to debut in the top 5 of the leaderboard?",
        "Will the lab announce its first clinical trial starts by May?",
        "Could the first human trial begin by July?",
        "Will the first human trial begin if the grant is approved?",
        "Will the report say the Pine theorem is solved?",
        "Will the Fir conjecture be proved to be impossible?",
        "Will Elm reach 3 million views unless a rival launches?",
        "Copper cannot reach 3 million views?",
        "Has the plan to prove the Green theorem been abandoned?",
        "Will the team announce that it can hit 1 million streams?",
        "Will the group cease trying to cross 1 million users?",
    ],
)
def test_milestone_requires_the_achievement_itself(title):
    pools, _ = competing([make(1, 0.19, title=title)], NOW, [], [])
    assert not pools["milestone"]


@pytest.mark.parametrize(
    "title",
    [
        "Will the Pine conjecture be solved by the end of 2025?",
        "Will a computer prove the Gold Lake theorem before 2025?",
        "River Bend theorem proven by end of 2025?",
        "Will Windmill's first vaccine trial start by Mar 31, 2025?",
        "First drug trial begins tomorrow?",
        "Will the next Copper Finch model (3.5+) debut in the top 5 on the hillside leaderboard by June 1, 2025?",
        "Will the station pass 1,500,000 listeners this year?",
        "Will Maple hit 1 million streams?",
        "Will Hazel cross 2 million views for the first time by March?",
    ],
)
def test_direct_achievements_may_have_deadlines(title):
    pools, _ = competing([make(1, 0.19, title=title)], NOW, [], [])
    assert pools["milestone"] == ["1"]


def test_planned_achievement_cannot_displace_a_real_milestone():
    direct = make(1, 0.12, title="Will Hazel pass 5 million followers?")
    intent = make(2, 0.19, title="Will Pine set a goal to pass 5 million followers?")
    pools, _ = competing([direct, intent], NOW, [], [], limit=1)
    assert pools["milestone"] == ["1"]


@pytest.mark.parametrize(
    "title",
    [
        "Will The Board Announce A First Human Trial Starting?",
        "Will Harbor Predict Its First Human Trial Starts By May?",
        "Will Copper Announce Its First Drug Trial Begins?",
        "Will The Report Say The Grove Theorem Solved?",
        "Will a plan to reach 1 million followers for the first time pass?",
        "Will Elm fail to cross 2 million listeners for the first time?",
    ],
)
def test_embedded_milestone_stays_out_with_title_case_or_record_words(title):
    pools, _ = competing([make(1, 0.19, title=title)], NOW, [], [])
    assert not pools["milestone"]


@pytest.mark.parametrize(
    "title",
    [
        "Will Experts Doubt AI Will Prove The Poppy Conjecture?",
        "Will Researchers Give Up Before They Prove The Mint Theorem?",
        "Will Experts Doubt AI Will prove the Poppy conjecture?",
        "Will Researchers Give Up Before They prove the Mint theorem?",
        "Will Nobody Solve The Mist Conjecture?",
        "Will Experts Doubt AI Proves The Peak Theorem?",
        "Will A Journalist Speculate The First Drug Trial Begins?",
        "Will Listeners Bet Bluebird Will Hit 3 Million Streams?",
        "Will The Band Expect A Debut in the Top 10 on a Chart?",
        "Will The Larch Conjecture Be Proven False?",
    ],
)
def test_capitalization_cannot_turn_a_clause_into_a_name(title):
    assert competing([make(1, 0.19, title=title)], NOW, [], [])[0]["milestone"] == []


@pytest.mark.parametrize(
    "auxiliary", ["Would", "Should", "Might", "Can", "May", "Could", "Must", "Shall"]
)
def test_hypothetical_or_ability_is_not_an_achievement(auxiliary):
    item = make(1, title=f"{auxiliary} AI prove the Sunrise conjecture?")
    assert not competing([item], NOW, [], [])[0]["milestone"]


@pytest.mark.parametrize(
    "title",
    [
        "Will mathematicians prove the Sage conjecture by 2025?",
        "Will her new single debut in the top 10 on the River 100 chart?",
        "Will the trailer reach 2,000,000 views?",
        "Will AI solve the Morning Dew Conjecture by May?",
        "Will the Grove Theorem be proven by next year?",
    ],
)
def test_direct_events_keep_named_subjects_plurals_and_dates(title):
    assert competing([make(1, title=title)], NOW, [], [])[0]["milestone"] == ["1"]


@pytest.mark.parametrize(
    "object_phrase",
    [
        "a special case of the Fern",
        "part of the Fern",
        "a step toward the Fern",
        "a weaker variant of the Fern",
        "an extension of the Fern",
        "an earlier proof of the Fern",
        "the assumptions behind the Fern",
        "one direction of the Fern",
        "a lemma supporting the Fern",
        "a corollary from the Fern",
        "existing results on the Fern",
        "a claim about the Fern",
        "the published version of the Fern",
        "the partial Fern",
        "the Known Cases Of Fern",
        "A Variant Of The Fern",
        "The Restricted Fern",
        "The Related Fern",
        "the simplified Fern",
        "an example for Fern",
        "the first two cases in the new Fern",
    ],
)
def test_milestone_needs_the_whole_named_target(object_phrase):
    for verb in ("prove", "solve"):
        title = f"Will AI {verb} {object_phrase} conjecture for the first time?"
        partial = make(1, 0.19, title=title)
        direct = make(2, 0.12, title="Will AI prove the Fern conjecture?")
        queues, _ = competing([partial, direct], NOW, [], [], limit=1)
        assert queues["milestone"] == ["2"]


@pytest.mark.parametrize(
    "title",
    [
        "Is A Version Of The Sunflower theorem proven?",
        "Will The Prior Sunflower theorem be proved?",
        "Will Part Of The Sunflower conjecture be solved?",
        "Evidence Of The Sunflower conjecture solved by 2025?",
        "Will The Lab Watch AI solve the Sunflower theorem?",
        "Will The Board Expect Researchers prove the Sunflower theorem?",
        "Will researchers Watch AI solve the Pine conjecture?",
        "Will anyone See AI solve the Pine conjecture?",
        "Will scientists Help AI prove the Pine theorem?",
        "Will AI prove the Previous-Proof Pine conjecture?",
        "Will AI solve the conjecture?",
        "Will the theorem be proven?",
        "Will AI prove a lemma for a single case of the Sunflower theorem for the first time?",
    ],
)
def test_indirect_or_unnamed_target_stays_out_of_milestones(title):
    assert not competing([make(1, title=title)], NOW, [], [])[0]["milestone"]


@pytest.mark.parametrize(
    "title",
    [
        "Will AI prove the Sunflower theorem by May?",
        "Will the Sunflower conjecture be solved?",
        "Is the Silver Birch theorem proven?",
        "Will someone solve the Hill-Top conjecture this year?",
        "Will a team of researchers solve the Small Pond theorem?",
        "Will Pine Lab solve the Crown conjecture?",
        "Will mathematicians prove the North Star Theorem?",
        "Will an AI model solve the Sunflower conjecture?",
        "Sand Creek conjecture solved by 2025?",
    ],
)
def test_direct_whole_targets_keep_their_deadlines(title):
    assert competing([make(1, title=title)], NOW, [], [])[0]["milestone"] == ["1"]


@pytest.mark.parametrize("apostrophe", ["'", "’"])
@pytest.mark.parametrize(
    "actor",
    [
        "No team",
        "NO scientists",
        "No AI",
        "No Research Lab",
        "No-one",
        "Nobody",
        "None",
        "Neither Team",
        "No One",
        "Neither model",
    ],
)
def test_negated_solver_cannot_crowd_out_a_direct_achievement(actor, apostrophe):
    target = f"the Lark{apostrophe}s Conjecture"
    trap = make(1, title=f"Will {actor} prove {target}?")
    valid = make(2, title=f"Will North Lab prove {target}?")
    assert not competing([trap], NOW, [], [])[0]["milestone"]
    assert competing([valid], NOW, [], [])[0]["milestone"] == ["2"]
    assert competing([trap, valid], NOW, [], [], limit=1)[0]["milestone"] == ["2"]


@pytest.mark.parametrize("apostrophe", ["'", "’"])
@pytest.mark.parametrize("name", ["Fern{}s Last Theorem", "the Lark{}s Conjecture"])
@pytest.mark.parametrize(
    "actor",
    [
        "Zero researchers",
        "Zero AI",
        "Few Mathematicians",
        "Nil Teams",
        "Nary A Scientist",
        "Naught Researchers",
        "Nought Labs",
        "Fewer Than Two",
        "Hardly Any",
        "Barely Any",
        "Scarcely Any",
        "Not One",
        "NOUGHT AI",
    ],
)
def test_downward_quantifiers_never_name_a_solver(apostrophe, name, actor):
    target = name.format(apostrophe)
    trap = make(1, title=f"Will {actor} prove {target}?")
    assert not competing([trap], NOW, [], [])[0]["milestone"]
    for direct in ["Nora", "Nobel Lab", "Noam", "AI", "North Lab"]:
        valid = make(2, title=f"Will {direct} prove {target}?")
        assert competing([trap, valid], NOW, [], [], limit=1)[0]["milestone"] == ["2"]


@pytest.mark.parametrize("target", ["the Hill's Theorem", "the Hill’s Theorem"])
@pytest.mark.parametrize(
    "actor",
    [
        "AI",
        "Researchers",
        "Scientists",
        "Mathematicians",
        "A Lab",
        "The Team",
        "Anyone",
        "North Lab",
    ],
)
@pytest.mark.parametrize(
    "modifier",
    [
        "Almost",
        "Nearly",
        "Partially",
        "Possibly",
        "Supposedly",
        "Reportedly",
        "Half",
        "More Or Less",
    ],
)
def test_role_does_not_absorb_an_incomplete_predicate(target, actor, modifier):
    trap = make(1, title=f"Will {actor} {modifier} prove {target}?")
    direct = make(2, title=f"Will AI prove {target}?")
    assert not competing([trap], NOW, [], [])[0]["milestone"]
    assert competing([trap, direct], NOW, [], [], limit=1)[0]["milestone"] == ["2"]


@pytest.mark.parametrize(
    "actor",
    [
        "Google DeepMind",
        "Nora Kelly",
        "AI model",
        "AI Research Lab",
        "North Lab",
        "a team of scientists",
        "Researchers",
        "AI",
    ],
)
def test_direct_solver_with_a_role_or_a_name(actor):
    direct = make(1, title=f"Will {actor} solve the Grove conjecture?")
    assert competing([direct], NOW, [], [])[0]["milestone"] == ["1"]


@pytest.mark.parametrize(
    "modifier",
    ["Incompletely", "Partway", "Halfway", "Part-Way", "Partially", "Partly"],
)
@pytest.mark.parametrize("actor", ["Mira", "North", "The Team"])
def test_proper_name_cannot_absorb_a_degree_of_completion(actor, modifier):
    trap = make(1, title=f"Will {actor} {modifier} solve the Grove conjecture?")
    assert not competing([trap], NOW, [], [])[0]["milestone"]


@pytest.mark.parametrize("field", ["research", "science", "development", "engineering"])
@pytest.mark.parametrize("role", ["lab", "team", "group"])
def test_typed_organization_is_a_whole_subject(field, role):
    for org in (f"AI {field} {role}", f"AI {field.title()} {role.title()}"):
        direct = make(1, title=f"Will {org} solve the Grove conjecture?")
        assert competing([direct], NOW, [], [])[0]["milestone"] == ["1"]


@pytest.mark.parametrize("word", ["research", "science", "engineering", "development"])
def test_organization_descriptor_alone_cannot_complete_a_subject(word):
    trap = make(1, title=f"Will AI {word} solve the Grove theorem?")
    assert not competing([trap], NOW, [], [])[0]["milestone"]


@pytest.mark.parametrize(
    "actor",
    [
        "AI Watch Lab",
        "AI Observe Team",
        "Anyone See Researchers",
        "Researchers Expect AI",
    ],
)
def test_organization_role_cannot_mask_an_embedded_actor(actor):
    trap = make(1, title=f"Will {actor} solve the Grove theorem?")
    assert not competing([trap], NOW, [], [])[0]["milestone"]


@pytest.mark.parametrize(
    "clause",
    [
        "The App Nearly hit 2 million users",
        "North Nearly reach 3 million followers",
        "The Song Partly debut in the top 10 on the chart",
        "AI Re-prove the Grove conjecture",
        "Cedar Half-hit 1 million views",
        "The Grove Almost conjecture be solved",
        "The Grove conjecture be partly proved",
        "The Grove conjecture be re-proved",
    ],
)
def test_modifier_cannot_win_an_achievement_slot(clause):
    trap = make(1, title=f"Will {clause}?")
    direct = make(2, title="Will Half Moon reach 3 million followers?")
    assert not competing([trap], NOW, [], [])[0]["milestone"]
    assert competing([trap, direct], NOW, [], [], limit=1)[0]["milestone"] == ["2"]
