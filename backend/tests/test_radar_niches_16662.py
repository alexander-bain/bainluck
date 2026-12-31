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
        # Half the made-up world: big, odd, a race with a deadline, over a year.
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
                "weight:big",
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
    summary = summary_of([a for a, _m in rows])
    assert bool(got["strong"]) is strong and bool(got["weak"]) is weak
    edges = niches.strengths(got, summary)
    blind = [b for b in niches.blind_spots(got, summary) if b["key"] == AWARDS]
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
    assert [e["key"] for e in niches.strengths(got, summary)] == [AWARDS]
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
    assert {e["key"] for e in niches.strengths(got, summary)} == {AWARDS, "shape:duel"}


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
    assert [e["label"] for e in niches.strengths(got, summary_of([tap(True)] * 6))] == [
        "NBA"
    ]
    # A verified name comes before both.
    got = build(
        rows,
        {n: about("area:nba", entities=[7]) for n in range(6)},
        names={7: "Orrin Vale"},
    )
    assert (
        niches.strengths(got, summary_of([tap(True)] * 6))[0]["label"] == "Orrin Vale"
    )


def test_a_niche_no_longer_listed_is_left_out_of_an_old_edition():
    kept = {
        "strong": [
            {"key": "area:gone", "right": 7, "of": 7},
            {"key": AWARDS, "right": 6, "of": 7},
        ],
        "weak": [{"key": "name:4", "right": 0, "of": 6}],  # a name that was not kept
    }
    summary = summary_of([tap(True)] * 7)
    assert [e["key"] for e in niches.strengths(kept, summary)] == [AWARDS]
    assert niches.blind_spots(kept, summary) == []
    assert niches.lead(kept, summary)["title"] == "You're strong on awards shows."


# ── Bands of chances ────────────────────────────────────────────────────────


def test_a_blind_spot_by_chances_carries_its_points_and_its_guesses():
    answers = [slider(34, 20)] * 9 + [slider(80, 80)] * 6
    summary = summary_of(answers)
    got = niches.blind_spots(None, summary)  # also for an edition from before niches
    assert got == [
        {
            "key": "band:long_shots",
            "label": "Long shots",
            "line": "14 points too high · 9 guesses",
            "picks": 9,
        }
    ]
    kept = build([(a, n) for n, a in enumerate(answers)], {})
    assert niches.strengths(kept, summary) == [
        {
            "key": "band:favorites",
            "label": "Favorites",
            "line": "0 points off on average · 6 guesses",
            "picks": 6,
        }
    ]


def test_near_on_average_by_missing_both_ways_is_not_a_strength():
    answers = [slider(60, 80), slider(100, 80)] * 4
    summary = summary_of(answers)
    assert summary["bias"][0]["points"] == 0
    kept = build([(a, n) for n, a in enumerate(answers)], {})
    assert kept["bands"] == [{"key": "favorites", "of": 8, "miss": 20}]
    assert niches.strengths(kept, summary) == []


@pytest.mark.parametrize(
    "count, gap, told", [(4, 30, False), (5, 4, False), (5, 5, True), (5, -5, True)]
)
def test_a_band_needs_five_guesses_and_five_points(count, gap, told):
    summary = summary_of([slider(80 + gap, 80)] * count)
    assert bool(niches.blind_spots(None, summary)) is told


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
        "basis": "Right on 7 of 8. Long shots: 14 points too high over 9 guesses.",
    }


def test_without_a_strength_the_takeaway_leads_and_the_blind_spot_follows():
    rows = [(wrong(), n) for n in range(6)] + [
        (slider(80, 81, "Sports"), 50 + n) for n in range(4)
    ]
    kept = build(rows, {n: about(DEADLINE) for n in range(6)})
    summary = summary_of([a for a, _m in rows])
    base, got = radar.takeaway(summary), niches.lead(kept, summary)
    assert got["title"].startswith(base["title"]) and got["bars"] == base["bars"]
    assert got["basis"].startswith(base["basis"])
    # The band is the bigger miss here. A niche is named when there is no such band.
    summary["bias"] = []
    assert niches.lead(kept, summary)["title"].endswith(
        " Your blind spot is deadlines."
    )
    assert niches.lead(kept, summary)["basis"].endswith(" Deadlines: right on 0 of 6.")


@pytest.mark.parametrize(
    "answers", [[], [right()], [right()] * 4, [slider(34, 20)] * 4]
)
def test_somebody_new_has_no_lead(answers):
    kept = build(
        [(a, n) for n, a in enumerate(answers)], {n: about(AWARDS) for n in range(9)}
    )
    summary = summary_of(answers)
    assert niches.lead(kept, summary) is None and niches.lead(None, summary) is None
    assert (
        niches.strengths(kept, summary) == []
        and niches.blind_spots(kept, summary) == []
    )


def test_nothing_specific_to_say_is_no_lead():
    answers = [slider(82, 80), slider(18, 20)] * 6
    assert (
        niches.lead(
            build([(a, n) for n, a in enumerate(answers)], {}), summary_of(answers)
        )
        is None
    )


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


def test_an_odd_market_in_the_band_they_misjudge():
    summary = summary_of([slider(34, 20, "Stars")] * 9)
    odd = live(1, topic="odd", percent=12, facts=about(oddity=4), volume=10)
    got = niches.choose_picks(crowd(live(2, topic="sports"), odd), None, summary)
    assert (
        got[0]["why"]
        == "You guess long shots 14 points too high on average. This is one."
    )
    assert got[0]["market_id"] == 1
    # The same odd market in a band they judge well has no reason to be here.
    assert niches.choose_picks([{**odd, "percent": 60}], None, summary) == []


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
    assert niches.lead(kept, summary) is None and niches.strengths(kept, summary) == []


def test_the_latest_word_on_a_card_stands():
    picks = [{"verdict": "both_dull", "market_a": 1, "market_b": None}] + [
        {"verdict": "both_great", "market_a": n, "market_b": None} for n in range(1, 6)
    ]
    kept = build([], {n: about(AWARDS) for n in range(1, 6)}, picks=picks)
    assert kept["liked"] == [{"key": AWARDS, "fun": 4, "of": 5}]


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
                slider(guess, actual, rng.choice(("Sports", "Stars", "World & money"))),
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
        played = {m for _a, m in rows} | {
            p[s] for p in picks for s in ("market_a", "market_b")
        }
        chosen = niches.choose_picks(cards, kept, summary, seen=played)
        assert not {p["market_id"] for p in chosen} & played
        assert len({p["market_id"] for p in chosen}) == len(chosen) <= 3
        claims = niches.strengths(kept, summary) + niches.blind_spots(kept, summary)
        assert (
            len(niches.strengths(kept, summary)) <= 3
            and len(niches.blind_spots(kept, summary)) <= 2
        )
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
            counts |= {str(abs(b["points"])) for b in summary["bias"]} | {"7", "11"}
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
