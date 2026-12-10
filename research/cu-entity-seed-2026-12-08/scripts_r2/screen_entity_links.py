#!/usr/bin/env python3
"""Apply the Checker's findings to the frozen Round 2 research links."""

from __future__ import annotations

from collections import defaultdict
import gzip
import hashlib
import json
from pathlib import Path
import re
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
FIX_LIST = "check/round_2/entity_link_screen_rules.json"
MARKETS = "markets_r2.jsonl.gz"
LINKS = "market_entities_r2.jsonl.gz"

Row = dict[str, Any]
LinkKey = tuple[int, str]
Pair = tuple[str, str]


def _link_key(row: Row) -> LinkKey:
    return row["market_id"], row["wikidata_id"]


def _pair(rule: Row) -> Pair:
    return rule["surface"], rule["wikidata_id"]


def _title_prefix(title: str) -> tuple[str, ...]:
    """Fold case and punctuation while retaining named index numbers."""
    return tuple(re.findall(r"[^\W_]+", title.casefold())[:4])


def _reviewed_rows(
    titles: dict[int, str], sure_links: list[Row], rules: Row
) -> tuple[set[LinkKey], set[LinkKey]]:
    by_pair: dict[Pair, set[int]] = defaultdict(set)
    for link in sure_links:
        for surface in link["surfaces"]:
            by_pair[surface, link["wikidata_id"]].add(link["market_id"])

    whole = set()
    for rule in rules["whole_links"]:
        pair = _pair(rule)
        market_ids = by_pair[pair]
        if (
            len(market_ids) != rule["market_count"]
            or not set(rule["evidence_market_ids"]) <= market_ids
        ):
            raise ValueError(f"Whole-link evidence for {pair} differs from the review")
        whole.update((market_id, pair[1]) for market_id in market_ids)

    groups = set()
    for rule in rules["title_groups"]:
        pair = _pair(rule)
        prefix = tuple(rule["title_prefix"])
        market_ids = sorted(
            market_id
            for market_id in by_pair[pair]
            if _title_prefix(titles[market_id]) == prefix
        )
        if (
            not market_ids
            or len(market_ids) != rule["market_count"]
            or market_ids[len(market_ids) // 2] != rule["representative_market_id"]
        ):
            raise ValueError(f"Title-group evidence for {pair} / {prefix} differs")
        groups.update((market_id, pair[1]) for market_id in market_ids)

    return whole, groups


def _markets(keys: set[LinkKey]) -> set[int]:
    return {market_id for market_id, _qid in keys}


def _coverage(market_count: int, sure_markets: set[int]) -> Row:
    return {
        "markets_with_a_sure_link": len(sure_markets),
        "share_percent": round(100 * len(sure_markets) / market_count, 4),
    }


def screen_links(
    markets: list[Row], links: list[Row], rules: Row
) -> tuple[list[Row], Row]:
    """Return screened copies and counts, with matches evaluated on original links."""
    titles = {row["market_id"]: row["name"] for row in markets}
    if not titles or len(titles) != len(markets):
        raise ValueError("The market snapshot needs unique market IDs")
    if len({_link_key(row) for row in links}) != len(links):
        raise ValueError("The link snapshot needs unique market and entity pairs")
    if any(row["market_id"] not in titles for row in links):
        raise ValueError("A link points outside the frozen market snapshot")

    sure_links = [row for row in links if row["status"] == "sure"]
    sure_keys = {_link_key(row) for row in sure_links}
    whole, groups = _reviewed_rows(titles, sure_links, rules)
    extra_groups = groups - whole
    demoted = whole | groups

    screened = []
    for row in links:
        key = _link_key(row)
        if key in demoted:
            reason = "checker_whole_link" if key in whole else "checker_title_group"
            row = {
                **row,
                "status": "unsure",
                "why_not_sure": [*row["why_not_sure"], reason],
            }
        screened.append(row)

    before = _markets(sure_keys)
    after_whole = _markets(sure_keys - whole)
    after = _markets(sure_keys - demoted)
    receipt = {
        "market_count": len(markets),
        "link_rows": len(links),
        "sure_link_rows_before": len(sure_links),
        "sure_link_rows_after": len(sure_keys - demoted),
        "sure_link_coverage": {
            "before": _coverage(len(markets), before),
            "after_whole_links": _coverage(len(markets), after_whole),
            "after": _coverage(len(markets), after),
        },
        "whole_link_screen": {
            "spelling_entity_pairs": len(rules["whole_links"]),
            "demoted_link_rows": len(whole),
            "markets_with_demotions": len(_markets(whole)),
            "markets_losing_last_sure_link": len(before - after_whole),
        },
        "title_group_screen": {
            "title_groups": len(rules["title_groups"]),
            "spelling_entity_pairs": len(
                {_pair(rule) for rule in rules["title_groups"]}
            ),
            "matched_link_rows": len(groups),
            "matched_markets": len(_markets(groups)),
            "already_demoted_link_rows": len(groups & whole),
            "additional_demoted_link_rows": len(extra_groups),
            "markets_with_additional_demotions": len(_markets(extra_groups)),
            "markets_losing_last_sure_link": len(after_whole - after),
        },
        "combined": {
            "demoted_link_rows": len(demoted),
            "markets_with_demotions": len(_markets(demoted)),
            "markets_losing_last_sure_link": len(before - after),
        },
    }
    return screened, receipt


def _checked_archive(path: Path, expected_hash: str) -> tuple[list[Row], str]:
    content = path.read_bytes()
    digest = hashlib.sha256(content).hexdigest()
    if digest != expected_hash:
        raise ValueError(f"{path.name} does not match the reviewed archive hash")
    return [json.loads(line) for line in gzip.decompress(content).splitlines()], digest


def dry_run(root: Path = ROOT) -> Row:
    fix_list = (root / FIX_LIST).read_bytes()
    rules = json.loads(fix_list)
    markets, market_hash = _checked_archive(
        root / MARKETS, rules["input_sha256"][MARKETS]
    )
    links, link_hash = _checked_archive(root / LINKS, rules["input_sha256"][LINKS])
    _, receipt = screen_links(markets, links, rules)
    return {
        "schema_version": 1,
        "reviewed_revision": rules["reviewed_revision"],
        "input_sha256": {
            MARKETS: market_hash,
            LINKS: link_hash,
            FIX_LIST: hashlib.sha256(fix_list).hexdigest(),
        },
        **receipt,
    }


if __name__ == "__main__":
    print(json.dumps(dry_run(), indent=2, sort_keys=True))
