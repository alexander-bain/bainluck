#!/usr/bin/env python3
"""Measure archive-backed recovery candidates without changing the screen."""

from __future__ import annotations

import csv
import gzip
import json
import re
from collections import defaultdict

from screen_entity_links import (
    FIX_LIST,
    LINKS,
    MARKETS,
    ROOT,
    _checked_archive,
    _title_prefix,
    screen_links,
)

METHODS = {
    "family": "Reuse the checked identity in another market with the same category and title prefix.",
    "city": "Resolve the explicitly named city in the weather title to one archived city ID.",
    "award": "Resolve an explicit award cycle to its own archived item.",
    "full_name": "Use a unique longer name in the title with a retained link in the same category.",
}


def words(value: str) -> str:
    return " ".join(re.findall(r"[^\W_]+", value.casefold()))


def contains(text: str, phrase: str) -> bool:
    return f" {phrase} " in f" {text} "


def attribution(markets, original, rules):
    targets = defaultdict(set)
    remaining = defaultdict(set)
    for row in original:
        if row["status"] == "sure":
            mid, item = row["market_id"], row["wikidata_id"]
            remaining[mid].add(item)
            for alias in row["surfaces"]:
                targets[alias, item].add(mid)
    findings = []
    for stage in ("whole_links", "title_groups"):
        for rule in rules[stage]:
            target = rule["wikidata_id"]
            scope = sorted(
                mid
                for mid in targets[rule["surface"], target]
                if "title_prefix" not in rule
                or _title_prefix(markets[mid]["name"]) == tuple(rule["title_prefix"])
            )
            assert len(scope) == rule["market_count"]
            lost = []
            for mid in scope:
                if target in remaining[mid]:
                    remaining[mid].remove(target)
                    if not remaining[mid]:
                        lost.append(mid)
            findings.append(
                {"stage": stage, "rule": rule, "scope": scope, "lost": lost}
            )
    return findings


def archived_grades(findings):
    """Use the archived independent sample and the Checker's actual observations."""
    evidence = defaultdict(set)
    with (ROOT / "check/round_2/sample_300.csv").open(
        newline="", encoding="utf-8"
    ) as stream:
        for row in csv.DictReader(stream):
            evidence[int(row["market_id"]), row["wikidata_id"]].add(row["link_grade"])
    for finding in findings:
        rule, scope = finding["rule"], finding["scope"]
        qid = rule["wikidata_id"]
        if finding["stage"] == "whole_links":
            observed = {scope[0], scope[len(scope) // 2], scope[-1]}
            wrong = set(rule["evidence_market_ids"])
            assert wrong <= observed
            for mid in observed:
                evidence[mid, qid].add("wrong" if mid in wrong else "correct")
        else:
            evidence[rule["representative_market_id"], qid].add("wrong")
    return {
        pair: next(iter(grades)) if len(grades) == 1 else "unclear"
        for pair, grades in evidence.items()
    }


_CYCLE = r"(?:20[0-9]{2}|[1-9][0-9]*(?:st|nd|rd|th))"


def award_markers(text: str, family: str) -> set[tuple[str, int]]:
    """Read year or ordinal only when it qualifies the named award."""
    mention = rf"{re.escape(family)}s?(?: awards?)?"
    prefix = re.findall(rf"\b({_CYCLE}) (?:annual )?{mention}\b", text)
    suffix = re.findall(rf"\b{mention} (?:edition )?({_CYCLE})\b", text)
    return {
        ("year", int(cue)) if cue.isdigit() else ("ordinal", int(cue[:-2]))
        for cue in (*prefix, *suffix)
    }


def award_cycle_index(entities: dict) -> dict:
    """Index only canonical series and edition names, including an edition on its own."""
    identity = re.compile(
        rf"(?:(?P<prefix>{_CYCLE}) (?:annual )?)?"
        rf"(?P<family>.+?) awards?"
        rf"(?: (?:edition )?(?P<suffix>{_CYCLE})(?: edition)?)?"
    )
    result = {}
    for item, record in entities.items():
        if record["kind"] not in {"competition", "event_concept"}:
            continue
        label = words(record["label"])
        match = identity.fullmatch(label)
        if not match or re.search(rf"\b{_CYCLE}\b", match["family"]):
            continue
        family = match["family"]
        editions = result.setdefault(family, defaultdict(set))
        # A canonical category or alias can contain the series name without
        # identifying the ceremony as an entity in its own right.
        for cue in (match["prefix"], match["suffix"]):
            if cue:
                marker = (
                    ("year", int(cue)) if cue.isdigit() else ("ordinal", int(cue[:-2]))
                )
                editions[marker].add(item)
    return result


def resolve_award_cycle(text: str, family: str, edition_index: dict) -> str | None:
    markers = award_markers(text, family)
    if not markers or len({kind for kind, _ in markers}) != len(markers):
        return None
    candidates = [edition_index.get(marker, set()) for marker in markers]
    return only(set.intersection(*(set(group) for group in candidates)))


def index_names(entities, screened):
    city_ids = {
        city["id"]
        for entity in entities.values()
        for key in ("birthplace_city", "headquarters_city", "in_city")
        if (city := entity.get("facts", {}).get(key))
    }
    cities = defaultdict(set)
    for item, entity in entities.items():
        if item in city_ids and entity["kind"] == "place":
            cities[words(entity["label"])].add(item)

    long_names = defaultdict(lambda: defaultdict(set))
    for row in screened:
        if row["status"] != "sure" or row["role"] != "title":
            continue
        item, field = row["wikidata_id"], row["category"]
        for name in {row["label"], *row["surfaces"]}:
            alias = words(name)
            if len(alias.split()) >= 2:
                long_names[field][alias].add(item)
    return cities, award_cycle_index(entities), long_names


def only(items):
    return next(iter(items)) if len(items) == 1 else None


def closest_named_id(names, text, *, include=lambda _alias: True) -> str | None:
    matches = [
        (len(alias.split()), ids)
        for alias, ids in names.items()
        if include(alias) and contains(text, alias)
    ]
    if not matches:
        return None
    longest = max(width for width, _ids in matches)
    return only({item for width, ids in matches if width == longest for item in ids})


def family_candidates(finding, markets, grades):
    item = finding["rule"]["wikidata_id"]
    families = defaultdict(lambda: defaultdict(set))
    for mid in finding["scope"]:
        verdict = grades.get((mid, item))
        if verdict:
            row = markets[mid]
            families[row["category"], _title_prefix(row["name"])][verdict].add(mid)
    return families


def propose(finding, mid, market, families, indexes):
    rule = finding["rule"]
    item = rule["wikidata_id"]
    field = market["category"]
    text, rejected_alias = words(market["name"]), words(rule["surface"])
    cities, awards, long_names = indexes
    if (
        field == "entertainment"
        and rejected_alias in awards
        and re.search(rf"\b{re.escape(rejected_alias)}s?\b", text)
    ):
        candidate = resolve_award_cycle(text, rejected_alias, awards[rejected_alias])
        return (candidate, "award") if candidate and candidate != item else None

    evidence = families.get((field, _title_prefix(market["name"])), {})
    if evidence.get("correct", set()) - {mid} and not (
        (evidence.get("wrong", set()) | evidence.get("unclear", set())) - {mid}
    ):
        return item, "family"

    if field == "weather":
        named_cities = {
            qid
            for alias, ids in cities.items()
            if any(
                contains(text, f"{preposition} {alias}")
                for preposition in ("in", "at", "near")
            )
            for qid in ids
        }
        if (candidate := only(named_cities)) is not None:
            return candidate, "city"
    if not rejected_alias:
        return None
    candidate = closest_named_id(
        long_names[field],
        text,
        include=lambda alias: (
            alias != rejected_alias
            and (
                contains(alias, rejected_alias)
                or (field == "golf" and alias.endswith("championship"))
            )
        ),
    )
    if candidate is not None and candidate != item:
        return candidate, "full_name"
    return None


def audit():
    rules = json.loads((ROOT / FIX_LIST).read_bytes())
    markets, market_hash = _checked_archive(
        ROOT / MARKETS, rules["input_sha256"][MARKETS]
    )
    links, link_hash = _checked_archive(ROOT / LINKS, rules["input_sha256"][LINKS])
    screened, receipt = screen_links(markets, links, rules)
    by_id = {m["market_id"]: m for m in markets}
    groups = attribution(by_id, links, rules)
    surviving_pairs = {
        (r["market_id"], r["wikidata_id"]) for r in screened if r["status"] == "sure"
    }
    survivors = {mid for mid, _ in surviving_pairs}
    lost = [mid for finding in groups for mid in finding["lost"]]
    before = {row["market_id"] for row in links if row["status"] == "sure"}
    assert (
        len(lost)
        == len(set(lost))
        == receipt["combined"]["markets_losing_last_sure_link"]
        == 253
    )
    assert set(lost) == before - survivors

    grades = archived_grades(groups)
    with gzip.open(ROOT / "entities_seed_r2.jsonl.gz", "rt", encoding="utf-8") as raw:
        entities = {
            record["wikidata_id"]: record
            for line in raw
            if (record := json.loads(line)).get("label")
        }
    indexes = index_names(entities, screened)
    rows = []
    for finding in groups:
        families = family_candidates(finding, by_id, grades)
        restored = []
        controls = []
        lost_ids = set(finding["lost"])
        for mid in finding["scope"]:
            if mid not in lost_ids and mid not in survivors:
                continue
            candidate = propose(finding, mid, by_id[mid], families, indexes)
            if candidate is None or (mid, candidate[0]) in surviving_pairs:
                continue
            qid, method = candidate
            grade = grades.get((mid, qid), "ungraded")
            record = {"market_id": mid, "item": qid, "method": method, "grade": grade}
            (restored if mid in lost_ids else controls).append(record)
        rows.append(
            {
                "stage": finding["stage"],
                "surface": finding["rule"]["surface"],
                "rejected_item": finding["rule"]["wikidata_id"],
                "title_prefix": finding["rule"].get("title_prefix"),
                "lost_ids": finding["lost"],
                "kept_markets_in_scope": sum(
                    mid in survivors for mid in finding["scope"]
                ),
                "recovery": restored,
                "kept_proposals": controls,
            }
        )
    return {
        "input_sha256": {MARKETS: market_hash, LINKS: link_hash},
        "lost_markets": len(lost),
        "kept_markets": len(survivors),
        "rule_descriptions": METHODS,
        "rows": rows,
    }


if __name__ == "__main__":
    print(json.dumps(audit(), indent=2, sort_keys=True))
