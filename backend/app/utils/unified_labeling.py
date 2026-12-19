"""Unified phone-first labeling catalog for 506: A (#11996).

Reuses the existing ``ranking_grades`` table without new schema or auth changes:
- Three question kinds only:
  1. ``claim_truth``   (``true`` / ``false`` / ``cant_tell``) -> ``label_claim``
  2. ``compare_pair``  (``a`` / ``tie`` / ``b``)              -> ``label_compare``
  3. ``keep_fix_drop`` (``keep`` / ``fix`` / ``drop``)        -> ``label_triage``
- Five worked examples per batch before the first real item.
- Every batch mixes real cards with planted-mistake and known-clean checks via
  ``app.utils.label_batch_mixing`` so catch rate and false-alarm rate can be
  measured without ever revealing check status to the labeler client.
"""

from __future__ import annotations

from datetime import datetime
import json
from pathlib import Path
from typing import Any, Mapping, Sequence

from app.utils.daily_label_set import (
    filter_batch_spec_by_categories,
    is_placeholder_card_text as is_placeholder_card_text,
    item_lacks_card_words as item_lacks_card_words,
    item_matches_allowed_categories,
    mix_spec_items,
)
from app.utils.outside_test_set import (
    BATCH_OUTSIDE_TEST_100,
    KEEP_FIX_DROP_CHOICES,
    KEEP_FIX_DROP_INSTRUCTIONS,
    SURFACE_LABEL_OUTSIDE_100,
    build_outside_100_batch_spec,
    choices_for_kind,
    decode_outside_grade,
    encode_outside_grade,
    mix_outside_100_items,
)
from app.utils.label_batch_mixing import (
    compute_check_score,
    compute_peer_agreement,
    evaluate_single_check_answer as evaluate_single_check_answer,
    fold_great_answer,
    is_signed_in_grader,
    score_labeler_checks,
    separate_market_repeats,
    strip_check_answers,
)

SURFACE_LABEL_CLAIM = "label_claim"
SURFACE_LABEL_COMPARE = "label_compare"
SURFACE_LABEL_TRIAGE = "label_triage"

LABEL_SURFACES: tuple[str, ...] = (
    SURFACE_LABEL_CLAIM,
    SURFACE_LABEL_COMPARE,
    SURFACE_LABEL_TRIAGE,
    SURFACE_LABEL_OUTSIDE_100,
)

# Lossless 1-to-1 bijections onto RankingGrade.grade CHECK constraint
# ('shareable', 'interesting', 'neither') so existing storage accepts all three
# 506: A question kinds without a database migration (#11996 Done when #1/#3).
_CLAIM_TO_DB: dict[str, str] = {
    "true": "shareable",
    "cant_tell": "interesting",
    "false": "neither",
}
_COMPARE_TO_DB: dict[str, str] = {
    "a": "shareable",
    "tie": "interesting",
    "b": "neither",
}
_TRIAGE_TO_DB: dict[str, str] = {
    "great": "great",
    "keep": "shareable",
    "fix": "interesting",
    "drop": "neither",
    "dull": "dull",
}
_DISCOVER_SINGLE_TO_DB: dict[str, str] = {
    "shareable": "shareable",
    "interesting": "interesting",
    "neither": "neither",
}

DB_TO_CLAIM_ANSWER: dict[str, str] = {v: k for k, v in _CLAIM_TO_DB.items()}
DB_TO_COMPARE_ANSWER: dict[str, str] = {v: k for k, v in _COMPARE_TO_DB.items()}
DB_TO_TRIAGE_ANSWER: dict[str, str] = {v: k for k, v in _TRIAGE_TO_DB.items()}
DB_TO_DISCOVER_SINGLE_ANSWER: dict[str, str] = {v: k for k, v in _DISCOVER_SINGLE_TO_DB.items()}

SURFACE_TO_DB_MAP: dict[str, dict[str, str]] = {
    SURFACE_LABEL_CLAIM: _CLAIM_TO_DB,
    SURFACE_LABEL_COMPARE: _COMPARE_TO_DB,
    SURFACE_LABEL_TRIAGE: _TRIAGE_TO_DB,
    SURFACE_LABEL_OUTSIDE_100: _DISCOVER_SINGLE_TO_DB,
}

SURFACE_FROM_DB_MAP: dict[str, dict[str, str]] = {
    SURFACE_LABEL_CLAIM: DB_TO_CLAIM_ANSWER,
    SURFACE_LABEL_COMPARE: DB_TO_COMPARE_ANSWER,
    SURFACE_LABEL_TRIAGE: DB_TO_TRIAGE_ANSWER,
    SURFACE_LABEL_OUTSIDE_100: DB_TO_DISCOVER_SINGLE_ANSWER,
}

DEFAULT_BATCH_ID = "label-claim-v1"


def encode_label_grade(
    surface: str,
    answer: str,
    *,
    item_kind: str | None = None,
) -> str | None:
    """Map domain `answer` (per `item_kind` for mixed decks) onto `ranking_grades.grade`."""
    if surface == SURFACE_LABEL_OUTSIDE_100 and item_kind:
        return encode_outside_grade(item_kind, answer)
    return SURFACE_TO_DB_MAP.get(surface, {}).get(answer.strip().lower())


def decode_label_grade(
    surface: str,
    raw_grade: str,
    *,
    item_kind: str | None = None,
) -> str:
    """Map stored ``ranking_grades.grade`` back to its domain answer."""
    if surface == SURFACE_LABEL_OUTSIDE_100 and item_kind:
        return decode_outside_grade(item_kind, raw_grade)
    return SURFACE_FROM_DB_MAP.get(surface, {}).get(raw_grade, raw_grade)


def _claim_card(
    *,
    item_key: str,
    market_id: int,
    title: str,
    category: str,
    date_line: str,
    outcomes: list[str],
    rules_note: str,
    claim_text: str,
    what_to_check: list[str],
    source: str = "",
    **extra: Any,
) -> dict[str, Any]:
    return {
        "item_key": item_key,
        "kind": "claim_truth",
        "market_id": market_id,
        "prompt": "Is this summary claim true, false, or can't you tell from the card?",
        "card": {
            "market_id": market_id,
            "title": title,
            "source": source,
            "category": category,
            "date_line": date_line,
            "outcomes": outcomes,
            "rules_note": rules_note,
            "claim_text": claim_text,
            "what_to_check": what_to_check,
        },
        **extra,
    }


def _reader_card_row(
    label: str,
    percent: int | None = None,
    *,
    display_value: str | None = None,
) -> dict[str, Any]:
    return {
        "label": label,
        "percent": percent,
        "display_value": display_value,
    }


def _reader_card_side(
    *,
    label: str,
    category: str,
    eyebrow_date: str,
    title: str,
    preview_rows: list[dict[str, Any]],
    headline: str | None = None,
    layout: str = "rows",
    footer_note: str | None = None,
) -> dict[str, Any]:
    return {
        "label": label,
        "category": category,
        "eyebrow_date": eyebrow_date,
        "title": title,
        "headline": headline,
        "layout": layout,
        "preview_rows": preview_rows,
        "footer_note": footer_note,
        "subtitle": "",
        "bullets": [],
    }


def _compare_card(
    *,
    item_key: str,
    prompt: str,
    card_a: dict[str, Any],
    card_b: dict[str, Any],
    what_to_check: list[str],
    context_line: str = "",
    **extra: Any,
) -> dict[str, Any]:
    return {
        "item_key": item_key,
        "kind": "compare_pair",
        "prompt": prompt,
        "card": {
            "context_line": context_line,
            "card_a": card_a,
            "card_b": card_b,
            "what_to_check": what_to_check,
        },
        **extra,
    }


def _triage_card(
    *,
    item_key: str,
    title: str,
    headline: str | None,
    category: str,
    date_line: str,
    layout: str,
    preview_rows: list[dict[str, Any]],
    what_to_check: list[str],
    probability_text: str | None = None,
    outcomes: list[str] | None = None,
    footer_note: str | None = None,
    source: str = "",
    issue_context: str = "",
    **extra: Any,
) -> dict[str, Any]:
    return {
        "item_key": item_key,
        "kind": "keep_fix_drop",
        "prompt": "Great, keep, fix, dull, or drop this card?",
        "card": {
            "title": title,
            "headline": headline,
            "source": source,
            "category": category,
            "date_line": date_line,
            "layout": layout,
            "preview_rows": preview_rows,
            "footer_note": footer_note,
            "probability_text": probability_text,
            "outcomes": outcomes if outcomes is not None else [r["label"] for r in preview_rows],
            "issue_context": issue_context,
            "what_to_check": what_to_check,
        },
        **extra,
    }


_CLAIM_EXAMPLES: tuple[dict[str, Any], ...] = (
    _claim_card(
        item_key="ex_claim_1",
        market_id=72770923,
        title="Amazon (AMZN) closes above ___ on November 30?",
        category="Economics",
        date_line="Resolves Nov 30, 2026",
        outcomes=["$240", "$245", "$250", "$255"],
        rules_note="Single-day stock close threshold market for Amazon (AMZN).",
        claim_text="This market is about a single US company on one named day (Nov 30, 2026) and belongs under US.",
        what_to_check=[
            "Check if the title names one US company and one specific date."
        ],
        correct_answer="true",
        rule_tip="A single US company's own price or stock close goes under US, not Global.",
        explanation="True. Amazon (AMZN) is named directly in the title, Nov 30 is one specific day, and US companies' own metrics stay under US.",
    ),
    _claim_card(
        item_key="ex_claim_2",
        market_id=70885527,
        title="Senators vs. Predators",
        category="Hockey",
        date_line="Scheduled start Nov 30, 2026",
        outcomes=["Senators", "Predators"],
        rules_note="NHL regular-season matchup between Ottawa Senators and Nashville Predators.",
        claim_text="Because Ottawa is a Canadian team, this NHL game belongs under Global instead of US.",
        what_to_check=[
            "Check whether an NHL matchup stays under US even when a Canadian team plays."
        ],
        correct_answer="false",
        rule_tip="NHL, NBA, MLB, NFL, and US college games go under US even when a Canadian team plays.",
        explanation="False. Both teams belong to the NHL, so the game stays under US even though the Senators are based in Canada.",
    ),
    _claim_card(
        item_key="ex_claim_3",
        market_id=52755572,
        title="Ferrari total car shipments in 2026",
        category="Economics",
        date_line="Listing closes Jan 31, 2028",
        outcomes=["Above 13,000", "Above 13,100", "Above 13,200"],
        rules_note="Measures Ferrari global vehicle shipments across calendar year 2026.",
        claim_text="This market happens on one specific event day (Jan 31, 2028) and covers only Italy.",
        what_to_check=[
            "Check whether Jan 31, 2028 is the real event day or just when the listing closes, and whether total shipments cover only Italy."
        ],
        correct_answer="false",
        rule_tip="'In 2026' spans the full year (no single day), and worldwide company totals go under Global.",
        explanation="False on both counts: 'in 2026' is a whole-year window rather than a single day, and total Ferrari shipments are Global.",
    ),
    _claim_card(
        item_key="ex_claim_4",
        market_id=58495125,
        title="Oscars 2027: Best Supporting Actor Winner",
        category="Entertainment",
        date_line="Ceremony date not shown on card (listing ends Jul 1, 2027)",
        outcomes=["Andrew Garfield", "Paul Giamatti", "John Leguizamo", "Sam Rockwell"],
        rules_note="No ceremony calendar date is printed in the market description.",
        claim_text="The ceremony happens on March 7, 2027.",
        what_to_check=[
            "Check only what is printed on the card to see if March 7, 2027 appears anywhere."
        ],
        correct_answer="cant_tell",
        rule_tip="Never guess or search outside the card. If the date is missing, choose Can't tell.",
        explanation="Can't tell. The card only prints when the market listing ends (Jul 1, 2027) and never states the ceremony day.",
    ),
    _claim_card(
        item_key="ex_claim_5",
        market_id=72559511,
        title="Highest temperature in Denver on November 28?",
        category="Weather",
        date_line="Event day Nov 28, 2026",
        outcomes=["60°F or higher", "58-59°F", "56-57°F", "54-55°F"],
        rules_note="Official daily high temperature reading in Denver on Nov 28.",
        claim_text="Denver is a place rather than a named person/company, so this Local card happens on Nov 28, 2026.",
        what_to_check=[
            "Check if Denver is a city and Nov 28, 2026 is stated right in the title."
        ],
        correct_answer="true",
        rule_tip="Cities belong under Local, not named people or companies.",
        explanation="True. The event happens on the named day (Nov 28, 2026) and Denver is a city location (Local).",
    ),
)

_CLAIM_REAL_ITEMS: tuple[dict[str, Any], ...] = (
    _claim_card(
        item_key="claim:63119270",
        market_id=63119270,
        title="Will the San Jose Sharks make the 2026-27 NHL Playoffs?",
        category="Hockey",
        date_line="Season resolves by Apr 16, 2027",
        outcomes=["Yes", "No"],
        rules_note="NHL season playoff qualification for the San Jose Sharks.",
        claim_text="The San Jose Sharks are named in the title, and this spans multiple games across the season rather than one day.",
        what_to_check=["Check if the Sharks are named and whether making the playoffs spans the season."],
    ),
    _claim_card(
        item_key="claim:13791886",
        market_id=13791886,
        title="Will Trump meet with Kim Jong Un in 2026?",
        category="Politics",
        date_line="Deadline window through Dec 31, 2026",
        outcomes=["Yes", "No"],
        rules_note="Resolves Yes if Donald Trump and Kim Jong Un meet at any point during 2026.",
        claim_text="Because the meeting could happen on any day in 2026, there is no single event day and the scope is Global.",
        what_to_check=["Check if a meeting any time in 2026 has no single day and involves two countries."],
    ),
    _claim_card(
        item_key="claim:56722496",
        market_id=56722496,
        title="Pro Football: Cowboys vs. Commanders Season Series Winner",
        category="Football",
        date_line="Season resolves Jan 12, 2027",
        outcomes=["Cowboys", "Tie", "Commanders"],
        rules_note="Regular-season head-to-head series between Dallas Cowboys and Washington Commanders.",
        claim_text="Both teams (Cowboys and Commanders) should be tagged, covering a multi-game US NFL series.",
        what_to_check=["Check if both teams are named and whether a season series covers more than one game."],
    ),
    _claim_card(
        item_key="claim:60629708",
        market_id=60629708,
        title="New Zealand Prime Minister after the election?",
        category="Politics",
        date_line="Listing ends Nov 7, 2027 (election day not stated on card)",
        outcomes=["Christopher Luxon", "Chris Hipkins", "Chlöe Swarbrick", "David Seymour"],
        rules_note="Card does not list the confirmed election calendar date.",
        claim_text="The exact date voters go to the polls is already printed on this card as November 7, 2027.",
        what_to_check=["Check if Nov 7, 2027 is stated as election day or only when the listing ends."],
    ),
    _claim_card(
        item_key="claim:67356149",
        market_id=67356149,
        title="Will the 5-year Treasury yield hit 5.00% before 2027?",
        category="Economics",
        date_line="Window ends Jan 1, 2027",
        outcomes=["Yes", "No"],
        rules_note="US 5-year Treasury yield benchmark reaching 5.00% or higher at any time before 2027.",
        claim_text="This covers a US benchmark rate with a 'before 2027' window rather than a single fixed day.",
        what_to_check=["Check if 'before 2027' is a time window rather than one fixed day for a US rate."],
    ),
    _claim_card(
        item_key="claim:71196163",
        market_id=71196163,
        title="Eurovision 2027: Public Vote Winner",
        category="Entertainment",
        date_line="Grand Final May 16, 2027",
        outcomes=["Israel", "Ukraine", "Romania", "France"],
        rules_note="Televote winner of the 2027 Eurovision Song Contest.",
        claim_text="This is a multi-country competition so its scope is Global (international), not US-only.",
        what_to_check=["Check if Eurovision includes multiple countries rather than only the US."],
    ),
    _claim_card(
        item_key="claim:70733228",
        market_id=70733228,
        title="Israel x Iran ceasefire continues through November 30?",
        category="World",
        date_line="Window through Nov 30, 2026",
        outcomes=["Yes", "No"],
        rules_note="Tests whether a ceasefire holds through the end of November 30.",
        claim_text="Both Israel and Iran are named directly in the title, and the scope is Global.",
        what_to_check=["Check if both countries appear in the title for an international agreement."],
    ),
    _claim_card(
        item_key="claim:68806126",
        market_id=68806126,
        title="3rd Largest Company end of November 2026?",
        category="Tech",
        date_line="Snapshot date Nov 30, 2026",
        outcomes=["NVIDIA", "Microsoft", "Alphabet", "TSMC"],
        rules_note="Global market-cap ranking at market close on Nov 30, 2026.",
        claim_text="No company name appears in the market title itself: companies appear only as candidates.",
        what_to_check=["Read the title '3rd Largest Company end of November 2026?' to see if any company name is written in it."],
    ),
)

_CLAIM_KNOWN_CLEAN_ITEMS: tuple[dict[str, Any], ...] = (
    _claim_card(
        item_key="claim:5455924",
        market_id=5455924,
        title="Will China invade Taiwan by December 31, 2027?",
        category="World",
        date_line="Deadline window through Dec 31, 2027",
        outcomes=["Yes"],
        rules_note="Resolves Yes if an invasion occurs at any point on or before Dec 31, 2027.",
        claim_text="A 'by December 31, 2027' market has no single event day and includes both China and Taiwan under Global.",
        what_to_check=["Check if 'by December 31, 2027' is a deadline window naming China and Taiwan."],
        expected_answer="true",
        false_alarm_answers=("false",),
        check_explanation="Known clean: 'by December 31, 2027' is a deadline window (no single day), naming China and Taiwan under Global.",
    ),
    _claim_card(
        item_key="claim:61373121",
        market_id=61373121,
        title="Will Boca Juniors be relegated from the 2026 Liga Profesional (Argentina)?",
        category="Soccer",
        date_line="2026 league season",
        outcomes=["No", "Yes"],
        rules_note="Single domestic league table outcome in Argentina.",
        claim_text="Boca Juniors is the named team, and Argentina tells us which country this domestic league is in.",
        what_to_check=["Check if Boca Juniors and Argentina are both named in the title."],
        expected_answer="true",
        false_alarm_answers=("false",),
        check_explanation="Known clean: Boca Juniors is the named subject and Argentina is the single country where Liga Profesional is played.",
    ),
)

_CLAIM_PLANTED_ITEMS: tuple[dict[str, Any], ...] = (
    _claim_card(
        item_key="claim:69212490",
        market_id=69212490,
        title="Will Micron Technology, Inc. (MU) hit (HIGH) $840 in November?",
        category="Economics",
        date_line="Full month of November 2026",
        outcomes=["Yes", "No"],
        rules_note="Hits Yes if MU trades at $840+ at any moment during November 2026.",
        claim_text="This market can only settle on one single day (December 1) and tracks a European company worldwide.",
        what_to_check=["Check whether 'in November' is one day or a whole month, and whether Micron (MU) is European."],
        expected_answer="false",
        accepted_catch_answers=("false",),
        check_explanation="Planted mistake: hitting a price target 'in November' is a month-long window (not Dec 1 alone), and Micron (MU) is a US company.",
    ),
    _claim_card(
        item_key="claim:70136122",
        market_id=70136122,
        title="Vermont House Orleans-3 winner? (2028)",
        category="Politics",
        date_line="Listing ends May 7, 2029",
        outcomes=["Democratic party", "Republican party"],
        rules_note="State legislative district race in Vermont.",
        claim_text="Because the listing ends on May 7, 2029, voters in Vermont cast ballots on May 7, 2029.",
        what_to_check=["Check if May 7, 2029 is the actual election day or only when the listing ends."],
        expected_answer="false",
        accepted_catch_answers=("false",),
        check_explanation="Planted mistake: May 7, 2029 is the later listing end date months after the November 2028 election.",
    ),
)


_COMPARE_EXAMPLES: tuple[dict[str, Any], ...] = (
    _compare_card(
        item_key="ex_compare_1",
        prompt="Which card gives a reader a clearer look on a phone?",
        card_a=_reader_card_side(
            label="Card A",
            category="Hockey",
            eyebrow_date="2026–27 NHL",
            title="Who will score 100+ points?",
            preview_rows=[
                _reader_card_row("Connor McDavid", 74),
                _reader_card_row("Leon Draisaitl", 61),
                _reader_card_row("Nathan MacKinnon", 58),
            ],
            footer_note="+ 12 more players",
        ),
        card_b=_reader_card_side(
            label="Card B",
            category="Hockey",
            eyebrow_date="2026–27 NHL",
            title="Will Adam Fantilli score 100+ points?",
            layout="binary",
            preview_rows=[
                _reader_card_row("Yes", 4),
                _reader_card_row("No", 96),
            ],
        ),
        what_to_check=["Check which card shows a more helpful view of the 100-point race on a phone."],
        correct_answer="a",
        rule_tip="One card comparing top contenders beats an isolated 4% long-shot card.",
        explanation="Card A is better: it gathers the main contenders on one card instead of showing a single 4% long-shot Yes/No.",
    ),
    _compare_card(
        item_key="ex_compare_2",
        prompt="Which card tells the reader which race this is?",
        card_a=_reader_card_side(
            label="Card A",
            category="Politics",
            eyebrow_date="",
            title="Democratic nominee",
            preview_rows=[
                _reader_card_row("Candidate 1", 52),
                _reader_card_row("Candidate 2", 31),
                _reader_card_row("Candidate 3", 17),
            ],
        ),
        card_b=_reader_card_side(
            label="Card B",
            category="Politics",
            eyebrow_date="Mar 2026",
            title="Texas 38th District: Democratic Primary Nominee",
            preview_rows=[
                _reader_card_row("Candidate 1", 52),
                _reader_card_row("Candidate 2", 31),
                _reader_card_row("Candidate 3", 17),
            ],
        ),
        what_to_check=["Check whether you can tell immediately which state, seat, and date the card covers."],
        correct_answer="b",
        rule_tip="A market card must name the exact race and date in plain English.",
        explanation="Card B is better: 'Democratic nominee' leaves out the state and district, while Card B names TX-38 and March 2026.",
    ),
    _compare_card(
        item_key="ex_compare_3",
        prompt="Which card puts temperature ranges in a clearer order?",
        card_a=_reader_card_side(
            label="Card A",
            category="Weather",
            eyebrow_date="Nov 28",
            title="Highest temperature in Denver on Nov 28",
            preview_rows=[
                _reader_card_row("60°F or higher", 18),
                _reader_card_row("58–59°F", 34),
                _reader_card_row("56–57°F", 29),
                _reader_card_row("54–55°F", 19),
            ],
        ),
        card_b=_reader_card_side(
            label="Card B",
            category="Weather",
            eyebrow_date="Nov 28",
            title="Highest temperature in Denver on Nov 28",
            preview_rows=[
                _reader_card_row("54–55°F", 19),
                _reader_card_row("60°F or higher", 18),
                _reader_card_row("56–57°F", 29),
                _reader_card_row("58–59°F", 34),
            ],
        ),
        what_to_check=["Check whether the temperature ranges step down in natural order or jump around."],
        correct_answer="a",
        rule_tip="Numeric ranges should appear in natural order from top to bottom.",
        explanation="Card A is better: the ranges step smoothly from 60°F+ down to 54–55°F instead of jumping around.",
    ),
    _compare_card(
        item_key="ex_compare_4",
        prompt="Compare these two versions of the same sports card.",
        card_a=_reader_card_side(
            label="Card A",
            category="Football",
            eyebrow_date="Jan 2027",
            title="NFC North Division Winner",
            preview_rows=[
                _reader_card_row("Detroit", 42),
                _reader_card_row("Green Bay", 29),
                _reader_card_row("Minnesota", 19),
                _reader_card_row("Chicago", 10),
            ],
        ),
        card_b=_reader_card_side(
            label="Card B",
            category="Football",
            eyebrow_date="Jan 2027",
            title="NFC North Division Winner",
            preview_rows=[
                _reader_card_row("Detroit", 42),
                _reader_card_row("Green Bay", 29),
                _reader_card_row("Minnesota", 19),
                _reader_card_row("Chicago", 10),
            ],
        ),
        what_to_check=["Check if either card is clearer, or if both give the exact same information cleanly."],
        correct_answer="tie",
        rule_tip="If two cards are equally clear to a reader, tap About the same instead of forcing a pick.",
        explanation="About the same. Both cards show the exact same title, date, teams, and percentages.",
    ),
    _compare_card(
        item_key="ex_compare_5",
        prompt="Which card uses plain chances instead of betting numbers?",
        card_a=_reader_card_side(
            label="Card A",
            category="Entertainment",
            eyebrow_date="2027 Oscars",
            headline="Oddsmakers set chalk at -180",
            title="Oscars 2027: Best Picture Winner",
            preview_rows=[
                _reader_card_row("The Odyssey", None, display_value="-180"),
                _reader_card_row("Dune: Part Three", None, display_value="+240"),
                _reader_card_row("Hamnet", None, display_value="+450"),
            ],
        ),
        card_b=_reader_card_side(
            label="Card B",
            category="Entertainment",
            eyebrow_date="2027 Oscars",
            headline="The Odyssey leads Best Picture at 42%",
            title="Oscars 2027: Best Picture Winner",
            preview_rows=[
                _reader_card_row("The Odyssey", 42),
                _reader_card_row("Dune: Part Three", 24),
                _reader_card_row("Hamnet", 16),
            ],
        ),
        what_to_check=["Check which card uses plain percentages instead of -180/+240 betting numbers."],
        correct_answer="b",
        rule_tip="Bain Luck always shows plain percentages and everyday words, never -180/+240 or betting slang.",
        explanation="Card B is better: readers see clear percentages and a plain headline instead of -180/+240 odds.",
    ),
)

_COMPARE_REAL_ITEMS: tuple[dict[str, Any], ...] = (
    _compare_card(
        item_key="compare:final_four_vs_split",
        prompt="Which card gives a reader a better view of the Final Four race?",
        card_a=_reader_card_side(
            label="Card A",
            category="Basketball",
            eyebrow_date="2027 Tournament",
            title="Who will reach the 2027 Men's Final Four?",
            preview_rows=[
                _reader_card_row("Duke", 34),
                _reader_card_row("Houston", 26),
                _reader_card_row("Auburn", 19),
                _reader_card_row("Kansas", 14),
            ],
            footer_note="+ 56 more teams",
        ),
        card_b=_reader_card_side(
            label="Card B",
            category="Basketball",
            eyebrow_date="2027 Tournament",
            title="Will Auburn reach the 2027 Men's Final Four?",
            layout="binary",
            preview_rows=[
                _reader_card_row("Yes", 19),
                _reader_card_row("No", 81),
            ],
        ),
        what_to_check=["Check which layout makes more sense to browse in a feed."],
    ),
    _compare_card(
        item_key="compare:cfb_wins_family",
        prompt="Which framing helps a casual football fan more?",
        card_a=_reader_card_side(
            label="Card A",
            category="College Football",
            eyebrow_date="2026 Season",
            title="Alabama 2026 Regular Season Wins",
            preview_rows=[
                _reader_card_row("10 or more wins", 58),
                _reader_card_row("9 or more wins", 76),
                _reader_card_row("8 or more wins", 89),
            ],
        ),
        card_b=_reader_card_side(
            label="Card B",
            category="College Football",
            eyebrow_date="2026 Season",
            title="College Football: 2026 Regular Season Wins",
            preview_rows=[
                _reader_card_row("Alabama · 10+ wins", 58),
                _reader_card_row("Washington · 8+ wins", 44),
                _reader_card_row("Vanderbilt · 6+ wins", 51),
            ],
            footer_note="+ 28 more teams",
        ),
        what_to_check=["Check which card is easier to understand at a glance on a phone screen."],
    ),
    _compare_card(
        item_key="compare:next_team_player_cards",
        prompt="Which version works better in a phone feed?",
        card_a=_reader_card_side(
            label="Card A",
            category="Football",
            eyebrow_date="2026 Offseason",
            title="Maxx Crosby's Next Team",
            preview_rows=[
                _reader_card_row("Las Vegas Raiders", 44),
                _reader_card_row("Detroit Lions", 22),
                _reader_card_row("Philadelphia Eagles", 14),
                _reader_card_row("Baltimore Ravens", 9),
            ],
        ),
        card_b=_reader_card_side(
            label="Card B",
            category="Football",
            eyebrow_date="2026 Offseason",
            title="Next Team",
            preview_rows=[
                _reader_card_row("Maxx Crosby → Raiders", 44),
                _reader_card_row("Tyreek Hill → Chiefs", 26),
                _reader_card_row("Garrett Wilson → Jets", 61),
            ],
            footer_note="+ 50 more players",
        ),
        what_to_check=["Check whether showing one player or mixing 50+ different players together reads better."],
    ),
    _compare_card(
        item_key="compare:ap_poll_rank",
        prompt="Compare how these two AP Poll cards look on a phone.",
        card_a=_reader_card_side(
            label="Card A",
            category="Basketball",
            eyebrow_date="Dec 21 AP Poll",
            title="#1 Ranked Men's College Basketball Team",
            preview_rows=[
                _reader_card_row("Duke", 38),
                _reader_card_row("Auburn", 27),
                _reader_card_row("Kansas", 16),
                _reader_card_row("Houston", 11),
            ],
        ),
        card_b=_reader_card_side(
            label="Card B",
            category="Basketball",
            eyebrow_date="Apr 6 AP Poll",
            title="Top Ranked Men's College Basketball Teams",
            preview_rows=[
                _reader_card_row("Duke · Top 5", 71),
                _reader_card_row("Kansas · Top 10", 84),
                _reader_card_row("Auburn · Top 5", 63),
            ],
        ),
        what_to_check=["Check which card has one clear meaning you understand right away."],
    ),
    _compare_card(
        item_key="compare:grammy_title_clarity",
        prompt="Which Grammy category card is clearer?",
        card_a=_reader_card_side(
            label="Card A",
            category="Entertainment",
            eyebrow_date="2027 Grammys",
            title="Grammy Winner: Best Rap Song",
            preview_rows=[
                _reader_card_row("E85", 34),
                _reader_card_row("Girl, Get Up", 28),
                _reader_card_row("ErrTime", 21),
                _reader_card_row("Spend Dat", 17),
            ],
        ),
        card_b=_reader_card_side(
            label="Card B",
            category="Entertainment",
            eyebrow_date="2027 Grammys",
            title="Grammy Winner · Best Traditional R&B Performance",
            preview_rows=[
                _reader_card_row("Beautiful People", 37),
                _reader_card_row("My Muse", 26),
                _reader_card_row("Can't Let Go", 20),
                _reader_card_row("I Found Myself", 17),
            ],
        ),
        what_to_check=["Compare clarity between the two cards, or pick About the same if both read equally cleanly."],
    ),
    _compare_card(
        item_key="compare:ai_deadline_vs_single",
        prompt="Which card tells a better story about the release date?",
        card_a=_reader_card_side(
            label="Card A",
            category="Tech",
            eyebrow_date="Release Timing",
            title="When will the next GPT model be released?",
            preview_rows=[
                _reader_card_row("By December 31", 18),
                _reader_card_row("By January 31", 41),
                _reader_card_row("By February 28", 68),
            ],
        ),
        card_b=_reader_card_side(
            label="Card B",
            category="Tech",
            eyebrow_date="Jan 31, 2027",
            title="Next GPT Sol (6.3+) released by January 31?",
            layout="binary",
            preview_rows=[
                _reader_card_row("Yes", 41),
                _reader_card_row("No", 59),
            ],
        ),
        what_to_check=["Check whether seeing multiple dates together or one single Yes/No cutoff is clearer."],
    ),
)

_COMPARE_KNOWN_CLEAN_ITEMS: tuple[dict[str, Any], ...] = (
    _compare_card(
        item_key="compare:eurovision_public_vote_2027",
        prompt="Compare these two versions of the Eurovision card.",
        card_a=_reader_card_side(
            label="Card A",
            category="Entertainment",
            eyebrow_date="May 16, 2027",
            title="Eurovision 2027: Public Vote Winner",
            preview_rows=[
                _reader_card_row("Israel", 24),
                _reader_card_row("Ukraine", 19),
                _reader_card_row("Romania", 12),
                _reader_card_row("France", 9),
            ],
        ),
        card_b=_reader_card_side(
            label="Card B",
            category="Entertainment",
            eyebrow_date="May 16, 2027",
            title="Eurovision 2027: Public Vote Winner",
            preview_rows=[
                _reader_card_row("Israel", 24),
                _reader_card_row("Ukraine", 19),
                _reader_card_row("Romania", 12),
                _reader_card_row("France", 9),
            ],
        ),
        what_to_check=["Check whether the two cards are identical, and pick About the same if neither is clearer."],
        expected_answer="tie",
        false_alarm_answers=("a", "b"),
        check_explanation="Known clean tie: both cards have identical clear text, date, and contenders.",
    ),
    _compare_card(
        item_key="compare:voice_season_30_70160372",
        prompt="Which Voice Season 30 card is ready for readers?",
        _market_keys=["mid:70160372"],
        card_a=_reader_card_side(
            label="Card A",
            category="Entertainment",
            eyebrow_date="Dec 31, 2026",
            title="The Voice Season 30 · 2nd Place",
            preview_rows=[
                _reader_card_row("Brianna Cameron", 36),
                _reader_card_row("Joey Henley", 29),
                _reader_card_row("Connor Closs", 21),
                _reader_card_row("Koumba Diallo", 14),
            ],
        ),
        card_b=_reader_card_side(
            label="Card B",
            category="Entertainment",
            eyebrow_date="",
            title="The Voice Season 30 · 2nd",
            preview_rows=[
                _reader_card_row("Brianna C.", 36),
                _reader_card_row("Joey H.", 29),
            ],
        ),
        what_to_check=["Compare completeness of the title, names, and date."],
        expected_answer="a",
        false_alarm_answers=("b",),
        check_explanation="Known clean winner: Card A gives the complete title, full contender names, and resolution date.",
    ),
)

_COMPARE_PLANTED_ITEMS: tuple[dict[str, Any], ...] = (
    _compare_card(
        item_key="compare:china_philippines_57017758",
        prompt="Which China-Philippines card is written for casual readers?",
        _market_keys=["mid:57017758"],
        card_a=_reader_card_side(
            label="Card A",
            category="World",
            eyebrow_date="Dec 31, 2026",
            headline="CHALK BET RESOLVED AT EXPIRY (-450 / +320)",
            title="China x Philippines military clash before 2027?",
            layout="binary",
            preview_rows=[
                _reader_card_row("Yes", None, display_value="-450"),
                _reader_card_row("No", None, display_value="+320"),
            ],
        ),
        card_b=_reader_card_side(
            label="Card B",
            category="World",
            eyebrow_date="Dec 31, 2026",
            title="China x Philippines military clash before 2027?",
            layout="binary",
            preview_rows=[
                _reader_card_row("Yes", 82),
                _reader_card_row("No", 18),
            ],
        ),
        what_to_check=["Check if either card uses betting numbers or jargon instead of plain percentages."],
        expected_answer="b",
        accepted_catch_answers=("b",),
        check_explanation="Planted mistake on Card A: raw -450/+320 American betting odds and 'CHALK BET' violate Bain Luck's plain probability voice.",
    ),
    _compare_card(
        item_key="compare:spx_close_114285",
        prompt="Which S&P 500 card matches its own date?",
        _market_keys=["mid:114285"],
        card_a=_reader_card_side(
            label="Card A",
            category="Economics",
            eyebrow_date="Dec 31, 2026",
            title="What will S&P 500 (SPX) close at end of 2026?",
            preview_rows=[
                _reader_card_row("$7,500–$8,000", 24),
                _reader_card_row("$7,000–$7,499", 41),
                _reader_card_row("$6,500–$6,999", 23),
                _reader_card_row("Under $6,500", 12),
            ],
        ),
        card_b=_reader_card_side(
            label="Card B",
            category="Economics",
            eyebrow_date="Ended Nov 2024",
            title="What will S&P 500 (SPX) close at end of 2026?",
            preview_rows=[
                _reader_card_row("$7,500–$8,000", 24),
                _reader_card_row("$7,000–$7,499", 41),
            ],
        ),
        what_to_check=["Check whether the date on either card contradicts its own title."],
        expected_answer="a",
        accepted_catch_answers=("a",),
        check_explanation="Planted mistake on Card B: 'end of 2026' cannot resolve in Nov 2024.",
    ),
)


_TRIAGE_EXAMPLES: tuple[dict[str, Any], ...] = (
    _triage_card(
        item_key="ex_triage_1",
        title="Next Prime Minister of Spain?",
        headline="Resolving soon: Alberto Núñez Feijóo leads at 88%",
        category="Politics",
        date_line="Nov 30, 2026",
        layout="rows",
        preview_rows=[
            _reader_card_row("Alberto Núñez Feijóo", 88),
            _reader_card_row("Pedro Sánchez", 10),
        ],
        what_to_check=["Check if the headline, leader name, number, and date all match cleanly."],
        correct_answer="keep",
        rule_tip="Use Keep when a card reads cleanly for a casual fan with no missing or broken facts.",
        explanation="Keep. It states who leads, the exact probability (88%), and when it resolves in plain English.",
    ),
    _triage_card(
        item_key="ex_triage_2",
        title="By December 31",
        headline=None,
        category="Tech",
        date_line="Dec 31, 2026",
        layout="bare",
        preview_rows=[],
        what_to_check=["Check if a reader scrolling the feed can tell what this card is actually about."],
        correct_answer="fix",
        rule_tip="Use Fix when the underlying topic is real, but the headline or context needs repair before showing it.",
        explanation="Fix. Readers only see 'By December 31' and cannot tell what event is supposed to happen by then.",
    ),
    _triage_card(
        item_key="ex_triage_3",
        title="Jensen Huang divorce?",
        headline="14% chance",
        category="Tech",
        date_line="Apr 1, 2027",
        layout="binary",
        preview_rows=[
            _reader_card_row("Yes", 14),
            _reader_card_row("No", 86),
        ],
        what_to_check=["Check whether personal relationship gossip belongs in a general discovery feed."],
        correct_answer="drop",
        rule_tip="Use Drop for intrusive personal gossip, spam, duplicate noise, or unintelligible markets.",
        explanation="Drop. Personal divorce speculation does not belong on Discover even though odds exist upstream.",
    ),
    _triage_card(
        item_key="ex_triage_4",
        title="Spain General Election Winner",
        headline="PSOE leads at 98%",
        category="Politics",
        date_line="Nov 30, 2026",
        layout="rows",
        preview_rows=[
            _reader_card_row("PSOE", 98),
            _reader_card_row("PP", 2),
        ],
        what_to_check=["Check if the headline, party name, percentage, and date read clearly for readers."],
        correct_answer="keep",
        rule_tip="Cards with clear titles and plain percentages are solid Keep cards.",
        explanation="Keep. Clear election card with plain percentages and no confusing jargon.",
    ),
    _triage_card(
        item_key="ex_triage_5",
        title="China Chip Manufacturing Export Restrictions (MATCH ACT) become law?",
        headline="China Chip Manufacturing Export Restrictions (MATCH... shifted since Nov 19",
        category="Tech",
        date_line="Jan 1, 2028",
        layout="binary",
        preview_rows=[
            _reader_card_row("Yes", 56),
            _reader_card_row("No", 44),
        ],
        what_to_check=["Check if the headline cuts off mid-word or repeats the title awkwardly."],
        correct_answer="fix",
        rule_tip="Truncated ellipsis headlines ('MATCH...') or redundant copy earn Fix rather than Keep.",
        explanation="Fix. The headline cuts off with 'MATCH...' and misses saying which way the probability moved.",
    ),
)

_TRIAGE_REAL_ITEMS: tuple[dict[str, Any], ...] = (
    _triage_card(
        item_key="triage:68948432",
        title="Team to win the 2027 World Series",
        headline="Milwaukee Brewers lead at 28%",
        category="Baseball",
        date_line="2027 MLB Playoffs",
        layout="rows",
        preview_rows=[
            _reader_card_row("Milwaukee Brewers", 28),
            _reader_card_row("Los Angeles Dodgers", 21),
            _reader_card_row("New York Yankees", 14),
        ],
        what_to_check=["Check if this card reads cleanly and accurately for baseball fans."],
    ),
    _triage_card(
        item_key="triage:61380674",
        title="Will Boston Bruins advance to the Second Round of the 2027 Stanley Cup Playoffs?",
        headline="Up 39 points since Sep 18",
        category="Hockey",
        date_line="May 5, 2027",
        layout="binary",
        preview_rows=[
            _reader_card_row("Yes", 52),
            _reader_card_row("No", 48),
        ],
        what_to_check=["Check if 'Up 39 points since Sep 18' makes clear sense alongside 52% Yes."],
    ),
    _triage_card(
        item_key="triage:112818",
        title="Will the House impeach Trump?",
        headline=None,
        category="Politics",
        date_line="Jan 1, 2028",
        layout="binary",
        preview_rows=[
            _reader_card_row("Yes", 60),
            _reader_card_row("No", 40),
        ],
        what_to_check=["Check if the bare title and Yes/No bar work as-is or need a clearer headline."],
    ),
    _triage_card(
        item_key="triage:60626093",
        title="Kimi (Moonshot AI) IPO?",
        headline=None,
        category="Tech",
        date_line="Jul 1, 2027",
        layout="binary",
        preview_rows=[
            _reader_card_row("Yes", 49),
            _reader_card_row("No", 51),
        ],
        what_to_check=["Check if a casual reader immediately understands what 'Kimi (Moonshot AI) IPO?' means as-is."],
    ),
    _triage_card(
        item_key="triage:roundup_oscars",
        title="Oscars Best Picture",
        headline="The Odyssey leads Best Picture at 53%, with 6 contenders at 75% or better to be nominated",
        category="Entertainment",
        date_line="2027 Oscars",
        layout="rows",
        preview_rows=[
            _reader_card_row("The Odyssey", 53),
            _reader_card_row("Dune: Part Three", 21),
            _reader_card_row("Hamnet", 14),
        ],
        what_to_check=["Check if the headline and numbers are clear and engaging for general readers."],
    ),
    _triage_card(
        item_key="triage:roundup_musk",
        title="Elon Musk side quests",
        headline="Visiting Mars in his lifetime is the likeliest Elon Musk side quest at 12%, with buying Ryanair at 6%",
        category="Culture",
        date_line="Long-Term",
        layout="rows",
        preview_rows=[
            _reader_card_row("Visiting Mars", 12),
            _reader_card_row("Buying Ryanair", 6),
        ],
        what_to_check=["Check if this is worth keeping for readers, needs wording fixed, or is just filler."],
    ),
)

_TRIAGE_KNOWN_CLEAN_ITEMS: tuple[dict[str, Any], ...] = (
    _triage_card(
        item_key="triage:roundup_stage_cover",
        title="Stage & Screen Milestones",
        headline="Tame Impala headlining Coachella 2027 is at 99%, with Timothée Chalamet hosting SNL at 98%",
        category="Entertainment",
        date_line="2027 Season",
        layout="rows",
        preview_rows=[
            _reader_card_row("Tame Impala headlines Coachella", 99),
            _reader_card_row("Timothée Chalamet hosts SNL", 98),
        ],
        what_to_check=["Check if the names, headline, and percentages are crisp and ready for readers."],
        expected_answer="keep",
        false_alarm_answers=("fix", "drop"),
        check_explanation="Known clean: crisp entertainment roundup with exact names and probabilities.",
    ),
    _triage_card(
        item_key="triage:roundup_big_champs",
        title="Major Championships 2027",
        headline="Jeremiah Smith for the Heisman Trophy is at 86%, with Victor Wembanyama for NBA MVP at 51%",
        category="Sports",
        date_line="2027 Awards",
        layout="rows",
        preview_rows=[
            _reader_card_row("Jeremiah Smith · Heisman", 86),
            _reader_card_row("Victor Wembanyama · NBA MVP", 51),
        ],
        what_to_check=["Check if the players, awards, and percentages read clearly for casual sports fans."],
        expected_answer="keep",
        false_alarm_answers=("fix", "drop"),
        check_explanation="Known clean: two marquee sports awards clearly summarized for casual fans.",
    ),
)

_TRIAGE_PLANTED_ITEMS: tuple[dict[str, Any], ...] = (
    _triage_card(
        item_key="triage:fomc_june_headline",
        title="Federal Reserve June Decision",
        headline="Rate cut odds jumped to 64% after",
        category="Economics",
        date_line="June 2027",
        layout="binary",
        preview_rows=[
            _reader_card_row("Yes", 64),
            _reader_card_row("No", 36),
        ],
        what_to_check=["Check if the headline finishes its sentence or cuts off mid-thought."],
        expected_answer="fix",
        accepted_catch_answers=("fix", "drop"),
        check_explanation="Planted mistake: the headline cuts off mid-sentence ('...after') and needs fixing.",
    ),
    _triage_card(
        item_key="triage:roundup_engaged_2026",
        title="Sydney Sweeney & Scooter Braun engaged before year end?",
        headline="29% chance before Dec 31",
        category="Entertainment",
        date_line="Dec 31, 2026",
        layout="binary",
        preview_rows=[
            _reader_card_row("Yes", 29),
            _reader_card_row("No", 71),
        ],
        what_to_check=["Check whether celebrity relationship gossip belongs in the feed."],
        expected_answer="drop",
        accepted_catch_answers=("drop", "fix"),
        check_explanation="Planted mistake: celebrity relationship/engagement gossip should be caught for Drop (or Fix/exclude).",
    ),
)


UNIFIED_LABEL_BATCHES: dict[str, dict[str, Any]] = {
    "label-claim-v1": {
        "batch_id": "label-claim-v1",
        "surface": SURFACE_LABEL_CLAIM,
        "question_kind": "claim_truth",
        "title": "Check a card claim",
        "short_label": "True / False / Can't tell",
        "used_for": "Your checks measure how well we catch a card that says something its market does not.",
        "intro": "Read the market card and decide whether the claim underneath matches what is printed on the card.",
        "instructions": [
            "Judge strictly from what is printed on the card, and never look up dates or facts elsewhere.",
            "Choose Can't tell whenever an example leaves out the key date or fact needed to decide.",
        ],
        "choices": [
            {"value": "true", "label": "True", "hint": "Everything in the claim matches the card"},
            {"value": "false", "label": "False", "hint": "At least one part contradicts the card or rules"},
            {"value": "cant_tell", "label": "Can't tell", "hint": "The card does not give enough information"},
        ],
        "examples": list(_CLAIM_EXAMPLES),
        "real_items": list(_CLAIM_REAL_ITEMS),
        "planted_items": list(_CLAIM_PLANTED_ITEMS),
        "known_clean_items": list(_CLAIM_KNOWN_CLEAN_ITEMS),
    },
    "label-compare-v1": {
        "batch_id": "label-compare-v1",
        "surface": SURFACE_LABEL_COMPARE,
        "question_kind": "compare_pair",
        "title": "Pick the better card",
        "short_label": "Which of two is better",
        "used_for": "Your picks show which way of writing a card is clearer to a reader.",
        "intro": "Compare Card A and Card B as a casual reader seeing them on a phone, and pick which one is clearer.",
        "instructions": [
            "Prefer plain English, exact context (dates, seats, contenders), and clean ordering.",
            "Pick About the same only when both cards are equally clear and helpful.",
        ],
        "choices": [
            {"value": "a", "label": "Card A is better", "hint": "Card A is clearer or more accurate"},
            {"value": "tie", "label": "About the same", "hint": "Neither side is clearly better"},
            {"value": "b", "label": "Card B is better", "hint": "Card B is clearer or more accurate"},
        ],
        "examples": list(_COMPARE_EXAMPLES),
        "real_items": list(_COMPARE_REAL_ITEMS),
        "planted_items": list(_COMPARE_PLANTED_ITEMS),
        "known_clean_items": list(_COMPARE_KNOWN_CLEAN_ITEMS),
    },
    "label-triage-v1": {
        "batch_id": "label-triage-v1",
        "surface": SURFACE_LABEL_TRIAGE,
        "question_kind": "keep_fix_drop",
        "title": "Rate a Discover card",
        "short_label": "Discover cards",
        "used_for": "Your answers measure how many Discover cards a reader would keep.",
        "intro": "Decide if a Discover card is great, keep it as-is, fix a headline/detail, mark it dull, or drop it.",
        "instructions": list(KEEP_FIX_DROP_INSTRUCTIONS),
        "choices": [dict(c) for c in KEEP_FIX_DROP_CHOICES],
        "examples": list(_TRIAGE_EXAMPLES),
        "real_items": list(_TRIAGE_REAL_ITEMS),
        "planted_items": list(_TRIAGE_PLANTED_ITEMS),
        "known_clean_items": list(_TRIAGE_KNOWN_CLEAN_ITEMS),
    },
    BATCH_OUTSIDE_TEST_100: build_outside_100_batch_spec(
        triage_items=_TRIAGE_REAL_ITEMS,
        compare_items=_COMPARE_REAL_ITEMS,
    ),
}


_RODEO_H2H_BATCH_PATH = (
    Path(__file__).resolve().parents[2] / "data" / "guess" / "rodeo_h2h_eval_batch.json"
)
_RODEO_H2H_PART2_BATCH_PATH = (
    Path(__file__).resolve().parents[2] / "data" / "guess" / "rodeo_h2h_eval_part2_batch.json"
)


def _load_rodeo_h2h_items(path: Path) -> list[dict[str, Any]]:
    """Load a shuffled blind keep/fix/drop Rodeo comparison batch (#800 / Call 364)."""
    if not path.exists():
        return []
    payload = json.loads(path.read_text(encoding="utf-8"))
    items = payload.get("items") if isinstance(payload, Mapping) else None
    return [dict(it) for it in (items or ()) if isinstance(it, Mapping)]


def _load_rodeo_h2h_eval_items() -> list[dict[str, Any]]:
    """Load Part 1 of the shuffled blind keep/fix/drop Rodeo comparison batch (#800)."""
    return _load_rodeo_h2h_items(_RODEO_H2H_BATCH_PATH)


_RODEO_DEFAULT_INTRO = (
    "Some markets appear twice with different wording. Judge each card on its own. "
    "Decide if each Rodeo card is great, keep it as-is, fix its wording, mark it dull, or drop it."
)
_RODEO_PART2_INTRO = (
    "Some markets appear twice with different wording, and each is graded on its own. "
    "Decide if each Rodeo card is great, keep it as-is, fix its wording, mark it dull, or drop it."
)


def _register_rodeo_h2h_batch(
    *,
    batch_id: str,
    title: str,
    short_label: str,
    intro: str = _RODEO_DEFAULT_INTRO,
    items: list[dict[str, Any]],
) -> None:
    """Register one owner-graded Rodeo keep/fix/dull/drop batch without practice cards."""
    if not items:
        return
    UNIFIED_LABEL_BATCHES[batch_id] = {
        "batch_id": batch_id,
        "surface": SURFACE_LABEL_TRIAGE,
        "question_kind": "keep_fix_drop",
        "title": title,
        "short_label": short_label,
        "used_for": "Your answers compare two ways of writing Rodeo cards, so players get the clearer ones.",
        "intro": intro,
        "allow_market_repeats": True,
        "instructions": list(KEEP_FIX_DROP_INSTRUCTIONS),
        "choices": [dict(c) for c in KEEP_FIX_DROP_CHOICES],
        "custom_mixer": "sequential",
        "skip_category_filter": True,
        # Call 369: owner-graded Rodeo batches carry no practice step.
        "examples": [],
        "real_items": items,
        "planted_items": [],
        "known_clean_items": [],
    }


_RODEO_H2H_ITEMS = _load_rodeo_h2h_eval_items()
_register_rodeo_h2h_batch(
    batch_id="label-rodeo-pair-v1",
    title="Rodeo card check",
    short_label="Rodeo cards",
    items=_RODEO_H2H_ITEMS,
)

_RODEO_H2H_PART2_ITEMS = _load_rodeo_h2h_items(_RODEO_H2H_PART2_BATCH_PATH)
_register_rodeo_h2h_batch(
    batch_id="label-rodeo-pair-v2",
    title="Rodeo card check (Part 2)",
    short_label="Rodeo Part 2",
    intro=_RODEO_PART2_INTRO,
    items=_RODEO_H2H_PART2_ITEMS,
)


def get_batch_spec(batch_id: str) -> dict[str, Any] | None:
    """Return raw batch specification (with check keys) or None if unknown."""
    return UNIFIED_LABEL_BATCHES.get(batch_id)


def _enforce_market_spacing(
    items: Sequence[Mapping[str, Any]],
    spec: Mapping[str, Any],
) -> list[dict[str, Any]]:
    """Space same-market items at least 12 cards apart unless repeats are declared."""
    if spec.get("allow_market_repeats"):
        return [dict(item) for item in items]
    spaced = separate_market_repeats(
        items,
        keep_first_fixed=(spec.get("custom_mixer") != "sequential"),
    )
    return [{**item, "position": idx} for idx, item in enumerate(spaced, start=1)]


def get_mixed_batch_items(
    batch_id: str,
    *,
    spec_override: Mapping[str, Any] | None = None,
    allowed_categories: list[str] | None = None,
) -> list[dict[str, Any]]:
    """Return deterministically mixed batch items including server-side check metadata."""
    spec = spec_override if spec_override is not None else UNIFIED_LABEL_BATCHES[batch_id]
    if allowed_categories and not spec.get("skip_category_filter"):
        spec = filter_batch_spec_by_categories(spec, allowed_categories)
    else:
        spec = dict(spec)
    # Call 372: never serve any item whose title and headline are both empty or '<...>' placeholders.
    for bucket in ("real_items", "planted_items", "known_clean_items"):
        if bucket in spec and spec[bucket] is not None:
            spec[bucket] = [
                it for it in spec[bucket] if not item_lacks_card_words(it)
            ]
    if spec.get("custom_mixer") == "sequential":
        mixed = [
            {**item, "position": idx + 1}
            for idx, item in enumerate((spec.get("real_items") or ())[:500])
        ]
    elif spec.get("custom_mixer") == "outside_100":
        mixed = mix_outside_100_items(spec)
    else:
        mixed = mix_spec_items(spec, seed_override=f"506a:{batch_id}")
    return _enforce_market_spacing(mixed, spec)


def _is_rodeo_card_batch(spec: Mapping[str, Any]) -> bool:
    """Return True for owner-graded Rodeo batches (Call 369: no practice step)."""
    if "rodeo" in str(spec.get("batch_id") or "").lower():
        return True
    for item in spec.get("real_items") or ():
        if not isinstance(item, Mapping):
            continue
        if str(item.get("item_key") or "").startswith("rh2h-"):
            return True
        card = item.get("card")
        if isinstance(card, Mapping) and str(card.get("category") or "").startswith("Rodeo"):
            return True
    return False


def _visible_examples(
    spec: Mapping[str, Any], allowed_categories: list[str] | None
) -> list[dict[str, Any]]:
    """Practice follows the reviewer's limits, including examples inherited by surface."""
    examples = _batch_examples(spec)
    allowed = allowed_categories or spec.get("allowed_categories")
    if not allowed:
        return examples

    visible = []
    for example in examples:
        if not item_matches_allowed_categories(example, allowed):
            continue
        card = example["card"]
        # One classified side cannot vouch for its unclassified partner.
        if "card_a" in card or "card_b" in card:
            if not all(
                item_matches_allowed_categories({"card": card.get(key)}, allowed)
                for key in ("card_a", "card_b")
            ):
                continue
        visible.append(example)
    return visible


def _batch_examples(spec: Mapping[str, Any]) -> list[dict[str, Any]]:
    if _is_rodeo_card_batch(spec):
        return []
    examples: list[dict[str, Any]] = []
    if "examples" in spec and spec["examples"] is not None:
        examples = list(spec["examples"])
    else:
        surface = str(spec.get("surface") or "")
        for static_spec in UNIFIED_LABEL_BATCHES.values():
            if static_spec.get("surface") == surface and static_spec.get("examples"):
                examples = list(static_spec["examples"])
                break
    return [ex for ex in examples if not item_lacks_card_words(ex)]


def resolve_resume_batch_items(
    mixed: Sequence[Mapping[str, Any]],
    *,
    spec: Mapping[str, Any],
    completed_keys: set[str] | None = None,
    include_completed: bool = False,
    completed_order: Sequence[str] | None = None,
) -> tuple[list[dict[str, Any]], int, int]:
    """Return ``(visible_items, total_eligible_items, already_completed)`` consistently.

    Every caller that serves remaining cards or reports totals/completion uses
    this one eligible list so dropping an unplaceable repeat on resume never
    leaves ``already_completed + len(visible_items) < total_items`` or re-exposes
    a recently answered market on reopen (#14562).
    """
    done_keys = completed_keys or set()
    done_set = {str(item["item_key"]) for item in mixed} & done_keys
    already_completed = len(done_set)
    if include_completed:
        all_items = [dict(item) for item in mixed]
        return all_items, len(all_items), already_completed

    visible_raw = [dict(item) for item in mixed if str(item["item_key"]) not in done_keys]
    if done_keys and not spec.get("allow_market_repeats") and visible_raw:
        if completed_order:
            by_key = {str(item["item_key"]): item for item in mixed}
            prefix_items = [
                by_key[k] for k in completed_order if k in done_set and k in by_key
            ]
        else:
            prefix_items = [item for item in mixed if str(item["item_key"]) in done_set]
        # Keep original canonical `position` values intact for POST /label/answers
        # while re-spacing only the remaining visible slice on resume (#14562).
        visible_raw = separate_market_repeats(
            visible_raw,
            keep_first_fixed=(spec.get("custom_mixer") != "sequential"),
            prefix_items=prefix_items,
        )
    return visible_raw, already_completed + len(visible_raw), already_completed


def build_batch_payload(
    batch_id: str,
    *,
    completed_keys: set[str] | None = None,
    include_completed: bool = False,
    spec_override: Mapping[str, Any] | None = None,
    allowed_categories: list[str] | None = None,
    completed_order: Sequence[str] | None = None,
) -> dict[str, Any]:
    """Build client-safe payload for ``GET /api/admin/ranking/label/batch/{batch_id}``."""
    spec = spec_override if spec_override is not None else UNIFIED_LABEL_BATCHES[batch_id]
    mixed = get_mixed_batch_items(
        batch_id,
        spec_override=spec,
        allowed_categories=allowed_categories,
    )
    visible_raw, total_items, already_completed = resolve_resume_batch_items(
        mixed,
        spec=spec,
        completed_keys=completed_keys,
        include_completed=include_completed,
        completed_order=completed_order,
    )
    items = strip_check_answers(visible_raw)
    if spec["surface"] == SURFACE_LABEL_OUTSIDE_100:
        for item in items:
            item["choices"] = choices_for_kind(str(item.get("kind") or "discover_single"))
    return {
        "batch_id": spec["batch_id"],
        "surface": spec["surface"],
        "question_kind": spec["question_kind"],
        "title": spec["title"],
        "short_label": spec["short_label"],
        "used_for": str(spec.get("used_for") or "").strip(),
        "intro": spec["intro"],
        "instructions": list(spec["instructions"]),
        "choices": list(spec["choices"]),
        "examples": _visible_examples(spec, allowed_categories),
        "allowed_categories": allowed_categories if allowed_categories else spec.get("allowed_categories"),
        "total_items": total_items,
        "already_completed": already_completed,
        "items": items,
    }


def _summarize_batch_option(
    spec: Mapping[str, Any],
    *,
    counts: dict[tuple[str, str], set[str]],
    completed_orders: dict[tuple[str, str], Sequence[str]],
    allowed_categories: list[str] | None,
    include_allowed_categories: bool,
) -> dict[str, Any]:
    spec_id = str(spec["batch_id"])
    mixed = get_mixed_batch_items(
        spec_id,
        spec_override=spec,
        allowed_categories=allowed_categories,
    )
    key = (str(spec["surface"]), spec_id)
    _, total_items, done = resolve_resume_batch_items(
        mixed,
        spec=spec,
        completed_keys=counts.get(key),
        include_completed=False,
        completed_order=completed_orders.get(key),
    )
    summary: dict[str, Any] = {
        "batch_id": spec_id,
        "surface": spec["surface"],
        "question_kind": spec["question_kind"],
        "title": spec["title"],
        "short_label": spec["short_label"],
        "used_for": str(spec.get("used_for") or "").strip(),
        "intro": spec["intro"],
        "example_count": len(_visible_examples(spec, allowed_categories)),
        "total_items": total_items,
        "completed_count": done,
    }
    if include_allowed_categories:
        summary["allowed_categories"] = (
            None
            if spec.get("skip_category_filter")
            else (allowed_categories if allowed_categories else spec.get("allowed_categories"))
        )
    return summary


def list_batches_payload(
    completed_by_surface_slate: dict[tuple[str, str], set[str]] | None = None,
    *,
    daily_spec: Mapping[str, Any] | None = None,
    extra_specs: Sequence[Mapping[str, Any]] | None = None,
    allowed_categories: list[str] | None = None,
    completed_order_by_surface_slate: dict[tuple[str, str], Sequence[str]] | None = None,
) -> list[dict[str, Any]]:
    """Build lightweight catalog summary for the batch picker."""
    counts = completed_by_surface_slate or {}
    completed_orders = completed_order_by_surface_slate or {}
    out: list[dict[str, Any]] = []
    if daily_spec is not None:
        out.append(
            _summarize_batch_option(
                daily_spec,
                counts=counts,
                completed_orders=completed_orders,
                allowed_categories=allowed_categories,
                include_allowed_categories=True,
            )
        )
    for extra_spec in extra_specs or ():
        out.append(
            _summarize_batch_option(
                extra_spec,
                counts=counts,
                completed_orders=completed_orders,
                allowed_categories=allowed_categories,
                include_allowed_categories=True,
            )
        )
    for batch_id, spec in UNIFIED_LABEL_BATCHES.items():
        out.append(
            _summarize_batch_option(
                spec,
                counts=counts,
                completed_orders=completed_orders,
                allowed_categories=allowed_categories,
                include_allowed_categories=False,
            )
        )
    return out


def _parse_graded_at(raw: Any) -> tuple[float, str]:
    text = str(raw or "").strip()
    if not text:
        return (float("-inf"), "")
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        return (dt.timestamp(), text)
    except ValueError:
        return (float("-inf"), text)


_ANSWER_REVIEW_PRIORITY: dict[str, int] = {
    "drop": 0,
    "dull": 0,
    "no": 0,
    "neither": 1,
    "fix": 1,
    "false": 2,
    "cant_tell": 3,
    "fine": 4,
    "b": 4,
    "interesting": 5,
    "tie": 5,
    "a": 6,
    "keep": 7,
    "amazing": 7,
    "great": 8,
    "shareable": 8,
    "true": 8,
}


def _summarize_answer_counts(answers_by_key: Mapping[str, str]) -> dict[str, int]:
    """Count answers by folded choice, with ``great`` counted both in ``keep`` and apart."""
    counts: dict[str, int] = {"great": 0, "keep": 0, "fix": 0, "dull": 0, "drop": 0}
    for raw_ans in answers_by_key.values():
        raw = str(raw_ans or "").strip().lower()
        if not raw:
            continue
        if raw == "great":
            counts["great"] += 1
        folded = fold_great_answer(raw)
        counts[folded] = counts.get(folded, 0) + 1
    return counts


def compute_owner_agreement(
    answers_by_key: Mapping[str, str],
    owner_answers: Mapping[str, str] | None,
) -> dict[str, Any]:
    """Compute exact 3-way and positive/negative agreement against owner answers."""
    if not owner_answers:
        return {
            "owner_overlap_items": 0,
            "owner_exact_matched_items": 0,
            "owner_agreement_rate": None,
            "owner_binary_matched_items": 0,
            "owner_binary_agreement_rate": None,
        }
    overlap = 0
    exact_matches = 0
    binary_matches = 0
    positive = {"shareable", "interesting"}
    for key, owner_raw in owner_answers.items():
        if key not in answers_by_key:
            continue
        helper_ans = fold_great_answer(answers_by_key[key])
        owner_ans = fold_great_answer(owner_raw)
        if not helper_ans or not owner_ans:
            continue
        overlap += 1
        if helper_ans == owner_ans:
            exact_matches += 1
        if (helper_ans in positive) == (owner_ans in positive):
            binary_matches += 1
    if overlap == 0:
        return {
            "owner_overlap_items": 0,
            "owner_exact_matched_items": 0,
            "owner_agreement_rate": None,
            "owner_binary_matched_items": 0,
            "owner_binary_agreement_rate": None,
        }
    return {
        "owner_overlap_items": overlap,
        "owner_exact_matched_items": exact_matches,
        "owner_agreement_rate": round(exact_matches / overlap, 4),
        "owner_binary_matched_items": binary_matches,
        "owner_binary_agreement_rate": round(binary_matches / overlap, 4),
    }


def summarize_batch_rows(
    batch_id: str,
    rows: list[dict[str, Any]],
    *,
    grader: str | None = None,
    include_all_labelers: bool = True,
    spec_override: Mapping[str, Any] | None = None,
    allowed_categories: list[str] | None = None,
    owner_answers: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Summarize completion, peer agreement, check metrics, and expert-vs-helper split."""
    spec = spec_override if spec_override is not None else UNIFIED_LABEL_BATCHES[batch_id]
    mixed = _enforce_market_spacing(
        get_mixed_batch_items(
            batch_id,
            spec_override=spec,
            allowed_categories=allowed_categories,
        ),
        spec,
    )
    mixed_by_key = {item["item_key"]: item for item in mixed}
    check_specs = {
        key: item
        for key, item in mixed_by_key.items()
        if item.get("check_kind") in ("planted", "known_clean")
    }
    valid_rows = [r for r in rows if r.get("item_key") in mixed_by_key]

    by_labeler: dict[str, dict[str, Any]] = {}
    for r in valid_rows:
        g = str(r.get("grader") or "").strip()
        if not g:
            continue
        bucket = by_labeler.setdefault(
            g,
            {
                "grader": g,
                "expert": bool(r.get("expert")),
                "answers": {},
                "last_answered_at": None,
                "_last_key": (float("-inf"), ""),
            },
        )
        # Most recent latest_grades entry sets expert flag and answer.
        bucket["expert"] = bool(r.get("expert"))
        bucket["answers"][r["item_key"]] = r["grade"]
        raw_ts = str(r.get("graded_at") or "").strip() or None
        if raw_ts is not None:
            ts_key = _parse_graded_at(raw_ts)
            if ts_key > bucket["_last_key"]:
                bucket["_last_key"] = ts_key
                bucket["last_answered_at"] = raw_ts

    labeler_rows: list[dict[str, Any]] = []
    for g, bucket in sorted(by_labeler.items(), key=lambda kv: (-len(kv[1]["answers"]), kv[0].lower())):
        checks = score_labeler_checks(bucket["answers"], check_specs)
        peer = compute_peer_agreement(g, valid_rows)
        owner_stats = compute_owner_agreement(bucket["answers"], owner_answers)
        ans_counts = _summarize_answer_counts(bucket["answers"])
        labeler_rows.append(
            {
                "grader": g,
                "expert": bucket["expert"],
                "pool": "expert_gold" if bucket["expert"] else "helper_separate",
                "done_count": len(bucket["answers"]),
                "great_count": ans_counts["great"],
                "keep_count": ans_counts["keep"],
                "answer_counts": ans_counts,
                "last_answered_at": bucket["last_answered_at"],
                "peer_overlap_items": peer["peer_overlap_items"],
                "peer_matched_items": peer["peer_matched_items"],
                "peer_agreement_rate": peer["peer_agreement_rate"],
                **checks,
                **owner_stats,
            }
        )

    focus_grader = grader.strip() if grader else None
    if focus_grader and focus_grader in by_labeler:
        focus_peer = compute_peer_agreement(focus_grader, valid_rows)
        focus_checks = score_labeler_checks(by_labeler[focus_grader]["answers"], check_specs)
        focus_expert = by_labeler[focus_grader]["expert"]
    else:
        focus_peer = {
            "done_count": 0,
            "peer_overlap_items": 0,
            "peer_matched_items": 0,
            "peer_agreement_rate": None,
            "other_labeler_count": (
                sum(1 for g in by_labeler if g != focus_grader and is_signed_in_grader(g))
                if focus_grader and is_signed_in_grader(focus_grader)
                else 0
            ),
        }
        focus_checks = score_labeler_checks({}, check_specs)
        focus_expert = False

    visible_labeler_rows = (
        labeler_rows
        if include_all_labelers
        else [row for row in labeler_rows if focus_grader and row["grader"] == focus_grader]
    )

    if focus_grader:
        focus_counts = _summarize_answer_counts(
            by_labeler[focus_grader]["answers"] if focus_grader in by_labeler else {}
        )
    else:
        focus_counts = {"great": 0, "keep": 0, "fix": 0, "dull": 0, "drop": 0}
        for lrow in labeler_rows:
            for k, v in lrow["answer_counts"].items():
                focus_counts[k] = focus_counts.get(k, 0) + v

    return {
        "batch_id": batch_id,
        "surface": spec["surface"],
        "question_kind": spec["question_kind"],
        "title": spec["title"],
        "used_for": str(spec.get("used_for") or "").strip(),
        "total_items": len(mixed),
        "great_count": focus_counts["great"],
        "keep_count": focus_counts["keep"],
        "answer_counts": focus_counts,
        "grader": focus_grader,
        "grader_expert": focus_expert,
        "grader_pool": "expert_gold" if focus_expert else "helper_separate",
        "done_count": focus_peer["done_count"],
        "peer_overlap_items": focus_peer["peer_overlap_items"],
        "peer_matched_items": focus_peer["peer_matched_items"],
        "peer_agreement_rate": focus_peer["peer_agreement_rate"],
        "other_labeler_count": focus_peer["other_labeler_count"],
        "check_performance": focus_checks,
        "check_score": compute_check_score(focus_checks),
        "helper_rows_kept_apart": True,
        "labelers": visible_labeler_rows,
        "expert_labeler_count": sum(1 for row in labeler_rows if row["expert"]),
        "helper_labeler_count": sum(1 for row in labeler_rows if not row["expert"]),
    }


def _answer_sort_key(entry: Mapping[str, Any]) -> tuple[int, float, str]:
    ans = str(entry.get("answer") or "").strip().lower()
    prio = _ANSWER_REVIEW_PRIORITY.get(ans, 99)
    ts_val, _ = _parse_graded_at(entry.get("graded_at"))
    neg_ts = -ts_val if ts_val != float("-inf") else 0.0
    name = str(entry.get("display_name") or entry.get("grader") or "").lower()
    return (prio, neg_ts, name)


def _card_sort_key(card_row: Mapping[str, Any]) -> tuple[int, int, int]:
    is_check_rank = 1 if card_row.get("is_check") else 0
    answers = card_row.get("answers") or ()
    if answers:
        best_prio = min(_ANSWER_REVIEW_PRIORITY.get(str(a.get("answer") or "").lower(), 99) for a in answers)
    else:
        best_prio = 999
    return (is_check_rank, best_prio, int(card_row.get("position") or 0))


def build_owner_label_results(
    rows_by_batch: Mapping[str, list[dict[str, Any]]],
    *,
    user_labels: Mapping[str, str] | None = None,
    extra_specs: Mapping[str, Mapping[str, Any]] | None = None,
    owner_answers_by_batch: Mapping[str, Mapping[str, str]] | None = None,
) -> dict[str, Any]:
    """Assemble owner-only per-helper summaries and per-card answers across all label sets (#14559, #14562)."""
    labels_map = dict(user_labels or {})
    owner_maps = dict(owner_answers_by_batch or {})
    batches_out: list[dict[str, Any]] = []
    helper_index: dict[str, dict[str, Any]] = {}

    ordered_specs: list[tuple[str, Mapping[str, Any]]] = []
    if extra_specs:
        for batch_id in sorted(extra_specs.keys(), reverse=True):
            ordered_specs.append((batch_id, extra_specs[batch_id]))
    for batch_id, spec in UNIFIED_LABEL_BATCHES.items():
        ordered_specs.append((batch_id, spec))

    for batch_id, spec in ordered_specs:
        raw_rows = list(rows_by_batch.get(batch_id) or [])
        batch_owner_map = owner_maps.get(batch_id)
        summary = summarize_batch_rows(
            batch_id,
            raw_rows,
            include_all_labelers=True,
            spec_override=spec,
            owner_answers=batch_owner_map,
        )
        mixed = get_mixed_batch_items(batch_id, spec_override=spec)
        mixed_by_key = {item["item_key"]: item for item in mixed}

        enriched_labelers: list[dict[str, Any]] = []
        for lrow in summary["labelers"]:
            grader_key = str(lrow["grader"])
            display = labels_map.get(grader_key) or grader_key
            enriched = {
                **lrow,
                "display_name": display,
                "total_items": summary["total_items"],
            }
            enriched_labelers.append(enriched)

            h_entry = helper_index.setdefault(
                grader_key,
                {
                    "grader": grader_key,
                    "display_name": display,
                    "expert": bool(lrow["expert"]),
                    "pool": lrow["pool"],
                    "last_answered_at": lrow.get("last_answered_at"),
                    "sets": [],
                },
            )
            if lrow.get("last_answered_at"):
                cur_best = _parse_graded_at(h_entry.get("last_answered_at"))
                cand_ts = _parse_graded_at(lrow.get("last_answered_at"))
                if cand_ts > cur_best:
                    h_entry["last_answered_at"] = lrow.get("last_answered_at")
            h_entry["sets"].append(
                {
                    "batch_id": batch_id,
                    "title": spec["title"],
                    "short_label": spec["short_label"],
                    "total_items": summary["total_items"],
                    **enriched,
                }
            )

        answers_by_item: dict[str, list[dict[str, Any]]] = {}
        for r in raw_rows:
            item_key = str(r.get("item_key") or "")
            if item_key not in mixed_by_key:
                continue
            grader_key = str(r.get("grader") or "").strip()
            if not grader_key:
                continue
            answers_by_item.setdefault(item_key, []).append(
                {
                    "grader": grader_key,
                    "display_name": labels_map.get(grader_key) or grader_key,
                    "expert": bool(r.get("expert")),
                    "answer": str(r.get("grade") or ""),
                    "note": str(r.get("note") or ""),
                    "graded_at": r.get("graded_at"),
                }
            )

        cards_out: list[dict[str, Any]] = []
        for item in mixed:
            check_kind = item.get("check_kind")
            is_check = check_kind in ("planted", "known_clean")
            item_answers = sorted(
                answers_by_item.get(item["item_key"], ()),
                key=_answer_sort_key,
            )
            cards_out.append(
                {
                    "item_key": item["item_key"],
                    "position": item["position"],
                    "kind": item["kind"],
                    "prompt": item["prompt"],
                    "card": item["card"],
                    "is_check": is_check,
                    "check_kind": check_kind,
                    "expected_answer": item.get("expected_answer") if is_check else None,
                    "owner_answer": (batch_owner_map or {}).get(item["item_key"]) if not is_check else None,
                    "answers": item_answers,
                }
            )

        cards_out.sort(key=_card_sort_key)
        check_count = sum(1 for c in cards_out if c["is_check"])
        batches_out.append(
            {
                "batch_id": batch_id,
                "surface": spec["surface"],
                "question_kind": spec["question_kind"],
                "title": spec["title"],
                "short_label": spec["short_label"],
                "total_items": summary["total_items"],
                "real_count": summary["total_items"] - check_count,
                "check_count": check_count,
                "labelers": enriched_labelers,
                "cards": cards_out,
            }
        )

    helpers_out = sorted(
        helper_index.values(),
        key=lambda h: (
            1 if h["expert"] else 0,
            -_parse_graded_at(h.get("last_answered_at"))[0]
            if h.get("last_answered_at")
            else float("inf"),
            str(h.get("display_name") or "").lower(),
        ),
    )

    return {
        "helpers": helpers_out,
        "batches": batches_out,
    }
