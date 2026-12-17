"""Tests for the claim-based Daily clue check (#15847, #15676).

Ensures the check verifies what a clue claims (numbers, dates, names, units,
ranking/qualifier words, and explicit biographical roles) rather than matching
every ordinary English word verbatim, with invented bidirectional clues.
"""

from __future__ import annotations

from datetime import timedelta

from app.utils.guess_daily_writer import validate_written_card
from tests.test_guess_daily_writer_14482 import _detail_for
from tests.test_guess_daily_writer_683a import _past_now


def _invented_market(
    market_id: int,
    *,
    name: str,
    description: str,
    rules: str = "",
    facts: list[str] | None = None,
    resolution_date: str = "2025-12-31T23:59:00+00:00",
) -> dict:
    now = _past_now()
    detail = _detail_for(
        market_id,
        [("Yes", 0.62), ("No", 0.38)],
        stamp=(now - timedelta(hours=1)).isoformat(),
        name=name,
        resolution_date=resolution_date,
    )
    detail["description"] = description
    if rules:
        detail["rules"] = rules
    if facts is not None:
        detail["facts"] = list(facts)
    return detail


def _validate_context(
    detail: dict,
    context: str,
    *,
    market_id: int = 991001,
    prompt: str,
) -> tuple[bool, list[str]]:
    now = _past_now()
    reasons: list[str] = []
    ok = validate_written_card(
        {
            "kind": "side",
            "topic": "Odd stuff",
            "emoji": "🏛️",
            "extras": ["📋", "⏳"],
            "prompt": prompt,
            "short": prompt[:60],
            "context": context,
            "source": {"market_id": market_id, "outcome_name": "Yes"},
        },
        expected_step="easy",
        market_details={market_id: detail},
        reference_time=now,
        day_seed="2025-06-16",
        played_fps=set(),
        reasons_out=reasons,
    )
    return ok, reasons


def test_paraphrased_clue_without_new_claims_passes_while_every_word_does_not_block():
    detail = _invented_market(
        991001,
        name="Will Pinebrook Rail merge with Cedar Transit before December 31, 2025?",
        description="Resolves Yes if federal transport authorities grant antitrust clearance by Dec 31, 2025.",
        rules="A signed completion certificate is required once regulators sign off.",
    )
    prompt = "Pinebrook Rail merges with Cedar Transit before December 31, 2025"
    passing_paraphrases = (
        "Approval happens once regulators clear the transaction ahead of December 31, 2025.",
        "Regulators review the transaction and issue paperwork before closing.",
        "Pinebrook Rail needs formal permission before the December 2025 cutoff.",
    )
    for line in passing_paraphrases:
        ok, reasons = _validate_context(detail, line, prompt=prompt)
        assert ok is True, (line, reasons)
        assert "context_ungrounded_fact" not in reasons


def test_clue_check_tests_all_five_claim_classes_bidirectionally():
    detail = _invented_market(
        991002,
        name="Does Station K9 reach 95°F on July 4, 2025?",
        description="National Weather Panel log at Station K9 using the midday gauge.",
        rules="Maximum reading must exceed 95°F in the July 4, 2025 bulletin.",
        facts=[
            "June 1, 2025 gauge bulletin logged 89°F and 34% humidity.",
            "Harbor Bureau confirms two consecutive calm summers never altered the gauge rule.",
        ],
    )
    prompt = "Station K9 reaches 95°F on July 4, 2025"

    supported_clues = (
        # Numbers & units equivalence (95°F -> 95 degrees Fahrenheit; 34% -> 34 percent; 2 -> two)
        "Station K9 logged 89 degrees Fahrenheit on June 1, 2025 ahead of the July 4, 2025 bulletin.",
        "Harbor Bureau logged 89°F and 34 percent humidity on June 1, 2025 under the gauge rule.",
        "Station K9 logged 89°F on June 1, 2025. Harbor Bureau notes two summers used this gauge setup.",
        # Ordinary sentence-start noun & verbs not present verbatim in corpus
        "Station K9 logged 89°F on June 1, 2025. Forecasters check midday logs before Harbor Bureau publishes the figure.",
    )
    for line in supported_clues:
        ok, reasons = _validate_context(detail, line, market_id=991002, prompt=prompt)
        assert ok is True, (line, reasons)

    unsupported_claims = (
        # Number claims
        ("Reaches 98 degrees Fahrenheit on July 4, 2025.", "98"),
        ("Seven stations confirm the reading on July 4, 2025.", "seven"),
        ("Reaches the 2nd threshold before sunset.", "2nd"),
        ("Station K9 records one vote on the bulletin.", "one"),
        # Date claims
        ("Follows the 2022 bulletin at Station K9.", "2022"),
        ("Scheduled for August 4, 2025 at Station K9.", "August"),
        ("Scheduled for July 10, 2025 at Station K9.", "July 10, 2025"),
        # Name claims
        ("Verified by Elena Vance at Station K9.", "Elena"),
        ("Reviewed in Brussels under the July 4, 2025 bulletin.", "Brussels"),
        ("Published by NOAA under the July 4, 2025 bulletin.", "NOAA"),
        # Unit claims
        ("Measured at 95 degrees Celsius on July 4, 2025.", "celsius"),
        ("Must hold for two weeks to clear.", "weeks"),
        ("Wins by two votes on the panel.", "votes"),
        ("Runs for three years under the bulletin.", "years"),
        # Ranking / superlative / quantifier / negation claims
        ("Marks the first reading above 95 degrees Fahrenheit.", "first"),
        ("Sets a new station record in July 2025.", "record"),
        ("Draws the most observers at Station K9 in July 2025.", "most"),
        ("Sets the highest mark on the midday gauge.", "highest"),
        ("Holds an all-time streak at Station K9.", "all-time"),
        ("Station K9 did not clear 95 degrees Fahrenheit.", "not"),
    )
    for line, expected_gap in unsupported_claims:
        ok, reasons = _validate_context(detail, line, market_id=991002, prompt=prompt)
        assert ok is False, (line, expected_gap, reasons)
        assert "context_ungrounded_fact" in reasons, (line, reasons)


def test_roast_placeholders_and_supported_paraphrase_keep_passing():
    now = _past_now()
    detail = _invented_market(
        991003,
        name="Will Harbor Arena host the 2025 Northbay Cup?",
        description="Committee votes by December 31, 2025.",
    )
    reasons: list[str] = []
    ok = validate_written_card(
        {
            "kind": "chance",
            "topic": "Odd stuff",
            "emoji": "🏟️",
            "extras": ["🏆", "📈"],
            "prompt": "Harbor Arena hosts the 2025 Northbay Cup",
            "short": "Harbor Arena hosts Northbay Cup",
            "context": "Inspectors weigh the bid ahead of December 31, 2025.",
            "source": {"market_id": 991003, "outcome_name": "Yes"},
            "roastHigh": "{n} said {g}% on Harbor Arena. Bold wager on the venue.",
            "roastLow": "{n} said {g}% on Harbor Arena. Skeptical read on the bid.",
        },
        expected_step="hard",
        market_details={991003: detail},
        reference_time=now,
        day_seed="2025-06-16",
        played_fps=set(),
        reasons_out=reasons,
    )
    assert ok is True, reasons


def test_reviewer2_team_name_contradiction_result_and_ordinary_limiters():
    detail_team = _invented_market(
        991004,
        name="Will the Tavora Owls win the 2026 Harbor Shield?",
        description=(
            "The Tavora Owls lost the 2024 final. "
            "Single game decides the trophy with no replay. "
            "Some bids clear committee review under the format rules."
        ),
    )

    # 1. Named non-market player/venue entity without evidence must refuse.
    for bad_context in (
        "Milo Owls fans expect a full Pinecrest Field.",
        "Kestrel leads the Owls ahead of finals.",
        # 2. Contradictory result against market facts must refuse (including synonyms).
        "The Owls won the 2024 final.",
        "The Owls took the 2024 final.",
        "The Owls edged the Hawks in the 2024 final.",
        "The Owls triumphed in the 2024 final.",
        "The Owls captured the 2024 final.",
        "The Owls fell in the 2024 semi-finals.",
        "The Owls secured the 2024 final.",
        "The Owls grabbed the 2024 final.",
        "The Owls were crowned in 2024.",
        # 3. Completed outcome assertion on open target must refuse (listed verbs & phrased outcomes).
        "The Owls won the 2026 Harbor Shield on December 20, 2025.",
        "The Owls lifted the 2026 Harbor Shield on December 20, 2025.",
        "The Owls are already champions.",
        "The 2026 Harbor Shield title went to the Owls.",
    ):
        ok, reasons = _validate_context(
            detail_team,
            bad_context,
            market_id=991004,
            prompt="Tavora Owls win the 2026 Harbor Shield",
        )
        assert ok is False, bad_context
        assert reasons, bad_context

    # 4. Ordinary prose words ("only", "every", "second", "not", "one") must pass
    # when they do not state an unsupported quantity, rank, record, or negation.
    for ok_context in (
        "It can't go to a replay: one game decides it.",
        "Not every bid clears committee review.",
        "Not every final needs extra time.",
        "Second chances carry this format forward.",
        "Only one team emerges each fall.",
    ):
        ok, reasons = _validate_context(
            detail_team,
            ok_context,
            market_id=991004,
            prompt="Tavora Owls win the 2026 Harbor Shield",
        )
        assert ok is True, (ok_context, reasons)

    # Still refuse genuine unsupported limiters / negations / ranks.
    for bad_limiter in (
        "The Owls did not lose the 2024 final.",
        "Not 3 games decide the trophy.",
        "The Owls finished in second place last year.",
    ):
        ok, reasons = _validate_context(
            detail_team,
            bad_limiter,
            market_id=991004,
            prompt="Tavora Owls win the 2026 Harbor Shield",
        )
        assert ok is False, bad_limiter


def test_call409_v2_13_short_names_restated_units_and_ordinary_rewordings():
    detail_units_and_names = _invented_market(
        991005,
        name="Does the National Weather Service confirm 25 bps cuts or $5M in United States aid?",
        description=(
            "Single decision without a tiebreaker: 10 miles per hour wind reading at 80F in District of Columbia. "
            "Must post a 2nd consecutive gain with no replay."
        ),
        rules="Settled on National Weather Service midday logs; 12 months count toward the 100% window.",
    )
    prompt = "National Weather Service logs District of Columbia reading"
    for valid_clue in (
        # Short names / acronyms / geographic aliases expanded from market text
        "The NWS tracks the United States bulletin in DC.",
        "The U.S. reading in D.C. confirms what National Weather Service logged.",
        # Restated units (bps <-> basis points, mph <-> miles per hour, 80F <-> degrees Fahrenheit, $5M <-> 5 million dollars)
        "Moves by 25 basis points after the 80 degrees Fahrenheit wind threshold at 10 mph.",
        "Needs 5 million dollars under the 100 percent window rule over a dozen months.",
        # Ordinary rewordings (consecutive <-> straight, no replay <-> without replay)
        "A 2nd straight gain settles the rule without a replay; agencies monitor the next bulletin.",
        # Generic non-name capitalized labels after punctuation / generic all-caps abbreviations
        "Rule note: Regular PM readings on TV use the Q1 log.",
    ):
        ok, reasons = _validate_context(
            detail_units_and_names,
            valid_clue,
            market_id=991005,
            prompt=prompt,
        )
        assert ok is True, (valid_clue, reasons)

    # Invented units / entities / wrong numbers / ungrounded unit nouns must still be rejected.
    for invalid_clue in (
        "Measured at 80 degrees Celsius in DC.",
        "Verified by NASA in DC.",
        "Must hold 9 million dollars to settle.",
        "Agencies held the record for centuries.",
        "The agency paused updates for weeks in DC.",
        "Scorers tally touchdowns across DC.",
    ):
        ok, reasons = _validate_context(
            detail_units_and_names,
            invalid_clue,
            market_id=991005,
            prompt=prompt,
        )
        assert ok is False, (invalid_clue, reasons)
        assert "context_ungrounded_fact" in reasons, (invalid_clue, reasons)

    # Conditional/present pre-outcome rule phrasing passes while past completed claims refuse.
    detail_trophy = _invented_market(
        991006,
        name="Will Cedar Rovers take the 2026 Harbor Trophy?",
        description="Cedar Rovers earn the trophy by finishing ahead of the field.",
    )
    ok_rule, reasons_rule = _validate_context(
        detail_trophy,
        "Taking the cup requires clearing the semifinal; losing the final ends the run.",
        market_id=991006,
        prompt="Cedar Rovers take the 2026 Harbor Trophy",
    )
    assert ok_rule is True, reasons_rule

    bad_past, reasons_past = _validate_context(
        detail_trophy,
        "Cedar Rovers took the 2026 Harbor Trophy.",
        market_id=991006,
        prompt="Cedar Rovers take the 2026 Harbor Trophy",
    )
    assert bad_past is False
    assert "context_ungrounded_fact" in reasons_past


def test_call409_v2_13_contractions_hypotheticals_examples_and_ordinary_idioms():
    detail = _invented_market(
        991007,
        name="Northland Metro Weekly Top 10 List: 2027",
        description="Northland Metro ranks entries from 1 to 10 across 100 listed venues in Canada.",
        rules="Paid public riders count toward the weekly chart using official Canadian Pro Basketball logs.",
    )
    prompt = "Northland Metro makes the 2027 Canadian weekly top 10 before Apex Union does"
    for valid_clue in (
        # Contractions like "won't" and sentence-start "They're" / imperatives / gerunds must not trip result/entity checks.
        "An exhibition match won't do. Only two entries compete in this race; they're ranked after week one.",
        "Use Northland Metro's public table; even 11th place would leave the venue on the outside.",
        "Look for a team notice: a second tie rules both out before the first day of qualifiers.",
        "Two winners sharing the award would leave this pick short. A trial could beat the cutoff.",
        "Counting the official record of the chart matters; billing at the top of the poster does not.",
    ):
        ok, reasons = _validate_context(
            detail,
            valid_clue,
            market_id=991007,
            prompt=prompt,
        )
        assert ok is True, (valid_clue, reasons)

    # Alphanumeric entity tokens like Z9K stay intact, and hyphenated entity compounds like NBA-approved pass.
    detail_model = _invented_market(
        991008,
        name="Does Crest Motors ship the Falcon Z9K in Pro Basketball arenas?",
        description="Crest Motors tests the Falcon Z9K under NBA rules.",
    )
    ok_model, reasons_model = _validate_context(
        detail_model,
        "Ownership requires a formal NBA-approved rollout of the Falcon Z9K.",
        market_id=991008,
        prompt="Crest Motors ships Falcon Z9K for NBA arenas",
    )
    assert ok_model is True, reasons_model

    # Genuine ungrounded past facts and external dates still refuse cleanly,
    # and lowercase "us" / "half" must not ground "American" or "majority".
    for invalid_clue in (
        "Northland Metro won four trophies in 2024.",
        "Rankings exclude venues added after August 14, 2026.",
    ):
        ok, reasons = _validate_context(
            detail,
            invalid_clue,
            market_id=991007,
            prompt=prompt,
        )
        assert ok is False, (invalid_clue, reasons)
        assert "context_ungrounded_fact" in reasons, (invalid_clue, reasons)

    detail_narrow = _invented_market(
        991009,
        name="Does Apex Union reach the threshold before November 2027?",
        description="Half of committee seats verify the threshold by November 2027.",
        rules="Contact us before November 2027 for official committee filings.",
    )
    for bad_alias in (
        "Committee filings follow American rules.",
        "Apex Union holds a majority of seats.",
    ):
        ok, reasons = _validate_context(
            detail_narrow,
            bad_alias,
            market_id=991009,
            prompt="Apex Union reaches the committee threshold",
        )
        assert ok is False, (bad_alias, reasons)
        assert "context_ungrounded_fact" in reasons, (bad_alias, reasons)


