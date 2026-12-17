"""Private practice replay for #15675. No model calls, per-item output or writes.

Run on the owner's side from backend with an authorized read-only PostgreSQL environment:
    python3 -B -m scripts.evals.search_practice --read-only

Only the final counts can leave that environment. The counterfactual operates on
the displayed pool. It does not measure retrieval or claim a live improvement.
"""

from __future__ import annotations

import asyncio
import json
import sys
from collections import Counter
from typing import Any

import asyncpg

from app.utils.search_eval_batch import (
    is_held_back_search,
    normalize_search_key,
    passes_search_pii_screen,
    score_search_eval_grades,
)

# Actual first draw, locked before grading. Only these names may go to stdout.
PRACTICE = {
    "top_20": 17,
    "repeated_hit": 30,
    "single_hit": 60,
    "zero_result_repeated": 15,
    "zero_result_single": 30,
}
KINDS = frozenset(("market", "event", "team", "event_concept", "collection"))
Row = dict[str, Any]


def require(ok: bool) -> None:
    if not ok:
        raise ValueError("Practice input failed verification")


def validate(rows: list[Row]) -> None:
    """Validate the entire practice partition before consulting any answer."""
    require(isinstance(rows, list) and len(rows) == sum(PRACTICE.values()))
    seen_keys: set[str] = set()
    seen_queries: set[str] = set()
    groups: Counter[str] = Counter()
    for row in rows:
        item = row["item"]
        require(item["holdout"] is False)
        key = item["item_key"]
        require(type(item["draw_index"]) is int and 1 <= item["draw_index"] <= 200)
        require(key == str(item["draw_index"]) and key not in seen_keys)
        seen_keys.add(key)
        query = normalize_search_key(item["query"])
        require(
            bool(query)
            and query not in seen_queries
            and passes_search_pii_screen(query)
        )
        require(not is_held_back_search(query))
        seen_queries.add(query)
        require(type(item["count"]) is int and item["count"] > 0)
        require(type(item["served_incomplete"]) is bool)
        groups[item["group"]] += 1
    require(groups == PRACTICE)


def check_card_ids(item: Row, row: Row) -> None:
    cards = item["cards"]
    require(isinstance(cards, list) and len(cards) <= 6)
    ids = set()
    for card in cards:
        require(
            card["kind"] in KINDS
            and bool(card["id"])
            and isinstance(card["title"], str)
        )
        require(card["card_id"] == f"{card['kind']}:{card['id']}")
        require(bool(normalize_search_key(card["title"])))
        require(all(isinstance(x, str) for x in card.get("outcomes", [])))
        ids.add(card["card_id"])
    require(len(ids) == len(cards))
    answer = row["answer"]
    require(
        answer in ("pick", "nothing_fits", "unclear", "something_should_have_come_up")
    )
    if answer == "pick":
        require(row["chosen_card_id"] in ids)
    else:
        require(row["chosen_card_id"] is None)
    if answer == "something_should_have_come_up":
        require(not cards)


def proposed_first(query: str, cards: list[Row], first: str | None) -> str | None:
    """One isolated trial. No grade, group, frequency or draw position is available."""
    if first is None:
        return None
    # A unique literal title may outrank a partial title. Preserve punctuation,
    # dates, signs, identical names and ties. Do not introduce a new candidate.
    matches = [
        c["card_id"]
        for c in cards
        if normalize_search_key(c["title"]) == normalize_search_key(query)
    ]
    return matches[0] if len(matches) == 1 else first


def failure_class(item: Row, grade: Row) -> str:
    if grade["answer"] == "nothing_fits":
        return "rejected_list"
    cards = {c["card_id"]: c for c in item["cards"]}
    old = cards[item["served_first_card_id"]]
    picked = cards[grade["chosen_card_id"]]
    query = normalize_search_key(item["query"])
    titles = [normalize_search_key(c["title"]) for c in cards.values()]
    if normalize_search_key(picked["title"]) == query:
        return "exact_title" if titles.count(query) == 1 else "tied_exact_title"
    if old["kind"] != picked["kind"]:
        return "different_result_type"
    if normalize_search_key(old["title"]) == normalize_search_key(picked["title"]):
        return "same_title_different_item"
    if any(normalize_search_key(name) == query for name in picked.get("outcomes", [])):
        return "outcome_name"
    return "other_same_type"


def verdict(item: Row, grade: Row, first: str | None) -> str:
    result = score_search_eval_grades(
        [item], [grade], first_card_by_item={item["item_key"]: first}
    )["per_group"][item["group"]]
    return next(name for name, n in result.items() if name != "graded" and n)


def report(rows: list[Row]) -> Row:
    validate(rows)
    items, grades = [], []
    excluded: Counter[str] = Counter()
    trial: dict[str, str | None] = {}
    for row in rows:
        item = row["item"]
        if item["served_incomplete"]:
            excluded["incomplete"] += 1
            continue
        check_card_ids(item, row)
        if (
            not item["cards"]
            and row.get("empty_search_v2") is not True
            and row["answer"] != "something_should_have_come_up"
        ):
            excluded["empty_needs_regrade"] += 1
            continue
        key = item["item_key"]
        first = item["served_first_card_id"]
        require(first is None or (isinstance(first, str) and bool(first)))
        # A previously unseen first result is not evidence for a promotion.
        trial[key] = (
            proposed_first(item["query"], item["cards"], first)
            if any(c["card_id"] == first for c in item["cards"])
            else first
        )
        items.append(item)
        grades.append(
            {
                "item_key": key,
                "answer": row["answer"],
                "chosen_card_id": row["chosen_card_id"],
            }
        )

    baseline = score_search_eval_grades(items, grades)
    candidate = score_search_eval_grades(items, grades, first_card_by_item=trial)
    classes: Counter[str] = Counter()
    demand: Counter[str] = Counter()
    changes: Counter[str] = Counter()
    weighted_changes: Counter[str] = Counter()
    for item, grade in zip(items, grades, strict=True):
        before = verdict(item, grade, item["served_first_card_id"])
        after = verdict(item, grade, trial[item["item_key"]])
        if grade["answer"] == "something_should_have_come_up":
            require(
                before == "nothing_shown_something_fit"
            )  # requires the Call 388 scorer
        if before == "wrong_first":
            reason = failure_class(item, grade)
            classes[reason] += 1
            demand[reason] += item["count"]
        if before != after:
            transition = f"{before}_to_{after}"
            changes[transition] += 1
            weighted_changes[transition] += item["count"]
    require(
        sum(classes.values())
        == sum(g["wrong_first"] for g in baseline["per_group"].values())
    )
    require(sum(demand.values()) == baseline["weighted_headline"]["wrong_first"])
    return {
        "practice": len(rows),
        "paired": len(items),
        "excluded": dict(excluded),
        "served": baseline,
        "unique_title_trial": candidate,
        "wrong_first": dict(classes.most_common()),
        "wrong_first_by_frequency": dict(demand.most_common()),
        "changes": dict(changes),
        "changes_by_frequency": dict(weighted_changes),
    }


# Verify completion by key. Filter before the latest answer is decoded.
PRACTICE_SQL = """
WITH snapshot AS (
    SELECT candidates
    FROM ranking_slate_snapshots
    WHERE surface = 'label_search' AND slate_id = 'search-first-200-v1'
      AND ranker_version = '15675-first-200'
    ORDER BY captured_at DESC, id DESC LIMIT 1
), rows AS (
    SELECT item, item->>'item_key' AS k
    FROM snapshot, jsonb_array_elements(candidates) AS item
), completion AS (
    SELECT count(*) AS total, count(DISTINCT k) AS distinct_keys,
           count(*) FILTER (WHERE item->'holdout' = 'true'::jsonb) AS reserved,
           count(*) FILTER (WHERE EXISTS (
               SELECT 1 FROM ranking_grades g
               WHERE g.surface = 'label_search' AND g.slate_id = 'search-first-200-v1'
                 AND g.expert AND g.item_key = rows.k
           )) AS graded
    FROM rows
), practice AS MATERIALIZED (
    SELECT rows.* FROM rows CROSS JOIN completion
    WHERE total = 200 AND distinct_keys = 200 AND graded = 200 AND reserved = 48
      AND item->'holdout' = 'false'::jsonb
)
SELECT jsonb_agg(jsonb_build_object('item', item)) FROM practice
"""

# Use the latest answer by time with ID breaking ties, as in #15929. Never
# bring back free text, a grader identity, or any grade outside the checked set.
ANSWERS_SQL = """
WITH latest AS MATERIALIZED (
    SELECT DISTINCT ON (item_key) item_key, note
    FROM ranking_grades
    WHERE surface = 'label_search' AND slate_id = 'search-first-200-v1'
      AND expert AND item_key = ANY($1::text[])
    ORDER BY item_key, graded_at DESC, id DESC
)
SELECT item_key, note::jsonb->>'answer' AS answer,
       note::jsonb->>'chosen_card_id' AS chosen_card_id,
       (note::jsonb->'empty_search_v2' = 'true'::jsonb) AS empty_search_v2
FROM latest
"""


async def load_rows(db: asyncpg.Connection) -> list[Row]:
    payload = await db.fetchval(PRACTICE_SQL)
    require(payload is not None)
    rows = json.loads(payload)
    validate(rows)
    by_key = {r["item"]["item_key"]: r for r in rows}
    grades = await db.fetch(ANSWERS_SQL, list(by_key))
    require({g["item_key"] for g in grades} == set(by_key))
    for grade in grades:
        by_key[grade["item_key"]].update(grade)
    return rows


async def read_snapshot() -> list[Row]:
    # A single snapshot prevents a new grade or slate changing the join.
    db = await asyncpg.connect(timeout=10, command_timeout=10)
    try:
        async with db.transaction(isolation="repeatable_read", readonly=True):
            return await load_rows(db)
    finally:
        await db.close()


def read_practice() -> list[Row]:
    return asyncio.run(read_snapshot())


def main() -> int:
    try:
        if sys.argv[1:] != ["--read-only"]:
            print("Use --read-only on the authorized scoring host.", file=sys.stderr)
            return 2
        summary = report(read_practice())
    except (
        TypeError,
        AttributeError,
        ValueError,
        KeyError,
        RecursionError,
        OSError,
        asyncpg.PostgresError,
        asyncpg.InterfaceError,
    ):
        print("Practice input refused. No scores released.", file=sys.stderr)
        return 1
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
