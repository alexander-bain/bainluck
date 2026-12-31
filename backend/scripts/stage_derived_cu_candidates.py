"""Replay an offline, single-winner market snapshot against the reviewed seed.

Run from backend with python scripts/stage_derived_cu_candidates.py markets.json
--output private.json. Supply {"markets": [...]} with positive integer id, name
(event title), domain, status, mutually_exclusive and outcomes. Outcomes need
id, name and probability (0..1). An optional catalog-local seed_id must agree
with the exact name and domain. No aliases, source copy or inline facts.

A real snapshot has to say how good its prices are, or the market is refused
(missing_evidence). A field scaled to 100 looks complete whatever it was missing.
- market: raw_mass (sum of the prices before any scaling to 100) and unpriced_options (how
  many options the venue lists with no usable price, whether or not they are listed here)
- every outcome: bid and ask (null for an empty side)
Also give, when known: rendered_percent as served, for the whole field; quote_age_hours on
an outcome; unpriced_catchall on a market, true when the site's own field lists an option
with no price ("somebody else") that is left out here. Beside it, give the page's own
outcome_prices_are_independent. A field the page allots no whole percentages over is
refused (independent_prices). What a snapshot could not say is counted on stderr.

The original offline export contains answers and evidence. For an answer-free
/grade/label batch, add --review-batch --max-derived-per-run 30. Use --synthetic
instead of a snapshot for practice. Only --local-inbox-socket writes to a local
review database. Nothing here writes to the Rodeo bank or authorizes release.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
import re
import sys
from collections import Counter
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

BACKEND = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.path.insert(0, str(BACKEND))

from app.utils.derived_cu_field import (
    bare_letters,
    has_status_note,
    listing_key,
    is_plain_text,
    is_vote_label,
    option_field_fault,
    plain_name,
    price_scale,
    read_contest,
    served_mass_tolerance,
    allotted_percents,
    served_percents,
    series_key,
)
from app.utils.derived_cu_review import review_batch
from app.utils.entity_verified_facts import (
    CrossWorldCandidate,
    make_outcome_fact_resolver,
    propose_cross_world_shared_fact_duels,
    resolve_verified_entity_fact,
)
from app.utils.guess_rodeo_card_kinds import (
    CardEligibilityError,
    check_single_winner_market,
    compute_group_by_fact,
    context_line_faults,
    propose_contest_specs,
    propose_derived_market_rodeo_specs,
)
from app.utils.guess_rodeo_rules import (
    has_context_lean_language,
    is_dealable,
    is_disallowed_rodeo_subject,
    machine_sub_faults,
    statement_faults,
    statement_market_faults,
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
    # Accents, suffixes and word order stay. Collisions are refused at load and replay.
    return domain, plain_name(name).casefold()


_REQUIRED = {"value", "source", "source_id", "source_url", "property_id", "verified_at"}


def _check_citation(entity, field, fact, today):
    if (
        field not in PROPERTIES
        or not resolve_verified_entity_fact(entity, field, for_full_field_sum=False)
        or not all(_text(fact.get(k)) for k in _REQUIRED)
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
            # ESPN numbers each league apart. A Wikidata item is one person everywhere,
            # and one person filed under two worlds would be paired with themselves.
            world = "" if fact["source"] == "wikidata" else domain
            source_key = (world, fact["source"], fact["source_id"])
            if evidence.setdefault(source_key, sid) != sid:
                raise ValueError("duplicate_source_identity")
        index[key] = entity
    return index


def _safe(line, percents=(), *, allow_event_year=False):
    # Apply the stricter ranking-leak guard to titles, names and composed copy alike.
    return (
        _text(line)
        and not _TITLE_LEAN.search(line)
        and not has_context_lean_language(line)
        and not is_disallowed_rodeo_subject(line)
        and not statement_faults(line)
        and not context_line_faults(
            line,
            card_kind="one_of_two",
            component_percents=percents,
            allowed_numbers=re.findall(r"\b20\d{2}\b", line) if allow_event_year else (),
        )
    )


def _copy_ok(prompt, sub, percents, market_name):
    return (
        _safe(prompt, percents, allow_event_year=True)
        and _safe(sub, percents)
        and not statement_faults(prompt, sub)
        and not statement_market_faults(prompt, market_name=market_name)
        and not machine_sub_faults(sub)
    )


# Faults of form that a contender's own name can carry: a subtitle's colon, a middle
# initial's full stop, a sequel's number. The words of a name are always screened.
_SHAPE_FAULTS = {"colon_label", "multiple_sentences", "ungrounded_number", "dash_joiner"}
_ABBREVIATED = re.compile(r"(?:^(\d{1,2})|\b([A-Z]|Jr|Sr|St|Dr|Mr|Mrs|Ms|Mt|vs))\.(?!\d)")
# Subjects and betting words the shared guards do not list. A contest title, a sponsor or
# a film name can hold any of them.
_OFF_LIMITS = re.compile(
    r"\b(?:murder\w*|kill(?:s|ed|er|ers|ing|ings)?|massacres?|affairs?|homicid\w*|genocid\w*|"
    r"manslaughter|suicid\w*|terror\w*|hamas|isis|al[- ]qaeda|bomb\w*|hostages?|shootings?|"
    r"assault\w*|rap(?:e|es|ist|ists)|traffick\w*|cannabis|marijuana|cocaine|heroin|fentanyl|opioids?|"
    r"meth|drugs?|holocaust|assassin\w*|prison\w*|crimes?|fraud\w*|cartels?|slaughter\w*|shooters?|"
    r"democrats|republicans|(?:democratic|republican|labour|conservative) party|"
    r"bets?|bett(?:ing|or|ors|er)|\w*bet(?:s|ting)?|wager\w*|gambl\w*|casinos?|punt(?:er|ers|ing)|"
    r"bookies?|bookmakers?|sportsbooks?|odds|evens|parlays?|handicap\w*|jackpots?|"
    r"lotter(?:y|ies)|betclic|betano|stake|poker|roulette|blackjack|"
    r"narcotics?|overdoses?|executions?|sharp money|chalk|nailed on|lock of|fifty[- ]fifty|"
    r"betfred|betfair|betway|bet365|unibet|draftkings|fanduel|william hill|ladbrokes|coral|"
    r"paddy power|caesars|bovada|pinnacle|kalshi|polymarket|predictit|robinhood)\b",
    re.IGNORECASE,
)
# "+150", "-110", "5 to 1", "7/2" beside a name. A title's season is not one of these.
_PRICE_FORMAT = re.compile(r"\$|(?<!\w)[+-]\d+\b|\b\d+ ?(?:to|/|-) ?\d+\b")


def _off_limits(text):
    # "O.d.d.s" is the word with stops in it.
    squeezed = re.sub(r"(?<=\b\w)[.\-_\u00b7](?=\w\b)", "", bare_letters(text))
    return bool(_OFF_LIMITS.search(text) or _OFF_LIMITS.search(squeezed))


def _name_ok(name):
    if (
        not _text(name)
        or not is_plain_text(name)
        or _off_limits(name)
        or _PRICE_FORMAT.search(name)
        or has_status_note(name)
    ):
        return False
    spelled = _ABBREVIATED.sub(lambda m: m[1] or m[2], name)
    faults = set(statement_faults(spelled)) - {"colon_label", "dash_joiner"}
    faults |= set(context_line_faults(spelled, card_kind="one_of_two")) - {"ungrounded_number"}
    return (
        not faults
        and not _TITLE_LEAN.search(name)
        and not has_context_lean_language(name)
        and not is_disallowed_rodeo_subject(name)
    )


def _exact_copy_ok(prompt, sub, percents, source_title, names):
    """Screen a card's words in full, and its shape with the contenders' names set aside."""
    shape = prompt
    for name in sorted(names, key=len, reverse=True):
        shape = shape.replace(name, "Contender")
    title_numbers = re.findall(r"\d+", re.sub(r"[-/–]", " ", source_title))
    for text, ignored in ((prompt, _SHAPE_FAULTS), (shape, set())):
        faults = set(statement_faults(text, sub)) | set(
            context_line_faults(
                text,
                card_kind="one_of_two",
                component_percents=percents,
                allowed_numbers=title_numbers,
            )
        )
        if faults - ignored:
            return False
    return (
        _text(prompt)
        and not _TITLE_LEAN.search(prompt)
        and not _off_limits(prompt)
        and not has_context_lean_language(prompt)
        and not is_disallowed_rodeo_subject(prompt)
        and _safe(sub, percents)
        and not machine_sub_faults(sub)
        and not statement_market_faults(prompt, market_name=source_title)
    )


# How a market settles a win that two contenders share, as the snapshot states it, and the
# line every card from that market carries (Ruling A). ``None`` is "the market has no such
# rule". Any other rule is one no card can describe yet.
SHARED_WIN_LINES = {
    None: "",
    "first_alphabetically": "A shared win counts for the name that is first alphabetically.",
}
_MAX_SPREAD = 0.10
_MIN_BID = 0.001  # the smallest step either venue quotes
_MAX_QUOTE_AGE_HOURS = 24
# The same budget as an unverified contender in a fact group.
_MAX_NO_BID_MASS = 0.01
_MIN_RAW_MASS, _MAX_RAW_MASS = 0.95, 1.10


def _number(value):
    return type(value) in (int, float) and math.isfinite(value)


def _gap(high, low):
    """The distance between two quotes. 0.35 - 0.25 is a hair under 0.10 as floats."""
    return round(high - low, 9)


def _check_market_evidence(market):
    """Refuse on what the snapshot says about the field before it was scaled to 100."""
    if "raw_mass" not in market or "unpriced_options" not in market or "shared_win" not in market or any(
        not isinstance(row, dict) or not {"bid", "ask", "quote_age_hours"} <= row.keys()
        for row in market["outcomes"]
    ):
        raise ValueError("missing_evidence")
    missing = market.get("unpriced_options", 0)
    if type(missing) is not int or missing < 0:
        raise ValueError("invalid_evidence")
    if type(market.get("unpriced_catchall", False)) is not bool:
        raise ValueError("invalid_evidence")
    if missing:
        raise ValueError("unpriced_option")
    # An option the snapshot leaves out may have a book nobody bids on, or no book at all.
    # The page allots over the first and calls the second independent prices. Its own word
    # is the only thing here that tells them apart.
    if market.get("unpriced_catchall") is True and "outcome_prices_are_independent" not in market:
        raise ValueError("missing_evidence")
    rule = market["shared_win"]
    if rule is not None and not _text(rule):
        raise ValueError("invalid_evidence")
    if rule not in SHARED_WIN_LINES:
        raise ValueError("unread_tie_rule")
    raw = market.get("raw_mass")
    if not _number(raw):
        raise ValueError("invalid_evidence")
    if raw < _MIN_RAW_MASS:
        raise ValueError("thin_field")
    if raw > _MAX_RAW_MASS:
        raise ValueError("overround_field")


def _check_served_mass(market, rows):
    """Refuse served prices that cannot have come from the mass the snapshot states."""
    # Scaled to 100 when the prices came to more, and left alone when they came to less.
    # Rows at the one-cent floor are served unscaled on top, up to two points of them.
    total, raw = math.fsum(r["probability"] for r in rows), market["raw_mass"]
    if total > 1.02 or (abs(total - 1) > 0.02 and abs(total - raw) > 0.001):
        raise ValueError("invalid_evidence")


def _check_quotes(market, rows):
    """Refuse a field with a wide, crossed, old or empty book. Return the no-bid rows."""
    raw = market["raw_mass"]
    no_bid = set()
    scale = price_scale(rows, raw)
    for row in rows:
        age = row["quote_age_hours"]
        if not _number(age) or age < 0:
            raise ValueError("invalid_evidence")
        if age > _MAX_QUOTE_AGE_HOURS:
            raise ValueError("old_quote")
        bid, ask = row["bid"], row["ask"]
        if any(v is not None and (not _number(v) or not 0 <= v <= 1) for v in (bid, ask)):
            raise ValueError("invalid_evidence")
        # A cent offered under an ask five cents away is nobody's price either.
        if bid is None or bid < _MIN_BID or (bid < 0.01 and ask is not None and _gap(ask, bid) > 0.05):
            no_bid.add(row["id"])
            continue
        if ask is None or ask <= bid or _gap(ask, bid) >= _MAX_SPREAD:
            raise ValueError("wide_quote")
        # The price must be one this book could have given.
        price = row["probability"] * scale
        if _gap(bid, price) > 0.01 or _gap(price, ask) > 0.01:
            raise ValueError("price_outside_quote")
    if _gap(math.fsum(r["probability"] for r in rows if r["id"] in no_bid), 0) > _MAX_NO_BID_MASS:
        raise ValueError("missing_bid")
    return no_bid


def _field(market, catalog, *, practice=False):
    # Read a restricted interchange format. Never trust supplied hints or fact maps.
    # Practice fields are invented and keep the wording their reviewed batches pinned.
    if (
        market.keys()
        - {
            "id",
            "name",
            "domain",
            "status",
            "mutually_exclusive",
            "outcome_prices_are_independent",
            "outcomes",
            "raw_mass",
            "unpriced_options",
            "unpriced_catchall",
            "shared_win",
        }
        or market.get("status") not in ("open", "active")
        or type(market.get("outcome_prices_are_independent", False)) is not bool
        or not _text(market.get("domain"))
        or not _text(market.get("name"))
        or not isinstance(market.get("outcomes"), list)
        or (practice and not _safe(market["name"], allow_event_year=True))
    ):
        raise ValueError("unsafe_market")
    if market.get("outcome_prices_are_independent") is True:
        raise ValueError("independent_prices")
    contest = None
    if not practice:
        # Name the reason. One bucket for all of these hid 42 refusals of 45.
        if market.get("mutually_exclusive") is not True:
            raise ValueError("not_mutually_exclusive")
        options = [r.get("name") if isinstance(r, dict) else None for r in market["outcomes"]]
        if not options or not all(_text(n) for n in options):
            raise ValueError("unsafe_outcome")
        if fault := option_field_fault(options):
            raise ValueError(fault)
        title = market["name"]
        if is_vote_label(market["domain"]):
            raise ValueError("off_limits_subject")
        if is_disallowed_rodeo_subject(title) or _off_limits(title):
            raise ValueError("off_limits_subject")
        contest = read_contest(title)
        if contest is None:
            raise ValueError("unread_title")
        if not _safe(contest.phrase.replace("-", " "), allow_event_year=True) and not _exact_copy_ok(
            f"Contender wins {contest.phrase}", "Any other result counts.", (), title, ()
        ):
            raise ValueError("unsafe_title")
        _check_market_evidence(market)
    meta = {}
    rows = []
    names = set()
    for row in market["outcomes"]:
        if (
            not isinstance(row, dict)
            or row.keys()
            - {
                "id",
                "name",
                "seed_id",
                "probability",
                "rendered_percent",
                "kalshi_no_bid",
                "is_winner",
                "resolution_source",
                "withheld",
                "bid",
                "ask",
                "quote_age_hours",
            }
            or not _id(row.get("id"))
            or row["id"] in meta
            or not (_safe(row.get("name")) if practice else _name_ok(row.get("name")))
            or row.get("kalshi_no_bid", False) is not False
            or row.get("withheld", False) is not False
            or row.get("is_winner", False) is not False
            or row.get("resolution_source") not in (None, "")
        ):
            raise ValueError("unsafe_outcome")
        p = row.get("probability")
        if type(p) not in (float, int) or not 0 <= p <= 1:
            raise ValueError("invalid_probability")
        if practice:
            key = _key(market["domain"], row["name"])
            entity = catalog.get(key)
        else:
            key, entity = _look_up(catalog, market["domain"], contest, row["name"])
        if key in names or (
            "seed_id" in row
            and (not _id(row["seed_id"]) or not entity or entity["seed_id"] != row["seed_id"])
        ):
            raise ValueError("ambiguous_entity")
        names.add(key)
        meta[row["id"]] = entity
        rows.append(dict(row))
    if contest:
        _check_served_mass(market, rows)
        # The export leaves the unpriced option out. The page's own field has it.
        percents = allotted_percents(
            rows, raw_mass=market["raw_mass"], unpriced_beside=market.get("unpriced_catchall") is True
        )
        if percents is None:
            # The page allots nothing over this field and calls its prices independent.
            raise ValueError("independent_prices")
    else:
        percents = served_percents(rows)
    for row, percent in zip(rows, percents, strict=True):
        if type(row.setdefault("rendered_percent", percent)) is not int or (
            row["rendered_percent"] != percent
        ):
            raise ValueError("stale_quote")
    field = {**market, "outcomes": sorted(rows, key=lambda r: r["id"])}
    faults = check_single_winner_market(field)
    if faults:
        raise ValueError(faults[0])
    if not practice:
        field["no_bid_ids"] = _check_quotes(market, rows)
        field["phrase"] = contest.phrase
        field["shared_win_line"] = SHARED_WIN_LINES[market["shared_win"]]
    return field, meta


def _look_up(catalog, label, contest, name):
    """The catalog entity this contender is, or none. Two rows for one name collide."""
    spelled = plain_name(name)
    found = None
    # Folding "ß" to "ss" would join two spellings that are two names.
    if spelled.casefold() == spelled.lower():
        for domain in {domain for domain, _ in catalog}:
            entity = catalog.get(_key(domain, name))
            if entity and contest.looks_up(label, domain, entity["kind"]):
                found = entity
    # "The Tarn-Foxes" and "Tarn Foxes" are one contender listed twice.
    return listing_key(spelled) or _key(label, name), found


def _place(value):
    return f"the {value}" if value in ("United States", "Philippines") else value


def _groups(field, meta):
    resolve = make_outcome_fact_resolver(meta)
    rows = field["outcomes"]
    mass = {row["id"]: Decimal(str(row["probability"])) for row in rows}
    total = sum(mass.values())
    # Served probabilities are rounded to eight places and can sum a hair over one.
    if total > 1 + Decimal(repr(served_mass_tolerance(len(rows)))):
        return
    short = max(Decimal(0), 1 - total)
    if "phrase" in field:
        short = max(short, 1 - Decimal(str(field["raw_mass"])))
        # A contender nobody is bidding on spends the budget. It is not a match.
        meta = {i: None if i in field["no_bid_ids"] else item for i, item in meta.items()}
        resolve = make_outcome_fact_resolver(meta)
    wins = f"wins {field.get('phrase') or 'the ' + field['name']}"
    for key, label in GROUP_LABELS.items():
        values = {row["id"]: resolve(row, key) for row in rows}
        # Missing field mass and unverified runners spend the same 1% budget.
        unknown = short + sum(mass[i] for i, value in values.items() if value is None)
        if unknown > Decimal("0.01"):
            continue
        for value, count in Counter(values.values()).items():
            if value is None or count < 2 or not _safe(value):
                continue
            try:
                answer, ids, unknown_rp = compute_group_by_fact(
                    field, fact_key=key, target_value=value, resolver=resolve
                )
            except CardEligibilityError:
                continue
            display = _place(value) if key == "country" else value
            prompt = f"{label.format(display)} {wins}"
            sub = "Any one of the matching contenders can win."
            percents = [answer, *(row["rendered_percent"] for row in rows)]
            if "phrase" in field:
                fine = _exact_copy_ok(prompt, sub, percents, field["name"], ())
            else:
                fine = _copy_ok(prompt, sub, percents, field["name"])
            if not fine:
                continue
            yield {
                "card_kind": "group_by_fact",
                "market_id": field["id"],
                "prompt": prompt,
                "sub": _with_shared_win(sub, field),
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


def _duel_shared_win(sides, tie_lines):
    """The shared-win line for a duel. It names the contest when only one side has a rule.

    There is one rule today, so two ruled sides share its line. A second rule would need
    a line for each side.
    """
    ruled = [c for c in sides if tie_lines.get(c.market_id)]
    if not ruled:
        return ""
    line, phrase = tie_lines[ruled[0].market_id]
    if len(ruled) == 2:
        return line
    return f"For {phrase}, {line[0].lower()}{line[1:]}"


def _duels(candidates, prices, titles, *, practice=False, tie_lines=None):
    def side(c, key):
        return {
            "market_id": c.market_id,
            "outcome_id": c.outcome_id,
            "seed_id": c.entity_id,
            "prompt": c.prompt,
            "percent": c.percent,
            "citation": c.entity_metadata["verified_facts"][key],
        }

    for duel in propose_cross_world_shared_fact_duels(candidates, limit=len(candidates) ** 2):
        a, b = duel.side_a, duel.side_b
        gap = abs(prices[a.market_id, a.outcome_id] - prices[b.market_id, b.outcome_id]) * 100
        if not 3 <= gap <= 25 or not _safe(duel.fact_value):
            continue
        hook = duel.hook
        if duel.fact_key == "handedness":
            hook = f"Both play {duel.fact_value}-handed"
        elif duel.fact_key == "country":
            hook = f"Both are from {_place(duel.fact_value)}"
        elif duel.fact_key == "alma_mater":
            hook = f"Both attended {duel.fact_value}"
        hook += "."
        percents = (a.percent, b.percent)
        if practice:
            fine = all(_copy_ok(c.prompt, hook, percents, titles[c.market_id]) for c in (a, b))
        else:
            fine = all(
                _exact_copy_ok(c.prompt, hook, percents, titles[c.market_id], (c.entity_name,))
                for c in (a, b)
            )
        # The line and each contest's words were screened where they were read.
        note = _duel_shared_win((a, b), tie_lines or {})
        if not fine:
            continue
        yield {
            "card_kind": "cross_world_duel",
            "fact_key": duel.fact_key,
            "fact_value": duel.fact_value,
            "hook": f"{hook} {note}" if note else hook,
            "side_a": side(a, duel.fact_key),
            "side_b": side(b, duel.fact_key),
            "higher_side": duel.higher_side,
            "gap_rp": duel.gap_rp,
        }


def _with_shared_win(sub, field):
    """The card's second line, with how a shared win counts where the market has a rule."""
    line = field.get("shared_win_line")
    return f"{sub} {line}" if line else sub


def _rodeo_specs(field):
    # Use the same deterministic arithmetic as the bank without ever syncing it.
    prices = [o["rendered_percent"] for o in field["outcomes"]]
    if "phrase" in field:
        specs = propose_contest_specs(field, field["phrase"], unnameable=field["no_bid_ids"])
        names = [o["name"] for o in field["outcomes"]]

        def fine(spec):
            shown = [spec.answer_rp, *prices]
            return _exact_copy_ok(spec.default_prompt, spec.default_sub, shown, field["name"], names)
    else:
        specs = propose_derived_market_rodeo_specs(field)

        def fine(spec):
            shown = [spec.answer_rp, *prices]
            return _copy_ok(spec.default_prompt, spec.default_sub, shown, field["name"])

    for spec in specs:
        if is_dealable(spec.answer_rp) and fine(spec):
            yield {
                "card_kind": spec.card_kind,
                "market_id": field["id"],
                "formula": dict(spec.formula),
                "prompt": spec.default_prompt,
                "sub": _with_shared_win(spec.default_sub, field),
            }


def stage(markets, catalog, *, include_rodeo=False, practice=False):
    """Stage only eligible cards. A rejected field never supplies a duel side.

    ``practice`` is for invented fields alone: it keeps the wording that the reviewed
    practice batches pinned, and skips the checks a real market's title and book need.
    """
    if not isinstance(markets, list) or any(
        not isinstance(m, dict) or not _id(m.get("id")) for m in markets
    ):
        raise ValueError("invalid_markets")
    titles = {m["id"]: m.get("name") for m in markets}
    if len(titles) != len(markets):
        raise ValueError("duplicate_market")
    cards, candidates, prices, tie_lines = [], [], {}, {}
    rejected = Counter()
    for market in sorted(markets, key=lambda m: m["id"]):
        try:
            field, meta = _field(market, catalog, practice=practice)
        except ValueError as rejection:
            rejected[str(rejection)] += 1
            continue
        if field.get("shared_win_line"):
            tie_lines[field["id"]] = (field["shared_win_line"], field["phrase"])
        cards.extend(_groups(field, meta))
        if include_rodeo:
            cards.extend(_rodeo_specs(field))
        for row in field["outcomes"]:
            item = meta[row["id"]]
            if not item or row["id"] in field.get("no_bid_ids", ()):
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
                    prompt=(
                        f"{item['name']} will win {field['phrase']}"
                        if "phrase" in field
                        else f"{item['name']} wins the {field['name']}"
                    ),
                    entity_metadata=item,
                )
            )
    cards.extend(_duels(candidates, prices, titles, practice=practice, tie_lines=tie_lines))
    return {"cards": cards, "rejected_markets": dict(rejected)}


def evidence_gaps(markets):
    """How many markets came without each kind of price evidence. Counts only."""
    gaps = Counter()
    for market in markets:
        listed = market.get("outcomes")
        rows = [r for r in listed if isinstance(r, dict)] if isinstance(listed, list) else []
        gaps["markets"] += 1
        gaps["no_raw_mass"] += "raw_mass" not in market
        gaps["no_unpriced_count"] += "unpriced_options" not in market
        gaps["no_book"] += not rows or any("bid" not in r or "ask" not in r for r in rows)
        gaps["no_quote_age"] += not rows or any("quote_age_hours" not in r for r in rows)
        gaps["no_shared_win_rule"] += "shared_win" not in market
        gaps["shared_win_rule"] += bool(market.get("shared_win"))
        gaps["unpriced_catchall"] += market.get("unpriced_catchall") is True
        gaps["catchall_without_the_pages_word"] += (
            market.get("unpriced_catchall") is True and "outcome_prices_are_independent" not in market
        )
    return dict(gaps)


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
        if not args.synthetic:
            receipt = {"refused": result["rejected_markets"], "evidence": evidence_gaps(markets)}
            print(json.dumps(receipt, sort_keys=True), file=sys.stderr)
        if args.review_batch:
            from scripts.local_review_inbox import validate_batch

            limit = args.max_derived_per_run if args.max_derived_per_run is not None else 30
            series = None
            if not args.synthetic:
                # A market with no usable name was refused above and carries no card.
                series = {m["id"]: series_key(m["name"]) for m in markets if _text(m.get("name"))}
            result = review_batch(
                result["cards"],
                max_derived_per_run=limit,
                synthetic=args.synthetic,
                series_by_market=series,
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
