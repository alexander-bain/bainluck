"""Probability Radar v2: niches, blind spots and why a market is offered (#16662).

No database and no model. Every row, name and market here is made up.

What these hold down:

* A strength or a blind spot has at least five guesses with a result behind it, on that
  many different markets, and says how many.
* A niche comes from what is stored with a market, in words this product chose. Words
  the enrichment made up, unlinked names and disagreeing facts are left out.
* Every number in a sentence is counted again here, a different way, and has to match.
* A market already played is never offered, and a headline everybody has seen gives way
  to one that is only this person's.
"""

from __future__ import annotations

import itertools
import random
import re

import pytest

from app.utils import probability_radar as radar
from app.utils import radar_niches as niches
from tests.test_probability_radar_math_16662 import NEEDS_EXPLAINING, slider, tap

#: Words the site never prints about a chance, and the two this card stays away from.
NOT_OURS = re.compile(
    r"\bsharp|\bedge|\block\b|\bvalue\b|https?:|www\.|[\u2013\u2014<>]", re.I
)

AWARDS, DEADLINE, WORLD = "area:awards", "shape:deadline", "weight:big"


def right(topic: str = "Stars") -> dict:
    return slider(70, 80, topic)


def wrong(topic: str = "Stars") -> dict:
    return slider(30, 80, topic)


def build(rows, facts, *, picks=(), names=None) -> dict:
    """``rows`` are (answer, market or markets), newest first."""
    behind = [m if isinstance(m, tuple) else (m,) for _a, m in rows]
    return niches.build_specific(
        [a for a, _m in rows], behind, picks, facts, names or {}
    )


def about(*keys: str, entities=(), oddity: int = 1) -> dict:
    return {"niches": list(keys), "entities": list(entities), "oddity": oddity}


def summary_of(answers, picks=()) -> dict:
    return radar.build_summary(answers, picks, {})


# ── What a market is filed under ────────────────────────────────────────────


def profile(**given) -> dict:
    return {
        "topic": "entertainment",
        "subtopic": "awards",
        "stakes": 2,
        "breadth": 3,
        "oddity": 1,
        "temporal_class": "event_tied",
        "frame": {},
        **given,
    }


@pytest.mark.parametrize(
    "stored, extra, keys",
    [
        (profile(), {}, ["area:awards"]),
        (profile(subtopic="Box Office"), {}, ["area:movies"]),
        # A word nobody here chose is not printed. The market is simply in no area.
        (profile(subtopic="vibes based pop lore"), {}, []),
        (profile(topic="politics", subtopic="odd word"), {}, ["area:politics"]),
        (
            profile(topic="politics", subtopic="ceasefire"),
            {},
            ["area:war_and_peace", "area:politics"],
        ),
        (
            profile(topic="economics", subtopic="fed"),
            {},
            ["area:interest_rates", "area:economics"],
        ),
        (profile(topic="tech", subtopic="ai"), {}, ["area:ai"]),
        (profile(topic="tech", subtopic="gadgets"), {}, []),
        (
            profile(topic="sports", subtopic="basketball"),
            {"category": "basketball", "league": "NBA"},
            ["area:nba", "area:basketball"],
        ),
        # The two stored sports disagree, so neither is believed.
        (
            profile(topic="sports", subtopic="golf"),
            {"category": "tennis", "league": "NBA"},
            [],
        ),
        # A league of another sport is not believed either.
        (
            profile(topic="sports", subtopic="golf"),
            {"category": "golf", "league": "NBA"},
            ["area:golf"],
        ),
        (
            profile(topic="sports", subtopic="awards"),
            {"category": "football", "league": "NFL"},
            ["area:sports_awards", "area:nfl", "area:football"],
        ),
        # Odd, a race with a deadline, over a year.
        (
            profile(
                stakes=5,
                oddity=4,
                temporal_class="deadline",
                frame={"horizon_kind": "annual"},
            ),
            {"shape": "field"},
            [
                "area:awards",
                "odd:odd",
                "shape:field",
                "shape:deadline",
                "span:year",
            ],
        ),
        (
            profile(stakes=None, oddity="odd", frame=None),
            {"shape": "container_member"},
            ["area:awards"],
        ),
        (None, {"category": "basketball", "league": "NBA"}, []),
        # The stakes of a TV final are high, and it is still no world news.
        (profile(stakes=5), {}, ["area:awards"]),
        (
            profile(topic="economics", subtopic="recession", stakes=5),
            {},
            ["area:economy", "area:economics", "weight:big"],
        ),
    ],
)
def test_a_market_is_filed_by_what_is_stored_with_it(stored, extra, keys):
    assert niches.market_facts(stored, **extra)["niches"] == keys


def test_only_verified_names_count():
    stored = profile(
        subjects=[
            {"ref": "entity:7", "entity_id": 7, "name": "Velta Cloud"},
            {"ref": "unresolved:somebody", "entity_id": 8, "name": "Somebody"},
            {"ref": "team:9", "entity_id": None, "name": "A made-up team"},
            {"ref": "", "entity_id": 10},
            "not a subject",
        ]
    )
    assert niches.market_facts(stored, linked=[3, 7, True, "4", 0, -1])["entities"] == [
        3,
        7,
    ]
    assert niches.market_facts(stored, linked="37")["entities"] == [7]


def test_none_of_the_names_need_explaining():
    for label, spoken in niches.NICHES.values():
        for words in (
            label,
            f"You're strong on {spoken}.",
            f"Your blind spot is {spoken}.",
        ):
            assert not radar.refused_words(words), words
            assert not NEEDS_EXPLAINING.search(words), words
            assert not NOT_OURS.search(words), words
        assert label[0].isupper() and len(label) <= 30


def test_every_area_a_market_can_be_in_has_a_name():
    areas = {
        *niches._SPORTS.values(),
        *(name for name, _sport in niches._LEAGUES.values()),
        *(
            a
            for table, whole in niches._TOPIC_AREAS.values()
            for a in (*table.values(), whole)
            if a
        ),
        "sports_awards",
    }
    assert {f"area:{a}" for a in areas} <= set(niches.NICHES)
    assert {
        f"shape:{s}" for s in (*niches._SHAPES.values(), *niches._TEMPORAL.values())
    } <= set(niches.NICHES)
    assert {f"span:{s}" for s in niches._SPANS.values()} <= set(niches.NICHES)
    # A league's sport is one the file knows.
    assert {sport for _n, sport in niches._LEAGUES.values()} <= set(
        niches._SPORTS.values()
    )


# ── When a claim may be made ────────────────────────────────────────────────


def niche_run(good: int, bad: int, key: str = AWARDS):
    rows = [(right(), n) for n in range(good)] + [
        (wrong(), 100 + n) for n in range(bad)
    ]
    facts = {m: about(key) for _a, m in rows}
    return rows, facts


@pytest.mark.parametrize(
    "good, bad, strong, weak",
    [
        (4, 0, False, False),  # perfect, and still too few
        (0, 4, False, False),
        (5, 0, True, False),
        (0, 5, False, True),
        (13, 7, True, False),  # 65%
        (16, 9, False, False),  # 64%
        (7, 13, False, True),  # 35%
        (9, 16, False, False),  # 36%
        (6, 6, False, False),
    ],
)
def test_a_claim_needs_five_guesses_and_a_clear_lead(good, bad, strong, weak):
    rows, facts = niche_run(good, bad)
    got = build(rows, facts)
    assert bool(got["strong"]) is strong and bool(got["weak"]) is weak
    edges = niches.strengths(got)
    blind = [b for b in niches.blind_spots(got) if b["key"] == AWARDS]
    assert [e["key"] for e in edges if e["key"] == AWARDS] == [AWARDS] * strong
    for claim in edges + blind:
        assert claim["picks"] >= radar.MIN_TOPIC_PICKS
        assert str(claim["picks"]) in claim["line"]
    if strong or weak:
        claim = (edges if strong else blind)[0]
        assert claim["line"] == f"Right on {good} of {good + bad}"


def test_a_market_guessed_again_and_again_is_one_guess():
    rows = [(right(), 1)] * 9
    assert build(rows, {1: about(AWARDS)})["strong"] == []
    # The first guess is the one that counts. The rows come newest first.
    rows = [(right(), n) for n in range(5)] + [(wrong(), n) for n in range(5)]
    got = build(rows, {n: about(AWARDS) for n in range(5)})
    assert got["strong"] == [] and got["weak"] == [{"key": AWARDS, "right": 0, "of": 5}]


def test_the_first_guess_on_each_market_is_the_one_kept():
    """Newest first in, oldest first out, whichever card or game named the market."""
    rows = [
        ({**right(), "card_id": "srv-9"}, (1,)),  # market 1 again, on another card
        ({**right(), "card_id": "made-up-c"}, ()),  # that card again, market unknown
        ({**right(), "card_id": "made-up-e"}, (4,)),  # 4 was shown on the card below
        ({**right(), "card_id": "made-up-d"}, (3, 4)),  # 3 was met, so it is no first
        ({**right(), "card_id": "made-up-f"}, (5,)),
        ({**wrong(), "card_id": "made-up-c"}, ()),
        ({**wrong(), "card_id": "made-up-b"}, (2, 3)),
        ({**wrong(), "card_id": "made-up-a"}, (1,)),
    ]
    kept = niches.first_tries([a for a, _m in rows], [m for _a, m in rows])
    assert [(a["card_id"], m) for a, m in kept] == [
        ("made-up-a", (1,)),
        ("made-up-b", (2, 3)),
        ("made-up-c", ()),
        ("made-up-f", (5,)),
    ]
    assert radar.topic_accuracy([a for a, _m in kept])["overall"]["percent"] == 25
    assert niches.first_tries([], []) == []


def test_a_market_first_met_on_a_card_without_a_score_does_not_count_later():
    """Its number was shown then, so the later guess is no guess."""
    unscored = {**right(), "card_kind": "count", "abs_error": None}
    rows = [(right(), n) for n in range(5)] + [(unscored, 0)]
    assert build(rows, {n: about(AWARDS) for n in range(5)})["strong"] == []
    rows = [(right(), n) for n in range(5)] + [(tap(True), (0, 77))]
    assert build(rows, {n: about(AWARDS) for n in range(5)})["strong"] == []


@pytest.mark.parametrize(
    "row",
    [
        (slider(50, 80), 9),  # took no side
        (slider(70, 50), 9),  # the card itself was 50
        ({**right(), "abs_error": None}, 9),  # no result
        (tap(None), 9),
        (tap(True, kind="most"), 9),  # more than two options
        (right(), (9, 10)),  # about two markets
        (right(), ()),  # about no market that is known
    ],
)
def test_what_is_not_a_guess_with_a_result_is_not_counted(row):
    rows = [(right(), n) for n in range(4)] + [row]
    facts = {n: about(AWARDS) for n in range(20)}
    assert build(rows, facts)["strong"] == []


def test_the_same_guesses_are_not_told_twice():
    """Every awards market here is also head to head. That is one strength, not two."""
    rows = [(right(), n) for n in range(8)]
    got = build(rows, {n: about(AWARDS, "shape:duel", "span:year") for n in range(8)})
    summary = summary_of([tap(True)] * 8)
    assert [e["key"] for e in niches.strengths(got)] == [AWARDS]
    # The other name still finds markets, with its own true count.
    pick = niches.choose_picks(
        [live(50, topic="odd", facts=about("shape:duel"))], got, summary
    )
    assert pick[0]["why"] == "You got 8 of 8 right on head-to-head matchups."
    # Two that share only some of their markets are both kept.
    facts = {
        n: about(*([AWARDS] if n < 8 else []), *(["shape:duel"] if n >= 5 else []))
        for n in range(14)
    }
    got = build([(right(), n) for n in range(14)], facts)
    assert {e["key"] for e in niches.strengths(got)} == {AWARDS, "shape:duel"}


def test_more_guesses_come_before_a_short_perfect_run():
    facts = {
        **{n: about(AWARDS) for n in range(5)},
        **{100 + n: about("area:golf") for n in range(30)},
    }
    rows = [(right(), n) for n in range(5)] + [
        ((right if n else wrong)(), 100 + n) for n in range(30)
    ]
    assert [r["key"] for r in build(rows, facts)["strong"]] == ["area:golf", AWARDS]


def test_between_equals_the_narrower_name_is_told():
    rows = [(tap(True), n) for n in range(6)]
    got = build(rows, {n: about("area:basketball", "area:nba") for n in range(6)})
    assert [e["label"] for e in niches.strengths(got)] == ["NBA"]
    # A verified name comes before both.
    got = build(
        rows,
        {n: about("area:nba", entities=[7]) for n in range(6)},
        names={7: "Orrin Vale"},
    )
    assert niches.strengths(got)[0]["label"] == "Orrin Vale"


def test_a_saved_name_is_checked_again_before_it_is_printed():
    kept = {
        "strong": [{"key": "name:7", "name": "Velta Sportsbook", "right": 6, "of": 6}],
        "known": [{"id": 7, "name": "Velta Sportsbook", "of": 6}],
    }
    assert niches.strengths(kept) == []
    card = live(50, topic="odd", facts=about(entities=[7]))
    assert niches.choose_picks([card], kept, summary_of([right()])) == []


def test_a_niche_no_longer_listed_is_left_out_of_an_old_edition():
    kept = {
        "strong": [
            {"key": "area:gone", "right": 7, "of": 7},
            {"key": AWARDS, "right": 6, "of": 7},
        ],
        "weak": [{"key": "name:4", "right": 0, "of": 6}],  # a name that was not kept
    }
    summary = summary_of([tap(True)] * 7)
    assert [e["key"] for e in niches.strengths(kept)] == [AWARDS]
    assert niches.blind_spots(kept) == []
    assert niches.lead(kept, summary)["title"] == "You're strong on awards shows."


# ── Bands of chances ────────────────────────────────────────────────────────


def each(answers) -> dict:
    """These answers, each on a market of its own."""
    return build([(a, n) for n, a in enumerate(answers)], {})


def test_a_blind_spot_by_chances_carries_its_points_and_its_guesses():
    kept = each([slider(34, 20)] * 9 + [slider(80, 80)] * 6)
    assert niches.blind_spots(kept) == [
        {
            "key": "band:long_shots",
            "label": "Long shots",
            "line": "14 points too high on average · 9 guesses",
            "picks": 9,
        }
    ]
    assert niches.strengths(kept) == [
        {
            "key": "band:favorites",
            "label": "Favorites",
            "line": "0 points off on average · 6 guesses",
            "picks": 6,
        }
    ]
    assert niches.strengths(None) == niches.blind_spots(None) == []


def test_near_on_average_by_missing_both_ways_is_not_a_strength():
    kept = each([slider(60, 80), slider(100, 80)] * 4)
    assert kept["bands"] == [
        {"key": "favorites", "of": 8, "points": 0, "miss": 20, "same": 0}
    ]
    assert niches.strengths(kept) == [] and niches.blind_spots(kept) == []


@pytest.mark.parametrize(
    "gaps, told",
    [
        ([19] * 4, False),  # four guesses
        ([5] * 5, False),
        ([6] * 5, True),
        ([-6] * 5, True),
        ([0, 0, 0, 0, 19, 19, 19], False),  # 8 on average, by fewer than half of them
        ([0, 0, 0, 0, -75], False),  # one bad miss is not a habit
        ([19, 19, 19, 0, 0], True),  # three of five
        ([19, 19, 19, 19, -3], True),
    ],
)
def test_a_blind_spot_is_a_habit(gaps, told):
    kept = each([slider(80 + gap, 80) for gap in gaps])
    got = niches.blind_spots(kept)
    assert bool(got) is told
    if told:
        points = radar.bucket_bias([slider(80 + gap, 80) for gap in gaps])[0]["points"]
        way = "high" if points > 0 else "low"
        assert (
            got[0]["line"]
            == f"{abs(points)} points too {way} on average · {len(gaps)} guesses"
        )


@pytest.mark.parametrize(
    "gaps, told",
    [
        ([1] * 4, None),
        ([5, -5, 5, -5, 5], "5 points off on average · 5 guesses"),
        ([6, -6, 6, -6, 6], None),
        ([1, 0, 0, 1, 1], "1 point off on average · 5 guesses"),  # 0.6 of a point
        ([3] * 5, None),  # close, and always a little high: the chart says so
    ],
)
def test_a_steady_hand_is_a_strength(gaps, told):
    kept = each([slider(60 + gap, 60) for gap in gaps])
    assert [e["line"] for e in niches.strengths(kept) if e["key"] == "band:likely"] == (
        [told] if told else []
    )


def test_a_band_counts_a_market_once_too():
    kept = build([(slider(20, 20), 1)] * 6, {})
    assert kept["bands"][0]["of"] == 1 and niches.strengths(kept) == []
    # The first guess is the one that counts, and it was a bad one.
    kept = build([(slider(20, 20), 1)] * 4 + [(slider(70, 20), 1)], {})
    assert kept["bands"] == [
        {"key": "long_shots", "of": 1, "points": 50, "miss": 50, "same": 1}
    ]


def test_a_card_without_a_market_is_still_one_card():
    """A bank card about a game names no market. Guessed five times, it is one guess."""
    day = {"game_kind": "daily", "day_pt": "day one"}
    again = {**slider(34, 20), "card_id": "srv-9", "game_kind": "rodeo"}
    showdown = {**again, "card_id": " SRV-9", "game_kind": "showdown"}
    first = {**slider(34, 20), "card_id": "e1", **day}
    next_day = {**first, "day_pt": "day two"}
    kept = build(
        [(a, ()) for a in (again, showdown, again, first, first, next_day)], {}
    )
    assert kept["bands"][0]["of"] == 3


# ── The first sentence ──────────────────────────────────────────────────────


def test_the_lead_is_the_best_niche_and_the_worst_band():
    rows = [(tap(n < 7), n) for n in range(8)]
    rows += [(slider(34, 20, "Sports"), 100 + n) for n in range(9)]
    kept = build(rows, {n: about(AWARDS) for n in range(8)})
    assert niches.lead(kept, summary_of([a for a, _m in rows])) == {
        "title": "You're strong on awards shows. You guess long shots too high.",
        "bars": [
            {"label": "You", "percent": 88, "word": "right"},
            {"label": "A coin flip", "percent": 50, "word": "right"},
        ],
        "basis": "Right on 7 of 8. Long shots: 14 points too high on average, over 9 guesses.",
    }


def test_without_a_strength_the_takeaway_leads_and_the_blind_spot_follows():
    rows = [(wrong(), n) for n in range(6)] + [
        (slider(80, 81, "Sports"), 50 + n) for n in range(4)
    ]
    kept = build(rows, {n: about(DEADLINE) for n in range(6)})
    summary = summary_of([a for a, _m in rows])
    base, got = radar.takeaway(summary), niches.lead(kept, summary)
    assert base["title"] == "A coin flip is ahead, for now."
    assert got["title"] == f"{base['title']} You guess favorites too low."
    assert got["bars"] == base["bars"]
    assert got["basis"] == (
        f"{base['basis']} Favorites: 30 points too low on average, over 10 guesses."
    )
    # A niche is named when there is no such band.
    kept["bands"] = []
    got = niches.lead(kept, summary)
    assert got["title"] == f"{base['title']} Your blind spot is deadlines."
    assert got["basis"] == f"{base['basis']} Deadlines: right on 0 of 6."


def test_too_few_guesses_in_all_lead_with_nothing_specific():
    assert niches.lead(STRONG_AWARDS, summary_of(PLAYED_SCREEN)) is not None
    assert niches.lead(STRONG_AWARDS, summary_of([right()] * 4)) is None
    assert niches.lead(STRONG_AWARDS, summary_of([])) is None


def test_nobody_is_told_they_are_good_and_bad_at_the_same_guesses():
    """Five elections right, ten other politics markets wrong."""
    rows = [(tap(True), n) for n in range(5)] + [
        (tap(False), 10 + n) for n in range(10)
    ]
    facts = {
        **{n: about("area:elections", "area:politics") for n in range(5)},
        **{10 + n: about("area:politics") for n in range(10)},
    }
    kept = build(rows, facts)
    assert [e["key"] for e in niches.strengths(kept)] == ["area:elections"]
    assert niches.blind_spots(kept) == []
    assert (
        "blind spot"
        not in niches.lead(kept, summary_of([a for a, _m in rows]))["title"]
    )


def test_a_topic_they_are_good_at_is_not_followed_by_a_part_of_it():
    """Nine world markets right, five big ones wrong: no "good at world news" and
    "blind spot: big world news" in one breath. The pill still tells it."""
    rows = [(tap(True, "World and money"), n) for n in range(9)]
    rows += [(tap(False, "World and money"), 20 + n) for n in range(5)]
    kept = build(rows, {20 + n: about(WORLD) for n in range(5)})
    summary = summary_of([a for a, _m in rows])
    assert radar.takeaway(summary)["title"] == "You're good at world news and money."
    assert niches.lead(kept, summary) is None
    assert [e["key"] for e in niches.blind_spots(kept)] == [WORLD]


def test_a_name_that_ends_in_a_full_stop_gets_no_second_one():
    rows = [(tap(True), n) for n in range(5)]
    for name, title in (
        ("Orrin Vale Jr.", "Orrin Vale Jr."),
        ("Velta!", "Velta!"),
        ("Velta", "Velta."),
    ):
        kept = build(rows, {n: about(entities=[7]) for n in range(5)}, names={7: name})
        summary = summary_of([a for a, _m in rows])
        assert niches.lead(kept, summary)["title"] == f"You're strong on {title}"
        got = niches.choose_picks([live(50, facts=about(entities=[7]))], kept, summary)
        assert got[0]["why"] == f"You got 5 of 5 right on {title}"


@pytest.mark.parametrize(
    "answers", [[], [right()], [right()] * 4, [slider(34, 20)] * 4]
)
def test_somebody_new_has_no_lead(answers):
    kept = build(
        [(a, n) for n, a in enumerate(answers)], {n: about(AWARDS) for n in range(9)}
    )
    summary = summary_of(answers)
    assert niches.lead(kept, summary) is None and niches.lead(None, summary) is None
    assert niches.strengths(kept) == [] and niches.blind_spots(kept) == []


def test_nothing_specific_to_say_is_no_lead():
    answers = [slider(82, 80), slider(18, 20)] * 6
    assert niches.lead(each(answers), summary_of(answers)) is None


# ── Three live markets, and why ─────────────────────────────────────────────


def live(
    market: int, *, topic: str = "screen", percent: int = 40, facts=None, **extra
) -> dict:
    return {
        "market_id": market,
        "topic": topic,
        "title": f"Will made-up thing {market} happen?",
        "answer": None,
        "percent": percent,
        "facts": facts or about(),
        "move": None,
        "volume": 1000,
        "story": f"story-{market}",
        **extra,
    }


def crowd(*first: dict, others: int = 12) -> list[dict]:
    """``first`` among enough other live cards to tell which ones everybody has seen."""
    return [
        *first,
        *(live(900 + n, topic="odd", volume=1000 + n) for n in range(others)),
    ]


STRONG_AWARDS = {
    "strong": [{"key": AWARDS, "right": 7, "of": 8}],
    "weak": [],
    "liked": [],
    "known": [],
    "bands": [],
}
PLAYED_SCREEN = [right()] * 7 + [wrong()]


def test_a_played_market_is_never_offered():
    cards = [live(n, facts=about(AWARDS)) for n in range(1, 6)]
    summary = summary_of(PLAYED_SCREEN)
    got = niches.choose_picks(cards, STRONG_AWARDS, summary, seen=[1, 2, 4])
    assert [p["market_id"] for p in got] == [3, 5]
    assert niches.choose_picks(cards, STRONG_AWARDS, summary, seen=range(9)) == []
    assert niches.choose_picks([], STRONG_AWARDS, summary) == []


def test_a_card_says_what_it_is_and_why():
    card = live(3, facts=about(AWARDS), answer="Made-up name", percent=41)
    assert niches.choose_picks([card], STRONG_AWARDS, summary_of(PLAYED_SCREEN)) == [
        {
            "market_id": 3,
            "title": "Will made-up thing 3 happen?",
            "answer": "Made-up name",
            "percent": 41,
            "topic": "screen",
            "topic_label": "Movies, TV and music",
            "href": "/futures/3",
            "why": "You got 7 of 8 right on awards shows.",
        }
    ]


def test_the_loudest_headline_gives_way_to_a_closer_match():
    loud = live(1, volume=9_000_000)
    closer = live(2, facts=about(AWARDS), volume=500)
    summary = summary_of(PLAYED_SCREEN)
    got = niches.choose_picks(crowd(loud, closer), STRONG_AWARDS, summary)
    assert got[0]["market_id"] == 2
    # And to a market on the same topic that is not the one everybody has seen.
    got = niches.choose_picks(crowd(loud, live(3), live(4), live(5)), None, summary)
    assert 1 not in [p["market_id"] for p in got[:3]]
    # When nothing better is live it is still a fair thing to show.
    assert [
        p["market_id"] for p in niches.choose_picks(crowd(loud), None, summary)
    ] == [1]


def test_a_mover_in_the_wheelhouse_comes_first_and_says_how_far():
    cards = [
        live(1, facts=about(AWARDS)),
        live(2, facts=about(AWARDS), move=-9),
        live(3, facts=about(AWARDS), move=4),
    ]
    got = niches.choose_picks(cards, STRONG_AWARDS, summary_of(PLAYED_SCREEN))
    assert [p["market_id"] for p in got] == [2, 1, 3]
    assert (
        got[0]["why"]
        == "Down 9 points in the last day. You got 7 of 8 right on awards shows."
    )
    assert "point" not in got[2]["why"]  # four points is not worth a mention


def test_a_mover_outside_the_wheelhouse_is_not_offered():
    assert (
        niches.choose_picks(
            [live(1, topic="sports", move=30)], STRONG_AWARDS, summary_of(PLAYED_SCREEN)
        )
        == []
    )


def test_an_odd_or_quiet_market_in_the_band_they_misjudge():
    answers = [slider(34, 20, "Stars")] * 9
    summary, kept = summary_of(answers), each(answers)
    odd = live(1, topic="odd", percent=12, facts=about(oddity=4), volume=10)
    got = niches.choose_picks(crowd(live(2, topic="sports"), odd), kept, summary)
    assert got[0]["market_id"] == 1
    assert (
        got[0]["why"]
        == "You guess long shots 14 points too high on average. This is one."
    )
    quiet = {**odd, "facts": about()}
    assert niches.choose_picks(crowd(quiet), kept, summary)[0]["market_id"] == 1
    # One that everybody is on, and that is not odd, is no find.
    assert niches.choose_picks(crowd({**quiet, "volume": 1011}), kept, summary) == []
    # The same odd market in a band they judge well has no reason to be here.
    assert niches.choose_picks([{**odd, "percent": 60}], kept, summary) == []
    # A race led at 12% has a front-runner, not a long shot.
    assert niches.choose_picks([{**odd, "answer": "Orrin Vale"}], kept, summary) == []


def test_between_two_like_markets_the_open_and_the_unusual_one_comes_first():
    kept, summary = STRONG_AWARDS, summary_of(PLAYED_SCREEN)
    settled = live(1, facts=about(AWARDS), percent=75)
    open_ = live(2, facts=about(AWARDS), percent=74)
    got = niches.choose_picks([settled, open_], kept, summary)
    assert [p["market_id"] for p in got] == [2, 1]
    plain, find = live(1, facts=about(AWARDS)), live(
        2, facts=about(AWARDS, oddity=4), volume=5
    )
    got = niches.choose_picks(crowd(plain, find), kept, summary)
    assert [p["market_id"] for p in got][:2] == [2, 1]


@pytest.mark.parametrize(
    "answers, picks, why",
    [
        # Four right out of four is not beating anything yet.
        ([right()] * 4, 0, "You've guessed on movies, TV and music before."),
        (
            [right()] * 5,
            0,
            "You're beating a coin flip on movies, TV and music, over 5 guesses.",
        ),
        (
            [tap(n < 26) for n in range(50)],
            0,
            "You've guessed on movies, TV and music before.",
        ),
        ([], 3, "You've graded cards on movies, TV and music before."),
        ([], 4, "You called 4 of 4 cards on movies, TV and music fun."),
    ],
)
def test_the_broad_reason_claims_no_more_than_there_is(answers, picks, why):
    pairs = [{"verdict": "a_better", "topic_a": "screen", "topic_b": None}] * picks
    got = niches.choose_picks([live(50)], None, summary_of(answers, pairs))
    assert [p["why"] for p in got] == [why]


def test_no_share_right_is_told_that_half_counts_a_guess_of_50():
    """Nine guesses of exactly 50 and three right would be "63% right"."""
    answers = [slider(50, 80, "Stars")] * 9 + [right()] * 3
    got = niches.choose_picks([live(50)], None, summary_of(answers))
    assert "%" not in got[0]["why"]


def test_three_markets_are_not_three_times_the_same_reason():
    kept = {
        **STRONG_AWARDS,
        "strong": [
            {"key": AWARDS, "right": 7, "of": 8},
            {"key": "area:golf", "right": 9, "of": 12},
        ],
    }
    cards = [live(n, facts=about(AWARDS)) for n in range(1, 5)] + [
        live(9, topic="sports", facts=about("area:golf"))
    ]
    got = niches.choose_picks(
        cards, kept, summary_of(PLAYED_SCREEN + [right("Sports")])
    )
    assert [p["market_id"] for p in got] == [1, 9, 2]


def test_one_story_is_offered_once():
    same = {"story": "one-story", "facts": about(AWARDS)}
    cards = [
        live(1, **same),
        live(2, **same),
        live(3, facts=about(AWARDS)),
        live(4, title="Will MADE-UP thing 3 happen", facts=about(AWARDS)),
    ]
    got = niches.choose_picks(cards, STRONG_AWARDS, summary_of(PLAYED_SCREEN))
    assert [p["market_id"] for p in got] == [1, 3]


def test_a_verified_name_is_the_best_reason():
    facts = {n: about(AWARDS, entities=[7]) for n in range(5)}
    names = {7: "Velta Cloud"}
    kept = build([(right(), n) for n in range(5)], facts, names=names)
    assert kept["strong"][0] == {
        "key": "name:7",
        "name": "Velta Cloud",
        "right": 5,
        "of": 5,
    }
    assert kept["known"] == [{"id": 7, "name": "Velta Cloud", "of": 5}]
    cards = [live(50, facts=about(AWARDS)), live(51, facts=about(entities=[7]))]
    got = niches.choose_picks(cards, kept, summary_of([right()] * 5))
    assert (got[0]["market_id"], got[0]["why"]) == (
        51,
        "You got 5 of 5 right on Velta Cloud.",
    )


def test_a_name_met_before_is_a_reason_without_a_claim():
    kept = build(
        [(right(), 1), (wrong(), 2), (right(), 3)],
        {1: about(entities=[7]), 2: about(entities=[7]), 3: about(entities=[8])},
        names={7: "Velta Cloud", 8: "Orrin Vale"},
    )
    summary = summary_of([right("Sports")])
    cards = [
        live(50, facts=about(entities=[7])),
        live(51, facts=about(entities=[8])),
        live(52, facts=about(entities=[9])),
    ]
    assert [p["why"] for p in niches.choose_picks(cards, kept, summary)] == [
        "You've guessed on 2 other markets about Velta Cloud.",
        "You've guessed on another market about Orrin Vale.",
    ]


def test_what_they_call_fun_is_a_reason():
    picks = [
        {"verdict": "a_better", "market_a": n, "market_b": 100 + n} for n in range(5)
    ]
    facts = {
        **{n: about(AWARDS) for n in range(5)},
        **{100 + n: about("area:golf") for n in range(5)},
    }
    kept = build([], facts, picks=picks)
    assert (
        kept["liked"] == [{"key": AWARDS, "fun": 5, "of": 5}] and kept["strong"] == []
    )
    summary = summary_of(
        [],
        [
            {"verdict": p["verdict"], "topic_a": "screen", "topic_b": "sports"}
            for p in picks
        ],
    )
    got = niches.choose_picks([live(50, facts=about(AWARDS))], kept, summary)
    assert got[0]["why"] == "You called 5 of 5 cards on awards shows fun."
    # Grading is not guessing: nobody is called strong for it.
    assert niches.lead(kept, summary) is None and niches.strengths(kept) == []


def test_the_latest_word_on_a_card_stands():
    picks = [{"verdict": "both_dull", "market_a": 1, "market_b": None}] + [
        {"verdict": "both_great", "market_a": n, "market_b": None} for n in range(1, 6)
    ]
    kept = build([], {n: about(AWARDS) for n in range(1, 6)}, picks=picks)
    assert kept["liked"] == [{"key": AWARDS, "fun": 4, "of": 5}]
    # Four cards say nothing yet, however much they were liked.
    kept = build([], {n: about(AWARDS) for n in range(1, 5)}, picks=picks[1:])
    assert kept["liked"] == []


def test_one_card_about_four_markets_is_not_four_guesses_about_a_name():
    facts = {n: about(entities=[7]) for n in range(6)}
    names = {7: "Orrin Vale"}
    assert build([(tap(True), (0, 1, 2, 3))], facts, names=names)["known"] == []
    kept = build([(tap(True), (0, 1, 2, 3)), (right(), 5)], facts, names=names)
    assert kept["known"] == [{"id": 7, "name": "Orrin Vale", "of": 1}]


def test_the_names_kept_are_the_ones_guessed_about_most():
    rows, facts, names = [], {}, {}
    for entity in range(1, niches.MAX_KNOWN + 11):
        names[entity] = f"Made-up {entity}"
        for _ in range(2 if entity > 10 else 1):
            facts[len(rows)] = about(entities=[entity])
            rows.append((right(), len(rows)))
    kept = build(rows, facts, names=names)["known"]
    assert len(kept) == niches.MAX_KNOWN and min(row["id"] for row in kept) == 11


@pytest.mark.parametrize(
    "name, printed",
    [
        ("Velta Cloud", "Velta Cloud"),
        ("  Velta   Cloud ", "Velta Cloud"),
        ("Velta Sportsbook", None),
        ("Orrin's Betting Shop", None),
        ("https://made-up.example/x", None),
        ("made-up.com", None),
        ("<b>Velta</b>", None),
        ("Velta \u2014 Cloud", None),
        ("V" * 41, None),
        ("t.co/abc", None),
        ("bit.ly/x", None),
        ("&lt;b&gt;", None),
        ("...", None),
        ("Velta\u202eCloud", None),  # turns the rest of the line around
        ("Velta\u200b Cloud", None),  # a space nobody sees
        ("Edge", None),
        ("Sharp Velta", None),
        ("AC/DC", "AC/DC"),
        ("U.S. Senate", "U.S. Senate"),
        ("Zo\u00eb O'Vale & Co.", "Zo\u00eb O'Vale & Co."),
        ("", None),
        (None, None),
    ],
)
def test_a_name_that_may_not_be_printed_is_never_used(name, printed):
    assert niches.clean_name(name) == printed
    kept = build(
        [(right(), n) for n in range(6)],
        {n: about(entities=[7]) for n in range(6)},
        names={7: name},
    )
    assert bool(kept["strong"]) is (printed is not None) and bool(kept["known"]) is (
        printed is not None
    )


# ── Everything it says, counted again ───────────────────────────────────────

KEYS = [k for k in niches.NICHES if k.partition(":")[0] in ("area", "shape", "weight")][
    :14
]


def made_up_person(seed: int):
    rng = random.Random(seed)
    markets = range(1, 61)
    facts = {
        m: about(
            *rng.sample(KEYS, rng.randint(0, 3)),
            entities=rng.sample(range(1, 6), rng.randint(0, 2)),
            oddity=rng.randint(1, 5),
        )
        for m in range(1, 121)
    }
    skill = rng.random()
    rows = []
    for _ in range(rng.choice((0, 3, 8, 30, 80))):
        actual = rng.randint(1, 99)
        guess = (
            rng.randint(51, 99)
            if (actual > 50) == (rng.random() < skill)
            else rng.randint(1, 50)
        )
        rows.append(
            (
                slider(
                    guess, actual, rng.choice(("Sports", "Stars", "World and money"))
                ),
                rng.choice(markets),
            )
        )
    picks = [
        {
            "verdict": rng.choice(list(radar._FUN)),
            "market_a": rng.choice(markets),
            "market_b": rng.choice(markets),
        }
        for _ in range(rng.choice((0, 4, 25)))
    ]
    names = {
        1: "Velta Cloud",
        2: "Orrin Vale",
        3: "Quill Nine",
        4: "Tarn Hollow",
        5: "Mira Sool",
    }
    cards = [
        live(
            m,
            topic=rng.choice(list(radar.TOPIC_LABELS)),
            percent=rng.randint(8, 92),
            facts=facts[m],
            move=rng.choice((None, 2, 7, -11)),
            volume=rng.randint(1, 10_000),
        )
        for m in range(1, 121)
    ]
    return rows, picks, facts, names, cards


def recount(rows, facts, member) -> tuple[int, int]:
    """Guesses right and guesses made, on the markets ``member`` picks. By hand."""
    first: dict[int, dict] = {}
    for answer, market in rows:  # newest first, so the last one written is the oldest
        first[market] = answer
    counted = [
        (a["guess_value"] > 50) == (a["answer_value"] > 50)
        for m, a in first.items()
        if member(facts[m]) and 50 not in (a["guess_value"], a["answer_value"])
    ]
    return sum(counted), len(counted)


def recount_band(rows, low: int, high: int) -> tuple[int, float, float]:
    """First guesses in a band, their average gap, and their average miss. By hand."""
    first: dict[int, dict] = {}
    for answer, market in rows:
        first[market] = answer
    gaps = [
        a["guess_value"] - a["answer_value"]
        for a in first.values()
        if low <= a["answer_value"] <= high
    ]
    return len(gaps), sum(gaps) / len(gaps), sum(map(abs, gaps)) / len(gaps)


def test_every_number_said_is_one_that_can_be_counted_again():
    told = 0
    for seed in range(120):
        rows, picks, facts, names, cards = made_up_person(seed)
        kept = build(rows, facts, picks=picks, names=names)
        by_topic = {m: "screen" for m in facts}
        summary = summary_of(
            [a for a, _m in rows],
            [
                {
                    "verdict": p["verdict"],
                    "topic_a": by_topic[p["market_a"]],
                    "topic_b": by_topic[p["market_b"]],
                }
                for p in picks
            ],
        )
        for part, least in (("strong", 65), ("weak", 0)):
            for row in kept[part]:
                kind, _, ident = row["key"].partition(":")
                member = (
                    (lambda f, i=int(ident): i in f["entities"])
                    if kind == "name"
                    else (lambda f, k=row["key"]: k in f["niches"])
                )
                assert recount(rows, facts, member) == (row["right"], row["of"])
                assert row["of"] >= 5
                assert 100 * row["right"] / row["of"] >= least - 0.5
                assert part == "strong" or 100 * row["right"] / row["of"] <= 35.5
                told += 1
        span = {key: (low, high) for key, _l, _r, low, high in radar.BUCKETS}
        for band in kept["bands"]:
            of, points, miss = recount_band(rows, *span[band["key"]])
            assert band["of"] == of
            assert (
                abs(band["points"] - points) <= 0.5 and abs(band["miss"] - miss) <= 0.5
            )
        played = {m for _a, m in rows} | {
            p[s] for p in picks for s in ("market_a", "market_b")
        }
        chosen = niches.choose_picks(cards, kept, summary, seen=played)
        assert not {p["market_id"] for p in chosen} & played
        assert len({p["market_id"] for p in chosen}) == len(chosen) <= 3
        claims = niches.strengths(kept) + niches.blind_spots(kept)
        assert len(niches.strengths(kept)) <= 3 and len(niches.blind_spots(kept)) <= 2
        assert all(c["picks"] >= 5 and str(c["picks"]) in c["line"] for c in claims)
        lead = niches.lead(kept, summary)
        words = [p["why"] for p in chosen] + [
            w for c in claims for w in (c["label"], c["line"])
        ]
        words += [lead["title"], lead["basis"]] if lead else []
        for said in words:
            assert not radar.refused_words(said) and not NOT_OURS.search(said), said
            assert not NEEDS_EXPLAINING.search(said), said
        for pick in chosen:
            assert pick["why"].endswith(".") and len(pick["why"]) <= 130
            counts = {
                str(n)
                for part in ("strong", "liked", "known")
                for r in kept[part]
                for n in (r.get("right"), r.get("fun"), r["of"])
            }
            counts |= {str(abs(b["points"])) for b in kept["bands"]} | {"7", "11"}
            counts |= {
                str(r[k])
                for r in summary["accuracy"]["topics"]
                for k in ("percent", "picks")
            }
            counts |= {
                str(r[k]) for r in summary["taste"]["topics"] for k in ("fun", "cards")
            }
            assert set(re.findall(r"\d+", pick["why"])) <= counts, pick["why"]
    assert told > 60  # the made-up people do have things to be told


def test_the_order_of_live_cards_only_breaks_ties():
    rows, picks, facts, names, cards = made_up_person(8)
    kept = build(rows, facts, picks=picks, names=names)
    summary = summary_of([a for a, _m in rows])
    first = niches.choose_picks(cards, kept, summary)
    assert first == niches.choose_picks(cards, kept, summary)
    best = [p["why"] for p in first][:1]
    assert (
        best == [p["why"] for p in niches.choose_picks(cards[::-1], kept, summary)][:1]
        or len(first) < 2
    )
    assert list(itertools.islice(first, 4)) == first
