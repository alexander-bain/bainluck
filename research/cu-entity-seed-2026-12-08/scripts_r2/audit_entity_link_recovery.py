#!/usr/bin/env python3
"""Measure archive-backed recovery candidates without changing the screen."""

from __future__ import annotations

import csv
import gzip
import json
import re
from collections import defaultdict
from dataclasses import dataclass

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
    "city": "Resolve the named city when the seed and location evidence identify one place.",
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


@dataclass
class CityCatalog:
    aliases: dict[str, set[str]]
    qualifiers: dict[str, dict[str, set[str]]]
    selectable: set[str]


_SETTLEMENT = re.compile(
    r"\b(?:city|town|village|municipality|settlement|county seat)\b"
)
_CITY_FACTS = (
    ("birthplace_city", "birthplace_state"),
    ("headquarters_city", "headquarters_state"),
    ("in_city", "in_state"),
)


def location_tokens(value: object) -> set[str]:
    values = value if isinstance(value, list) else [value]
    tokens = set()
    for item in values:
        if isinstance(item, str):
            tokens.add(words(item))
        elif isinstance(item, dict):
            tokens.update(words(item[key]) for key in ("id", "label") if item.get(key))
    return tokens - {""}


def index_cities(entities: dict) -> CityCatalog:
    labels = defaultdict(set)
    qualifiers = defaultdict(lambda: defaultdict(set))
    # The archived settlement facts can name a city even when it has no
    # top-level row in the seed. Keep those namesakes in the same lookup.
    for entity in entities.values():
        facts = entity.get("facts", {})
        for city_field, state_field in _CITY_FACTS:
            city = facts.get(city_field)
            if city and city.get("id") and city.get("label"):
                item = city["id"]
                labels[item].add(city["label"])
                qualifiers[item]["state"].update(
                    location_tokens(facts.get(state_field))
                )

    selectable = set()
    for item, entity in entities.items():
        if entity["kind"] != "place":
            continue
        facts = entity.get("facts", {})
        types = location_tokens(facts.get("type"))
        if item not in labels and not any(_SETTLEMENT.search(kind) for kind in types):
            continue
        selectable.add(item)
        labels[item].add(entity["label"])
        labels[item].update(entity.get("aliases") or ())
        qualifiers[item]["state"].update(location_tokens(facts.get("in_state")))
        qualifiers[item]["country"].update(location_tokens(facts.get("country")))
        qualifiers[item]["station"].update(
            location_tokens(facts.get("weather_stations"))
        )
        for provider, codes in (facts.get("provider_location_codes") or {}).items():
            qualifiers[item][f"code:{provider}"].update(location_tokens(codes))

    by_alias = defaultdict(set)
    for item, names in labels.items():
        for label in names:
            for name in (label, re.split(r"[,\(]", label, maxsplit=1)[0]):
                if alias := words(name):
                    by_alias[alias].add(item)
    return CityCatalog(
        dict(by_alias),
        {item: dict(value) for item, value in qualifiers.items()},
        selectable,
    )


def resolve_weather_city(market: dict, cities: CityCatalog) -> str | None:
    text = words(market["name"])
    matches = [
        (len(alias), match.end(), ids)
        for alias, ids in cities.aliases.items()
        if (match := re.search(rf"\b(?:in|at|near) {re.escape(alias)}\b", text))
    ]
    if not matches:
        return None
    width = max(length for length, _, _ in matches)
    selected = [(tail, ids) for length, tail, ids in matches if length == width]
    candidates = set().union(*(ids for _, ids in selected))
    code_field = f"code:{market.get('source', '')}"
    provided = {
        key: location_tokens(market.get(key)) for key in ("state", "country", "station")
    }
    provided[code_field] = location_tokens(market.get("location_code"))
    # Place names followed immediately by a known state or country count as
    # qualifiers. A region elsewhere in the title does not qualify the city.
    for tail, _ in selected:
        suffix = text[tail:].strip()
        for field in ("state", "country"):
            known = {
                token
                for item in candidates
                for token in cities.qualifiers.get(item, {}).get(field, ())
            }
            matches = [
                token
                for token in known
                if suffix == token or suffix.startswith(token + " ")
            ]
            if matches:
                token = max(matches, key=lambda value: (len(value), value))
                provided[field].add(token)
                suffix = suffix[len(token) :].strip()

    for field, tokens in provided.items():
        if not tokens:
            continue
        values = {
            item: cities.qualifiers.get(item, {}).get(field, set())
            for item in candidates
        }
        exact = {item for item, qualifiers in values.items() if tokens <= qualifiers}
        if not exact:
            return None
        # An explicit station or provider location code maps to the exact
        # retained place. Unknown jurisdiction facts can still be namesakes.
        candidates = exact | (
            {item for item, v in values.items() if not v}
            if field in {"state", "country"}
            else set()
        )
    candidate = only(candidates)
    return candidate if candidate in cities.selectable else None


def index_names(entities, screened):
    cities = index_cities(entities)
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
    same_family = bool(evidence.get("correct", set()) - {mid}) and not (
        (evidence.get("wrong", set()) | evidence.get("unclear", set())) - {mid}
    )
    if field == "weather":
        candidate = resolve_weather_city(market, cities)
        if candidate is None:
            return None
        return candidate, "family" if same_family and candidate == item else "city"
    if same_family:
        return item, "family"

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
