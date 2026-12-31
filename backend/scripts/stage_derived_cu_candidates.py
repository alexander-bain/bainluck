"""Replay an offline, single-winner market snapshot against the reviewed seed.

Run from backend with python scripts/stage_derived_cu_candidates.py markets.json
--output private.json. Supply {"markets": [...]} with positive integer id, name
(event title), domain, status, mutually_exclusive and outcomes. Outcomes need
id, name and probability (0..1). An optional catalog-local seed_id must agree
with the exact name and domain. No aliases, source copy or inline facts.

Titles such as "Cedar Cup: Winner" or "Who will win the Cedar Cup?" are reduced
to one contest name. Anything that is not one contest with one winner is
refused, and rejected_markets counts each reason. A supplied rendered_percent
must match the whole-field allocation readers see.

The original offline export contains answers and evidence. For an answer-free
/grade/label batch, add --review-batch --max-derived-per-run 30. Use --synthetic
instead of a snapshot for practice. Only --local-inbox-socket writes to a local
review database. Nothing here writes to the Rodeo bank or authorizes release.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import sys
from collections import Counter, defaultdict
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

BACKEND = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.path.insert(0, str(BACKEND))

from app.utils.derived_cu_review import review_batch, series_key
from app.utils.entity_verified_facts import (
    CrossWorldCandidate,
    make_outcome_fact_resolver,
    propose_cross_world_shared_fact_duels,
    resolve_verified_entity_fact,
)
from app.utils.graded_card import rendered_percent
from app.utils.guess_rodeo_card_kinds import (
    CardEligibilityError,
    check_single_winner_market,
    clean_label,
    compute_group_by_fact,
    contest_title,
    context_line_faults,
    fold_label,
    is_one_word_name,
    is_printable_name,
    is_work_title,
    may_be_same_name,
    name_parts,
    outcome_label_class,
    propose_derived_market_rodeo_specs,
    shown_numbers,
    title_numbers,
)
from app.utils.guess_rodeo_rules import (
    RODEO_STATEMENT_MAX_CHARS,
    has_context_lean_language,
    is_dealable,
    is_disallowed_rodeo_subject,
    machine_sub_faults,
    statement_faults,
    statement_market_faults,
)
from app.utils.outcome_display import (
    _allocate_whole_percents,
    is_venue_floor_price,
    normalize_display_probs,
)

SEED = BACKEND / "data/entities/verified_entity_facts_seed.json"
GROUP_LABELS = {
    "country": "A contender from {}",
    "alma_mater": "Someone who attended {}",
    "birth_metro": "Someone born in {}",
    "home_state": "A contender from {}",
    "party": "A {} contender",
}
SOURCE_HOSTS = {
    "wikidata": {"www.wikidata.org"},
    "espn": {"github.com"},
    "official_roster": {"bioguide.congress.gov", "github.com", "raw.githubusercontent.com"},
}


# Limit the offline interchange to the fields actually reviewed in this seed.
PROPERTIES = {
    "country": {
        "P27",
        "COUNTRY",
        "country",
        "organisation.description",
        "Nationality",
        "countryCode",
    },
    "birth_metro": {"P19"},
    "home_state": {"state", "venue_address_state"},
    "party": {"party"},
    "alma_mater": {"COLLEGE", "college", "playerBio.education"},
    "handedness": {"PlayHand.Description", "Plays", "playing_hand"},
}
# These title leaks can occur even without a number or an explicit probability.
_TITLE_LEAN = re.compile(
    r"\b(?:favou?rites?|favoured|odds[\s‑-]on|shoo[\s-]?in|sure thing|safe bet|"
    r"(?:almost|all but|virtually) certain|too close to call|(?:tipped|projected|poised) to win|"
    r"(?:slim|outside|little|no) chance|underdogs?|guaranteed|certain to win)\b",
    re.IGNORECASE,
)


def _unique_object(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate_json_key")
    return obj


def _read(path):
    return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=_unique_object)


def _id(value):
    return type(value) is int and value > 0


def _text(value):
    return isinstance(value, str) and bool(value.strip()) and value.isprintable()


def _key(domain, name):
    # Typing differences only. Accents, initials and suffixes still tell people apart.
    name = re.sub("[‐‑]", "-", clean_label(name).replace("’", "'"))
    name = re.sub(r"\b(jr|sr)\.$", r"\1", " ".join(name.casefold().split()))
    return re.sub(r"[\s_-]+", "_", clean_label(domain).casefold()), name


_NO_VALUE = {"none", "null", "unknown", "n/a", "na", "tbd", "other", "-"}
_SHORT_PLACES = {
    "america",
    "czechia",
    "holland",
    "korea",
    "republic of ireland",
    "turkiye",
    "u.k.",
    "u.s.",
}
_REQUIRED = {"value", "source", "source_id", "source_url", "property_id", "verified_at"}


def _check_citation(entity, field, fact, today):
    if (
        field not in PROPERTIES
        or not resolve_verified_entity_fact(entity, field, for_full_field_sum=False)
        or not all(_text(fact.get(k)) for k in _REQUIRED)
        or fold_label(fact["value"]) in _NO_VALUE
        or (
            field in ("country", "home_state")
            and (fact["value"].isupper() or fold_label(fact["value"]) in _SHORT_PLACES)
        )
        or fact.keys() - _REQUIRED - {"place_id", "source_value"}
    ):
        raise ValueError("unverified_fact")
    url = urlsplit(fact["source_url"])
    verified = date.fromisoformat(fact["verified_at"])
    source, sid, prop = fact["source"], fact["source_id"], fact["property_id"]
    if (
        url.scheme != "https"
        or url.netloc not in SOURCE_HOSTS.get(source, ())
        or not url.path.strip("/")
        or prop not in PROPERTIES[field]
        or not re.fullmatch(r"[A-Za-z0-9-]+", sid)
        or verified > today
        or verified.isoformat() != fact["verified_at"]
        or (field == "handedness" and fact["value"] not in ("left", "right"))
        or (entity["kind"] == "team" and field not in ("home_state", "country"))
    ):
        raise ValueError("invalid_citation")
    if source == "wikidata" and (
        not re.fullmatch(r"Q[1-9][0-9]*", sid) or url.path != "/wiki/" + sid or url.fragment != prop
    ):
        raise ValueError("invalid_wikidata_reference")
    if (
        (source == "wikidata") != (prop in ("P19", "P27"))
        or ((source == "espn") != (prop == "venue_address_state"))
        or (source == "espn" and not sid.isdigit())
    ):
        raise ValueError("source_property_mismatch")
    # Many towns share a name, so a birthplace is only comparable by its own id.
    if field == "birth_metro" and not re.fullmatch(
        r"Q[1-9][0-9]*", str(fact.get("place_id"))
    ):
        raise ValueError("missing_place_id")


def load_catalog(path=SEED):
    """Fail the whole catalog on ambiguous identities or incomplete provenance."""
    data = _read(path)
    if (
        type(data["schema_version"]) is not int
        or data["schema_version"] != 1
        or not isinstance(data["entities"], list)
        or not data["entities"]
    ):
        raise ValueError("invalid_catalog")
    index = {}
    seen = set()
    evidence = {}
    today = datetime.now(ZoneInfo("America/Los_Angeles")).date()
    for entity in data["entities"]:
        name, domain, sid = entity["name"], entity["domain"], entity["seed_id"]
        if not (
            _text(name) and _text(domain) and _id(sid) and entity["kind"] in ("person", "team")
        ):
            raise ValueError("invalid_entity")
        key = _key(domain, name)
        if sid in seen or key in index:
            raise ValueError("duplicate_entity")
        seen.add(sid)
        facts = entity["verified_facts"]
        if not isinstance(facts, dict) or not facts:
            raise ValueError("missing_facts")
        for field, fact in facts.items():
            _check_citation(entity, field, fact, today)
            source_key = (domain, fact["source"], fact["source_id"])
            if evidence.setdefault(source_key, sid) != sid:
                raise ValueError("duplicate_source_identity")
        index[key] = entity
    return index


# A period after an initial or one of these is part of a name, not a sentence end.
_NAME_PERIOD = re.compile(
    r"\b(?:[A-Z]|Jr|Sr|Dr|St|Mt|Ft|Lt|Mr|Mrs|Ms|Inc|Co|Ltd|Corp)\."
)
# These copy rules also catch surnames such as "Price". Such a row keeps its
# share of the field, but no card may print it.
_COUNT_ONLY_FAULTS = {
    "copy-price-family",
    "copy-books",
    "ungrounded_number",
    "colon_label",
}
_LEADING_ROLE = re.compile(r"\bleading (?=role\b)", re.IGNORECASE)
_STATES = (
    (
        "Alabama Alaska Arizona Arkansas California Colorado Connecticut Delaware Florida Georgia "
        "Hawaii Idaho Illinois Indiana Iowa Kansas Kentucky Louisiana Maine Maryland Massachusetts "
        "Michigan Minnesota Mississippi Missouri Montana Nebraska Nevada New_Hampshire New_Jersey "
        "New_Mexico New_York North_Carolina North_Dakota Ohio Oklahoma Oregon Pennsylvania "
        "Rhode_Island South_Carolina South_Dakota Tennessee Texas Utah Vermont Virginia Washington "
        "West_Virginia Wisconsin Wyoming"
    )
    .replace("_", "\\s")
    .split()
)
_STATE_CODES = {"NY": "New York", "NJ": "New Jersey"}
_THE_PLACES = {
    "Bahamas",
    "Czech Republic",
    "Dominican Republic",
    "Netherlands",
    "Philippines",
    "United Arab Emirates",
    "United Kingdom",
    "United States",
}
# One place or school can be stored under two values, and a sum over one of them is short.
_KINGDOM = {"united kingdom", "great britain"}
_KINGDOM_PARTS = {"england", "scotland", "wales", "northern ireland"}
_SCHOOLS = {
    "byu": "brigham young",
    "lsu": "louisiana state",
    "ole miss": "mississippi",
    "penn state": "pennsylvania state",
    "pitt": "pittsburgh",
    "smu": "southern methodist",
    "nc state": "north carolina state",
    "tcu": "texas christian",
    "ucf": "central florida",
    "uconn": "connecticut",
    "ucla": "california los angeles",
    "unc": "north carolina",
    "usc": "southern california",
}
_STATE_NAME = re.compile(
    r"\b(?:West\sVirginia|" + "|".join(_STATES) + r")\b", re.IGNORECASE
)


def _faults(line, percents=(), *, grounded=(), names=(), domain="", as_sub=False):
    """Every reason a line may not be printed, checked as one line of finished copy."""
    if not _text(line):
        return {"empty_line"}
    for name in names:
        if "." in name:
            line = line.replace(name, _NAME_PERIOD.sub(lambda m: m[0][:-1], name))
    # "Best Actor in a Leading Role" names a category. It is not a lean.
    line = _LEADING_ROLE.sub("", line)
    faults = set(statement_faults(line))
    if as_sub:
        # The sub has its own, longer limit. statement_faults(prompt, sub) checks it.
        faults.discard("prompt_too_long")
    faults.update(
        context_line_faults(
            line,
            card_kind="one_of_two",
            component_percents=percents,
            allowed_numbers=grounded,
        )
    )
    # Apply the stricter ranking-leak guard to titles, names and composed copy alike.
    if any(
        _TITLE_LEAN.search(x) or has_context_lean_language(x)
        for x in (line, fold_label(line))
    ):
        faults.add("lean")
    if is_disallowed_rodeo_subject(line, category=domain):
        faults.add("disallowed_subject")
    return faults


def _safe(line, percents=(), *, allow_event_year=False):
    years = re.findall(r"\b20\d{2}\b", line) if allow_event_year and _text(line) else ()
    return not _faults(line, percents, grounded=years)


def _copy_ok(prompt, sub, percents, market_name, *, title="", names=(), domain=""):
    """Check a finished card against the market's own words, as the source wrote them."""
    grounded = title_numbers(title or market_name)
    rules = {"grounded": grounded, "names": names, "domain": domain}
    plain = [_LEADING_ROLE.sub("", x) for x in (prompt, sub)]
    for name in names:
        plain = [
            x.replace(name, _NAME_PERIOD.sub(lambda m: m[0][:-1], name)) for x in plain
        ]
    # "42nd", "XLII" and "Forty-Two" give away a 42 as surely as the digits do.
    printed = [title, *(name for name in names if name in prompt or name in sub)]
    if any(shown_numbers(text) & set(percents) for text in printed):
        return False
    return (
        not _faults(prompt, percents, **rules)
        and not _faults(sub, percents, as_sub=True, **rules)
        and not statement_faults(*plain)
        and not statement_market_faults(plain[0], market_name=market_name)
        and not machine_sub_faults(sub)
    )


def _title(market, practice):
    name = market.get("name")
    if practice:
        if not _safe(name, allow_event_year=True):
            raise ValueError("unsafe_title")
        return name, f"the {name}"
    title, target, reason = contest_title(name)
    if reason:
        raise ValueError(reason)
    if _faults(title, grounded=title_numbers(title)):
        raise ValueError("unsafe_title")
    return title, target


def _row_reason(row, seen):
    """Refuse any row whose quote or result is not a plain open price."""
    if not isinstance(row, dict) or row.keys() - {
        "id",
        "name",
        "seed_id",
        "probability",
        "rendered_percent",
        "kalshi_no_bid",
        "is_winner",
        "resolution_source",
        "withheld",
    }:
        return "unexpected_outcome_field"
    if not _id(row.get("id")) or row["id"] in seen:
        return "invalid_outcome_id"
    if row.get("kalshi_no_bid", False) is not False:
        return "no_bid_outcome"
    if row.get("withheld", False) is not False:
        return "withheld_outcome"
    # Both columns stay null until the market resolves.
    if row.get("is_winner") not in (None, False) or type(row.get("is_winner")) is int:
        return "resolved_outcome"
    if row.get("resolution_source") not in (None, ""):
        return "resolved_outcome"
    p = row.get("probability")
    if type(p) not in (float, int) or not 0 <= p <= 1:
        return "invalid_probability"
    return None


def _printable(name, domain):
    """Whether a card may print this name. A hint inside a name refuses the field."""
    faults = _faults(name, names=(name,), domain=domain)
    if faults - _COUNT_ONLY_FAULTS:
        raise ValueError("unsafe_outcome")
    return not faults and is_printable_name(name)


def _whole_percents(rows):
    """Return ``(percents, floors, complete, other)`` for the field as readers see it.

    The API rounds each share to eight places, so a full field can total a hair
    above or below one. Those rows share exactly 100 points by largest
    remainder. Never rescale them: that would move a point between tied rows.

    The site scales a raw field before it shows it, and a snapshot does not say
    whether that has happened. ``other`` holds the percents of the second
    reading. Where the two differ, only a supplied percent settles a row.
    """
    prices = [Decimal(str(row["probability"])) for row in rows]
    dust = Decimal("0.00000001") * len(rows)
    # One recorded bid flag means the book was read, so one cent is a real price there.
    book_backed = any("kalshi_no_bid" in row for row in rows)
    floors = [
        not book_backed and is_venue_floor_price(row["probability"]) for row in rows
    ]
    priced = sum(p for p, floor in zip(prices, floors) if not floor)

    def allocate(floors):
        exact = [0.0 if floor else float(p * 100) for p, floor in zip(prices, floors)]
        return _allocate_whole_percents(rows, exact, floors, 100)

    if abs(priced - 1) <= dust:
        # The one-cent venue floor is a ceiling on an unknown price, shown as 0.
        percents = allocate(floors)
        return percents, floors, True, percents
    if sum(prices) - 1 > dust:
        raise ValueError("over_round_field")
    # Read as raw prices, by the site's own code. It leaves some fields unscaled.
    site = [{k: v for k, v in row.items() if k != "rendered_percent"} for row in rows]
    normalize_display_probs(site)
    alone = [rendered_percent(row["probability"]) for row in rows]
    shown = {row["id"]: row.get("rendered_percent") for row in site}
    as_raw = [
        own if shown.get(r["id"]) is None else shown[r["id"]]
        for r, own in zip(rows, alone)
    ]
    floors = [False] * len(rows)
    if abs(sum(prices) - 1) <= dust:
        return allocate(floors), floors, True, as_raw
    return alone, floors, False, as_raw


def _field(market, catalog, *, practice=False):
    """Read a restricted interchange format. Never trust supplied hints or fact maps.

    ``practice`` keeps the wording of the pinned rehearsals, whose invented
    titles are milestones and counts. A snapshot can never ask for it.
    """
    if market.keys() - {
        "id",
        "name",
        "domain",
        "status",
        "mutually_exclusive",
        "outcome_prices_are_independent",
        "outcomes",
    }:
        raise ValueError("unexpected_market_field")
    if market.get("status") not in ("open", "active"):
        raise ValueError("not_open")
    if market.get("outcome_prices_are_independent") not in (None, False) or (
        type(market.get("outcome_prices_are_independent")) is int
    ):
        raise ValueError("independent_prices")
    if market.get("mutually_exclusive") is not True:
        raise ValueError("not_mutually_exclusive")
    if not _text(market.get("domain")):
        raise ValueError("missing_domain")
    if not isinstance(market.get("outcomes"), list):
        raise ValueError("missing_outcomes")
    title, target = _title(market, practice)
    domain = market["domain"]
    is_work = is_work_title(title)
    meta, names, rows = {}, set(), []
    printable, classes, cores = set(), {}, defaultdict(list)
    for row in market["outcomes"]:
        if reason := _row_reason(row, meta):
            raise ValueError(reason)
        label = clean_label(row.get("name"))
        if practice:
            if not _safe(label):
                raise ValueError("unsafe_outcome")
            printable.add(row["id"])
        else:
            classes[row["id"]] = outcome_label_class(label)
            if classes[row["id"]] == "matchup" or (
                classes[row["id"]] == "range"
                and (
                    "range" in list(classes.values())[:-1]
                    or not is_one_word_name(label)
                )
            ):
                raise ValueError("range_or_matchup_outcome")
            if _printable(label, domain):
                printable.add(row["id"])
        entity = catalog.get(_key(domain, label))
        # The loose comparison only refuses. A join still needs the exact name.
        key = _key(domain, label)
        core, *marks = name_parts(label)
        if (
            key in names
            or (
                not practice
                and any(may_be_same_name((core, *marks), x) for x in cores[core])
            )
            or (
                "seed_id" in row
                and (
                    not _id(row["seed_id"])
                    or not entity
                    or entity["seed_id"] != row["seed_id"]
                )
            )
        ):
            raise ValueError("ambiguous_entity")
        names.add(key)
        cores[core].append((core, *marks))
        meta[row["id"]] = None if is_work and "seed_id" not in row else entity
        rows.append({**row, "name": label})
    slots = sum(r["probability"] for r in rows if classes.get(r["id"]) == "placeholder")
    if slots > 0.01 + 1e-9:
        raise ValueError("unnamed_outcome")
    percents, floors, complete, other = (
        _whole_percents(rows) if rows else ([], [], False, [])
    )
    doubtful = {
        row["id"]: max(a, b)
        for row, a, b in zip(rows, percents, other, strict=True)
        if a != b and row.get("rendered_percent") is None and not practice
    }
    # A row below 5% is never an answer, so only the sums that use it are refused.
    if any(is_dealable(percent) for percent in doubtful.values()):
        raise ValueError("ambiguous_percents")
    for row, percent in zip(rows, percents, strict=True):
        shown = row.get("rendered_percent")
        if shown is not None and (type(shown) is not int or shown != percent):
            raise ValueError("stale_quote")
        row["rendered_percent"] = percent
    field = {
        **market,
        "name": title,
        "outcomes": sorted(rows, key=lambda r: r["id"]),
        "source_name": market["name"],
        "target": target,
        "complete": complete,
        "floor_ids": {r["id"] for r, floor in zip(rows, floors, strict=True) if floor},
        "printable_ids": printable,
        "doubtful_ids": set(doubtful),
        "can_have_no_winner": "no_winner" in classes.values(),
    }
    # The source wording can reveal a ladder that the shorter title no longer shows.
    faults = check_single_winner_market(field) or check_single_winner_market(
        {**field, "name": clean_label(market["name"])}
    )
    if faults:
        raise ValueError(faults[0])
    return field, meta


def _field_copy_ok(field, prompt, sub, percents):
    return _copy_ok(
        prompt,
        sub,
        # No answer is below 5, so "Formula 1" gives nothing away beside a 1% row.
        [p for p in percents if is_dealable(p)],
        field["source_name"],
        title=field["name"],
        names=[
            row["name"]
            for row in field["outcomes"]
            if row["id"] in field["printable_ids"]
        ],
        domain=field["domain"],
    )


def _sum_holds(field, ids, answer):
    """Separately rounded rows can drift. The shown sum must stay within a point."""
    exact = sum(
        Decimal(str(r["probability"])) for r in field["outcomes"] if r["id"] in ids
    )
    return abs(answer - 100 * exact) <= 1


def _state_is_disputed(entity):
    """A club can play in one state and be named for another. Neither line is safe."""
    fact = entity["verified_facts"].get("home_state") if entity else None
    if not fact or entity["kind"] != "team":
        return False
    named = {fold_label(m) for m in _STATE_NAME.findall(entity["name"])}
    named |= {
        fold_label(v) for k, v in _STATE_CODES.items() if k in entity["name"].split()
    }
    return bool(named - {fold_label(fact["value"])})


def _place(value):
    return f"the {value}" if value in _THE_PLACES else value


def _split_values(key, values):
    """Values of one field that may be one place or school written two ways."""
    if key == "country":
        parts = {v for v in values if fold_label(v) in _KINGDOM | _KINGDOM_PARTS}
        whole = {v for v in parts if fold_label(v) in _KINGDOM}
        return parts if whole and len(parts) > 1 else set()
    if key != "alma_mater":
        return set()
    schools = defaultdict(set)
    for value in values:
        name = re.sub(
            r"\b(?:the|university|college|of|at)\b|[^a-z ]", " ", fold_label(value)
        )
        name = re.sub(r"\bst$", "state", " ".join(name.split()))
        schools[_SCHOOLS.get(name, name)].add(value)
    return {v for same in schools.values() if len(same) > 1 for v in same}


def _groups(field, meta):
    resolve = make_outcome_fact_resolver(meta)
    rows = field["outcomes"]
    mass = {row["id"]: Decimal(str(row["probability"])) for row in rows}
    floors = field["floor_ids"]
    total = sum(p for i, p in mass.items() if i not in floors)
    for key, label in GROUP_LABELS.items():
        if key == "home_state" and any(
            _state_is_disputed(entity) for entity in meta.values()
        ):
            continue
        values = {row["id"]: resolve(row, key) for row in rows}
        # Missing field mass, unverified runners and unknown floor prices share one 1% budget.
        unknown = (0 if field["complete"] else 1 - total) + sum(
            mass[i] for i, value in values.items() if value is None or i in floors
        )
        if unknown > Decimal("0.01"):
            continue
        split = _split_values(key, {v for v in values.values() if v is not None})
        for value, count in Counter(values.values()).items():
            if value is None or value in split or count < 2 or not _safe(value):
                continue
            places = {
                meta[i]["verified_facts"][key].get("place_id")
                for i, v in values.items()
                if v == value
            }
            if len(places) > 1:
                continue
            try:
                answer, ids, unknown_rp = compute_group_by_fact(
                    field, fact_key=key, target_value=value, resolver=resolve
                )
            except CardEligibilityError:
                continue
            if field["doubtful_ids"] & set(ids):
                continue
            display = _place(value) if key == "country" else value
            subject = label.format(display).replace("A Independent", "An Independent")
            prompt = f"{subject} wins {field['target']}"
            sub = "Any one of the matching contenders can win."
            percents = [answer, *(row["rendered_percent"] for row in rows)]
            if not _sum_holds(field, set(ids) - floors, answer) or not _field_copy_ok(
                field, prompt, sub, percents
            ):
                continue
            yield {
                "card_kind": "group_by_fact",
                "market_id": field["id"],
                "prompt": prompt,
                "sub": sub,
                "answer_rp": answer,
                "unknown_mass": float(unknown),
                "formula": {
                    "fact_key": key,
                    "target_value": value,
                    "matched_outcome_ids": ids,
                    "unknown_share": unknown_rp,
                    "entity_metadata_by_outcome_id": {
                        str(i): {
                            "seed_id": meta[i]["seed_id"],
                            "verified_facts": {key: meta[i]["verified_facts"][key]},
                        }
                        for i, v in values.items()
                        if v is not None
                    },
                },
            }


def _hook(duel):
    hook = duel.hook
    if duel.fact_key == "handedness":
        hook = f"Both play {duel.fact_value}-handed"
    elif duel.fact_key == "country":
        hook = f"Both are from {_place(duel.fact_value)}"
    elif duel.fact_key == "alma_mater":
        hook = f"Both attended {duel.fact_value}"
    return hook + "."


def _duels(candidates, prices, fields, *, practice=False):
    def side(c, key):
        return {
            "market_id": c.market_id,
            "outcome_id": c.outcome_id,
            "seed_id": c.entity_id,
            "prompt": c.prompt,
            "percent": c.percent,
            "citation": c.entity_metadata["verified_facts"][key],
        }

    def contest(c):
        return series_key(fields[c.market_id]["name"])

    def accept(duel):
        a, b = duel.side_a, duel.side_b
        if not practice and contest(a) == contest(b):
            return False
        gap = abs(prices[a.market_id, a.outcome_id] - prices[b.market_id, b.outcome_id]) * 100
        return (
            3 <= gap <= 25
            and _safe(duel.fact_value)
            and not (
                duel.fact_key == "home_state"
                and any(_state_is_disputed(c.entity_metadata) for c in (a, b))
            )
            and all(
                _field_copy_ok(
                    fields[c.market_id], c.prompt, _hook(duel), (a.percent, b.percent)
                )
                for c in (a, b)
            )
        )

    # The pinned rehearsals were drawn from one fact per pair, checked afterwards.
    limit = len(candidates) ** 2
    duels = (
        filter(accept, propose_cross_world_shared_fact_duels(candidates, limit=limit))
        if practice
        else propose_cross_world_shared_fact_duels(
            candidates, limit=limit, accept=accept
        )
    )
    for duel in duels:
        yield {
            "card_kind": "cross_world_duel",
            "fact_key": duel.fact_key,
            "fact_value": duel.fact_value,
            "hook": _hook(duel),
            "side_a": side(duel.side_a, duel.fact_key),
            "side_b": side(duel.side_b, duel.fact_key),
            "higher_side": duel.higher_side,
            "gap_rp": duel.gap_rp,
        }


def _rodeo_specs(field, *, practice=False):
    # Use the same deterministic arithmetic as the bank without ever syncing it.
    prices = [o["rendered_percent"] for o in field["outcomes"]]
    extra = (
        {}
        if practice
        else {
            "win_target": field["target"],
            "nameable": lambda row: row["id"] in field["printable_ids"],
            "max_prompt_chars": RODEO_STATEMENT_MAX_CHARS,
        }
    )
    for spec in propose_derived_market_rodeo_specs(field, **extra):
        if spec.card_kind == "everyone_but_favorite" and (
            field["can_have_no_winner"] or not field["complete"]
        ):
            continue
        if spec.card_kind == "sum_of_named_outcomes" and not _sum_holds(
            field, spec.formula["outcome_ids"], spec.answer_rp
        ):
            continue
        used = {
            i
            for v in spec.formula.values()
            for i in (v if isinstance(v, list) else [v])
        }
        if field["doubtful_ids"] & used:
            continue
        if is_dealable(spec.answer_rp) and _field_copy_ok(
            field, spec.default_prompt, spec.default_sub, [spec.answer_rp, *prices]
        ):
            yield {
                "card_kind": spec.card_kind,
                "market_id": field["id"],
                "formula": dict(spec.formula),
                "prompt": spec.default_prompt,
                "sub": spec.default_sub,
            }


def stage(markets, catalog, *, include_rodeo=False, practice=False):
    """Stage only eligible cards. A rejected field never supplies a duel side."""
    if not isinstance(markets, list) or any(
        not isinstance(m, dict) or not _id(m.get("id")) for m in markets
    ):
        raise ValueError("invalid_markets")
    if len({m["id"] for m in markets}) != len(markets):
        raise ValueError("duplicate_market")
    cards, candidates, prices, fields = [], [], {}, {}
    rejected = Counter()
    for market in sorted(markets, key=lambda m: m["id"]):
        try:
            field, meta = _field(market, catalog, practice=practice)
        except ValueError as rejection:
            rejected[str(rejection)] += 1
            continue
        fields[field["id"]] = field
        cards.extend(_groups(field, meta))
        if include_rodeo:
            cards.extend(_rodeo_specs(field, practice=practice))
        for row in field["outcomes"]:
            item = meta[row["id"]]
            if not item or row["id"] not in field["printable_ids"]:
                continue
            prices[field["id"], row["id"]] = Decimal(str(row["probability"]))
            candidates.append(
                CrossWorldCandidate(
                    market_id=field["id"],
                    outcome_id=row["id"],
                    entity_id=item["seed_id"],
                    entity_name=item["name"],
                    topic=item["domain"],
                    percent=row["rendered_percent"],
                    prompt=f"{row['name']} wins {field['target']}",
                    entity_metadata=item,
                )
            )
    cards.extend(_duels(candidates, prices, fields, practice=practice))
    return {"cards": cards, "rejected_markets": dict(rejected)}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("snapshot", type=Path, nargs="?")
    source.add_argument("--synthetic", action="store_true")
    parser.add_argument("--review-batch", action="store_true")
    parser.add_argument("--max-derived-per-run", type=int)
    parser.add_argument("--local-inbox-socket", type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args(argv)
    if not args.review_batch and (
        args.local_inbox_socket or args.synthetic or args.max_derived_per_run is not None
    ):
        parser.error("Review options require --review-batch")
    try:
        catalog = load_catalog()
        if args.synthetic:
            from scripts.derived_cu_fixtures import synthetic_markets

            markets = synthetic_markets(catalog)
        else:
            snapshot = _read(args.snapshot)
            if not isinstance(snapshot, dict) or snapshot.keys() != {"markets"}:
                raise ValueError("invalid_snapshot")
            markets = snapshot["markets"]
        result = stage(
            markets, catalog, include_rodeo=args.review_batch, practice=args.synthetic
        )
        if args.review_batch:
            from scripts.local_review_inbox import validate_batch

            limit = args.max_derived_per_run if args.max_derived_per_run is not None else 30
            # Rehearsals are pinned and audited separately. Every real wave has a series budget.
            series = {
                m["id"]: series_key(m["name"], m.get("domain"))
                for m in markets
                if _text(m.get("name"))
            }
            result = review_batch(
                result["cards"],
                max_derived_per_run=limit,
                synthetic=args.synthetic,
                series_of=None if args.synthetic else series.__getitem__,
            )
            counts = Counter(row["card"]["category"] for row in result["drafts"])
            asyncio.run(validate_batch(result))
        else:
            counts = Counter(card["card_kind"] for card in result["cards"])
        payload = json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False)
        with open(
            args.output, "x", encoding="utf-8", opener=lambda p, flags: os.open(p, flags, 0o600)
        ) as out:
            out.write(payload + "\n")
    except (ValueError, KeyError, TypeError, OSError):
        parser.error("Invalid snapshot, review limit or catalog, or output could not be created")
    if args.local_inbox_socket:
        from scripts.local_review_inbox import save_and_verify

        try:
            counts["reopened"] = asyncio.run(save_and_verify(result, args.local_inbox_socket))
        except Exception:  # noqa: BLE001 -- DB errors can include private card text.
            parser.error("Private file saved. Local review import or verification failed.")
    print(json.dumps(counts))


if __name__ == "__main__":
    main()
