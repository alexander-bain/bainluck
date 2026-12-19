"""Calendar days and markets invented for the comparison queue."""

from itertools import count, islice
from collections import Counter
import pytest
from app.utils import fun_choices as f
from app.utils.fun_presentations import lineups


def records(n):
    keys = islice((k for i in count() if f.practice_key(k := f"fun:sample:elm{i}")), n)
    names = [
        "Birch",
        "Aspen",
        "Moss",
        "Copper",
        "Pebble",
        "Opal",
        "Lime",
        "Maple",
        "Larch",
        "Rose",
        "Ash",
        "Elm",
        "Pine",
        "Stone",
        "Aloe",
        "Sky",
    ]
    rows = []
    for i, k in enumerate(keys):
        if i < len(names):
            title = (
                "Will "
                + names[i]
                + " "
                + [
                    "be delayed beyond June?",
                    "release a new novel?",
                    "launch a weather balloon?",
                    "join the lake club?",
                ][i // 4]
            )
            topic = "movies"
        else:
            title = f"Will ship {i} reach the island?"
            topic = "art" if i % 2 else "science"
        rows.append(f.Market(k, title, topic, "great" if i % 5 == 0 else "keep"))
    return rows


@pytest.mark.parametrize("n", [20, 22, 24, 26, 28, 30, 32, 34, 36, 38, 40, 160])
def test_spacing_keeps_the_full_set_and_the_five_swaps(n):
    rows = records(n)
    for day in ("day-a", "day-b", "day-c"):
        output = f.deck(day, rows, set(), [])
        assert output == f.deck(day, rows[::-1], set(), [])
        assert len(output) == 50
        last = {}
        by_key = {}
        repeats = 0
        matchups = set()
        for index, choice in enumerate(output, 1):
            keys = frozenset(choice.left.keys() + choice.right.keys())
            if choice.repeat_of:
                repeats += 1
                j, original = by_key[choice.repeat_of]
                assert index - j >= 12 and choice == original.swap(choice.repeat_of)
            else:
                assert keys not in matchups
                matchups.add(keys)
            for key in keys:
                assert index - last.get(key, -99) >= min(12, (n - 8) // 2)
                last[key] = index
            by_key[choice.item(day, index)["item_key"]] = (index, choice)
        assert repeats == 5
        if n >= 38:
            assert any(len(keys) > 2 for keys in matchups)
            assert (
                Counter(c.kind for c in output if not c.repeat_of)["presentation"] == 10
            )


@pytest.mark.parametrize(
    "template",
    [
        "Will Elm be delayed beyond {}?",
        "Will Elm be delayed until {}?",
        "Will Elm be delayed in {}?",
        "Will Elm be delayed past {}?",
        "Will Elm be delayed {}?",
        "Will Elm be delayed through {}?",
        "Will Elm be delayed before {}?",
        "Will Elm be delayed by {}?",
        "Will Elm be delayed as of {}?",
        "Will Elm be delayed no later than {}?",
        "{} delayed",
    ],
)
def test_named_deadlines_or_fragments_are_not_distinct_subjects(template):
    variants = [
        f.Market(m.key, template.format(month), "movies", "keep")
        for m, month in zip(records(3), ["April", "June", "September"])
    ]
    assert not lineups("day", variants, set())


def test_month_words_in_distinct_film_names_survive():
    rows = [
        f.Market(m.key, f"Will {name} be delayed beyond Christmas?", "movies", "keep")
        for m, name in zip(records(3), ["May Hill", "June Bay", "August Sky"])
    ]
    assert len(lineups("day", rows, set())[0]) == 3


def test_groups_do_not_combine_two_questions_as_a_single_proposition():
    rows = [
        f.Market(m.key, f"Will {name} be delayed? Is it ready?", "movies", "keep")
        for m, name in zip(records(3), ["Fir", "Quill", "Nova"])
    ]
    assert not lineups("day", rows, set())


def test_next_day_cannot_reuse_an_answered_pair_or_group_to_fill_gaps():
    rows = records(38)
    used = set()
    groups = set()
    for day in ("first", "second", "third"):
        deck = f.deck(day, rows, used, [], groups)
        assert len(deck) == 50
        previous = {}
        for i, pair in enumerate(deck):
            keys = tuple(sorted(set(pair.left.keys() + pair.right.keys())))
            for k in keys:
                assert i - previous.get(k, -99) >= 12
                previous[k] = i
            if pair.repeat_of:
                continue
            if len(keys) > 2:
                assert keys not in groups
                groups.add(keys)
            else:
                assert (pair.kind, *keys) not in used
                used.add((pair.kind, *keys))


@pytest.mark.parametrize(
    ("topic", "titles"),
    [
        (
            "movies",
            [
                "Will Elm be delayed again?",
                "Will Elm be delayed to next year?",
                "Will Elm be delayed this spring?",
            ],
        ),
        (
            "movies",
            [
                "Will Elm be delayed before the Oscars?",
                "Will Elm be delayed at Cannes?",
                "Will Elm be delayed this spring?",
            ],
        ),
        (
            "culture",
            [
                "Will Ana and Ben get engaged this year?",
                "Will Ana and Ben get engaged at Christmas?",
                "Will Ana and Ben get engaged on vacation?",
            ],
        ),
        (
            "film",
            [
                "Will Elm be delayed?",
                "Will Elm be delayed again soon?",
                "Will the Elm film be delayed?",
            ],
        ),
        (
            "film",
            [
                "Will Elm be postponed?",
                "Will the movie Elm be pushed back?",
                "Will the release date of Ｅlm be delayed at sea?",
            ],
        ),
        (
            "people",
            [
                "Will Ben & Ana get engaged?",
                "Will Ana and Ben become engaged on land?",
                "Will Ben and Ana get engaged by sea?",
            ],
        ),
        (
            "math",
            [
                "Will AI prove the Reef theorem at camp?",
                "Will the Reef theorem be solved by AI?",
                "Will an AI resolve Reef theorem tomorrow?",
            ],
        ),
        (
            "arts",
            [
                "Will Elm launch a rocket on Earth?",
                "Will Elm launch a rocket on Mars?",
                "Will Elm launch a rocket on Venus?",
            ],
        ),
    ],
)
def test_member_is_a_subject_not_the_terms_of_the_action(topic, titles):
    rows = [f.Market(m.key, t, topic, "keep") for m, t in zip(records(3), titles)]
    assert not lineups("day", rows, set())


@pytest.mark.parametrize(
    ("topic", "titles"),
    [
        (
            "film",
            [
                "Will Elm be delayed again?",
                "Will Bay be delayed at Cannes?",
                "Will Leaf be delayed on vacation?",
                "Will Elm be delayed after filming?",
            ],
        ),
        (
            "culture",
            [
                "Will Ana and Ben get engaged this year?",
                "Will Ba and Cy get engaged at Christmas?",
                "Will Lin and Ray get engaged on vacation?",
                "Will Ben & Ana get engaged at sea?",
            ],
        ),
        (
            "math",
            [
                "Will AI prove the Reef theorem at camp?",
                "Will AI prove Hill conjecture?",
                "Will the Bay hypothesis be resolved by AI?",
                "Will the Reef theorem be solved by AI?",
            ],
        ),
    ],
)
def test_three_distinct_subjects_with_different_terms_and_a_duplicate(topic, titles):
    rows = [f.Market(m.key, t, topic, "keep") for m, t in zip(records(4), titles)]
    groups = lineups("day", rows, set())
    assert groups == lineups("day", rows[::-1], set())
    assert len(groups) == 1 and len(groups[0]) == 3
    assert len(set(groups[0]) & {rows[0], rows[3]}) == 1


def test_existing_days_still_reproduce_the_old_signature():
    titles = [
        "Will Elm be delayed again?",
        "Will Elm be delayed to next year?",
        "Will Elm be delayed this spring?",
    ]
    variants = [
        f.Market(m.key, t, "movies", "keep") for m, t in zip(records(3), titles)
    ]
    assert len(lineups("old", variants, set(), legacy=True)[0]) == 3
    assert not lineups("new", variants, set())


@pytest.mark.parametrize(
    "titles",
    [
        ["Elm's release", "Elm's premiere", "Elm"],
        ["Elm's release", "the release of Elm", "Elm's launch"],
        ["Elm’s debut", "Elm's theatrical release date", "the premiere of Elm"],
        ["Elm", "Elm\u3164", "\u3164Elm"],
        ["Elm", "E\u115flm", "\uffa0Elm"],
        ["Elm", "E\ufe0flm", "El\u034fm"],
        ["Elm", "E\u2800lm", "El\U000e0100m"],
    ],
)
def test_possessives_and_invisible_characters_are_not_different_films(titles):
    rows = [
        f.Market(m.key, f"Will {name} be delayed again?", "film", "great")
        for m, name in zip(records(3), titles)
    ]
    assert not lineups("set", rows, set())


def test_subject_containment_is_symmetric_and_does_not_merge_unrelated_names():
    names = ["Bay City", "City", "Bay City Club", "Elm", "Oak"]
    rows = [
        f.Market(m.key, f"Will {name} win the annual cup?", "sport", "great")
        for m, name in zip(records(5), names)
    ]
    for day in ("one", "two", "three", "four", "five"):
        assert not lineups(day, rows[:3], set())
        (group,) = lineups(day, rows, set())
        assert len(group) == 3 and set(rows[-2:]) <= set(group)
        assert lineups(day, rows[::-1], set()) == [group]
    # A word shared between genuinely different names does not suffice.
    names = ["Bay City", "North City", "Oak City"]
    others = [
        f.Market(m.key, f"Will {name} win the annual cup?", "sport", "great")
        for m, name in zip(records(3), names)
    ]
    assert len(lineups("one", others, set())[0]) == 3


def test_short_form_cannot_be_counted_as_a_third_club():
    names = ["Real Madrid", "Madrid", "Real Madrid CF"]
    rows = [
        f.Market(m.key, f"Will {name} win the winter tournament?", "sport", "great")
        for m, name in zip(records(3), names)
    ]
    assert not lineups("one", rows, set())
    assert len(lineups("one", rows, set(), legacy=True)[0]) == 3


@pytest.mark.parametrize(
    "names",
    [
        [
            "the first local release of Plum",
            "the streaming premiere of Plum",
            "the regional debut of Plum",
        ],
        ["Plum's autumn release", "Plum’s domestic launch", "Plum's premiere in June"],
        [
            "Plum release in town",
            "the release of Plum in town",
            "Plum's limited release date",
        ],
        [
            "the scheduled release date for Plum",
            "Plum's public premiere",
            "the debut of Fern",
        ],
        [
            "the release of Plum in spring",
            "the launch of Plum on video",
            "the premiere of Plum at the festival",
        ],
    ],
)
def test_release_qualifiers_do_not_create_subjects(names):
    rows = [
        f.Market(r.key, f"Will {name} be delayed?", "film", "keep")
        for r, name in zip(records(3), names)
    ]
    assert not lineups("day", rows, set())


def test_release_terms_are_kept_on_the_card_not_in_the_identity():
    names = [
        "the fall premiere of Blue Bay",
        "Blue Bay’s regional release date",
        "the launch of Blue Bay in June",
        "the release date of Big Bell",
        "Bright Field's summer debut",
        "the summer debut of Bright Field",
    ]
    rows = [
        f.Market(r.key, f"Will {name} be delayed?", "film", "keep")
        for r, name in zip(records(len(names)), names, strict=True)
    ]
    for day in ("morning", "evening", "noon"):
        # A season and a one-word film title can occupy the same place.
        # Only the explicit object supplies a reliable third film.
        assert not lineups(day, rows[:-1], set())
        (group,) = lineups(day, rows, set())
        assert len(group) == 3
        assert {rows[3], rows[5]} <= set(group)
        assert set(group) <= set(rows)


def test_release_word_placement_does_not_distinguish_a_film():
    # Mix an article, a noun after the name, and open-ended qualifiers.
    names = [
        "the Plum release",
        "the Plum premiere",
        "Plum's US release",
        "Plum’s U.S. release",
        "the U.S. release date of Plum",
        "Plum's 2041 release",
        "Plum's limited release",
        "the theatrical Plum release",
        "Plum's surprise regional streaming release",
        "the advance screening of Plum",
        "the Pine release",
        "the Elm premiere",
    ]
    rows = [
        f.Market(r.key, f"Will {name} be postponed?", "movies", "keep")
        for r, name in zip(records(len(names)), names)
    ]
    for day in ("first", "second", "third", "fourth"):
        assert not lineups(day, rows[:-1], set())
        (group,) = lineups(day, rows, set())
        assert len(group) == 3 and set(rows[-2:]) <= set(group)


def test_prepositions_inside_distinct_plain_film_titles_are_kept():
    rows = [
        f.Market(r.key, f"Will Fog in {name} be delayed?", "film", "keep")
        for r, name in zip(records(3), ("Spring", "Summer", "Autumn"))
    ]
    assert len(lineups("one", rows, set())[0]) == 3


@pytest.mark.parametrize("film", ["Quill", "Amber Coast"])
@pytest.mark.parametrize("possessor", ["Arc Studio's", "Moonwork’s"])
def test_company_possessive_cannot_create_a_second_slot_for_a_film(film, possessor):
    from app.utils.fun_presentations import _subject

    names = [
        film,
        f"{possessor} {film} release",
        "Copper Vale",
        "Snowfall",
        f"{film}'s regional premiere",
        f"{possessor} Snowfall premiere",
        f"{possessor} {film}'s release",
    ]
    rows = [
        f.Market(r.key, f"Will {name} be delayed?", "movies", "keep")
        for r, name in zip(records(len(names)), names)
    ]
    for i in (1, 4, 5, 6):
        assert not _subject(rows[i].title, "delays")
    for i in range(28):
        day = f"day-{i}"
        for pool in (rows[:4], [rows[0], rows[2], rows[3]], rows):
            (group,) = lineups(day, pool, set())
            assert set(group) == {rows[0], rows[2], rows[3]}


@pytest.mark.parametrize(
    "pattern",
    [
        "the release of Pearl across {}",
        "the release date for Pearl throughout {}",
        "the screening of Pearl covering {}",
        "the premiere of Pearl reaching {}",
        "the rollout of Pearl to {}",
        "the release of Pearl {}",
    ],
)
def test_distribution_scope_does_not_turn_one_release_into_three(pattern):
    for terms in [
        ("West Bay", "North Ford", "East Point"),
        ("2 regions", "6 regions", "8 regions"),
        ("one district", "two districts", "three districts"),
    ]:
        rows = [
            f.Market(r.key, f"Will {pattern.format(t)} be delayed?", "film", "keep")
            for r, t in zip(records(3), terms, strict=True)
        ]
        for i in range(12):
            assert not lineups(str(i), rows, set())


def test_distribution_guard_keeps_distinct_titles_and_all_original_terms():
    names = [
        "the release of Green Cove in five cities",
        "the release of Lake Ash on video",
        "The River Runs Home",
    ]
    rows = [
        f.Market(r.key, f"Will {n} be delayed?", "film", "keep")
        for r, n in zip(records(3), names, strict=True)
    ]
    for i in range(12):
        (members,) = lineups(str(i), rows, set())
        assert set(members) == set(rows)


@pytest.mark.parametrize(
    "pattern, suffixes",
    [
        ("the release of Pearl {}", ("globally", "abroad", "nationally")),
        ("the premiere of Pearl {} in May", ("regionally", "stateside", "everywhere")),
        ("the release date for Pearl {} in May", ("Here", "There", "Elsewhere")),
        ("Pearl in {} regions", ("2", "6", "8")),
        ("Pearl in {} regions", ("two", "six", "eight")),
        ("Pearl across {} regions", ("eleven", "9", "twenty-three")),
        ("Pearl in {}", ("a dozen cities", "a hundred cities", "a million homes")),
        ("Pearl in {} of theaters", ("dozens", "hundreds", "thousands")),
        ("Pearl in {} regions", ("several", "many", "a few")),
        ("Pearl in {} markets", ("multiple", "numerous", "an estimated dozen")),
    ],
)
def test_changing_only_an_ambiguous_distribution_tail_cannot_fill_a_slot(
    pattern, suffixes
):
    names = [pattern.format(word) for word in suffixes] + ["Oak", "Jasper"]
    rows = [
        f.Market(r.key, f"Will {n} be delayed?", "film", "keep")
        for r, n in zip(records(5), names, strict=True)
    ]
    for i in range(12):
        day = str(i)
        assert not lineups(day, rows[:3], set())
        assert not lineups(day, rows[:4], set())
        (group,) = lineups(day, rows, set())
        assert len(group) == 3 and set(rows[-2:]) <= set(group)
        assert lineups(day, rows[::-1], set()) == [group]


def test_plain_titles_sharing_a_first_word_do_not_conflict_with_each_other():
    names = ("Hill Town", "Hill in Winter", "Hill 2")
    rows = [
        f.Market(r.key, f"Will {name} be delayed?", "film", "keep")
        for r, name in zip(records(3), names, strict=True)
    ]
    (group,) = lineups("one", rows, set())
    assert set(group) == set(rows)
