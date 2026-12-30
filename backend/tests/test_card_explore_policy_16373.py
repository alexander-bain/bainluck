"""#16373: spread arms, the weakest-link rule and the 85/15 slot split."""

import ast
import random
from dataclasses import replace
from decimal import Context, Decimal, localcontext
from itertools import combinations, permutations
from pathlib import Path

import pytest

import app.utils.card_explore_policy as policy_module
from app.utils.card_explore_policy import (
    DEFAULT_POLICY,
    MIN_GAP,
    Allocation,
    Arm,
    CardCandidate,
    CardLeg,
    CardPolicy,
    DifficultyTier,
    Reason,
    allocate_slots,
    evaluate_card,
    exploit_pool,
    explore_quota,
    exposure_keys,
)

D = Decimal


def leg(name, chance, **changes):
    """A clean, interesting option. Its reader guess defaults to an even contest."""
    base = {
        "market_id": f"m-{name}",
        "title": f"Will {name} headline the festival?",
        "probability": D(str(chance)),
        "volume_24h": D(500),
        "quality": D("0.9"),
        "story_key": f"story {name}",
        "entities": frozenset({f"subject {name}"}),
        "topic": "entertainment",
        "geography": "us",
        "unaided_prior": D("0.5"),
    }
    return CardLeg(**{**base, **changes})


def card(*legs, score="0.5"):
    return CardCandidate(tuple(legs), D(str(score)))


def pair(spread, **changes):
    # Added exactly, so the policy sees the spread as written.
    high = Context(prec=60).add(D("0.2"), D(str(spread)))
    return card(leg("low", "0.2", **changes), leg("high", high))


CHANCES = {3: ("0.2", "0.4", "0.6"), 4: ("0.2", "0.4", "0.6", "0.8")}


def multiway(size, **changes):
    names = "abcd"[:size]
    return [leg(n, c, **changes) for n, c in zip(names, CHANCES[size], strict=True)]


# ── Spread boundaries ───────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("spread", "arm", "reason"),
    [
        ("0", None, Reason.GAP_TOO_SMALL),
        ("0.0799", None, Reason.GAP_TOO_SMALL),
        ("0.07999999999999999999999999999999", None, Reason.GAP_TOO_SMALL),
        ("0.08", Arm.EXPLOIT, None),
        ("0.0801", Arm.EXPLOIT, None),
        ("0.30", Arm.EXPLOIT, None),
        ("0.3001", None, Reason.BETWEEN_ARMS),
        ("0.305", None, Reason.BETWEEN_ARMS),
        ("0.3099", None, Reason.BETWEEN_ARMS),
        ("0.31", Arm.EXPLORE_WIDE_SPREAD, None),
        ("0.55", Arm.EXPLORE_WIDE_SPREAD, None),
        ("0.5501", None, Reason.SPREAD_TOO_WIDE),
        ("0.75", None, Reason.SPREAD_TOO_WIDE),
    ],
)
def test_pair_spread_picks_one_arm_or_none(spread, arm, reason):
    verdict = evaluate_card(pair(spread))
    assert verdict.arm is arm
    assert verdict.tier is DifficultyTier.TWO_WAY
    assert verdict.reasons == (() if reason is None else (reason,))
    assert verdict.min_gap == D(spread)


def test_a_float_that_only_looks_like_eight_points_is_judged_on_its_written_value():
    # 0.36 - 0.28 is 0.07999999999999996 in floats and exactly 0.08 here.
    assert 0.36 - 0.28 < 0.08
    legs = leg("a", "0.28"), leg("b", "0.36")
    assert evaluate_card(card(*legs)).arm is Arm.EXPLOIT


def test_a_callers_decimal_settings_cannot_round_a_spread():
    with localcontext() as context:
        context.prec = 1
        assert evaluate_card(pair("0.0799")).reasons == (Reason.GAP_TOO_SMALL,)
        assert explore_quota(99) == 14


@pytest.mark.parametrize("size", [3, 4])
def test_every_neighboring_gap_on_a_larger_card_needs_eight_points(size):
    assert evaluate_card(card(*multiway(size))).arm is Arm.EXPLORE_MULTIWAY
    for at in range(1, size):
        for gap, reasons in (("0.0799", (Reason.GAP_TOO_SMALL,)), ("0.08", ())):
            chances = [D("0.1")]
            for i in range(1, size):
                chances.append(chances[-1] + (D(gap) if i == at else D("0.2")))
            legs = [leg(n, c) for n, c in zip("abcd", chances, strict=False)]
            for order in permutations(legs):
                verdict = evaluate_card(card(*order))
                assert verdict.reasons == reasons
                assert verdict.min_gap == D(gap)


@pytest.mark.parametrize("size", [0, 1, 5])
def test_only_two_three_or_four_options(size):
    legs = [leg(str(i), D(i) / 10) for i in range(size)]
    assert evaluate_card(card(*legs)).reasons == (Reason.OPTION_COUNT,)


# ── The weakest option decides ──────────────────────────────────────────────

BAD_LEGS = {
    "low quality": ({"quality": D("0.2999")}, Reason.WEAK_LEG),
    "zero quality": ({"quality": D(0)}, Reason.WEAK_LEG),
    "unknown quality": ({"quality": None}, Reason.WEAK_LEG),
    "zero volume": ({"volume_24h": D(0)}, Reason.DEAD_VOLUME),
    "negative volume": ({"volume_24h": D(-1)}, Reason.DEAD_VOLUME),
    "unknown volume": ({"volume_24h": None}, Reason.DEAD_VOLUME),
    "volume not a number": ({"volume_24h": D("NaN")}, Reason.DEAD_VOLUME),
    "foreign election": (
        {
            "title": "Next Prime Minister of Spain?",
            "topic": "politics",
            "geography": "country:ES",
        },
        Reason.FOREIGN_POLITICS,
    ),
    "politics, place unknown": (
        {"topic": "Politics", "geography": None},
        Reason.FOREIGN_POLITICS,
    ),
    "local politics": (
        {"topic": "politics", "geography": "local"},
        Reason.FOREIGN_POLITICS,
    ),
    "player prop": (
        {"title": "Player O/U 25.5 points", "topic": "sports"},
        Reason.DULL_MARKET,
    ),
    "profile junk flag": (
        {"junk_flags": frozenset({"ladder"})},
        Reason.DULL_MARKET,
    ),
    "no subject": ({"entities": frozenset()}, Reason.MISSING_IDENTITY),
    "blank story": ({"story_key": "  "}, Reason.MISSING_IDENTITY),
    "no topic": ({"topic": ""}, Reason.MISSING_IDENTITY),
}


@pytest.mark.parametrize("size", [2, 3, 4])
@pytest.mark.parametrize("bad", BAD_LEGS)
def test_one_bad_option_rejects_the_card_however_good_the_rest_are(size, bad):
    changes, reason = BAD_LEGS[bad]
    if size == 2:
        legs = [leg("a", "0.2", quality=D(1)), leg("b", "0.4", quality=D(1))]
    else:
        legs = multiway(size, quality=D(1))
    assert evaluate_card(card(*legs, score=1)).arm is not None
    for at in range(size):
        spoiled = list(legs)
        spoiled[at] = replace(legs[at], **changes)
        verdict = evaluate_card(card(*spoiled, score=1))
        assert verdict.arm is None
        assert reason in verdict.reasons
        assert allocate_slots([card(*spoiled, score=1)], 100).slots == ()


@pytest.mark.parametrize("size", [3, 4])
def test_a_high_average_never_rescues_a_weak_option(size):
    legs = multiway(size, quality=D(1))
    legs[0] = replace(legs[0], quality=D("0.29"))
    mean = sum(one.quality for one in legs) / size
    assert mean > D("0.75")
    verdict = evaluate_card(card(*legs, score=1))
    assert verdict.reasons == (Reason.WEAK_LEG,)
    assert verdict.weakest_quality == D("0.29")
    # Four merely acceptable options beat that average and are allowed.
    fair = [replace(one, quality=DEFAULT_POLICY.min_leg_quality) for one in legs]
    assert evaluate_card(card(*fair, score=0)).arm is Arm.EXPLORE_MULTIWAY


def test_national_us_politics_and_foreign_culture_are_allowed():
    us = leg("a", "0.2", topic="politics", geography="us")
    abroad = leg("b", "0.4", topic="entertainment", geography="country:ES")
    assert evaluate_card(card(us, abroad)).arm is Arm.EXPLOIT


@pytest.mark.parametrize("size", [2, 3, 4])
@pytest.mark.parametrize(
    ("field", "value", "reason"),
    [
        ("story_key", "Story  A", Reason.SHARED_STORY),
        ("entities", frozenset({"SUBJECT a", "x"}), Reason.SHARED_ENTITY),
        ("market_id", "M-A", Reason.REPEATED_MARKET),
    ],
)
def test_no_card_shares_anything_between_any_two_options(size, field, value, reason):
    for at in range(1, size):
        legs = multiway(max(size, 3))[:size]
        legs[at] = replace(legs[at], **{field: value})
        assert evaluate_card(card(*legs)).reasons == (reason,)


def test_two_stories_about_one_subject_are_refused_in_both_pair_arms():
    for spread, arm in (("0.2", Arm.EXPLOIT), ("0.4", Arm.EXPLORE_WIDE_SPREAD)):
        a, b = pair(spread).legs
        assert evaluate_card(card(a, b)).arm is arm
        # One name in common is enough, however many others differ.
        b = replace(b, entities=b.entities | a.entities)
        assert a.story_key != b.story_key
        for order in ((a, b), (b, a)):
            assert evaluate_card(card(*order)).reasons == (Reason.SHARED_ENTITY,)
            assert allocate_slots([card(*order)], 20).slots == ()


# ── Wide pairs must surprise a reader ───────────────────────────────────────


@pytest.mark.parametrize(
    ("low", "high", "kept"),
    [
        ("0.5", "0.5", True),  # looks even
        ("0.7", "0.3", True),  # readers would pick the underdog
        ("0.3", "0.55", True),  # expects 25, market says 40
        ("0.3", "0.5501", False),  # surprise just under 15
        ("0.2", "0.6", False),  # sees it coming
        ("0.1", "0.9", False),  # expects a bigger blowout still
    ],
)
def test_a_wide_pair_needs_a_real_gap_between_guess_and_market(low, high, kept):
    legs = (
        leg("a", "0.2", unaided_prior=D(low)),
        leg("b", "0.6", unaided_prior=D(high)),
    )
    for order in permutations(legs):
        verdict = evaluate_card(card(*order))
        assert verdict.reasons == (() if kept else (Reason.OBVIOUS_BLOWOUT,))


def test_a_pair_readers_already_see_as_lopsided_is_a_blowout():
    # The market disagrees by 20 points, but 35 is already a lopsided guess.
    legs = (
        leg("a", "0.2", unaided_prior=D("0.2")),
        leg("b", "0.75", unaided_prior=D("0.55")),
    )
    assert evaluate_card(card(*legs)).reasons == (Reason.OBVIOUS_BLOWOUT,)


def test_a_wide_pair_needs_both_guesses_and_two_strong_options():
    for at in range(2):
        for change, reason in (
            ({"unaided_prior": None}, Reason.MISSING_PRIOR),
            ({"quality": D("0.4999")}, Reason.WEAK_LEG),
        ):
            legs = [leg("a", "0.2"), leg("b", "0.6")]
            legs[at] = replace(legs[at], **change)
            assert evaluate_card(card(*legs)).reasons == (reason,)
            # Neither applies to a normal pair.
            legs = [leg("a", "0.2"), leg("b", "0.4")]
            legs[at] = replace(legs[at], **change)
            assert evaluate_card(card(*legs)).arm is Arm.EXPLOIT


# ── The slot split ──────────────────────────────────────────────────────────


def deck(exploit=0, wide=0, three=0, four=0):
    """Disjoint allowed cards of each kind, best first."""
    cards = []
    for kind, count, chances in (
        ("e", exploit, ("0.2", "0.4")),
        ("w", wide, ("0.2", "0.6")),
        ("t", three, CHANCES[3]),
        ("f", four, CHANCES[4]),
    ):
        for i in range(count):
            legs = [leg(f"{kind}{i:03}{j}", c) for j, c in enumerate(chances)]
            cards.append(card(*legs, score=D("0.9") - D(i) / 1000))
    return cards


def counts(result: Allocation):
    return [sum(slot.arm is arm for slot in result.slots) for arm in Arm]


@pytest.mark.parametrize(
    ("slots", "quota"),
    [(0, 0), (1, 0), (5, 0), (6, 0), (7, 1), (13, 1), (14, 2), (20, 3), (100, 15)],
)
def test_the_explore_share_rounds_down(slots, quota):
    assert explore_quota(slots) == quota
    result = allocate_slots(deck(100, 50, 50, 50), slots)
    assert (len(result.slots), result.unfilled) == (slots, 0)
    assert counts(result)[0] == slots - quota


def test_no_policy_can_explore_more_than_fifteen_percent():
    for share in ("0.1501", "0.20", "1"):
        with pytest.raises(ValueError, match="explore_share"):
            CardPolicy(explore_share=D(share))
        with pytest.raises(ValueError, match="explore_share"):
            replace(DEFAULT_POLICY, explore_share=D(share))
    # A smaller share is fine, down to none.
    cards = deck(30, 5, 5, 5)
    for share, explore in (("0.15", 3), ("0.10", 2), ("0", 0)):
        result = allocate_slots(cards, 20, CardPolicy(explore_share=D(share)))
        assert counts(result)[0] == 20 - explore and len(result.slots) == 20


def test_twenty_slots_split_seventeen_to_three_and_every_slot_is_tagged():
    result = allocate_slots(deck(30, 5, 5, 5), 20)
    tags = [(slot.arm.value, slot.tier.value) for slot in result.slots]
    assert tags == [("exploit", "2-way")] * 17 + [
        ("explore_wide_spread", "2-way"),
        ("explore_multiway", "3-way"),
        ("explore_wide_spread", "2-way"),
    ]
    assert len(exploit_pool(result.slots)) == 17
    assert len(exploit_pool(result.slots, include_explore=True)) == 20


def test_sets_of_five_reach_fifteen_percent_over_time():
    cards = deck(200, 40, 40, 40)
    shown, slots = set(), []
    for day in range(20):
        result = allocate_slots(cards, 5, prior_slots=day * 5, exposed=shown)
        assert len(result.slots) == 5
        for slot in result.slots:
            shown |= exposure_keys(slot.card)
        slots += result.slots
        explore = len(slots) - len(exploit_pool(slots))
        assert explore == explore_quota(len(slots))
    assert len({slot.card.key for slot in slots}) == 100
    kinds = [slot.tier.value for slot in slots if slot.arm is not Arm.EXPLOIT]
    assert [kinds.count(tier) for tier in ("2-way", "3-way", "4-way")] == [8, 4, 3]


def test_unused_explore_slots_go_to_exploit():
    assert counts(allocate_slots(deck(30), 20)) == [20, 0, 0]
    assert counts(allocate_slots(deck(30, four=1), 20)) == [19, 0, 1]


def test_a_shortage_of_exploit_cards_never_raises_the_explore_share():
    result = allocate_slots(deck(6, 9, 9, 9), 20)
    assert counts(result) == [6, 1, 0]
    assert result.unfilled == 13
    # With no exploit card at all there is nothing to compare explore against.
    assert allocate_slots(deck(0, 9, 9, 9), 20).slots == ()


def test_exploring_cannot_change_which_exploit_cards_win():
    exploit = deck(30)
    # Better scored explore cards that reuse the best exploit cards' markets.
    rivals = [
        card(exploit[i].legs[0], leg(f"rival{i}", "0.7"), score=1) for i in range(10)
    ]
    assert all(evaluate_card(c).arm is Arm.EXPLORE_WIDE_SPREAD for c in rivals)
    alone = [slot.card for slot in allocate_slots(exploit, 20).slots]
    mixed = allocate_slots(exploit + rivals + deck(wide=5), 20)
    kept = [slot.card for slot in exploit_pool(mixed.slots)]
    assert kept == alone[: len(kept)] and len(kept) == 17
    assert not {c.key for c in rivals} & {slot.card.key for slot in mixed.slots}


def test_larger_cards_rank_by_their_weakest_option_before_their_score():
    def three(name, weakest, score):
        legs = [leg(f"{name}{j}", c, quality=D(1)) for j, c in enumerate(CHANCES[3])]
        legs[1] = replace(legs[1], quality=D(weakest))
        return card(*legs, score=score)

    flashy, even = three("flashy", "0.35", 1), three("even", "0.7", "0.1")
    result = allocate_slots([flashy, even, *deck(6)], 7)
    assert result.slots[-1].card == even


def test_cards_already_shown_are_refused_by_market_story_or_subject():
    one = pair("0.2")
    for key in exposure_keys(one):
        for spelling in (key, key.upper()):
            verdict = evaluate_card(one, exposed=[spelling])
            assert verdict.reasons == (Reason.ALREADY_SHOWN,)
            assert allocate_slots([one], 1, exposed=[spelling]).slots == ()
    assert evaluate_card(one, exposed=["market:other"]).arm is Arm.EXPLOIT


def random_cards(rng, count):
    cards = []
    for _ in range(count):
        size = rng.choice([2, 2, 2, 3, 4])
        legs = [
            leg(
                f"r{rng.randrange(60)}",
                D(rng.randrange(1, 100)) / 100,
                quality=D(rng.randrange(20, 101)) / 100,
                unaided_prior=rng.choice([None, D(rng.randrange(101)) / 100]),
                entities=frozenset({f"person {rng.randrange(90)}"}),
                volume_24h=rng.choice([D(0), D(9), D(9), D(9), D(9)]),
            )
            for _ in range(size)
        ]
        cards.append(card(*legs, score=D(rng.randrange(101)) / 100))
    return cards


def test_random_slates_keep_every_promise_in_any_input_order():
    rng = random.Random(16373)
    explored = 0
    for _ in range(40):
        cards = random_cards(rng, rng.randrange(400))
        total, prior = rng.randrange(25), rng.randrange(40)
        result = allocate_slots(cards, total, prior_slots=prior)
        assert len(result.slots) + result.unfilled == total
        assert all(reasons for _, reasons in result.rejected)

        explore = len(result.slots) - len(exploit_pool(result.slots))
        explored += explore
        allowed = explore_quota(prior + len(result.slots)) - explore_quota(prior)
        assert explore <= allowed

        for a, b in combinations(result.slots, 2):
            assert exposure_keys(a.card).isdisjoint(exposure_keys(b.card))
        for slot in result.slots:
            chances = [one.probability for one in slot.card.legs]
            assert all(abs(a - b) >= MIN_GAP for a, b in combinations(chances, 2))
            assert all(one.volume_24h > 0 for one in slot.card.legs)
            assert slot.weakest_quality == min(one.quality for one in slot.card.legs)
            assert slot.weakest_quality >= D("0.3")
            spread = max(chances) - min(chances)
            if len(chances) > 2:
                assert slot.arm is Arm.EXPLORE_MULTIWAY
            elif slot.arm is Arm.EXPLOIT:
                assert spread <= D("0.30")
            else:
                assert D("0.31") <= spread <= D("0.55")

        alone = allocate_slots(
            [c for c in cards if evaluate_card(c).arm is Arm.EXPLOIT], total
        )
        kept = exploit_pool(result.slots)
        assert kept == alone.slots[: len(kept)]

        rng.shuffle(cards)
        turned = [replace(c, legs=c.legs[::-1]) for c in cards]
        for again in (cards, turned):
            other = allocate_slots(again, total, prior_slots=prior)
            assert [(s.card.key, s.arm) for s in other.slots] == [
                (s.card.key, s.arm) for s in result.slots
            ]
    assert explored > 30


# ── Inputs and isolation ────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("make", "error"),
    [
        (lambda: replace(leg("a", "0.2"), probability=0.2), TypeError),
        (lambda: leg("a", "1.01"), ValueError),
        (lambda: leg("a", "NaN"), ValueError),
        (lambda: leg("a", "0.2", quality=1), TypeError),
        (lambda: leg("a", "0.2", unaided_prior=D(-1)), ValueError),
        (lambda: leg("a", "0.2", volume_24h=5.0), TypeError),
        (lambda: leg("a", "0.2", entities="abc"), TypeError),
        (lambda: card(leg("a", "0.2"), score="Infinity"), ValueError),
        (lambda: CardPolicy(explore_share=D("1.5")), ValueError),
        (lambda: CardPolicy(explore_share=0.15), TypeError),
        (lambda: allocate_slots([], -1), ValueError),
        (lambda: allocate_slots([], True), ValueError),
        (lambda: allocate_slots([], 5, prior_slots=1.5), ValueError),
        (lambda: evaluate_card(pair("0.2"), exposed="market:a"), TypeError),
    ],
)
def test_malformed_inputs_fail_loudly(make, error):
    with pytest.raises(error):
        make()


def test_the_policy_reads_nothing_and_changes_nothing():
    tree = ast.parse(Path(policy_module.__file__).read_text())
    imported = {
        node.module if isinstance(node, ast.ImportFrom) else alias.name
        for node in ast.walk(tree)
        if isinstance(node, (ast.Import, ast.ImportFrom))
        for alias in node.names
    }
    assert imported == {
        "__future__",
        "collections.abc",
        "dataclasses",
        "decimal",
        "enum",
        "itertools",
        "app.utils.card_surfaces",
        "app.utils.exceptional_discover_cards",
    }
    cards = deck(10, 3, 3, 3)
    before = list(cards)
    first = allocate_slots(iter(cards), 20)
    assert cards == before and allocate_slots(cards, 20) == first


# ── Contrasting-fate pairs and series cap (#16373) ──────────────────────────


def test_contrasting_fate_same_subject_pair_is_allowed_in_both_pair_arms():
    for spread, arm in (("0.2", Arm.EXPLOIT), ("0.4", Arm.EXPLORE_WIDE_SPREAD)):
        high = Context(prec=60).add(D("0.2"), D(spread))
        a = leg(
            "a",
            "0.2",
            title="Will Acme launch its flagship product in 2027?",
            entities=frozenset({"Acme"}),
            predicate_family="product_launch",
        )
        b = leg(
            "b",
            high,
            title="Will Acme file for bankruptcy in 2027?",
            entities=frozenset({"acme"}),
            predicate_family="bankruptcy",
        )
        for order in ((a, b), (b, a)):
            verdict = evaluate_card(card(*order))
            assert verdict.arm is arm
            assert verdict.reasons == ()


def test_same_subject_pair_with_blank_or_matching_predicate_is_refused():
    for pred_a, pred_b in (("", ""), ("launch", ""), ("launch", "LAUNCH")):
        a = leg(
            "a",
            "0.2",
            title="Will Acme launch product Alpha?",
            entities=frozenset({"Acme"}),
            predicate_family=pred_a,
        )
        b = leg(
            "b",
            "0.4",
            title="Will Acme acquire Beta Corp?",
            entities=frozenset({"Acme"}),
            predicate_family=pred_b,
        )
        assert evaluate_card(card(a, b)).reasons == (Reason.SHARED_ENTITY,)


def test_monotone_deadline_and_strike_ladders_are_refused():
    # Explicit shared deadline_family blocks even with distinct predicate_family labels.
    a = leg(
        "a",
        "0.2",
        title="Will Acme launch before June 2027?",
        entities=frozenset({"Acme"}),
        predicate_family="early_launch",
        deadline_family="acme-launch-date",
    )
    b = leg(
        "b",
        "0.45",
        title="Will Acme launch before December 2027?",
        entities=frozenset({"Acme"}),
        predicate_family="late_launch",
        deadline_family="acme-launch-date",
    )
    assert evaluate_card(card(a, b)).reasons == (Reason.MONOTONE_DEADLINE,)
    assert allocate_slots([card(a, b)], 20).slots == ()

    # Title skeleton catches monotone deadlines/strikes even when deadline_family is blank.
    c = leg(
        "c",
        "0.2",
        title="Will Acme hit 120 stores in 2027?",
        entities=frozenset({"Acme"}),
        predicate_family="target_high",
    )
    d = leg(
        "d",
        "0.4",
        title="Will Acme hit 100 stores in 2027?",
        entities=frozenset({"Acme"}),
        predicate_family="target_low",
    )
    assert evaluate_card(card(c, d)).reasons == (Reason.MONOTONE_DEADLINE,)


def test_multiway_cards_and_cross_card_slates_still_forbid_shared_entities():
    a = leg(
        "a",
        "0.2",
        title="Will Acme launch its phone in 2027?",
        entities=frozenset({"Acme"}),
        predicate_family="launch",
    )
    b = leg(
        "b",
        "0.4",
        title="Will Acme go bankrupt in 2027?",
        entities=frozenset({"Acme"}),
        predicate_family="bankruptcy",
    )
    c = leg(
        "c",
        "0.6",
        title="Will Acme replace its CEO in 2027?",
        entities=frozenset({"Other"}),
        predicate_family="ceo_change",
    )
    assert evaluate_card(card(a, b, c)).reasons == (Reason.SHARED_ENTITY,)

    # Two separate contrasting-fate cards sharing Acme may not both enter one slate.
    e1 = card(a, b, score="0.9")
    e2 = card(
        leg(
            "d",
            "0.25",
            title="Will Acme win Design Award in 2027?",
            entities=frozenset({"Acme"}),
            predicate_family="award",
        ),
        leg(
            "e",
            "0.45",
            title="Will Acme be fined in 2027?",
            entities=frozenset({"Acme"}),
            predicate_family="fine",
        ),
        score="0.8",
    )
    result = allocate_slots([e1, e2], 2)
    assert len(result.slots) == 1
    assert result.slots[0].card == e1
    assert result.unfilled == 1


def test_lowering_explore_share_mid_series_never_exceeds_ceiling():
    cards = deck(50, 30, 30, 30)
    shown, prior_slots, prior_explore = set(), 0, 0
    for share in ("0.15", "0.15", "0.15", "0.15", "0.12"):
        result = allocate_slots(
            cards,
            5,
            CardPolicy(explore_share=D(share)),
            prior_slots=prior_slots,
            prior_explore_slots=prior_explore,
            exposed=shown,
        )
        assert len(result.slots) == 5
        prior_slots += len(result.slots)
        prior_explore += sum(s.arm is not Arm.EXPLOIT for s in result.slots)
        for slot in result.slots:
            shown |= exposure_keys(slot.card)
    assert (prior_slots, prior_explore) == (25, 3)

    # Conservative default when prior_explore_slots is omitted also pauses at 3/25.
    shown2 = set()
    total_explore = 0
    for step, share in enumerate(("0.15", "0.15", "0.15", "0.15", "0.12")):
        result = allocate_slots(
            cards,
            5,
            CardPolicy(explore_share=D(share)),
            prior_slots=step * 5,
            exposed=shown2,
        )
        total_explore += sum(s.arm is not Arm.EXPLOIT for s in result.slots)
        for slot in result.slots:
            shown2 |= exposure_keys(slot.card)
    assert total_explore == 3


def test_invalid_prior_explore_slots_fails_loudly():
    for bad in (-1, True, 1.5, 6):
        with pytest.raises(ValueError, match="prior_explore_slots"):
            allocate_slots([], 5, prior_slots=5, prior_explore_slots=bad)


def _fresh_card(prefix: str, idx: int, probs: tuple[str, ...]) -> CardCandidate:
    legs = [
        leg(
            f"{prefix}-{idx}-{j}",
            p,
            quality=D("0.80"),
            volume_24h=D(500),
            story_key=f"story-{prefix}-{idx}-{j}",
            entities=frozenset({f"entity-{prefix}-{idx}-{j}"}),
            unaided_prior=D("0.50"),
        )
        for j, p in enumerate(probs)
    ]
    return card(*legs, score="0.50")


def _mixed_supply(prefix: str, count: int = 7) -> list[CardCandidate]:
    regular = [_fresh_card(f"{prefix}-reg", i, ("0.30", "0.50")) for i in range(count)]
    wide = [_fresh_card(f"{prefix}-wide", i, ("0.20", "0.60")) for i in range(count)]
    three = [
        _fresh_card(f"{prefix}-3w", i, ("0.20", "0.35", "0.50")) for i in range(count)
    ]
    four = [
        _fresh_card(f"{prefix}-4w", i, ("0.20", "0.35", "0.50", "0.65"))
        for i in range(count)
    ]
    return regular + wide + three + four


def test_supply_drought_never_exceeds_batch_size_or_banks_exploration():
    # Exact Checker/Coordinator repro: 8 x 5 regular-only calls (40 prior, 0 explore),
    # then request 5 cards from mixed supply in both input orders.
    for reversed_order in (False, True):
        shown: set[str] = set()
        prior_slots = 0
        prior_explore = 0
        for batch in range(8):
            reg_only = [_fresh_card(f"drought-{batch}", i, ("0.30", "0.50")) for i in range(7)]
            if reversed_order:
                reg_only.reverse()
            result = allocate_slots(
                reg_only,
                5,
                prior_slots=prior_slots,
                prior_explore_slots=prior_explore,
                exposed=shown,
            )
            assert len(result.slots) == 5
            assert result.unfilled == 0
            assert all(s.arm is Arm.EXPLOIT for s in result.slots)
            prior_slots += len(result.slots)
            for s in result.slots:
                shown |= exposure_keys(s.card)
        assert (prior_slots, prior_explore) == (40, 0)

        mixed = _mixed_supply("after-drought", 7)
        if reversed_order:
            mixed.reverse()
        next_batch = allocate_slots(
            mixed,
            5,
            prior_slots=prior_slots,
            prior_explore_slots=prior_explore,
            exposed=shown,
        )
        assert len(next_batch.slots) == 5
        assert next_batch.unfilled == 0
        explore_picked = sum(s.arm is not Arm.EXPLOIT for s in next_batch.slots)
        assert explore_picked <= explore_quota(45) - explore_quota(40)

    # Exact 1-slot repro: 20 prior regular slots, 0 explore, request 1 card.
    one_slot = allocate_slots(
        _mixed_supply("one-slot", 7),
        1,
        prior_slots=20,
        prior_explore_slots=0,
    )
    assert len(one_slot.slots) == 1
    assert one_slot.unfilled == 0
    assert sum(s.arm is not Arm.EXPLOIT for s in one_slot.slots) <= (
        explore_quota(21) - explore_quota(20)
    )


def test_132_transition_matrix_never_overfills_or_banks_exploration():
    # Checker's 132-transition matrix: prior 0..50 step 5, request 1/5/10,
    # mixed or explore-only supply, forward and reversed orders.
    transitions = 0
    for prior_slots in range(0, 55, 5):
        for total_slots in (1, 5, 10):
            for explore_only in (False, True):
                mixed = _mixed_supply(f"m-{prior_slots}-{total_slots}-{int(explore_only)}", 7)
                if explore_only:
                    mixed = [c for c in mixed if len(c.legs) > 2 or abs(c.legs[1].probability - c.legs[0].probability) > D("0.30")]
                for reversed_order in (False, True):
                    deck_in = list(reversed(mixed)) if reversed_order else list(mixed)
                    result = allocate_slots(
                        deck_in,
                        total_slots,
                        prior_slots=prior_slots,
                        prior_explore_slots=0,
                    )
                    transitions += 1
                    assert len(result.slots) <= total_slots
                    assert result.unfilled == total_slots - len(result.slots) >= 0
                    explore_picked = sum(s.arm is not Arm.EXPLOIT for s in result.slots)
                    window_cap = explore_quota(prior_slots + len(result.slots)) - explore_quota(prior_slots)
                    series_cap = explore_quota(prior_slots + len(result.slots))
                    assert explore_picked <= min(len(result.slots), window_cap, series_cap)
    assert transitions == 132
