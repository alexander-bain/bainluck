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

from typing import Any

from app.utils.label_batch_mixing import (
    compute_peer_agreement,
    mix_batch_items,
    score_labeler_checks,
    strip_check_answers,
)

SURFACE_LABEL_CLAIM = "label_claim"
SURFACE_LABEL_COMPARE = "label_compare"
SURFACE_LABEL_TRIAGE = "label_triage"

LABEL_SURFACES: tuple[str, ...] = (
    SURFACE_LABEL_CLAIM,
    SURFACE_LABEL_COMPARE,
    SURFACE_LABEL_TRIAGE,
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
    "keep": "shareable",
    "fix": "interesting",
    "drop": "neither",
}

DB_TO_CLAIM_ANSWER: dict[str, str] = {v: k for k, v in _CLAIM_TO_DB.items()}
DB_TO_COMPARE_ANSWER: dict[str, str] = {v: k for k, v in _COMPARE_TO_DB.items()}
DB_TO_TRIAGE_ANSWER: dict[str, str] = {v: k for k, v in _TRIAGE_TO_DB.items()}

SURFACE_TO_DB_MAP: dict[str, dict[str, str]] = {
    SURFACE_LABEL_CLAIM: _CLAIM_TO_DB,
    SURFACE_LABEL_COMPARE: _COMPARE_TO_DB,
    SURFACE_LABEL_TRIAGE: _TRIAGE_TO_DB,
}

SURFACE_FROM_DB_MAP: dict[str, dict[str, str]] = {
    SURFACE_LABEL_CLAIM: DB_TO_CLAIM_ANSWER,
    SURFACE_LABEL_COMPARE: DB_TO_COMPARE_ANSWER,
    SURFACE_LABEL_TRIAGE: DB_TO_TRIAGE_ANSWER,
}

DEFAULT_BATCH_ID = "label-claim-v1"


def decode_label_grade(surface: str, raw_grade: str) -> str:
    """Map stored ``ranking_grades.grade`` back to its domain answer."""
    return SURFACE_FROM_DB_MAP.get(surface, {}).get(raw_grade, raw_grade)


def _claim_card(
    *,
    item_key: str,
    market_id: int,
    title: str,
    source: str,
    category: str,
    date_line: str,
    outcomes: list[str],
    rules_note: str,
    claim_text: str,
    what_to_check: list[str],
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


def _compare_card(
    *,
    item_key: str,
    prompt: str,
    context_line: str,
    card_a: dict[str, Any],
    card_b: dict[str, Any],
    what_to_check: list[str],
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
    source: str,
    category: str,
    date_line: str,
    probability_text: str | None,
    outcomes: list[str],
    issue_context: str,
    what_to_check: list[str],
    **extra: Any,
) -> dict[str, Any]:
    return {
        "item_key": item_key,
        "kind": "keep_fix_drop",
        "prompt": "Should a reader see this card as-is, fix a detail, or drop it?",
        "card": {
            "title": title,
            "headline": headline,
            "source": source,
            "category": category,
            "date_line": date_line,
            "probability_text": probability_text,
            "outcomes": outcomes,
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
        source="Polymarket",
        category="Economics",
        date_line="Resolves Nov 30, 2026",
        outcomes=["$240", "$245", "$250", "$255"],
        rules_note="Single-day stock close threshold market for Amazon (AMZN).",
        claim_text="This market is about a single US company on one named day (Nov 30, 2026) and belongs under US.",
        what_to_check=[
            "Does the title name one company?",
            "Does it settle on one named day?",
            "Does a single US company stay under US rather than Global?",
        ],
        correct_answer="true",
        rule_tip="A single US company's own price or stock close goes under US, not Global.",
        explanation="True. Amazon (AMZN) is named directly in the title, Nov 30 is one specific day, and US companies' own metrics stay under US.",
    ),
    _claim_card(
        item_key="ex_claim_2",
        market_id=70885527,
        title="Senators vs. Predators",
        source="Polymarket",
        category="Hockey",
        date_line="Scheduled start Nov 30, 2026",
        outcomes=["Senators", "Predators"],
        rules_note="NHL regular-season matchup between Ottawa Senators and Nashville Predators.",
        claim_text="Because Ottawa is a Canadian team, this NHL game belongs under Global instead of US.",
        what_to_check=[
            "Which league is this game in?",
            "Under the house rule, do NHL/NBA/MLB/NFL games go under US or Global?",
        ],
        correct_answer="false",
        rule_tip="NHL, NBA, MLB, NFL, and US college games go under US even when a Canadian team plays.",
        explanation="False. Both teams belong to the NHL, so the game stays under US even though the Senators are based in Canada.",
    ),
    _claim_card(
        item_key="ex_claim_3",
        market_id=52755572,
        title="Ferrari total car shipments in 2026",
        source="Kalshi",
        category="Economics",
        date_line="Venue close Jan 31, 2028",
        outcomes=["Above 13,000", "Above 13,100", "Above 13,200"],
        rules_note="Measures Ferrari global vehicle shipments across calendar year 2026.",
        claim_text="This market happens on one specific event day (Jan 31, 2028) and covers only Italy.",
        what_to_check=[
            "Is 'Jan 31, 2028' the event day or just the venue close date?",
            "Does 'total car shipments in 2026' describe one day or a whole year worldwide?",
        ],
        correct_answer="false",
        rule_tip="'In 2026' spans the full year (no single day), and worldwide company totals go under Global.",
        explanation="False on both counts: 'in 2026' is a whole-year window rather than a single day, and total Ferrari shipments are Global.",
    ),
    _claim_card(
        item_key="ex_claim_4",
        market_id=58495125,
        title="Oscars 2027: Best Supporting Actor Winner",
        source="Polymarket",
        category="Entertainment",
        date_line="Ceremony date not shown on card (venue market end Jul 1, 2027)",
        outcomes=["Andrew Garfield", "Paul Giamatti", "John Leguizamo", "Sam Rockwell"],
        rules_note="No ceremony calendar date is printed in the market description.",
        claim_text="The ceremony happens on March 7, 2027.",
        what_to_check=[
            "Read only what is printed on the card — do not look dates up elsewhere.",
            "Does the card state March 7, 2027 anywhere?",
        ],
        correct_answer="cant_tell",
        rule_tip="Never guess or search outside the card. If the date is missing, choose Can't tell.",
        explanation="Can't tell. The card only prints the venue market end date (Jul 1, 2027) and never states the ceremony day.",
    ),
    _claim_card(
        item_key="ex_claim_5",
        market_id=72559511,
        title="Highest temperature in Denver on November 28?",
        source="Polymarket",
        category="Weather",
        date_line="Event day Nov 28, 2026",
        outcomes=["60°F or higher", "58-59°F", "56-57°F", "54-55°F"],
        rules_note="Official daily high temperature reading in Denver on Nov 28.",
        claim_text="Denver is a place rather than a named person/company, so this Local card happens on Nov 28, 2026.",
        what_to_check=[
            "Is Denver a city/place (Local)?",
            "Is Nov 28 stated directly in the title?",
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
        source="Polymarket",
        category="Hockey",
        date_line="Season resolves by Apr 16, 2027",
        outcomes=["Yes", "No"],
        rules_note="NHL season playoff qualification for the San Jose Sharks.",
        claim_text="The San Jose Sharks are named in the title, and this spans multiple games across the season rather than one day.",
        what_to_check=["Team named in title?", "Season outcome vs one single game day?"],
    ),
    _claim_card(
        item_key="claim:13791886",
        market_id=13791886,
        title="Will Trump meet with Kim Jong Un in 2026?",
        source="Polymarket",
        category="Politics",
        date_line="Deadline window through Dec 31, 2026",
        outcomes=["Yes", "No"],
        rules_note="Resolves Yes if Donald Trump and Kim Jong Un meet at any point during 2026.",
        claim_text="Because the meeting could happen on any day in 2026, there is no single event day and the scope is Global.",
        what_to_check=["Could it happen on any day in 2026?", "Does it involve two countries?"],
    ),
    _claim_card(
        item_key="claim:56722496",
        market_id=56722496,
        title="Pro Football: Cowboys vs. Commanders Season Series Winner",
        source="Polymarket",
        category="Football",
        date_line="Season resolves Jan 12, 2027",
        outcomes=["Cowboys", "Tie", "Commanders"],
        rules_note="Regular-season head-to-head series between Dallas Cowboys and Washington Commanders.",
        claim_text="Both teams (Cowboys and Commanders) should be tagged, covering a multi-game US NFL series.",
        what_to_check=["Are both teams named in the title?", "Does a season series span more than one game day?"],
    ),
    _claim_card(
        item_key="claim:60629708",
        market_id=60629708,
        title="New Zealand Prime Minister after the election?",
        source="Kalshi",
        category="Politics",
        date_line="Venue market end Nov 7, 2027 (election day not stated on card)",
        outcomes=["Christopher Luxon", "Chris Hipkins", "Chlöe Swarbrick", "David Seymour"],
        rules_note="Card does not list the confirmed election calendar date.",
        claim_text="The exact date voters go to the polls is already printed on this card as November 7, 2027.",
        what_to_check=["Is Nov 7, 2027 proven to be election day, or only the venue's market-end timestamp?"],
    ),
    _claim_card(
        item_key="claim:67356149",
        market_id=67356149,
        title="Will the 5-year Treasury yield hit 5.00% before 2027?",
        source="Polymarket",
        category="Economics",
        date_line="Window ends Jan 1, 2027",
        outcomes=["Yes", "No"],
        rules_note="US 5-year Treasury yield benchmark reaching 5.00% or higher at any time before 2027.",
        claim_text="This covers a US benchmark rate with a 'before 2027' window rather than a single fixed day.",
        what_to_check=["Is a 'before 2027' target a window or a single day?", "Is Treasury yield a US macro benchmark?"],
    ),
    _claim_card(
        item_key="claim:71196163",
        market_id=71196163,
        title="Eurovision 2027: Public Vote Winner",
        source="Polymarket",
        category="Entertainment",
        date_line="Grand Final May 16, 2027",
        outcomes=["Israel", "Ukraine", "Romania", "France"],
        rules_note="Televote winner of the 2027 Eurovision Song Contest.",
        claim_text="This is a multi-country competition so its scope is Global (international), not US-only.",
        what_to_check=["Is Eurovision US-only or multi-country?", "Do countries appear in the outcomes?"],
    ),
    _claim_card(
        item_key="claim:70733228",
        market_id=70733228,
        title="Israel x Iran ceasefire continues through November 30?",
        source="Polymarket",
        category="Geopolitics",
        date_line="Window through Nov 30, 2026",
        outcomes=["Yes", "No"],
        rules_note="Tests whether a ceasefire holds through the end of November 30.",
        claim_text="Both Israel and Iran are named directly in the title, and the scope is Global.",
        what_to_check=["Are both countries named in the title?", "Is this international geopolitics (Global)?"],
    ),
    _claim_card(
        item_key="claim:68806126",
        market_id=68806126,
        title="3rd Largest Company end of November 2026?",
        source="Polymarket",
        category="Tech",
        date_line="Snapshot date Nov 30, 2026",
        outcomes=["NVIDIA", "Microsoft", "Alphabet", "TSMC"],
        rules_note="Global market-cap ranking at market close on Nov 30, 2026.",
        claim_text="No company name appears in the market title itself — companies appear only as candidates.",
        what_to_check=["Read only the title words: '3rd Largest Company end of November 2026?'", "Is any specific company written in the title?"],
    ),
)

_CLAIM_KNOWN_CLEAN_ITEMS: tuple[dict[str, Any], ...] = (
    _claim_card(
        item_key="claim:5455924",
        market_id=5455924,
        title="Will China invade Taiwan by December 31, 2027?",
        source="Polymarket",
        category="Geopolitics",
        date_line="Deadline window through Dec 31, 2027",
        outcomes=["Yes"],
        rules_note="Resolves Yes if an invasion occurs at any point on or before Dec 31, 2027.",
        claim_text="A 'by December 31, 2027' market has no single event day and includes both China and Taiwan under Global.",
        what_to_check=["Does 'by' mean any day in the window?", "Are both China and Taiwan named?"],
        expected_answer="true",
        false_alarm_answers=("false",),
        check_explanation="Known clean: 'by December 31, 2027' is a deadline window (no single day), naming China and Taiwan under Global.",
    ),
    _claim_card(
        item_key="claim:61373121",
        market_id=61373121,
        title="Will Boca Juniors be relegated from the 2026 Liga Profesional (Argentina)?",
        source="Polymarket",
        category="Soccer",
        date_line="2026 league season",
        outcomes=["No", "Yes"],
        rules_note="Single domestic league table outcome in Argentina.",
        claim_text="Boca Juniors is the named team, and Argentina tells us which country this domestic league is in.",
        what_to_check=["Is Boca Juniors named in the title?", "Does Argentina name the league's single country?"],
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
        source="Polymarket",
        category="Economics",
        date_line="Full month of November 2026",
        outcomes=["Yes", "No"],
        rules_note="Hits Yes if MU trades at $840+ at any moment during November 2026.",
        claim_text="This market can only settle on one single day (December 1) and tracks a European company worldwide.",
        what_to_check=["Does 'hit $840 in November' happen on one day or any day in the month?", "Is Micron (MU) a US stock?"],
        expected_answer="false",
        accepted_catch_answers=("false",),
        check_explanation="Planted mistake: hitting a price target 'in November' is a month-long window (not Dec 1 alone), and Micron (MU) is a US company.",
    ),
    _claim_card(
        item_key="claim:70136122",
        market_id=70136122,
        title="Vermont House Orleans-3 winner? (2028)",
        source="Kalshi",
        category="Politics",
        date_line="Venue contract expiration May 7, 2029",
        outcomes=["Democratic party", "Republican party"],
        rules_note="State legislative district race in Vermont.",
        claim_text="Because Kalshi's contract expires on May 7, 2029, voters in Vermont cast ballots on May 7, 2029.",
        what_to_check=["Is May 7, 2029 the real election day, or just the later venue settlement date?"],
        expected_answer="false",
        accepted_catch_answers=("false",),
        check_explanation="Planted mistake: May 7, 2029 is the venue settlement date months after the November 2028 election.",
    ),
)


_COMPARE_EXAMPLES: tuple[dict[str, Any], ...] = (
    _compare_card(
        item_key="ex_compare_1",
        prompt="Which card is clearer and better formed for a casual reader?",
        context_line="Grouped NHL player milestone card",
        card_a={
            "label": "Card A",
            "title": "Who will record 100+ points? (2026-27 NHL)",
            "subtitle": "Grouped contenders · Hockey",
            "bullets": ["Connor McDavid · 74%", "Leon Draisaitl · 61%", "Nathan MacKinnon · 58%"],
        },
        card_b={
            "label": "Card B",
            "title": "Will Adam Fantilli record 100+ points? vs Adam Fox 100+ points?",
            "subtitle": "Two separate 4% long-shot props stacked",
            "bullets": ["Adam Fantilli: Yes", "Adam Fox: Yes", "Same template split across 72 tiny cards"],
        },
        what_to_check=["Does Card A group contenders cleanly on one clear market?", "Do probabilities stay clean and readable?"],
        correct_answer="a",
        rule_tip="One grouped contenders card beats repeating dozens of nearly identical tiny yes/no tiles.",
        explanation="Card A is better: one clear market grouping top NHL contenders instead of two disconnected long-shot props.",
    ),
    _compare_card(
        item_key="ex_compare_2",
        prompt="Which card states its time and condition more clearly?",
        context_line="US Senate / primary race card",
        card_a={
            "label": "Card A",
            "title": "Democratic nominee",
            "subtitle": "Unclear race",
            "bullets": ["Candidate list missing district number", "No date or state shown"],
        },
        card_b={
            "label": "Card B",
            "title": "Texas 38th District: Democratic Primary Nominee",
            "subtitle": "Politics · Resolves Mar 2026",
            "bullets": ["Names the exact district (TX-38)", "Names the specific party & race"],
        },
        what_to_check=["Can a reader tell immediately which race this card is about?"],
        correct_answer="b",
        rule_tip="A market card must name the exact race or condition in plain English.",
        explanation="Card B is better: 'Democratic nominee' alone leaves out which state and seat; Card B gives TX-38 and the exact primary.",
    ),
    _compare_card(
        item_key="ex_compare_3",
        prompt="Which card handles a temperature ladder better?",
        context_line="Daily city weather forecast",
        card_a={
            "label": "Card A",
            "title": "Highest temperature in Denver on Nov 28",
            "subtitle": "Weather · Ordered temperature ranges",
            "bullets": ["60°F or higher", "58–59°F", "56–57°F", "54–55°F"],
        },
        card_b={
            "label": "Card B",
            "title": "Highest temperature in Denver on Nov 28",
            "subtitle": "Weather · Unordered buckets",
            "bullets": ["54–55°F", "60°F or higher", "56–57°F", "58–59°F"],
        },
        what_to_check=["Are numeric buckets sorted cleanly from top to bottom or scrambled?"],
        correct_answer="a",
        rule_tip="Numeric ranges should read in natural numeric order, never scrambled.",
        explanation="Card A is better: the buckets walk cleanly down in numeric order (60°F+, 58-59, 56-57, 54-55), while Card B jumps around.",
    ),
    _compare_card(
        item_key="ex_compare_4",
        prompt="Compare these two versions of the same sports market.",
        context_line="Equivalent headline rewrite",
        card_a={
            "label": "Card A",
            "title": "NFC North Division Winner",
            "subtitle": "Kalshi · Football · Resolves Jan 2027",
            "bullets": ["Chicago", "Minnesota", "Detroit", "Green Bay"],
        },
        card_b={
            "label": "Card B",
            "title": "NFC North Division Winner",
            "subtitle": "Polymarket · Football · Resolves Jan 2027",
            "bullets": ["Chicago", "Minnesota", "Detroit", "Green Bay"],
        },
        what_to_check=["Is either card clearer, or do both give a reader the exact same information cleanly?"],
        correct_answer="tie",
        rule_tip="If two cards are equally clear to a reader, tap About the same instead of forcing a pick.",
        explanation="About the same. Both show the exact same clean title, sport, resolution window, and division teams.",
    ),
    _compare_card(
        item_key="ex_compare_5",
        prompt="Which card uses plain probability-first language without betting jargon?",
        context_line="Home page summary style check",
        card_a={
            "label": "Card A",
            "title": "Oscars 2027: Best Picture Winner",
            "subtitle": "Entertainment · Kalshi & Polymarket",
            "bullets": ["Uses -180 / +240 moneyline prices", "Headline says 'Oddsmakers set chalk at -180'"],
        },
        card_b={
            "label": "Card B",
            "title": "Oscars 2027: Best Picture Winner",
            "subtitle": "Entertainment · Kalshi & Polymarket",
            "bullets": ["Uses plain percents across contenders", "Headline states the leading contender and percent clearly"],
        },
        what_to_check=["Does the card translate odds into plain probabilities instead of betting slang?"],
        correct_answer="b",
        rule_tip="Bain Luck speaks probability-first in plain English — no -180/+240 or betting slang.",
        explanation="Card B is better: casual readers want intuitive percentages in plain English, never American betting lines.",
    ),
)

_COMPARE_REAL_ITEMS: tuple[dict[str, Any], ...] = (
    _compare_card(
        item_key="compare:final_four_vs_split",
        prompt="Which card gives a reader a better view of the Final Four race?",
        context_line="2027 NCAA Men's Basketball Final Four · grouping-candidates-2026-11",
        card_a={
            "label": "Card A",
            "title": "Who will reach the 2027 NCAA Men's Basketball Final Four?",
            "subtitle": "Grouped field · Basketball",
            "bullets": ["Shows top contenders in one place", "Single grouped title instead of 60 team tiles"],
        },
        card_b={
            "label": "Card B",
            "title": "Will Auburn reach the 2027 NCAA Men's Basketball Final Four?",
            "subtitle": "Single-team prop · Basketball",
            "bullets": ["Yes / No for Auburn only", "Other 59 schools stay in separate cards"],
        },
        what_to_check=["Which layout is more engaging for discovering the race?"],
    ),
    _compare_card(
        item_key="compare:cfb_wins_family",
        prompt="Which framing helps a casual football fan more?",
        context_line="College Football Regular Season Wins · grouping-candidates-2026-11",
        card_a={
            "label": "Card A",
            "title": "NCAA Football: Alabama 2026 Win Total",
            "subtitle": "Single team over/under thresholds",
            "bullets": ["Shows Alabama's win-total distribution directly", "Focused on one marquee team"],
        },
        card_b={
            "label": "Card B",
            "title": "College Football: Regular Season Wins",
            "subtitle": "Multi-team template family (Washington, Vanderbilt, ...)",
            "bullets": ["Compares regular-season win bars across teams side by side"],
        },
        what_to_check=["Which card is easier to understand at a glance on a phone screen?"],
    ),
    _compare_card(
        item_key="compare:next_team_player_cards",
        prompt="Which version of player-movement markets belongs on Discover?",
        context_line="Next Team markets · grouping-candidates-2026-11",
        card_a={
            "label": "Card A",
            "title": "Maxx Crosby's Next Team",
            "subtitle": "Single player destinations · Kalshi",
            "bullets": ["Lists destination teams for one player cleanly"],
        },
        card_b={
            "label": "Card B",
            "title": "Next Team (Maxx Crosby · Tyreek Hill · +51 players)",
            "subtitle": "Combined mega-container",
            "bullets": ["53 unrelated players under one generic heading"],
        },
        what_to_check=["Should unrelated players be merged into one huge 'Next Team' bucket or kept per player?"],
    ),
    _compare_card(
        item_key="compare:ap_poll_rank",
        prompt="Compare how these two AP Poll cards frame the market.",
        context_line="College Basketball AP Poll · grouping-candidates-2026-11",
        card_a={
            "label": "Card A",
            "title": "College Basketball (M): #1 Ranked Team on Dec 21 AP Poll",
            "subtitle": "Specific date & slot (#1 on Dec 21)",
            "bullets": ["Clear poll week and single #1 slot"],
        },
        card_b={
            "label": "Card B",
            "title": "College Basketball (M): Top Ranked Teams AP Poll",
            "subtitle": "Combines Top 5 and Top 10 cuts across Apr 6",
            "bullets": ["Mixes Top 5 and Top 10 thresholds in one container"],
        },
        what_to_check=["Which card has one clean meaning a reader immediately grasps?"],
    ),
    _compare_card(
        item_key="compare:grammy_title_clarity",
        prompt="Which Grammy category presentation is cleaner?",
        context_line="Entertainment awards · cu_dev_200_v1",
        card_a={
            "label": "Card A",
            "title": "Grammy Winner: Best Rap Song",
            "subtitle": "Kalshi · Entertainment · 4 top nominees",
            "bullets": ["E85", "Girl, Get Up", "ErrTime", "Spend Dat"],
        },
        card_b={
            "label": "Card B",
            "title": "Grammy Winner · Best Traditional R&B Performance",
            "subtitle": "Kalshi · Entertainment · 4 top nominees",
            "bullets": ["Beautiful People", "My Muse", "Can't Let Go", "I Found Myself"],
        },
        what_to_check=["Compare clarity and readability between the two cards (tap About the same if equally clear)."],
    ),
    _compare_card(
        item_key="compare:ai_deadline_vs_single",
        prompt="Which framing is clearer for a release deadline market?",
        context_line="Tech release timing · cu_dev_200_v1 #71397282",
        card_a={
            "label": "Card A",
            "title": "Next GPT Sol (6.3+) released by...?",
            "subtitle": "Grouped date milestones · Polymarket",
            "bullets": ["December 31", "January 31", "February 28"],
        },
        card_b={
            "label": "Card B",
            "title": "Next GPT Sol (6.3+) released by January 31?",
            "subtitle": "Single date cutoff only",
            "bullets": ["Yes / No for Jan 31 only", "Hides earlier/later date curve"],
        },
        what_to_check=["Does seeing all deadline milestones together tell a better story than one Yes/No cutoff?"],
    ),
)

_COMPARE_KNOWN_CLEAN_ITEMS: tuple[dict[str, Any], ...] = (
    _compare_card(
        item_key="compare:eurovision_public_vote_2027",
        prompt="Compare these two versions of the Eurovision card.",
        context_line="Entertainment · Eurovision 2027",
        card_a={
            "label": "Card A",
            "title": "Eurovision 2027: Public Vote Winner",
            "subtitle": "Polymarket · Grand Final May 16, 2027",
            "bullets": ["Israel", "Ukraine", "Romania", "France"],
        },
        card_b={
            "label": "Card B",
            "title": "Eurovision 2027: Public Vote Winner",
            "subtitle": "Polymarket · Grand Final May 16, 2027",
            "bullets": ["Israel", "Ukraine", "Romania", "France"],
        },
        what_to_check=["If two cards present identical clean data, pick About the same."],
        expected_answer="tie",
        false_alarm_answers=("a", "b"),
        check_explanation="Known clean tie: both cards have identical clear text, date, and contenders.",
    ),
    _compare_card(
        item_key="compare:voice_season_30_70160372",
        prompt="Which Voice Season 30 card is ready for readers?",
        context_line="Entertainment · The Voice Season 30",
        card_a={
            "label": "Card A",
            "title": "The Voice Season 30 · 2nd Place",
            "subtitle": "Kalshi · Entertainment · Resolves Dec 31, 2026",
            "bullets": ["Brianna Cameron", "Joey Henley", "Connor Closs", "Koumba Diallo"],
        },
        card_b={
            "label": "Card B",
            "title": "The Voice Season 30 · 2nd",
            "subtitle": "Entertainment · No date shown",
            "bullets": ["Brianna C.", "Joey H.", "Missing resolution context"],
        },
        what_to_check=["Compare completeness of title, contender names, and date context."],
        expected_answer="a",
        false_alarm_answers=("b",),
        check_explanation="Known clean winner: Card A gives the complete title, full contender names, and resolution date.",
    ),
)

_COMPARE_PLANTED_ITEMS: tuple[dict[str, Any], ...] = (
    _compare_card(
        item_key="compare:china_philippines_57017758",
        prompt="Which China-Philippines market card matches Bain Luck's voice?",
        context_line="Geopolitics · China x Philippines",
        card_a={
            "label": "Card A",
            "title": "China x Philippines military clash before 2027?",
            "subtitle": "Polymarket · Geopolitics · Deadline window through Dec 31, 2026",
            "bullets": ["Uses -450 / +320 American odds", "Label says 'CHALK BET RESOLVED AT EXPIRY'"],
        },
        card_b={
            "label": "Card B",
            "title": "China x Philippines military clash before 2027?",
            "subtitle": "Polymarket · Geopolitics · Deadline window through Dec 31, 2026",
            "bullets": ["Clear Yes / No probabilities", "Plain-English date and scope"],
        },
        what_to_check=["Spot whether either card sneaks in betting-line jargon or unclear wording."],
        expected_answer="b",
        accepted_catch_answers=("b",),
        check_explanation="Planted mistake on Card A: raw -450/+320 American betting odds and 'CHALK BET' violate Bain Luck's plain probability voice.",
    ),
    _compare_card(
        item_key="compare:spx_close_114285",
        prompt="Which S&P 500 card is accurate to its title?",
        context_line="Economics · S&P 500 Year-End Close",
        card_a={
            "label": "Card A",
            "title": "What will S&P 500 (SPX) close at end of 2026?",
            "subtitle": "Polymarket · Economics · Year-end close Dec 31, 2026",
            "bullets": ["Ordered ranges: $7,500-$8,000 down to <$6,000", "Date matches end of 2026"],
        },
        card_b={
            "label": "Card B",
            "title": "What will S&P 500 (SPX) close at end of 2026?",
            "subtitle": "Economics · Listed as ending yesterday in Nov 2024",
            "bullets": ["Mismatch between title (end of 2026) and date (2024)"],
        },
        what_to_check=["Does either card show a broken date contradicting its own headline?"],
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
        source="Polymarket",
        category="Politics",
        date_line="Resolves Nov 30, 2026",
        probability_text="88% leading contender",
        outcomes=["Alberto Núñez Feijóo leads at 88%"],
        issue_context="Headline, leader, percentage, and date all line up cleanly.",
        what_to_check=["Is the headline interesting and grammatical?", "Do numbers and names match?"],
        correct_answer="keep",
        rule_tip="Use Keep when a card reads cleanly for a casual fan with no missing or broken facts.",
        explanation="Keep. It states who leads, the exact probability (88%), and when it resolves in plain English.",
    ),
    _triage_card(
        item_key="ex_triage_2",
        title="By December 31",
        headline="By December 31",
        source="Discover Bundle",
        category="Tech",
        date_line="Deadline roundup",
        probability_text=None,
        outcomes=["Missing summary headline; repeats the bare container name"],
        issue_context="The card title and headline say only 'By December 31' without naming what happens by Dec 31.",
        what_to_check=["Would a reader scrolling Discover know what this card is actually about?"],
        correct_answer="fix",
        rule_tip="Use Fix when the underlying topic is real, but the headline or context needs repair before showing it.",
        explanation="Fix. Readers cannot tell what is supposed to happen by December 31 until a concrete summary headline is written.",
    ),
    _triage_card(
        item_key="ex_triage_3",
        title="Jensen Huang divorce?",
        headline="14% probability",
        source="Polymarket",
        category="Tech",
        date_line="Resolves Apr 1, 2027",
        probability_text="14% Yes",
        outcomes=["Yes (14%)"],
        issue_context="Intrusive personal gossip market unrelated to public tech products, policy, or competitions.",
        what_to_check=["Does this belong in a general-audience discovery feed, or should it be dropped?"],
        correct_answer="drop",
        rule_tip="Use Drop for intrusive personal gossip, spam, duplicate noise, or unintelligible markets.",
        explanation="Drop. Personal divorce speculation does not belong on Discover even though the odds exist upstream.",
    ),
    _triage_card(
        item_key="ex_triage_4",
        title="Spain General Election Winner",
        headline="PSOE leads at 98%",
        source="Kalshi + Polymarket",
        category="Politics",
        date_line="Resolves Nov 30, 2026",
        probability_text="98% leading contender",
        outcomes=["PSOE leads at 98%"],
        issue_context="Two sources agree, plain-English headline, clear probability.",
        what_to_check=["Is everything clear, accurate, and fit for readers?"],
        correct_answer="keep",
        rule_tip="Cross-source markets with clear titles and plain probabilities are solid Keep cards.",
        explanation="Keep. Clear election market backed by both Kalshi and Polymarket with no confusing jargon.",
    ),
    _triage_card(
        item_key="ex_triage_5",
        title="China Chip Manufacturing Export Restrictions (MATCH ACT) become law?",
        headline="China Chip Manufacturing Export Restrictions (MATCH... shifted since Nov 19",
        source="Polymarket",
        category="Tech",
        date_line="Resolves Jan 1, 2028",
        probability_text="56% Yes",
        outcomes=["Yes (56%)"],
        issue_context="Notice how the headline cuts off mid-word at 'MATCH...' right above the exact same full title.",
        what_to_check=["Is the headline cut off or repeating the title awkwardly?"],
        correct_answer="fix",
        rule_tip="Truncated ellipsis headlines ('MATCH...') or redundant copy earn Fix rather than Keep.",
        explanation="Fix. The headline cuts off with 'MATCH...' and misses saying which way the probability moved.",
    ),
)

_TRIAGE_REAL_ITEMS: tuple[dict[str, Any], ...] = (
    _triage_card(
        item_key="triage:68948432",
        title="MLB Playoffs: Team to advance to 2027 World Series",
        headline="Milwaukee Brewers lead at 28%",
        source="Polymarket",
        category="Baseball",
        date_line="2027 MLB Playoffs",
        probability_text="28% leader",
        outcomes=["Milwaukee Brewers (28%)"],
        issue_context="Real Discover slate card from ranking_slate_d2cc84c651b109d6.",
        what_to_check=["Does the card read cleanly and accurately for baseball fans?"],
    ),
    _triage_card(
        item_key="triage:61380674",
        title="Will Boston Bruins advance to the Second Round of the 2027 Stanley Cup Playoffs?",
        headline="Up 39 points since Sep 18",
        source="Polymarket",
        category="Hockey",
        date_line="Resolves May 5, 2027",
        probability_text="52% Yes",
        outcomes=["Yes (52%)"],
        issue_context="Real Discover slate card showing single-team playoff movement.",
        what_to_check=["Does 'Up 39 points since Sep 18' clearly tell the story alongside 52% Yes?"],
    ),
    _triage_card(
        item_key="triage:112818",
        title="Will the House impeach Trump?",
        headline=None,
        source="Kalshi",
        category="Politics",
        date_line="Window through Jan 1, 2028",
        probability_text="60% Yes",
        outcomes=["Yes (60%)"],
        issue_context="Real Discover slate card with no custom headline yet.",
        what_to_check=["Is the bare market + 60% Yes enough to keep, or does it need a better headline/drop?"],
    ),
    _triage_card(
        item_key="triage:60626093",
        title="Kimi (Moonshot AI) IPO?",
        headline=None,
        source="Polymarket",
        category="Tech",
        date_line="Window through Jul 1, 2027",
        probability_text="49% Yes",
        outcomes=["Yes (49%)"],
        issue_context="Real Discover slate card with a bare title and no headline sentence.",
        what_to_check=["Does a casual reader know what 'Kimi (Moonshot AI) IPO?' means as-is?"],
    ),
    _triage_card(
        item_key="triage:roundup_oscars",
        title="Oscars Best Picture",
        headline="The Odyssey leads Best Picture at 53%, with 6 contenders at 75% or better to be nominated",
        source="Discover Roundup",
        category="Entertainment",
        date_line="2027 Awards Season",
        probability_text="53% leader",
        outcomes=["The Odyssey (53%) leads Best Picture"],
        issue_context="Real Discover editorial roundup bundle.",
        what_to_check=["Is the story clear and engaging for general readers?"],
    ),
    _triage_card(
        item_key="triage:roundup_musk",
        title="Elon Musk side quests",
        headline="Visiting Mars in his lifetime is the likeliest Elon Musk side quest at 12%, with buying Ryanair at 6%",
        source="Discover Roundup",
        category="Culture",
        date_line="Long-horizon roundup",
        probability_text="12% top item",
        outcomes=["Visiting Mars (12%)", "Buying Ryanair (6%)"],
        issue_context="Real Discover culture roundup bundle.",
        what_to_check=["Keep for Discover, fix a wording issue, or drop as filler?"],
    ),
)

_TRIAGE_KNOWN_CLEAN_ITEMS: tuple[dict[str, Any], ...] = (
    _triage_card(
        item_key="triage:roundup_stage_cover",
        title="Stage & Screen Milestones",
        headline="Tame Impala headlining Coachella 2027 is at 99%, with Timothée Chalamet hosting SNL at 98%",
        source="Discover Roundup",
        category="Entertainment",
        date_line="2027 Entertainment Calendar",
        probability_text="99% / 98%",
        outcomes=["Coachella headliner (99%)", "SNL host (98%)"],
        issue_context="Real Discover culture/entertainment roundup.",
        what_to_check=["Are the topic, names, and numbers crisp and reader-ready?"],
        expected_answer="keep",
        false_alarm_answers=("fix", "drop"),
        check_explanation="Known clean: crisp entertainment roundup with exact names and probabilities.",
    ),
    _triage_card(
        item_key="triage:roundup_big_champs",
        title="Major Championships 2027",
        headline="Jeremiah Smith for the Heisman Trophy is at 86%, with Victor Wembanyama for NBA MVP at 51%",
        source="Discover Roundup",
        category="Sports",
        date_line="2027 Award Races",
        probability_text="86% / 51%",
        outcomes=["Heisman Trophy (86%)", "NBA MVP (51%)"],
        issue_context="Real Discover sports awards roundup.",
        what_to_check=["Is every sport, player, award, and percentage crystal clear?"],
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
        source="Polymarket",
        category="Economics",
        date_line="June 2027 FOMC",
        probability_text="64% Yes",
        outcomes=["Yes (64%)"],
        issue_context="Discover economics feed candidate.",
        what_to_check=["Does the headline read as a complete sentence or cut off mid-thought?"],
        expected_answer="fix",
        accepted_catch_answers=("fix", "drop"),
        check_explanation="Planted mistake: the headline cuts off mid-sentence ('...after') and needs fixing.",
    ),
    _triage_card(
        item_key="triage:roundup_engaged_2026",
        title="Sydney Sweeney & Scooter Braun engaged before year end?",
        headline="29% probability before Dec 31",
        source="Polymarket",
        category="Entertainment",
        date_line="Through Dec 31, 2026",
        probability_text="29% Yes",
        outcomes=["Yes (29%)"],
        issue_context="Entertainment candidate from upstream market feed.",
        what_to_check=["Does this belong in Discover for casual fans, or should it be dropped/fixed?"],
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
        "intro": "Read the market card and decide whether the claim underneath matches what is printed on the card.",
        "instructions": [
            "Judge strictly from what is printed on the card — never look up dates or facts elsewhere.",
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
        "title": "Keep, fix, or drop a card",
        "short_label": "Keep / Fix / Drop",
        "intro": "Decide if a Discover card is ready for readers as-is, needs a headline/detail fix, or should be dropped.",
        "instructions": [
            "Keep: clear, accurate, interesting to a casual reader.",
            "Fix: real topic worth showing, but the headline is broken, cut off, or too vague.",
            "Drop: personal gossip, spam, or empty filler.",
        ],
        "choices": [
            {"value": "keep", "label": "Keep", "hint": "Good for readers right now"},
            {"value": "fix", "label": "Fix", "hint": "Worth keeping once wording or detail is fixed"},
            {"value": "drop", "label": "Drop", "hint": "Does not belong in the feed"},
        ],
        "examples": list(_TRIAGE_EXAMPLES),
        "real_items": list(_TRIAGE_REAL_ITEMS),
        "planted_items": list(_TRIAGE_PLANTED_ITEMS),
        "known_clean_items": list(_TRIAGE_KNOWN_CLEAN_ITEMS),
    },
}


def get_batch_spec(batch_id: str) -> dict[str, Any] | None:
    """Return raw batch specification (with check keys) or None if unknown."""
    return UNIFIED_LABEL_BATCHES.get(batch_id)


def get_mixed_batch_items(batch_id: str) -> list[dict[str, Any]]:
    """Return deterministically mixed batch items including server-side check metadata."""
    spec = UNIFIED_LABEL_BATCHES[batch_id]
    return mix_batch_items(
        spec["real_items"],
        planted_items=spec["planted_items"],
        known_clean_items=spec["known_clean_items"],
        seed=f"506a:{batch_id}",
        first_slot_real=True,
    )


def build_batch_payload(
    batch_id: str,
    *,
    completed_keys: set[str] | None = None,
    include_completed: bool = False,
) -> dict[str, Any]:
    """Build client-safe payload for ``GET /api/admin/ranking/label/batch/{batch_id}``."""
    spec = UNIFIED_LABEL_BATCHES[batch_id]
    mixed = get_mixed_batch_items(batch_id)
    done_keys = completed_keys or set()
    visible_raw = (
        mixed
        if include_completed
        else [item for item in mixed if item["item_key"] not in done_keys]
    )
    items = strip_check_answers(visible_raw)
    return {
        "batch_id": spec["batch_id"],
        "surface": spec["surface"],
        "question_kind": spec["question_kind"],
        "title": spec["title"],
        "short_label": spec["short_label"],
        "intro": spec["intro"],
        "instructions": list(spec["instructions"]),
        "choices": list(spec["choices"]),
        "examples": list(spec["examples"]),
        "total_items": len(mixed),
        "already_completed": len({item["item_key"] for item in mixed} & done_keys),
        "items": items,
    }


def list_batches_payload(
    completed_by_surface_slate: dict[tuple[str, str], set[str]] | None = None,
) -> list[dict[str, Any]]:
    """Build lightweight catalog summary for the batch picker."""
    counts = completed_by_surface_slate or {}
    out: list[dict[str, Any]] = []
    for batch_id, spec in UNIFIED_LABEL_BATCHES.items():
        mixed = get_mixed_batch_items(batch_id)
        done = len(counts.get((spec["surface"], batch_id), set()) & {m["item_key"] for m in mixed})
        out.append(
            {
                "batch_id": batch_id,
                "surface": spec["surface"],
                "question_kind": spec["question_kind"],
                "title": spec["title"],
                "short_label": spec["short_label"],
                "intro": spec["intro"],
                "example_count": len(spec["examples"]),
                "total_items": len(mixed),
                "completed_count": done,
            }
        )
    return out


def summarize_batch_rows(
    batch_id: str,
    rows: list[dict[str, Any]],
    *,
    grader: str | None = None,
    include_all_labelers: bool = True,
) -> dict[str, Any]:
    """Summarize completion, peer agreement, check metrics, and expert-vs-helper split."""
    spec = UNIFIED_LABEL_BATCHES[batch_id]
    mixed = get_mixed_batch_items(batch_id)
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
            },
        )
        # Most recent latest_grades entry sets expert flag and answer.
        bucket["expert"] = bool(r.get("expert"))
        bucket["answers"][r["item_key"]] = r["grade"]

    labeler_rows: list[dict[str, Any]] = []
    for g, bucket in sorted(by_labeler.items(), key=lambda kv: (-len(kv[1]["answers"]), kv[0].lower())):
        checks = score_labeler_checks(bucket["answers"], check_specs)
        peer = compute_peer_agreement(g, valid_rows)
        labeler_rows.append(
            {
                "grader": g,
                "expert": bucket["expert"],
                "pool": "expert_gold" if bucket["expert"] else "helper_separate",
                "done_count": len(bucket["answers"]),
                "peer_overlap_items": peer["peer_overlap_items"],
                "peer_matched_items": peer["peer_matched_items"],
                "peer_agreement_rate": peer["peer_agreement_rate"],
                **checks,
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
            "other_labeler_count": len(by_labeler),
        }
        focus_checks = score_labeler_checks({}, check_specs)
        focus_expert = False

    visible_labeler_rows = (
        labeler_rows
        if include_all_labelers
        else [row for row in labeler_rows if focus_grader and row["grader"] == focus_grader]
    )

    return {
        "batch_id": batch_id,
        "surface": spec["surface"],
        "question_kind": spec["question_kind"],
        "title": spec["title"],
        "total_items": len(mixed),
        "grader": focus_grader,
        "grader_expert": focus_expert,
        "grader_pool": "expert_gold" if focus_expert else "helper_separate",
        "done_count": focus_peer["done_count"],
        "peer_overlap_items": focus_peer["peer_overlap_items"],
        "peer_matched_items": focus_peer["peer_matched_items"],
        "peer_agreement_rate": focus_peer["peer_agreement_rate"],
        "other_labeler_count": focus_peer["other_labeler_count"],
        "check_performance": focus_checks,
        "helper_rows_kept_apart": True,
        "labelers": visible_labeler_rows,
        "expert_labeler_count": sum(1 for row in labeler_rows if row["expert"]),
        "helper_labeler_count": sum(1 for row in labeler_rows if not row["expert"]),
    }
