"""#13422: a ladder card is always sent the rung that is its answer.

The card names one rung: the earliest date, or the last level it draws, at 50%
or more; with none, the likeliest rung. The server sent the first twelve rungs and
the website draws the first eight levels it gets, so on a longer ladder the card
named the last rung it happened to have.

`named_by_the_website` is the website's rule (`ladderMarks` and
`heatmapShownCells` in FuturesCard.tsx) and `named_by_the_iphone` the iPhone's
(`heatMapBetterThanEvenIndex`), written out here so that the test reads what a
person would read. All markets and numbers are invented.
"""

import calendar
import random
import re
from datetime import date
from pathlib import Path

import pytest

from app.utils.discover_card_archetypes import (
    _LADDER_RUNGS_DRAWN,
    _LADDER_RUNGS_SENT,
    classify_discover_card_archetype,
)


def _card(rungs, name="How high will Acme (ACM) finish the week?"):
    return classify_discover_card_archetype(
        name=name,
        outcomes=[{"name": label, "probability": chance} for label, chance in rungs],
        outcome_count=len(rungs),
        group_id="group",
        status="open",
    )


def _priced(points):
    return [p for p in points if p["probability"] is not None]


def _named(points):
    over_even = [p for p in points if p["probability"] >= 0.5]
    if not over_even:
        return max(points, key=lambda p: p["probability"])["label"]
    if all(p["source"] == "date_bucket" for p in points):
        return over_even[0]["label"]
    return over_even[-1]["label"]


def named_by_the_website(card):
    points = _priced(card["threshold_points"])
    if all(p["source"] == "date_bucket" for p in points):
        return _named(points)
    return _named(points[:_LADDER_RUNGS_DRAWN])


def named_by_the_iphone(card):
    return _named(_priced(card["threshold_points"]))


def _levels(first, chances):
    return [(f"${first + step}", chance) for step, chance in enumerate(chances)]


THIRTEEN = _levels(
    199, [0.96, 0.95, 0.94, 0.93, 0.88, 0.86, 0.81, 0.71, 0.59, 0.44, 0.31, 0.21, 0.12]
)
#: Twenty-six levels: twenty all but certain ones, then the fall.
LONG = _levels(
    500, [0.99] * 16 + [0.97, 0.95, 0.9, 0.82, 0.68, 0.52, 0.36, 0.2, 0.1, 0.04]
)


@pytest.mark.parametrize(
    "rungs, answer",
    [
        pytest.param(THIRTEEN, "$207", id="thirteen levels, the ninth is the answer"),
        pytest.param(LONG, "$521", id="twenty-six levels"),
        pytest.param(
            _levels(10, [0.99] * 11 + [0.9]), "$21", id="the last level is still likely"
        ),
        pytest.param(
            [
                (f"Above {n}", c)
                for n, c in zip(
                    range(40, 60), [0.98] * 14 + [0.7, 0.55, 0.4, 0.3, 0.2, 0.1]
                )
            ],
            "Above 55",
            id="levels written with a word",
        ),
        pytest.param(
            [
                (f"${n}-${n + 5}", c)
                for n, c in zip(
                    range(100, 155, 5),
                    [0.01, 0.01, 0.02, 0.03, 0.04, 0.05, 0.07, 0.09, 0.15, 0.36, 0.17],
                )
            ],
            "$145-$150",
            id="price ranges, none over even: the favourite",
        ),
    ],
)
def test_the_card_names_the_rung_that_is_the_answer(rungs, answer):
    card = _card(rungs)
    assert card["suggested_format"] == "threshold_heatmap"
    assert named_by_the_website(card) == answer
    assert named_by_the_iphone(card) == answer
    assert (
        len(_priced(card["threshold_points"])[:_LADDER_RUNGS_DRAWN])
        == _LADDER_RUNGS_DRAWN
    )
    assert len(card["threshold_points"]) <= _LADDER_RUNGS_SENT


def test_the_rungs_stay_in_order_and_have_no_gap():
    sent = [p["label"] for p in _card(THIRTEEN)["threshold_points"]]
    labels = [label for label, _ in THIRTEEN]
    start = labels.index(sent[0])
    assert sent == labels[start : start + len(sent)]
    # Four rungs below the answer, as the website centres a date ladder.
    assert sent.index("$207") == 4


# Always years ahead of the day the test runs.
YEAR = date.today().year + 5
DATES = [
    f"{month} {day}, {YEAR}"
    for month, day in [
        ("January", 31),
        ("February", 28),
        ("March", 31),
        ("April", 30),
        ("May", 31),
        ("June", 30),
        ("July", 31),
        ("August", 31),
        ("September", 30),
        ("October", 31),
        ("November", 30),
        ("December", 31),
    ]
] + [
    f"{month} {day}, {YEAR + 1}"
    for month, day in [("March", 31), ("June", 30), ("December", 31)]
]


def test_a_long_date_ladder_reaches_its_first_likely_date():
    chances = [
        0.01,
        0.02,
        0.03,
        0.05,
        0.07,
        0.1,
        0.13,
        0.17,
        0.2,
        0.25,
        0.3,
        0.36,
        0.44,
        0.53,
        0.8,
    ]
    card = _card(list(zip(DATES, chances)), name="When will Acme list its shares?")
    assert all(p["source"] == "date_bucket" for p in card["threshold_points"])
    assert len(card["threshold_points"]) == _LADDER_RUNGS_SENT
    # The 53% rung, the first one that is more likely than not.
    assert named_by_the_website(card) == named_by_the_iphone(card) == DATES[13]


@pytest.mark.parametrize(
    "rungs, name",
    [
        pytest.param(
            THIRTEEN[5:], "How high will Acme finish the week?", id="eight levels"
        ),
        pytest.param(
            THIRTEEN[7:10], "How high will Acme finish the week?", id="three levels"
        ),
        pytest.param(
            _levels(
                199, [0.7, 0.4, 0.3, 0.2, 0.1, 0.08, 0.06, 0.05, 0.04, 0.03, 0.02, 0.01]
            ),
            "How high will Acme finish the week?",
            id="twelve levels, the answer is among the first",
        ),
        pytest.param(
            list(zip(DATES[:12], [0.05 * n for n in range(1, 13)])),
            "When will Acme list its shares?",
            id="twelve dates: the apps centre those themselves",
        ),
    ],
)
def test_a_card_that_already_showed_its_answer_is_unchanged(rungs, name):
    card = _card(rungs, name=name)
    assert [p["label"] for p in card["threshold_points"]] == [
        label for label, _ in rungs
    ]


def _or_lower(chances):
    return [(f"${100 + step} or lower", chance) for step, chance in enumerate(chances)]


def test_a_rising_ladder_that_draws_its_answer_is_left_as_it_was():
    # "or lower": the first rung over even is the answer, and it is among the eight.
    rungs = _or_lower(
        [0.05, 0.1, 0.2, 0.3, 0.4, 0.55, 0.6, 0.7, 0.8, 0.9, 0.95, 0.97, 0.98, 0.99]
    )
    sent = [p["label"] for p in _card(rungs)["threshold_points"]]
    assert sent == [label for label, _ in rungs[:12]]


def test_a_rising_ladder_ends_with_its_tightest_likely_level():
    # The other direction of the same fault: eight rungs at 1% to 30%, and the answer above.
    card = _card(
        _or_lower([0.01] * 5 + [0.03, 0.08, 0.15, 0.3, 0.45, 0.62, 0.8, 0.93, 0.98])
    )
    assert named_by_the_website(card) == named_by_the_iphone(card) == "$110 or lower"
    assert len(card["threshold_points"]) == _LADDER_RUNGS_DRAWN


@pytest.mark.parametrize(
    "chances, answer",
    [
        pytest.param(
            [
                0.985,
                0.99,
                0.992,
                0.99,
                0.993,
                0.991,
                0.99,
                0.992,
                0.99,
                0.991,
                0.03,
                0.01,
            ],
            "$209",
            id="near its close: all but certain, then nothing",
        ),
        pytest.param(
            [0.98, 0.95, 0.9, 0.8, 0.6, 0.4, 0.3, 0.2, 0.1, 0.05, 0.03, 0.02, 0.55],
            "$204",
            id="a stray quote far above the answer",
        ),
        pytest.param(
            [0.99] * 9 + [0.7, 0.3, 0.05, 0.01, 0.55, 0.01],
            "$209",
            id="a stray quote just above the window",
        ),
        pytest.param(
            [0.3, 0.98, 0.97, 0.95, 0.92, 0.9, 0.88, 0.8, 0.7, 0.59, 0.4, 0.2, 0.1],
            "$209",
            id="a stray quote below a likely ladder",
        ),
        pytest.param(
            [0.3, 0.2, 0.1, 0.05, 0.04, 0.03, 0.02, 0.02, 0.01, 0.01, 0.55],
            "$200",
            id="an unlikely ladder with one stray quote",
        ),
        pytest.param(
            [0.01] * 9 + [0.95, 0.02, 0.01],
            "$209",
            id="price ranges near their close",
        ),
    ],
)
def test_noise_and_stray_quotes_do_not_move_the_answer(chances, answer):
    assert named_by_the_website(_card(_levels(200, chances))) == answer


def test_every_shape_of_a_long_ladder_shows_its_answer():
    rng = random.Random(13422)
    checked = {"falls": 0, "rises": 0, "ranges": 0}
    for _ in range(600):
        size = rng.randint(9, 40)
        middle, width = rng.uniform(0, size), rng.choice([0.05, 0.4, 1.5, 4])
        steepness = [max(-9, min(9, (step - middle) / width)) for step in range(size)]
        curve = [1 / (1 + 10**x) for x in steepness]
        shape = rng.choice(list(checked))
        if shape == "falls":  # with a wobble where every price is all but certain
            chances = [c - rng.uniform(0, 0.008) if c > 0.97 else c for c in curve]
            likely = [i for i, c in enumerate(chances) if c >= 0.5]
            answer, rungs = (likely or [0])[-1], _levels(300, chances)
        elif shape == "rises":
            chances = curve[::-1]
            likely = [i for i, c in enumerate(chances) if c >= 0.5]
            if likely and likely[0] < _LADDER_RUNGS_DRAWN:
                continue  # drawn already, see above
            answer, rungs = (likely or [size - 1])[0], _or_lower(chances)
        else:
            edges = [1.0, *curve, 0.0]
            chances = [low - high for low, high in zip(edges, edges[1:])]
            answer = chances.index(max(chances))
            if chances[0] - chances[max(0, answer - 1)] > 0.05:
                continue  # two hills: left as it was
            rungs = [(f"${10 * n}-${10 * n + 10}", c) for n, c in enumerate(chances, 1)]
        card = _card(rungs)
        assert named_by_the_website(card) == rungs[answer][0], (shape, chances)
        assert named_by_the_iphone(card) == rungs[answer][0], (shape, chances)
        checked[shape] += 1
    assert min(checked.values()) > 80


MONTHS = calendar.month_name[1:]


def _months(first, count, chances, year=2031):
    """Monthly dates, each on the 15th, each with its year in its name."""
    return [
        (f"{MONTHS[(first + n) % 12]} 15, {year + (first + n) // 12}", chance)
        for n, chance in zip(range(count), chances)
    ]


@pytest.mark.parametrize(
    "title", ["{} by {} 15?", "{} on or before {} 15?", "{}: {} 15"]
)
@pytest.mark.parametrize("first", [0, 5, 10])
@pytest.mark.parametrize("count", [16, 21])
def test_a_day_without_its_year_is_sent_with_every_year_it_could_mean(
    count, first, title
):
    """The Coordinator's control: only the fifth price moves, from 50% to 49%, and
    the date that the title names changed from the first month to the thirteenth."""
    crossing = [0.1, 0.2, 0.3, 0.4, 0.5, 0.54]
    crossing += [0.54 + 0.02 * n for n in range(1, count - 5)]
    below = [*crossing[:4], 0.49, *crossing[5:]]
    slow = [0.1 + 0.04 * n for n in range(count)]
    name = title.format("Will the Lakeside line open", MONTHS[first])
    for chances in (crossing, below, slow):
        rungs = _months(first, count, chances)
        card = _card(rungs, name=name)
        points = card["threshold_points"]
        labels = [p["label"] for p in points]

        meant = [x for x in labels if x.startswith(f"{MONTHS[first]} 15,")]
        assert meant == [rungs[0][0], rungs[12][0]]
        assert len(points) == _LADDER_RUNGS_SENT
        assert labels == [label for label, _ in rungs if label in labels], "in order"
        answer = next(label for label, chance in rungs if chance >= 0.5)
        assert named_by_the_website(card) == named_by_the_iphone(card) == answer


def test_a_day_that_only_one_month_can_mean_is_sent_too():
    rungs = _months(0, 24, [0.2 + 0.03 * n for n in range(24)])
    asked = rungs[21][0]
    named = _card(rungs, name=f"Will the Lakeside line open by {asked}?")
    assert asked in [p["label"] for p in named["threshold_points"]]
    # Without a day in the title the window is the one around the answer.
    plain = _card(rungs, name="When will the Lakeside line open?")
    assert asked not in [p["label"] for p in plain["threshold_points"]]


@pytest.mark.parametrize("title", ["{} by {} 15, {}?", "{} before {} 15 {}?"])
@pytest.mark.parametrize("first", [1, 5, 9])
@pytest.mark.parametrize("count", [28, 33])
def test_a_day_with_its_year_is_that_day_whatever_the_window(count, first, title):
    """The Checker's control: only the seventeenth price moves, from 50% to 49%,
    and with it the third of the days came in and the second one went."""
    crossing = [0.12 + 0.02 * n for n in range(16)]
    crossing += [min(0.99, x) for x in (0.5, *(0.54 + 0.02 * n for n in range(count)))]
    below = [*crossing[:16], 0.49, *crossing[17:]]
    for asked_after in (0, 12, 24):
        for chances in (crossing, below):
            rungs = _months(first, count, chances, year=2030)
            label, chance = rungs[asked_after]
            name = title.format(
                "Will the Lakeside line open", MONTHS[first], label[-4:]
            )
            points = _card(rungs, name=name)["threshold_points"]
            assert {p["label"]: p["probability"] for p in points}[label] == chance
            assert len(points) == _LADDER_RUNGS_SENT
            likely = next(label for label, chance in rungs if chance >= 0.5)
            assert _named(points) == likely


def _crossing(count):
    """Only the seventeenth price moves, from 50% to 49%, as in the Checker's control."""
    crossing = [0.12 + 0.02 * n for n in range(16)]
    crossing += [min(0.99, x) for x in (0.5, *(0.54 + 0.02 * n for n in range(count)))]
    return crossing[:count], [*crossing[:16], 0.49, *crossing[17:count]]


OF_A_MONTH = [
    "by {month} {year}?",
    "before {short}. {year}?",
    "through {month}, {year}?",
    "by the end of {month} {year}?",
    "by {year}-{number:02d}?",
]
OF_A_DAY = [
    "by 15 {month} {year}?",
    "by the 15th of {month}, {year}?",
    "by {year}-{number:02d}-15?",
    "by {number}/15/{year}?",
    "by {number}/15/{short_year}?",
    "by {number}-15-{year}?",
    "by 15/{number}/{year}?",
    "through 15/{number}/{short_year}?",
    "before 15-{number}-{year}?",
]


@pytest.mark.parametrize(
    "rung, title",
    [("{month} {year}", way) for way in OF_A_MONTH]
    + [("By {month} {year}", way) for way in OF_A_MONTH]
    + [("{month} 15, {year}", way) for way in OF_A_DAY],
)
@pytest.mark.parametrize("first", [1, 5, 9])
@pytest.mark.parametrize("count", [28, 33])
def test_a_named_month_is_sent_like_a_named_day(count, first, rung, title):
    """ "By February 2031?" lost its own month from the card when a price far away
    crossed 50%: the selection kept only dates that have a day."""
    for asked_after in (0, 12, 24):
        for chances in _crossing(count):
            parts = [
                {"month": MONTHS[(first + n) % 12], "year": 2030 + (first + n) // 12}
                for n in range(count)
            ]
            rungs = [(rung.format(**p), c) for p, c in zip(parts, chances)]
            label, chance = rungs[asked_after]
            asked = parts[asked_after]
            number = MONTHS.index(asked["month"]) + 1
            way = title.format(
                **asked,
                short=asked["month"][:3],
                short_year=asked["year"] - 2000,
                number=number,
            )
            points = _card(rungs, name=f"Will the clock tower open {way}")
            points = points["threshold_points"]
            assert {p["label"]: p["probability"] for p in points}[label] == chance
            assert len(points) == _LADDER_RUNGS_SENT
            assert _named(points) == next(x for x, c in rungs if c >= 0.5)


@pytest.mark.parametrize("rung", ["{}", "Before {}"])
@pytest.mark.parametrize("title", ["by {}?", "in {}?", "before the end of {}?"])
def test_a_named_year_is_sent_from_a_ladder_of_years(title, rung):
    for asked_after in (0, 14, 27):
        for chances in _crossing(28):
            rungs = [(rung.format(2030 + n), c) for n, c in enumerate(chances)]
            name = f"Will the clock tower open {title.format(2030 + asked_after)}"
            points = _card(rungs, name=name)["threshold_points"]
            assert rungs[asked_after][0] in [p["label"] for p in points]
            assert len(points) == _LADDER_RUNGS_SENT


def test_a_month_without_its_year_is_sent_with_two_of_its_years():
    """Two are enough to tell that the title does not say which."""
    for chances in _crossing(28):
        rungs = [
            (f"{MONTHS[(1 + n) % 12]} {2030 + (1 + n) // 12}", c)
            for n, c in enumerate(chances)
        ]
        points = _card(rungs, name=f"Will the tower open by {MONTHS[1]}?")
        sent = [p["label"] for p in points["threshold_points"]]
        assert len([x for x in sent if x.startswith(MONTHS[1])]) == 2
        assert len(sent) == _LADDER_RUNGS_SENT


def _marked(points):
    return [p["label"] for p in points if p.get("asked_by_title")]


def test_the_one_date_the_title_asks_for_is_marked():
    """The website draws eight of the twelve and keeps the marked one among them."""
    for count in (9, 12, 28):
        rungs = _months(1, count, _crossing(count)[0], year=2030)
        asked = rungs[count - 2][0]
        for name, marked in (
            (f"Will the Lakeside line open by {asked}?", [asked]),
            ("When will the Lakeside line open?", []),
            (f"Will the Lakeside line open by {MONTHS[0]} 3, 2030?", []),
        ):
            assert _marked(_card(rungs, name=name)["threshold_points"]) == marked


def test_a_date_that_could_be_two_of_them_is_not_marked():
    rungs = _months(1, 28, _crossing(28)[0], year=2030)
    for name in (f"by {MONTHS[1]} 15?", f"by {rungs[0][0]} or {rungs[9][0]}?"):
        card = _card(rungs, name=f"Will the Lakeside line open {name}")
        assert _marked(card["threshold_points"]) == []


def test_a_word_that_only_looks_like_a_month_moves_nothing():
    rungs = _months(1, 28, _crossing(28)[0], year=2030)
    plain = _card(rungs, name="When will the clock tower open?")
    for name in (
        "Which tower may open first?",
        "Will the 12 towers of the march open?",
        "Will they march in step 15 times?",
    ):
        assert (
            _card(rungs, name=name)["threshold_points"] == plain["threshold_points"]
        ), name


def test_a_year_that_the_market_does_not_have_moves_nothing():
    rungs = _months(1, 28, [0.12 + 0.02 * n for n in range(28)], year=2030)
    other_year = f"{rungs[0][0][:-4]}{2041}"
    absent = _card(rungs, name=f"Will the Lakeside line open by {other_year}?")
    plain = _card(rungs, name="When will the Lakeside line open?")
    assert absent["threshold_points"] == plain["threshold_points"]


def test_a_day_of_every_year_leaves_the_window_alone():
    """Two of them are in it already, so nobody can take one for the answer."""
    last_day = f"{MONTHS[-1]} 31"
    rungs = [(f"{last_day}, {2030 + n}", 0.03 * n) for n in range(1, 31)]
    with_day = _card(rungs, name=f"Will the Lakeside line open by {last_day}?")
    plain = _card(rungs, name="When will the Lakeside line open?")
    assert with_day["threshold_points"] == plain["threshold_points"]


def test_film_scores_keep_the_rungs_their_group_compares():
    rungs = [
        (f"Above {n}", c)
        for n, c in zip(
            range(45, 100, 5),
            [0.99, 0.98, 0.97, 0.96, 0.94, 0.9, 0.84, 0.75, 0.6, 0.3, 0.1],
        )
    ]
    card = _card(rungs, name="The Examples · Rotten Tomatoes score")
    assert card["comparison_theme"] == "rotten_tomatoes_scores"
    assert [p["label"] for p in card["threshold_points"]] == [
        label for label, _ in rungs
    ]


def test_levels_without_a_price_take_up_no_place():
    unpriced = [(f"${n}", None) for n in range(180, 199)]
    card = _card(unpriced + THIRTEEN)
    assert named_by_the_website(card) == named_by_the_iphone(card) == "$207"
    # A short priced part behind many unpriced levels is sent too.
    short = _card(unpriced + THIRTEEN[6:11])
    assert named_by_the_website(short) == "$207"
    # One price is no ladder: the card keeps deciding that for itself.
    lone = _card(unpriced[:4] + THIRTEEN[8:9])
    assert len(lone["threshold_points"]) == 5


def test_the_website_still_draws_eight_levels():
    card = (
        Path(__file__).resolve().parents[2]
        / "frontend/components/discover/FuturesCard.tsx"
    )
    if not card.exists():
        pytest.skip("the website's files are not in this checkout")
    drawn = re.search(r"const HEATMAP_MAX_RUNGS = (\d+);", card.read_text())
    assert drawn and int(drawn.group(1)) == _LADDER_RUNGS_DRAWN
