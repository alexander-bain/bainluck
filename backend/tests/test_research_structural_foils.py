"""Synthetic structural probes and product compiler contracts."""

import random
import sys
from dataclasses import replace
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from tools.research_loop import structural_foils as sf
from tools.research_loop.multi_index_retrieval import Market, population


def fixture(i):
    tag = str(i)
    a, b = (
        Market(
            s + tag,
            s + tag,
            s + tag,
            "milestone",
            s,
            price,
            vector=v,
            event="event" + s + tag,
            proposition="result" + s + tag,
            deadline_family="limit" + s + tag,
        )
        for s, price, v in [
            ("a", 0.275, (1.0, -1.0, 1e-10, 2.0)),
            ("b", 0.085, (-1.0, 1.0, 1e-11, 3.0)),
        ]
    )
    if i % 4 == 0:
        a = replace(a, predicate="engagement")
        b = replace(b, predicate="championship_winner", entity=a.entity)
    elif i % 4 == 1:
        a = replace(a, predicate="album_release")
        b = replace(b, predicate="rare_event")
    elif i % 4 == 2:
        a = replace(a, geo=tag, window="same")
        b = replace(b, geo=tag, window="same")
    else:
        a = replace(a, predicate="household_bill")
        b = replace(b, predicate="macro_policy")
    return a, b


def fact(m):
    return sf.Evidence(
        {"is_arbitrary_line": False, "volume_24h": 10, "category": "Culture"},
        {
            "entity_cluster": m.entity,
            "asset": "none",
            "sport": "major_season" if m.domain == "sports" else "none",
            "weather": "other_weather" if m.domain == "weather" else "none",
            "politics": "us_national" if m.domain == "politics" else "none",
            "salience_0_4": 4,
        },
        "Outcome " + m.key,
        0,
        True,
    )


def args(ms):
    return {
        "markets": ms,
        "membership": [],
        "verified_aliases": [],
        "excluded": [],
        "offers": {w: [] for w in [*(f"w{i}" for i in range(1, 11)), "w7b"]},
    }


def proposal(ms):
    data = args(ms)
    pop = population(**data)
    evidence = {m.key: fact(m) for m in ms}
    approvals = {
        sf.proposal(pop, keys, f, evidence): True
        for keys, (families, _) in sf.scout(pop, valence={}).items()
        for f in families
    }
    return {**data, "evidence": evidence, "approvals": approvals}


def test_coordinates_and_compilers():
    rng = random.Random(472)
    markets = [m for i in range(12) for m in fixture(i)]
    data = proposal(markets)
    expected = sf.compile_pairs(**data)
    assert {v["family"] for v in expected.values()} == set(sf.GENERATORS)
    for card in expected.values():
        face = card["draft"]["card"]
        assert (
            len(face["preview_rows"]) == 2
            and not face["sub_text"]
            and not face["footer_note"]
        )
        assert all(row["percent"] is None for row in face["preview_rows"])
        assert [r["label"] for r in face["preview_rows"]] == [
            m["label"] for m in card["bundle"]["members"]
        ]
    for _ in range(100):
        order = rng.sample(range(4), 4)
        rng.shuffle(markets)
        data["markets"] = [
            replace(m, vector=tuple(m.vector[i] for i in order)) for m in markets
        ]
        assert sf.compile_pairs(**data) == expected


def test_history_approval_and_alias_closure():
    a, b = fixture(2)
    data = proposal([a, b])
    assert sf.compile_pairs(**data)
    for key in list(data["offers"]):
        with pytest.raises(ValueError, match="history"):
            sf.compile_pairs(
                **{**data, "offers": {w: [] for w in data["offers"] if w != key}}
            )
    data["membership"] = [("old", ["alias"]), ("retired", ["alias", "bridge"])]
    data["verified_aliases"] = [("bridge", a.entity)]
    data["offers"]["w7b"] = ["old"]
    assert not sf.compile_pairs(**data)
    data = proposal([a, b])
    data["evidence"][a.key] = replace(fact(a), label="Changed copy")
    assert not sf.compile_pairs(**data)
    for flag in (1, "true", False):
        assert not sf.compile_pairs(
            **{**proposal([a, b]), "approvals": {k: flag for k in data["approvals"]}}
        )


def stress(n):
    bad = clean = 0
    for i in range(n):
        a, b = fixture(i)
        family = tuple(sf.GENERATORS)[i % 4]

        def admitted(x, y, proof, family=family):
            pop = population(**args([x, y]))
            return (
                sf._cleared(x, fact(x))
                and sf._cleared(y, proof)
                and family in sf.scout(pop, valence={}).get((x.key, y.key), ((),))[0]
            )

        clean += admitted(a, b, fact(b))
        traps = [
            {"deadline_family": a.deadline_family},
            {"event": a.event, "side": "other"},
            {"proposition": a.proposition},
            {"implies": (a.proposition,)},
            {"reserved": True},
            {"event": a.event},
        ]
        j = i // 4 % 14
        if j < len(traps):
            b = replace(b, **traps[j])
            e = fact(b)
        elif j == 6:
            e = replace(fact(b), resolved=False)
        else:
            category = (
                "soccer",
                "esports",
                "foreign_politics",
                "state_city_politics",
                "crypto",
                "stock_price",
                "commodity_strike",
            )[j - 7]
            e = replace(fact(b), source={**fact(b).source, "category": category})
        bad += not admitted(a, b, e)
    return bad, clean


def test_traps():
    assert stress(10000) == (10000, 10000)


def test_typed_boundaries():
    a, b = fixture(1)
    for m in (
        replace(b, entity=a.entity),
        replace(b, price=0.16),
        replace(b, predicate="sports_line"),
        replace(b, deadline_family=""),
        replace(b, price=0.20),
    ):
        assert not sf.compile_pairs(**proposal([a, m]))
    a, b = fixture(0)
    assert not sf.compile_pairs(**proposal([a, replace(b, predicate=a.predicate)]))


def test_secondary_retired_and_unresolved_block_clean_link():
    a, b = fixture(3)
    data = proposal([a, b])
    old = replace(
        a, key="connector", story="gone", entity="retired", secondary=(b.entity,)
    )
    data["markets"].append(old)
    data["offers"]["w1"].append(old.story)
    assert not sf.compile_pairs(**data)
    data["offers"]["w1"].clear()
    data["evidence"][old.key] = replace(fact(old), resolved=False)
    assert not sf.compile_pairs(**data)


def test_cumulative_and_same_event_without_opposite_tags():
    a, b = fixture(2)
    for other in [
        replace(b, event=a.event),
        replace(b, deadline_family=a.deadline_family),
        replace(b, implies=(a.proposition,)),
        replace(b, proposition=a.proposition),
    ]:
        data = proposal([a, other])
        pop = population(**args([a, other]))
        data["approvals"] = {
            sf.proposal(
                pop, (a.key, b.key), "place_time_collision", data["evidence"]
            ): True
        }
        assert not sf.compile_pairs(**data)


def test_half_point_and_no_study_labels(monkeypatch):
    from app.utils import graded_card

    data = proposal(fixture(3))
    assert sf.compile_pairs(**data)
    monkeypatch.setattr(graded_card, "rendered_percent", lambda p: 0)
    with pytest.raises(ValueError, match="display"):
        sf.compile_pairs(**data)


@pytest.mark.parametrize("i", range(4))
def test_condition_cannot_be_removed_even_with_reapproval(i):
    a, b = fixture(i)
    data = proposal([a, b])
    pop = population(**args([a, b]))
    for end in ("June", "July"):
        for prefix in (
            "The quartet plays by ",
            "The brass quartet performs its first outdoor concert of the festival season before the end of ",
        ):
            label = prefix + end
            data["evidence"][a.key] = replace(fact(a), label=label)
            review = sf.proposal(
                pop, (a.key, b.key), tuple(sf.GENERATORS)[i], data["evidence"]
            )
            data["approvals"] = {review: True}
            result = sf.compile_pairs(**data)
            if len(label) > 90:
                assert not result
            else:
                output = result[a.key, b.key]
                assert output["bundle"]["members"][0]["label"] == label
                assert output["draft"]["card"]["preview_rows"][0]["label"] == label


def test_approved_pairs_are_not_limited_by_scout_budget():
    ms = []
    for i in range(20):
        a, b = fixture(4 * i + 3)
        ms.extend(
            [replace(a, price=(280 + i) / 1000), replace(b, price=(35 + i) / 1000)]
        )
    data = args(ms)
    pop = population(**data)
    evidence = {m.key: fact(m) for m in ms}
    assert len(sf.scout(pop, valence={})) == 400
    assert len(sf.scout(pop, valence={}, probes=32)) == 400
    # A budget below the crowd still samples, and approvals do not depend on it.
    assert len(sf.scout(pop, valence={}, probes=2)) < 400
    wanted = {(a.key, b.key) for a, b in zip(ms[::2], ms[1::2], strict=True)}
    approvals = {
        sf.proposal(pop, keys, "wallet_vs_world", evidence): True for keys in wanted
    }
    assert (
        set(sf.compile_pairs(**data, evidence=evidence, approvals=approvals)) == wanted
    )
    # Wrong family approval cannot confer a structural relation.
    other = {
        sf.proposal(pop, keys, "probability_foil", evidence): True for keys in wanted
    }
    assert not sf.compile_pairs(**data, evidence=evidence, approvals=other)


def market(key, predicate, domain, price, **slots):
    return Market(
        key,
        key,
        slots.pop("entity", "subject " + key),
        predicate,
        domain,
        price,
        event="event " + key,
        proposition="result " + key,
        deadline_family="limit " + key,
        **slots,
    )


def crowded(kind, noise=25):
    """400 cross-domain links, with every price level buried in invalid neighbors."""
    markets, wanted = [], set()
    for i in range(20):
        high, low = (280 + i) / 1000, (35 + i) / 1000
        markets.append(market(f"a{i:02}", "album_release", "culture", high))
        markets.append(market(f"b{i:02}", "rare_event", "science", low))
        wanted.update((f"a{i:02}", f"b{j:02}") for j in range(20))
        for j in range(noise):
            if kind == "domain":
                markets.append(market(f"x{i:02}-{j}", "rare_event", "culture", low))
                markets.append(market(f"y{i:02}-{j}", "album_release", "science", high))
            else:
                # The member's own story, spread over every partner price.
                price = (35 + j % 20) / 1000
                other = market(f"z{i:02}-{j}", "rare_event", "science", price)
                markets.append(replace(other, story=f"a{i:02}"))
    return markets, wanted


@pytest.mark.parametrize("kind", ["domain", "story"])
def test_crowded_same_price_clusters_keep_every_planted_link(kind):
    markets, wanted = crowded(kind)
    expected = sf.scout(population(**args(markets)), valence={})
    assert len(wanted) == 400 and len(wanted & expected.keys()) == 400
    for pair in expected:
        a, b = (next(m for m in markets if m.key == k) for k in pair)
        assert a.domain != b.domain and a.story != b.story
    random.Random(472).shuffle(markets)
    assert sf.scout(population(**args(markets)), valence={}) == expected


def test_scouting_work_per_market_is_bounded(monkeypatch):
    checks = []
    valid = sf._valid
    monkeypatch.setattr(sf, "_valid", lambda *a: checks.append(1) or valid(*a))
    rates = []
    for noise in (25, 100):
        markets, _ = crowded("domain", noise)
        checks.clear()
        sf.scout(population(**args(markets)), valence={})
        rates.append(len(checks) / len(markets))
    # Four times the crowd, same work for each member.
    assert max(rates) <= 2 * 16 * 2 and rates[1] <= rates[0] * 1.1


# Rows as the archive holds them. Valence is unannotated, people sit in the
# secondary slot, and places and windows arrive in more than one spelling.
ARCHIVE = {
    "fate_paradox": [
        (
            ("celebrity_engagement", "culture", 0.35, {"entity": "ent_star_one"}),
            ("championship_winner", "sports", 0.2, {"secondary": ("Star One",)}),
        ),
        (
            ("company_acquisition", "economy", 0.35, {"entity": "Studio Two"}),
            ("movie_or_game_delay", "culture", 0.2, {"secondary": ("studio-two",)}),
        ),
        (
            ("athlete_retirement", "sports", 0.35, {"entity": "Star Three"}),
            ("award_win", "culture", 0.2, {"entity": "star three"}),
        ),
    ],
    "place_time_collision": [
        (
            ("space_mission", "science", 0.4, {"geo": "us:xx:port", "window": "2020"}),
            ("weather", "weather", 0.2, {"geo": "US:XX:Port", "window": "2020-Q3"}),
        ),
        (
            ("space_mission", "science", 0.4, {"geo": "us:xx:bay", "window": "2020"}),
            ("weather", "weather", 0.2, {"geo": "us:xx:bay", "window": "2020-03-09"}),
        ),
        (
            (
                "space_mission",
                "science",
                0.4,
                {"geo": "us:xx:hill", "window": "Q3 2020"},
            ),
            ("weather", "weather", 0.2, {"geo": "us:xx:hill", "window": "2020q3"}),
        ),
    ],
    "probability_foil": [
        (
            ("movie_or_game_delay", "culture", 0.35, {}),
            ("championship_winner", "sports", 0.18, {}),
        ),
        (
            ("consumer_price_threshold", "economy", 0.35, {}),
            ("time_person_of_year", "culture", 0.17, {}),
        ),
    ],
    "wallet_vs_world": [
        (
            ("consumer_price_threshold", "economy", 0.35, {}),
            ("tax_or_bill_passed", "politics", 0.2, {}),
        ),
    ],
}


def rows(pairs, prefix):
    for i, pair in enumerate(pairs):
        yield [
            market(f"{prefix}{i}{side}", *row[:3], **row[3])
            for side, row in zip("ab", pair, strict=True)
        ]


def test_archive_shaped_rows_reach_all_four_families():
    wallets = [
        market(f"w{i:03}", "household_bill", "economy", (300 + i) / 1000)
        for i in range(100)
    ]
    planted = {
        (a.key, b.key): (family, a, b)
        for family, pairs in ARCHIVE.items()
        for a, b in rows(pairs, family)
    }
    markets = wallets + [m for _, *pair in planted.values() for m in pair]
    leads = sf.scout(population(**args(markets)), valence={})
    assert all(family in leads[k][0] for k, (family, *_) in planted.items())
    # Each one also survives every veto and both compilers once reviewed.
    for keys, (family, a, b) in planted.items():
        assert sf.compile_pairs(**proposal([a, b]))[keys]["family"] == family


def near_miss(family, i, **changes):
    a, b = next(rows([ARCHIVE[family][i]], "t"))
    return a, replace(b, **changes)


@pytest.mark.parametrize(
    "pair",
    [
        near_miss("fate_paradox", 0, secondary=("Star Two",)),
        near_miss("fate_paradox", 0, secondary=("none",)),
        near_miss("fate_paradox", 0, predicate="celebrity_engagement"),
        near_miss("fate_paradox", 1, predicate="weather"),
        near_miss("fate_paradox", 1, domain="economy"),
        near_miss("place_time_collision", 0, geo="us:xx:bay"),
        near_miss("place_time_collision", 0, geo="none"),
        [replace(m, geo="none") for m in near_miss("place_time_collision", 0)],
        near_miss("place_time_collision", 0, window="2021-Q3"),
        near_miss("place_time_collision", 0, window="2020-Q5"),
        near_miss("place_time_collision", 0, window="2020-13"),
        near_miss("place_time_collision", 0, window="FY2020"),
        near_miss("place_time_collision", 0, window="unknown"),
        near_miss("place_time_collision", 0, domain="science"),
        near_miss("place_time_collision", 2, window="2020-Q2"),
        near_miss("place_time_collision", 2, window="2020-08"),
        near_miss("probability_foil", 0, price=0.19),
        near_miss("probability_foil", 0, price=0.04),
        near_miss("probability_foil", 0, predicate="sports_player_milestone"),
        near_miss("probability_foil", 0, domain="culture"),
        near_miss("probability_foil", 1, predicate="weather"),
        near_miss("wallet_vs_world", 0, price=0.3),
        near_miss("wallet_vs_world", 0, story="t0a"),
        *(
            # Two stories joined only through the same third party.
            [replace(m, secondary=("Shared Body",)) for m in near_miss(family, 0)]
            for family in (
                "place_time_collision",
                "probability_foil",
                "wallet_vs_world",
            )
        ),
    ],
)
def test_near_misses_fail_scouting_and_signed_approval(pair):
    data = proposal(pair)
    pop = population(**args(pair))
    assert not sf.scout(pop, valence={})
    # Scouting is not the only guard. Sign every family by hand as well.
    keys = tuple(m.key for m in pair)
    data["approvals"] = {
        sf.proposal(pop, keys, family, data["evidence"]): True
        for family in sf.GENERATORS
    }
    assert not sf.compile_pairs(**data)


def reviewed_fate(pair, *, signs=(0, 0), aliases=(), clusters=None, **changes):
    """Scout and compile one pair on one population with a fresh approval."""
    data = {**args(pair), "verified_aliases": list(aliases), **changes}
    evidence = {}
    for i, m in enumerate(pair):
        proof = replace(fact(m), valence=signs[i])
        if clusters:
            scope = {**proof.scope, "entity_cluster": clusters[i]}
            proof = replace(proof, scope=scope)
        evidence[m.key] = proof
    pop = population(**data)
    keys = tuple(sorted(evidence))
    review = sf.proposal(pop, keys, "fate_paradox", evidence)
    leads = sf.scout(pop, valence={k: e.valence for k, e in evidence.items()})
    found = "fate_paradox" in leads.get(keys, ((),))[0]
    cards = sf.compile_pairs(**data, evidence=evidence, approvals={review: True})
    # Without its approval the same pair never compiles.
    assert not sf.compile_pairs(**data, evidence=evidence, approvals={})
    return found, set(cards) == {keys}


@pytest.mark.parametrize("example", [0, 1, 2])
@pytest.mark.parametrize(
    ("signs", "kept"),
    [
        ((1, 1), False),
        ((-1, -1), False),
        ((1, -1), True),
        ((-1, 1), True),
        ((0, 0), True),
        ((0, 1), True),
        ((-1, 0), True),
    ],
)
def test_matching_valence_is_never_fate_on_either_branch(example, signs, kept):
    pair = near_miss("fate_paradox", example)
    assert reviewed_fate(pair, signs=signs) == (kept, kept)
    # One subject named directly on both legs follows the same rule.
    assert reviewed_fate(fixture(0), signs=signs) == (kept, kept)


ONE, TWO, EARLIER = "Morgan Example", "Zed Example Club", "Aardvark Example"


def named_pair(names_first, spelling=None):
    """Two subjects, one of them named in the other market's secondary slot."""
    a, b = fixture(0)
    a, b = replace(a, entity=ONE), replace(b, entity=TWO)
    if names_first:
        return a, replace(b, secondary=(spelling or ONE,))
    return replace(a, secondary=(spelling or TWO,)), b


@pytest.mark.parametrize("names_first", [True, False])
@pytest.mark.parametrize("clusters", [None, ("cluster one", "cluster two")])
def test_a_verified_alias_never_drops_a_named_link(names_first, clusters):
    target = ONE if names_first else TWO
    middle = "Middle Example"
    chain = [(target, middle), (middle, EARLIER)]
    for aliases in (
        [],
        [(target, EARLIER)],
        [(EARLIER, target)],
        [(target, "zz later example")],
        chain,
        chain[::-1],
    ):
        known = {target, *(name for link in aliases for name in link)}
        for name in known:
            for spelling in (name, name.upper(), name.replace(" ", "-")):
                pair = named_pair(names_first, spelling)
                result = reviewed_fate(pair, aliases=aliases, clusters=clusters)
                assert result == (True, True)
                result = reviewed_fate(pair[::-1], aliases=aliases, clusters=clusters)
                assert result == (True, True)


def spellings(name):
    return name, name.lower(), name.upper(), name.replace(" ", "-")


@pytest.mark.parametrize("names_first", [True, False])
@pytest.mark.parametrize("flip", [1, -1])
def test_conflicting_alias_sets_stay_separate_in_every_spelling(names_first, flip):
    # Two spellings of one name, each verified against a different name. Which
    # spelling happens to represent a set must never join the two sets.
    later = "Zz Later Example"
    a, b = fixture(0)
    if names_first:
        apart = replace(a, entity=EARLIER), replace(b, secondary=(later,))
    else:
        apart = replace(a, secondary=(EARLIER,)), replace(b, entity=later)
    for left in spellings(EARLIER):
        for right in spellings(later):
            aliases = [(ONE, left)[::flip], (ONE.replace(" ", "-"), right)[::flip]]
            for order in (aliases, aliases[::-1]):
                for pair in (apart, apart[::-1]):
                    assert reviewed_fate(pair, aliases=order) == (False, False)
                # The link as written survives, and so does each verified one.
                for name in (ONE, ONE.replace(" ", "-"), EARLIER, later):
                    pair = named_pair(True, name)
                    assert reviewed_fate(pair, aliases=order) == (True, True)


@pytest.mark.parametrize("names_first", [True, False])
def test_an_alias_does_not_create_an_unverified_or_exposed_link(names_first):
    target = ONE if names_first else TWO
    # An alias between two other names says nothing about this pair.
    stranger = named_pair(names_first, "Someone Else")
    aliases = [("Someone Else", "Another Name"), (target, EARLIER)]
    assert reviewed_fate(stranger, aliases=aliases) == (False, False)
    # Exclusion may shorten a generated phrase. A positive link may not.
    phrase = "ent_will_" + target.replace(" ", "_")
    shortened = named_pair(names_first, phrase)
    pop = population(**{**args(shortened), "verified_aliases": [(target, EARLIER)]})
    assert len(set(pop.group.values())) == 1
    for aliases in ([], [(target, EARLIER)]):
        assert reviewed_fate(shortened, aliases=aliases) == (False, False)
    # A prior offer to either member still withholds the pair.
    pair = named_pair(names_first)
    for m in pair:
        offers = {**args(pair)["offers"], "w7b": [m.story]}
        result = reviewed_fate(pair, aliases=[(target, EARLIER)], offers=offers)
        assert result == (False, False)


def test_an_alias_that_makes_one_subject_still_needs_one_cluster():
    a, b = fixture(0)
    pair = replace(a, entity=ONE), replace(b, entity=TWO)
    same, apart = ("cluster one",) * 2, ("cluster one", "cluster two")
    assert reviewed_fate(pair, clusters=same) == (False, False)
    assert reviewed_fate(pair, aliases=[(ONE, TWO)], clusters=same) == (True, True)
    assert reviewed_fate(pair, aliases=[(ONE, TWO)], clusters=apart) == (True, False)


def test_shared_or_placeholder_subjects_are_not_fate_even_when_approved():
    a, b = near_miss("fate_paradox", 1)
    shared = [replace(a, entity="A", secondary=("Studio Two",)), b]
    unresolved = [replace(m, entity="none", secondary=()) for m in (a, b)]
    for pair in (shared, unresolved):
        pop = population(**args(pair))
        assert not sf.scout(pop, valence={})
        assert not sf._valid(pop, *pair, "fate_paradox", {})


def test_a_members_own_large_story_cannot_hide_its_partners():
    # Two stories, each with two real partners and 3,000 of its own neighbors.
    # Prices put each crowd between its story and those partners.
    markets = [
        replace(market(f"{key}{i}", *row, price), story=story)
        for key, row, price, story, count in (
            ("a", ("album_release", "culture"), 0.301, "left", 2),
            ("b", ("rare_event", "science"), 0.11, "right", 2),
            ("x", ("album_release", "culture"), 0.3005, "right", 3000),
            ("y", ("rare_event", "science"), 0.1105, "left", 3000),
        )
        for i in range(count)
    ]
    leads = sf.scout(population(**args(markets)), valence={}, probes=1)
    assert {(a, b) for a in ("a0", "a1") for b in ("b0", "b1")} <= leads.keys()


@pytest.mark.parametrize("family", ARCHIVE)
def test_wider_recall_keeps_every_evidence_veto(family):
    for pair in rows(ARCHIVE[family], "v"):
        data = proposal(pair)
        assert sf.compile_pairs(**data)
        clean = data["evidence"][pair[1].key]
        for bad in (
            replace(clean, resolved=False),
            replace(clean, source={**clean.source, "is_arbitrary_line": True}),
            replace(clean, source={**clean.source, "category": "soccer"}),
            replace(clean, source={**clean.source, "volume_24h": 0}),
            replace(clean, scope={**clean.scope, "salience_0_4": 2}),
        ):
            evidence = {**data["evidence"], pair[1].key: bad}
            pop = population(**args(pair))
            review = sf.proposal(pop, tuple(m.key for m in pair), family, evidence)
            changed = {**data, "evidence": evidence, "approvals": {review: True}}
            assert not sf.compile_pairs(**changed)


def test_one_subject_still_needs_one_reviewed_cluster():
    # Separate clusters are fine for a named secondary, never for one subject.
    for i, expected in ((0, 1), (2, 0)):
        a, b = near_miss("fate_paradox", i)
        data = proposal([a, b])
        for m, cluster in ((a, "cluster left"), (b, "cluster right")):
            scope = {**fact(m).scope, "entity_cluster": cluster}
            data["evidence"][m.key] = replace(fact(m), scope=scope)
        pop = population(**args([a, b]))
        review = sf.proposal(pop, (a.key, b.key), "fate_paradox", data["evidence"])
        data["approvals"] = {review: True}
        assert len(sf.compile_pairs(**data)) == expected


def test_full_width_vectors_and_input_order_never_change_leads():
    rng = random.Random(472)
    markets = [
        replace(m, vector=tuple(rng.gauss(0, 1) for _ in range(768)))
        for family, pairs in ARCHIVE.items()
        for pair in rows(pairs, family)
        for m in pair
    ]
    expected = sf.scout(population(**args(markets)), valence={})
    assert {f for families, _ in expected.values() for f in families} == set(
        sf.GENERATORS
    )
    for _ in range(100):
        order = rng.sample(range(768), 768)
        rng.shuffle(markets)
        moved = [replace(m, vector=tuple(m.vector[i] for i in order)) for m in markets]
        assert sf.scout(population(**args(moved)), valence={}) == expected
