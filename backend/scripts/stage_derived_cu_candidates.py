"""Replay an offline, single-winner market snapshot against the reviewed seed.

Run from backend with python scripts/stage_derived_cu_candidates.py markets.json
--output private.json. Supply {"markets": [...]} with positive integer id, name
(event title), domain, status, mutually_exclusive and outcomes. Outcomes need
id, name and probability (0..1). An optional catalog-local seed_id must agree
with the exact name and domain. No aliases, source copy or inline facts.

The original offline export contains answers and evidence. For an answer-free
/grade/label batch, add --review-batch --max-derived-per-run 30. Use --synthetic
instead of a snapshot for practice. Only --local-inbox-socket writes to a local
review database. Nothing here writes to the Rodeo bank or authorizes release.
"""

from __future__ import annotations

import argparse
import json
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

from app.utils.derived_cu_review import review_batch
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
    compute_group_by_fact,
    context_line_faults,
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
    return domain, " ".join(name.casefold().split())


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
            source_key = (domain, fact["source"], fact["source_id"])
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


def _field(market, catalog):
    # Read a restricted interchange format. Never trust supplied hints or fact maps.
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
        }
        or market.get("status") not in ("open", "active")
        or market.get("outcome_prices_are_independent", False) is not False
        or not _text(market.get("domain"))
        or not _safe(market.get("name"), allow_event_year=True)
        or not isinstance(market.get("outcomes"), list)
    ):
        raise ValueError("unsafe_market")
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
            }
            or not _id(row.get("id"))
            or row["id"] in meta
            or not _safe(row.get("name"))
            or row.get("kalshi_no_bid", False) is not False
            or row.get("withheld", False) is not False
            or row.get("is_winner", False) is not False
            or row.get("resolution_source") not in (None, "")
        ):
            raise ValueError("unsafe_outcome")
        p = row.get("probability")
        if type(p) not in (float, int) or not 0 <= p <= 1:
            raise ValueError("invalid_probability")
        rp = rendered_percent(p)
        if (
            type(row.get("rendered_percent", rp)) is not int
            or row.get("rendered_percent", rp) != rp
        ):
            raise ValueError("stale_quote")
        key = _key(market["domain"], row["name"])
        entity = catalog.get(key)
        if key in names or (
            "seed_id" in row
            and (not _id(row["seed_id"]) or not entity or entity["seed_id"] != row["seed_id"])
        ):
            raise ValueError("ambiguous_entity")
        names.add(key)
        meta[row["id"]] = entity
        rows.append({**row, "rendered_percent": rp})
    field = {**market, "outcomes": sorted(rows, key=lambda r: r["id"])}
    faults = check_single_winner_market(field)
    if faults:
        raise ValueError(faults[0])
    return field, meta


def _place(value):
    return f"the {value}" if value in ("United States", "Philippines") else value


def _groups(field, meta):
    resolve = make_outcome_fact_resolver(meta)
    rows = field["outcomes"]
    mass = {row["id"]: Decimal(str(row["probability"])) for row in rows}
    total = sum(mass.values())
    if total > 1:
        return
    for key, label in GROUP_LABELS.items():
        values = {row["id"]: resolve(row, key) for row in rows}
        # Missing field mass and unverified runners spend the same 1% budget.
        unknown = 1 - total + sum(mass[i] for i, value in values.items() if value is None)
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
            prompt = f"{label.format(display)} wins the {field['name']}"
            sub = "Any one of the matching contenders can win."
            if not _copy_ok(
                prompt, sub, [answer, *(row["rendered_percent"] for row in rows)], field["name"]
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


def _duels(candidates, prices, titles):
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
        if not all(
            _copy_ok(c.prompt, hook, (a.percent, b.percent), titles[c.market_id]) for c in (a, b)
        ):
            continue
        yield {
            "card_kind": "cross_world_duel",
            "fact_key": duel.fact_key,
            "fact_value": duel.fact_value,
            "hook": hook,
            "side_a": side(a, duel.fact_key),
            "side_b": side(b, duel.fact_key),
            "higher_side": duel.higher_side,
            "gap_rp": duel.gap_rp,
        }


def _rodeo_specs(field):
    # Use the same deterministic arithmetic as the bank without ever syncing it.
    prices = [o["rendered_percent"] for o in field["outcomes"]]
    for spec in propose_derived_market_rodeo_specs(field):
        if is_dealable(spec.answer_rp) and _copy_ok(
            spec.default_prompt, spec.default_sub, [spec.answer_rp, *prices], field["name"]
        ):
            yield {
                "card_kind": spec.card_kind,
                "market_id": field["id"],
                "formula": dict(spec.formula),
                "prompt": spec.default_prompt,
                "sub": spec.default_sub,
            }


def stage(markets, catalog, *, include_rodeo=False):
    """Stage only eligible cards. A rejected field never supplies a duel side."""
    if not isinstance(markets, list) or any(
        not isinstance(m, dict) or not _id(m.get("id")) for m in markets
    ):
        raise ValueError("invalid_markets")
    titles = {m["id"]: m.get("name") for m in markets}
    if len(titles) != len(markets):
        raise ValueError("duplicate_market")
    cards, candidates, prices = [], [], {}
    rejected = Counter()
    for market in sorted(markets, key=lambda m: m["id"]):
        try:
            field, meta = _field(market, catalog)
        except ValueError as rejection:
            rejected[str(rejection)] += 1
            continue
        cards.extend(_groups(field, meta))
        if include_rodeo:
            cards.extend(_rodeo_specs(field))
        for row in field["outcomes"]:
            item = meta[row["id"]]
            if not item:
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
                    prompt=f"{item['name']} wins the {field['name']}",
                    entity_metadata=item,
                )
            )
    cards.extend(_duels(candidates, prices, titles))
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
        result = stage(markets, catalog, include_rodeo=args.review_batch)
        if args.review_batch:
            import asyncio

            from scripts.local_review_inbox import validate_batch

            limit = args.max_derived_per_run if args.max_derived_per_run is not None else 30
            result = review_batch(result["cards"], max_derived_per_run=limit, synthetic=args.synthetic)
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
