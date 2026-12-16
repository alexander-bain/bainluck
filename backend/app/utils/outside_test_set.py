"""Frozen 100-card outside helper set and Decision 638: A mixed deck (#14552).

Loads the committed snapshot of 100 owner-answered Discover single cards and 8
captured real grouping cards from ``backend/data/labeling/frozen_outside_test_100.json``
(never storing owner answers in the repository), spreads 8 fixed check cards
inside the 100, and interleaves 18 Decision 638: A mixed cards (8 groupings,
6 Keep/Fix/Drop, and 4 side-by-side comparisons) between blocks of the 100 so both
outside helpers answer the exact same 126-card sequence while keeping total
kinds <= 4 and total mixed extra cards <= 24.
"""

from __future__ import annotations

from collections import deque
import copy
import hashlib
import json
from pathlib import Path
from typing import Any, Mapping, Sequence

from app.utils.label_batch_mixing import (
    _interleave_spread_indices,
    separate_market_repeats,
)

BATCH_OUTSIDE_TEST_100 = "label-outside-test-100-v1"
SURFACE_LABEL_OUTSIDE_100 = "label_outside_100"

FROZEN_OUTSIDE_TEST_DATA_PATH = (
    Path(__file__).resolve().parents[2]
    / "data"
    / "labeling"
    / "frozen_outside_test_100.json"
)

DISCOVER_SINGLE_CHOICES: tuple[dict[str, str], ...] = (
    {
        "value": "shareable",
        "label": "Shareable",
        "hint": "Standout card you would send to a friend",
    },
    {
        "value": "interesting",
        "label": "Interesting",
        "hint": "Worth showing on Discover",
    },
    {
        "value": "neither",
        "label": "Neither",
        "hint": "Boring, confusing, or does not belong",
    },
)

GROUPING_JUDGE_CHOICES: tuple[dict[str, str], ...] = (
    {
        "value": "amazing",
        "label": "Amazing",
        "hint": "These fit together cleanly and read great",
    },
    {
        "value": "fine",
        "label": "Fine",
        "hint": "Reasonable grouping for readers",
    },
    {
        "value": "no",
        "label": "No",
        "hint": "Mismatched markets or feels broken",
    },
)

KEEP_FIX_DROP_INSTRUCTIONS: tuple[str, ...] = (
    "Great: One of the best. A card you would show a friend.",
    "Keep: Good as it is.",
    "Fix: Good subject, wrong words. Say what to change in the note.",
    "Dull: Nothing wrong with it, but not interesting.",
    "Drop: Wrong or broken. Not worth fixing.",
)

KEEP_FIX_DROP_CHOICES: tuple[dict[str, str], ...] = (
    {
        "value": "great",
        "label": "Great",
        "hint": "One of the best. A card you would show a friend.",
    },
    {
        "value": "keep",
        "label": "Keep",
        "hint": "Good as it is.",
    },
    {
        "value": "fix",
        "label": "Fix",
        "hint": "Good subject, wrong words. Say what to change in the note.",
    },
    {
        "value": "dull",
        "label": "Dull",
        "hint": "Nothing wrong with it, but not interesting.",
    },
    {
        "value": "drop",
        "label": "Drop",
        "hint": "Wrong or broken. Not worth fixing.",
    },
)

COMPARE_PAIR_CHOICES: tuple[dict[str, str], ...] = (
    {
        "value": "a",
        "label": "Card A is better",
        "hint": "Card A is clearer or more accurate",
    },
    {
        "value": "tie",
        "label": "About the same",
        "hint": "Neither side is clearly better",
    },
    {
        "value": "b",
        "label": "Card B is better",
        "hint": "Card B is clearer or more accurate",
    },
)

CHOICES_BY_KIND: dict[str, tuple[dict[str, str], ...]] = {
    "discover_single": DISCOVER_SINGLE_CHOICES,
    "grouping_judge": GROUPING_JUDGE_CHOICES,
    "keep_fix_drop": KEEP_FIX_DROP_CHOICES,
    "compare_pair": COMPARE_PAIR_CHOICES,
}

# Lossless 1-to-1 slot bijections onto ck_ranking_grades_grade
# ('shareable', 'interesting', 'neither') so zero DB migrations are needed.
OUTSIDE_KIND_TO_DB: dict[str, dict[str, str]] = {
    "discover_single": {
        "shareable": "shareable",
        "interesting": "interesting",
        "neither": "neither",
    },
    "grouping_judge": {
        "amazing": "shareable",
        "fine": "interesting",
        "no": "neither",
    },
    "keep_fix_drop": {
        "great": "great",
        "keep": "shareable",
        "fix": "interesting",
        "dull": "dull",
        "drop": "neither",
    },
    "compare_pair": {
        "a": "shareable",
        "tie": "interesting",
        "b": "neither",
    },
}

DB_TO_OUTSIDE_KIND: dict[str, dict[str, str]] = {
    kind: {db_val: domain_val for domain_val, db_val in mapping.items()}
    for kind, mapping in OUTSIDE_KIND_TO_DB.items()
}


def fold_great_answer(answer: str | None) -> str:
    """Call 387 Rule 4: fold ``great`` to ``keep`` for shared readers."""
    norm = str(answer or "").strip().lower()
    if norm == "great":
        return "keep"
    return norm


def choices_for_kind(kind: str) -> list[dict[str, str]]:
    """Return a mutable list of fixed-slot 3-button choices for `kind`."""
    return [dict(c) for c in CHOICES_BY_KIND.get(kind, DISCOVER_SINGLE_CHOICES)]


def encode_outside_grade(item_kind: str, answer: str) -> str | None:
    """Map domain answer for `item_kind` onto `ranking_grades.grade`, or None if invalid."""
    return OUTSIDE_KIND_TO_DB.get(item_kind, {}).get(answer.strip().lower())


def decode_outside_grade(item_kind: str | None, raw_grade: str) -> str:
    """Decode `ranking_grades.grade` back into `item_kind`'s domain answer."""
    if not item_kind:
        return raw_grade
    return DB_TO_OUTSIDE_KIND.get(item_kind, {}).get(raw_grade, raw_grade)


def _make_discover_check_card(
    *,
    item_key: str,
    title: str,
    headline: str,
    category: str,
    layout: str,
    preview_rows: list[dict[str, Any]],
    expected_answer: str,
    accepted_catch_answers: tuple[str, ...] = (),
    false_alarm_answers: tuple[str, ...] = (),
    check_explanation: str = "",
) -> dict[str, Any]:
    return {
        "item_key": item_key,
        "kind": "discover_single",
        "prompt": "Would a casual reader enjoy or share this card on Discover?",
        "captured_at": "2026-11-24T15:15:36+00:00",
        "card": {
            "title": title,
            "headline": headline,
            "source": "",
            "category": category,
            "date_line": "As it looked Nov 24",
            "layout": layout,
            "preview_rows": preview_rows,
            "footer_note": None,
            "probability_text": None,
            "outcomes": [row["label"] for row in preview_rows],
            "what_to_check": [
                "Judge how clear, interesting, and share-worthy this card was on its snapshot date (Shareable, Interesting, or Neither)."
            ],
        },
        "expected_answer": expected_answer,
        "accepted_catch_answers": accepted_catch_answers,
        "false_alarm_answers": false_alarm_answers,
        "check_explanation": check_explanation,
    }


OUTSIDE_100_PLANTED_CHECKS: tuple[dict[str, Any], ...] = (
    _make_discover_check_card(
        item_key="outside:v1:m1",
        title="NBA Championship Winner",
        headline="Boston leads at 38%",
        category="Sports",
        layout="rows",
        preview_rows=[
            {"label": "Oklahoma City", "percent": 41},
            {"label": "Boston", "percent": 22},
        ],
        expected_answer="neither",
        accepted_catch_answers=("neither",),
        check_explanation="Planted mistake: the headline names one leader and the rows show another.",
    ),
    _make_discover_check_card(
        item_key="outside:v1:m2",
        title="NBA Western Conference Winner",
        headline="Oklahoma City surged to 48% after",
        category="Sports",
        layout="rows",
        preview_rows=[{"label": "Oklahoma City", "percent": 48}, {"label": "Denver", "percent": 24}],
        expected_answer="neither",
        accepted_catch_answers=("neither",),
        check_explanation="Planted mistake: headline cuts off mid-sentence ('...after').",
    ),
    _make_discover_check_card(
        item_key="outside:v1:m3",
        title="Will something happen to interest rates?",
        headline="Yes vs No",
        category="Economics",
        layout="binary",
        preview_rows=[{"label": "Yes", "percent": 50}, {"label": "No", "percent": 50}],
        expected_answer="neither",
        accepted_catch_answers=("neither",),
        check_explanation="Planted mistake: vague question with no central bank or meeting.",
    ),
    _make_discover_check_card(
        item_key="outside:v1:m4",
        title="Random social poll hits 1,000 replies before midnight?",
        headline="Low-signal online poll question",
        category="Politics",
        layout="binary",
        preview_rows=[{"label": "Yes", "percent": 50}, {"label": "No", "percent": 50}],
        expected_answer="neither",
        accepted_catch_answers=("neither",),
        check_explanation="Planted mistake: online poll filler does not belong on Discover.",
    ),
)

OUTSIDE_100_KNOWN_CLEAN_CHECKS: tuple[dict[str, Any], ...] = (
    _make_discover_check_card(
        item_key="outside:v1:k1",
        title="Federal Reserve cuts rates at least once in 2027?",
        headline="Yes leads at 64%",
        category="Economics",
        layout="binary",
        preview_rows=[{"label": "Yes", "percent": 64}, {"label": "No", "percent": 36}],
        expected_answer="shareable",
        false_alarm_answers=("neither",),
        check_explanation="Known clean: concrete economic market with plain odds.",
    ),
    _make_discover_check_card(
        item_key="outside:v1:k2",
        title="Which AI lab leads Chatbot Arena at year end?",
        headline="Anthropic leads at 44% ahead of OpenAI at 37%",
        category="Tech",
        layout="rows",
        preview_rows=[
            {"label": "Anthropic", "percent": 44},
            {"label": "OpenAI", "percent": 37},
            {"label": "Google DeepMind", "percent": 19},
        ],
        expected_answer="shareable",
        false_alarm_answers=("neither",),
        check_explanation="Known clean: crisp AI benchmark market with named contenders.",
    ),
    _make_discover_check_card(
        item_key="outside:v1:k3",
        title="Taylor Swift releases a studio album in 2027?",
        headline="Yes leads at 67%",
        category="Entertainment",
        layout="binary",
        preview_rows=[{"label": "Yes", "percent": 67}, {"label": "No", "percent": 33}],
        expected_answer="shareable",
        false_alarm_answers=("neither",),
        check_explanation="Known clean: clear cultural milestone with binary odds.",
    ),
    _make_discover_check_card(
        item_key="outside:v1:k4",
        title="SpaceX Starship completes orbital refueling test in 2027?",
        headline="Yes leads at 68%",
        category="Tech",
        layout="binary",
        preview_rows=[{"label": "Yes", "percent": 68}, {"label": "No", "percent": 32}],
        expected_answer="shareable",
        false_alarm_answers=("neither",),
        check_explanation="Known clean: specific space milestone with clean odds.",
    ),
)

OUTSIDE_100_EXAMPLES: tuple[dict[str, Any], ...] = (
    {
        "item_key": "ex_outside_discover_shareable",
        "kind": "discover_single",
        "prompt": "Would a casual reader enjoy or share this card on Discover?",
        "choices": list(DISCOVER_SINGLE_CHOICES),
        "card": {
            "title": "Oscars 2027: Best Picture Winner",
            "headline": "Front-runner leads at 41% with tight three-film race",
            "category": "Entertainment",
            "date_line": "As it looked Nov 24",
            "layout": "rows",
            "preview_rows": [
                {"label": "The Odyssey", "percent": 41},
                {"label": "Digger", "percent": 29},
            ],
            "outcomes": ["The Odyssey", "Digger"],
            "what_to_check": [
                "Practice: clear, timely, broad appeal -> Shareable."
            ],
        },
        "correct_answer": "shareable",
        "rule_tip": "Standout broad-interest topic with clean numbers = Shareable.",
        "explanation": "Movies/awards races with clear contenders are great cards friends share.",
    },
    {
        "item_key": "ex_outside_discover_neither",
        "kind": "discover_single",
        "prompt": "Would a casual reader enjoy or share this card on Discover?",
        "choices": list(DISCOVER_SINGLE_CHOICES),
        "card": {
            "title": "Will X post volume exceed 1400 on Tuesday?",
            "headline": "No clear milestone",
            "category": "Tech",
            "date_line": "As it looked Nov 19",
            "layout": "binary",
            "preview_rows": [{"label": "Yes", "percent": 52}, {"label": "No", "percent": 48}],
            "outcomes": ["Yes", "No"],
            "what_to_check": [
                "Practice: noisy threshold filler with low casual appeal -> Neither."
            ],
        },
        "correct_answer": "neither",
        "rule_tip": "Threshold spam or uninteresting minutiae = Neither.",
        "explanation": "Daily social post counts are tedious for casual Discover readers.",
    },
    {
        "item_key": "ex_outside_grouping_amazing",
        "kind": "grouping_judge",
        "prompt": "Do these markets belong together as one card?",
        "choices": list(GROUPING_JUDGE_CHOICES),
        "card": {
            "title": "Fed & Rates",
            "headline": "Three Federal Reserve rate and chair odds grouped together",
            "category": "Economics",
            "date_line": "Grouping · As it looked Nov 24",
            "layout": "rows",
            "preview_rows": [
                {"label": "Fed Decision in December?", "percent": 85},
                {"label": "Another Fed rate hike in 2026?", "percent": 95},
            ],
            "outcomes": ["Fed Decision in December?", "Another Fed rate hike in 2026?"],
            "what_to_check": [
                "Practice: cohesive theme where reading all rows together adds context -> Amazing."
            ],
        },
        "correct_answer": "amazing",
        "rule_tip": "Same topic/story across all rows = Amazing.",
        "explanation": "Every row clearly belongs to the Federal Reserve interest-rate story.",
    },
    {
        "item_key": "ex_outside_triage_fix",
        "kind": "keep_fix_drop",
        "prompt": "Great, keep, fix, dull, or drop this card?",
        "choices": list(KEEP_FIX_DROP_CHOICES),
        "card": {
            "title": "NFC North Champion",
            "headline": "Detroit surged to 58% after",
            "category": "Sports",
            "date_line": "2026 Season",
            "layout": "rows",
            "preview_rows": [
                {"label": "Detroit", "percent": 58},
                {"label": "Minnesota", "percent": 25},
            ],
            "outcomes": ["Detroit", "Minnesota"],
            "what_to_check": [
                "Practice: good market with a cut-off headline -> Fix."
            ],
        },
        "correct_answer": "fix",
        "rule_tip": "Real topic with a broken/cut-off headline = Fix.",
        "explanation": "The matchup is solid, so only the truncated headline needs fixing.",
    },
    {
        "item_key": "ex_outside_compare_a",
        "kind": "compare_pair",
        "prompt": "Which card is clearer on a phone?",
        "choices": list(COMPARE_PAIR_CHOICES),
        "card": {
            "context_line": "",
            "card_a": {
                "label": "Card A",
                "category": "Politics",
                "eyebrow_date": "Nov 2026",
                "title": "House Control 2026",
                "headline": "Democrats lead at 61%",
                "layout": "binary",
                "preview_rows": [
                    {"label": "Democrats", "percent": 61},
                    {"label": "Republicans", "percent": 39},
                ],
            },
            "card_b": {
                "label": "Card B",
                "category": "Politics",
                "eyebrow_date": "Unknown date",
                "title": "Congress Party Thing",
                "headline": "Side A vs Side B",
                "layout": "binary",
                "preview_rows": [
                    {"label": "Side A", "percent": 61},
                    {"label": "Side B", "percent": 39},
                ],
            },
            "what_to_check": [
                "Practice: exact names and plain headline beat vague wording -> Card A."
            ],
        },
        "correct_answer": "a",
        "rule_tip": "Prefer specific names and clean dates over vague labels.",
        "explanation": "Card A names the exact chamber, election year, and parties.",
    },
)


def load_frozen_outside_test_data(
    path: Path = FROZEN_OUTSIDE_TEST_DATA_PATH,
) -> dict[str, Any]:
    """Load the frozen 100 single cards + 8 grouping items from disk."""
    raw = json.loads(path.read_text(encoding="utf-8"))
    return {
        "single_items": [copy.deepcopy(item) for item in (raw.get("items") or ())],
        "grouping_items": [copy.deepcopy(item) for item in (raw.get("grouping_items") or ())],
    }


def _category_bucket(item: Mapping[str, Any]) -> str:
    card = item.get("card")
    if isinstance(card, Mapping) and card.get("category"):
        return str(card["category"]).strip().lower()
    return "other"


def _round_robin_categories(items: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Order `items` deterministically while rotating categories so none clump."""
    buckets: dict[str, deque[dict[str, Any]]] = {}
    ordered = sorted(
        (copy.deepcopy(dict(it)) for it in items),
        key=lambda x: hashlib.sha256(
            f"outside100:v1:single:{x['item_key']}".encode("utf-8")
        ).hexdigest(),
    )
    for item in ordered:
        buckets.setdefault(_category_bucket(item), deque()).append(item)
    queues = [buckets[k] for k in sorted(buckets, key=lambda k: (-len(buckets[k]), k))]
    out: list[dict[str, Any]] = []
    while queues:
        next_queues: list[deque[dict[str, Any]]] = []
        for q in queues:
            out.append(q.popleft())
            if q:
                next_queues.append(q)
        queues = next_queues
    return out


def _interleave_checks_into_singles(
    singles: Sequence[Mapping[str, Any]],
    planted: Sequence[Mapping[str, Any]],
    known_clean: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """Spread planted and known-clean checks evenly across the frozen 100 singles."""
    p_list = [
        dict(copy.deepcopy(dict(it)), check_kind="planted")
        for it in planted
    ]
    k_list = [
        dict(copy.deepcopy(dict(it)), check_kind="known_clean")
        for it in known_clean
    ]
    checks: list[dict[str, Any]] = []
    for idx in range(max(len(p_list), len(k_list))):
        if idx < len(p_list):
            checks.append(p_list[idx])
        if idx < len(k_list):
            checks.append(k_list[idx])

    base = [copy.deepcopy(dict(it)) for it in singles]
    if not checks:
        return base
    if not base:
        return checks

    lead = [base[0]]
    tail = base[1:]
    total_tail = len(tail) + len(checks)
    check_slots = set(_interleave_spread_indices(total_tail, len(checks)))
    merged: list[dict[str, Any]] = []
    r_idx = 0
    c_idx = 0
    for pos in range(total_tail):
        if pos in check_slots and c_idx < len(checks):
            merged.append(checks[c_idx])
            c_idx += 1
        elif r_idx < len(tail):
            merged.append(tail[r_idx])
            r_idx += 1
    while c_idx < len(checks):
        merged.append(checks[c_idx])
        c_idx += 1
    return lead + merged


def _build_mixed_extras_cycle(
    grouping_items: Sequence[Mapping[str, Any]],
    triage_items: Sequence[Mapping[str, Any]],
    compare_items: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """Interleave up to 24 mixed extra cards cleanly without repeating extra kinds back-to-back."""
    g_queue = deque(copy.deepcopy(dict(it)) for it in grouping_items)
    t_queue = deque()
    for raw_t in triage_items:
        item = copy.deepcopy(dict(raw_t))
        item["kind"] = "keep_fix_drop"
        item["prompt"] = "Great, keep, fix, dull, or drop this card?"
        t_queue.append(item)
    c_queue = deque()
    for raw_c in compare_items:
        item = copy.deepcopy(dict(raw_c))
        item["kind"] = "compare_pair"
        item["prompt"] = "Which card is clearer on a phone?"
        c_queue.append(item)

    mixed_extras: list[dict[str, Any]] = []
    while g_queue or t_queue or c_queue:
        if g_queue:
            mixed_extras.append(g_queue.popleft())
        if t_queue:
            mixed_extras.append(t_queue.popleft())
        if c_queue:
            mixed_extras.append(c_queue.popleft())
    return mixed_extras


def mix_outside_100_items(spec: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Assemble the deterministic 126-card mixed deck with 1-based positions."""
    real_items = list(spec.get("real_items") or ())
    singles = [it for it in real_items if it.get("kind", "discover_single") == "discover_single"]
    extras = [it for it in real_items if it.get("kind") != "discover_single"]

    groupings = [it for it in extras if it.get("kind") == "grouping_judge"]
    triages = [it for it in extras if it.get("kind") == "keep_fix_drop"]
    compares = [it for it in extras if it.get("kind") == "compare_pair"]

    ordered_singles = _round_robin_categories(singles)
    spine = _interleave_checks_into_singles(
        ordered_singles,
        spec.get("planted_items") or (),
        spec.get("known_clean_items") or (),
    )
    mixed_extras = _build_mixed_extras_cycle(groupings, triages, compares)

    if not mixed_extras:
        combined = spine
    elif not spine:
        combined = mixed_extras
    else:
        lead = [spine[0]]
        tail = spine[1:]
        total_tail = len(tail) + len(mixed_extras)
        extra_slots = set(_interleave_spread_indices(total_tail, len(mixed_extras)))
        merged_tail: list[dict[str, Any]] = []
        s_idx = 0
        e_idx = 0
        for pos in range(total_tail):
            if pos in extra_slots and e_idx < len(mixed_extras):
                merged_tail.append(mixed_extras[e_idx])
                e_idx += 1
            elif s_idx < len(tail):
                merged_tail.append(tail[s_idx])
                s_idx += 1
        while e_idx < len(mixed_extras):
            merged_tail.append(mixed_extras[e_idx])
            e_idx += 1
        combined = lead + merged_tail

    combined = separate_market_repeats(combined, keep_first_fixed=True)

    positioned: list[dict[str, Any]] = []
    for pos, item in enumerate(combined, start=1):
        entry = copy.deepcopy(dict(item))
        entry["position"] = pos
        positioned.append(entry)
    return positioned


def build_outside_100_batch_spec(
    *,
    triage_items: Sequence[Mapping[str, Any]],
    compare_items: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Return the complete static spec for `label-outside-test-100-v1`."""
    frozen = load_frozen_outside_test_data()
    real_singles = frozen["single_items"]
    real_groupings = frozen["grouping_items"][:8]
    real_triages = [copy.deepcopy(dict(it)) for it in triage_items[:8]]
    for item in real_triages:
        item["kind"] = "keep_fix_drop"
        item["prompt"] = "Great, keep, fix, dull, or drop this card?"
    real_compares = [copy.deepcopy(dict(it)) for it in compare_items[:4]]
    for item in real_compares:
        item["kind"] = "compare_pair"
        item["prompt"] = "Which card is clearer on a phone?"

    return {
        "batch_id": BATCH_OUTSIDE_TEST_100,
        "surface": SURFACE_LABEL_OUTSIDE_100,
        "question_kind": "discover_single",
        "title": "126 cards",
        "short_label": "126 cards",
        "used_for": "Your answers measure how good a real day of Discover was: its cards, its groupings and its wording.",
        "intro": (
            "One hundred twenty-six cards, each shown as it looked on the day we saved it. "
            "Read the question at the top of each card. The buttons at the bottom stay in the same place."
        ),
        "instructions": [
            "Judge each card as it looked on its date, not as things stand today.",
            "Most cards ask the same question. A few ask a different one, so read the question first.",
        ],
        "choices": list(DISCOVER_SINGLE_CHOICES),
        "examples": list(OUTSIDE_100_EXAMPLES),
        "real_items": real_singles + real_groupings + real_triages + real_compares,
        "planted_items": list(OUTSIDE_100_PLANTED_CHECKS),
        "known_clean_items": list(OUTSIDE_100_KNOWN_CLEAN_CHECKS),
        "custom_mixer": "outside_100",
    }
