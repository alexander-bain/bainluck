"""Resolve a single title subject against a local entity registry snapshot."""

from collections import defaultdict
import re

from app.services.entity_registry import ENTITY_KINDS, normalize_alias

# Capture a subject slot, never the outcome list, opponent or season qualifier.
# Multi-party events, categories in an award and otherwise uncertain roles abstain.
_RULES = (
    (
        "football",
        "person",
        "americanfootball",
        r"Will (.+?) (?:have|average|record) [\d,.]+[+ ]",
    ),
    ("hockey", "person", "icehockey", r"Will (.+?) record [\d,.]+[+ ]"),
    (
        "basketball",
        "team",
        "basketball",
        r"Will (?:the )?(.+?) (?:reach|advance to|make) the ",
    ),
    (
        "soccer",
        "team",
        "soccer",
        r"Will (?:the )?(.+?) (?:be relegated from|reach|finish|qualify for) ",
    ),
    (
        "football",
        "team",
        "americanfootball",
        r"Will (?:the )?(.+?) (?:advance to|make) the ",
    ),
    ("hockey", "team", "icehockey", r"Will (?:the )?(.+?) (?:advance to|make) the "),
    ("baseball", "person", "baseball", r"(.+?)(?::)? Next Team\b"),
    ("football", "person", "americanfootball", r"(.+?)(?::)? Next Team\b"),
    (
        "entertainment",
        "person",
        None,
        r"Will ([^“\"]+?) be nominated for Best (?:Supporting )?(?:Actor|Actress|Director)\b",
    ),
)


def registry_index(rows):
    index = defaultdict(dict)
    for row in rows:
        eid = row["id"]
        if row["kind"] not in ENTITY_KINDS:
            continue
        if type(eid) is not int or eid <= 0:
            raise ValueError("invalid registry record")
        for name in [row["name"], *row["aliases"]]:
            key = normalize_alias(name)
            if key:
                index[key][eid] = row["kind"], row["sport"]
    return index


def link(title, category, index):
    """Return a registry ID only on unique, full, type-compatible evidence."""
    if re.search(r"\b(?:vs\.?|versus|against|and|or)\b|[/&]", title, re.I):
        return None
    for subtopic, kind, sport, pattern in _RULES:
        match = re.match(pattern, title, re.I) if category == subtopic else None
        if not match:
            continue
        key = normalize_alias(match[1])
        if not key or (kind == "person" and " " not in key):
            return None
        ids = [
            eid
            for eid, (k, s) in index.get(key, {}).items()
            if kind == k and sport == s
        ]
        return ids[0] if len(ids) == 1 else None
    return None


def independent_result(sample, ballot):
    """Do not count unreviewed or indeterminate links as correct."""
    ids = {row["market_id"] for row in sample}
    if len(sample) != 200 or len(ids) != 200 or set(ballot) != ids:
        raise ValueError("expected one judgment for each sampled market")
    if set(ballot.values()) - {"right", "wrong", "uncertain"}:
        raise ValueError("unexpected grade")
    wrong = sum(v == "wrong" for v in ballot.values())
    uncertain = sum(v == "uncertain" for v in ballot.values())
    return {
        "wrong": wrong,
        "uncertain": uncertain,
        "within_observed_limit": not uncertain and wrong <= 4,
    }
