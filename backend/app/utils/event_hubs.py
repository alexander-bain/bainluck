"""One verified selector for a collection, its Discover card and Search (#12288).

The worker can stage a Kit without a licence. Only a licensed pass can replace
the public index. The index holds identities, never reusable prices or links.
"""

from __future__ import annotations

import hashlib
import json
import logging
import math
import os
from collections import defaultdict
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.models.models import FuturesMarket
from app.utils import grouping_licence_registry, request_cache
from app.utils.container_presentation import market_destination
from app.utils.container_proposer import (
    _passes_scout_taste_and_harm,
    display_shape,
    normalize_market_record,
    score_family_interest,
)
from app.utils.event_relations import EVENT_HUB_SLUG as SLUG
from app.utils.event_relations import enrich_event_relations, event_groups
from app.utils.futures_liveness import market_reads_settled
from app.utils.grouping_families import Family
from app.utils.kit_container_page_builder import (
    _numeric_rung_sort_key,
    _parse_date_marker,
    _parse_iso_dt,
    _pct_display,
    _sorted_outcomes,
    _sources_count,
    is_settled_market,
)
from app.utils.kit_v1_spec import (
    _make_kit_card,
    _mark_bar_single,
    _mark_number,
    _mark_tile,
    _mark_word,
    validate_kit_v1_card,
)
from app.utils.machinery_auto_promote import (
    CALL_239_FRESHNESS_MAX_AGE_S,
    CALL_239_MIN_TRADING_MEMBERS,
    evaluate_machinery_promotion_gate,
)
from app.utils.machinery_proposal_feedback import _query_killed_machinery_state
from app.utils.market_interestingness import score_market_interestingness
from app.utils.roundup_containers import roundup_container_id, roundup_revision
from app.utils.search_collections import build_collection_summary
from app.utils.theme_collection_ref import _side_read

logger = logging.getLogger(__name__)
INDEX_KEY = "containers:event-hubs:v1"
INDEX_TTL = 26 * 3600
MAX_HUBS = 6
MAX_MEMBERS = 32
# Empty by default (fail-closed): matches Rodeo's OWNER_RELEASED_DERIVED_IDS pattern
# so enabling AUTO_EVENT_HUBS_ENABLED with a licence never publishes unapproved
# editions without exact per-edition owner clearance (#12288, Call 594).
OWNER_RELEASED_EVENT_HUB_SLUGS: frozenset[str] = frozenset()
Market = dict[str, Any]
Feedback = tuple[frozenset[str], dict[str, frozenset[int]], bool, bool]


def is_edition_released(slug: str) -> bool:
    """Return True only when this exact event hub slug is cleared for release."""
    return isinstance(slug, str) and slug in OWNER_RELEASED_EVENT_HUB_SLUGS


def _now() -> datetime:
    return datetime.now(UTC)


def enabled() -> bool:
    """A switch cannot grant a licence or override a suspension."""
    if os.getenv("AUTO_EVENT_HUBS_ENABLED", "").lower() not in {"1", "true"}:
        return False
    try:
        return grouping_licence_registry.is_kind_licensed("series_hub")
    except (OSError, ValueError, TypeError, AttributeError):
        logger.warning("Event hub licence unavailable", exc_info=True)
        return False


def _positive(value: Any) -> bool:
    return type(value) is int and 0 < value < 2**53


def _trading(market: Market, now: datetime) -> bool:
    if (
        not _positive(market.get("id"))
        or market.get("status") != "open"
        or not isinstance(market.get("name"), str)
        or not market["name"].strip()
        or not isinstance(market.get("outcomes"), (list, tuple))
        or not all(isinstance(leg, dict) for leg in market["outcomes"])
        or market.get("event_status") not in (None, "scheduled", "live", "in_progress")
        or is_settled_market(market, now)
        or market_reads_settled(
            SimpleNamespace(market_metadata=market.get("market_metadata")), now=now
        )
        or not _passes_scout_taste_and_harm(market.get("name"), market.get("description"))
    ):
        return False
    for field in ("resolution_date", "expiration_time", "close_time"):
        if market.get(field) is not None:
            deadline = _parse_iso_dt(market[field])
            if deadline is None or deadline <= now:
                return False
    ids: set[int] = set()
    for leg in market.get("outcomes") or ():
        price = leg.get("current_probability")
        if price is None:
            price = leg.get("probability")
        stamp = _parse_iso_dt(leg.get("last_updated") or market.get("observed_at"))
        if (
            not _positive(leg.get("id"))
            or leg["id"] in ids
            or not isinstance(leg.get("name"), str)
            or not leg["name"].strip()
            or leg.get("is_winner")
            or leg.get("resolution_source")
            or type(price) not in (float, int)
            or not math.isfinite(price)
            or not 0 < price < 1
            or stamp is None
            or not 0 <= (now - stamp).total_seconds() <= CALL_239_FRESHNESS_MAX_AGE_S
        ):
            return False
        ids.add(leg["id"])
    return bool(ids) and display_shape(market) != "unshaped"


def _verified(page: dict, members: list[Market], now: datetime, feedback: Feedback) -> bool:
    """Run the shared promotion rules on the exact labels and members shown."""
    slug = page["slug"]
    links = page["members"]
    by_id = {m["id"]: m for m in members}
    if sorted(by_id) != page["covered_market_ids"] or sorted(by_id) != sorted(
        link["id"] for link in links
    ):
        return False
    for link in links:
        if link["href"] != market_destination(link["id"])["web"]:
            return False
        if link["outcome_id"] not in {o["id"] for o in by_id[link["id"]]["outcomes"]}:
            return False
    for section in page["sections"]:
        if section["route"].get("slug") != slug:
            return False
    killed, killed_sets, ok, _ = feedback
    rows = [{"label": link["name"], "market_id": link["id"]} for link in links]
    gate = evaluate_machinery_promotion_gate(
        {
            **summary({**page, "revision": page.get("revision")}),
            "data": {
                "items": [
                    {
                        **m,
                        "outcomes": [
                            {**o, "probability": o.get("current_probability", o.get("probability"))}
                            for o in m["outcomes"]
                        ],
                    }
                    for m in members
                ],
                "roundup": {"machinery_card": {"title": page["title"], "rows": rows}},
            },
        },
        slug=slug,
        now=now,
        killed_state_ok=ok,
        killed_slugs={item.removeprefix("machinery-") for item in killed},
        killed_member_sets=killed_sets,
    )
    return gate.public


def _candidate(
    key: str,
    title: str,
    members: list[Market],
    now: datetime,
    feedback: Feedback,
    excluded_keys: set[str],
) -> dict | None:
    if len(members) < CALL_239_MIN_TRADING_MEMBERS:
        return None
    slug = "event-" + hashlib.sha256(key.encode()).hexdigest()[:20]
    if {slug, title.casefold(), "machinery-" + slug} & excluded_keys:
        return None
    if not _passes_scout_taste_and_harm(title):
        return None
    # A member with an invalid quote can never supply a visible leader.
    members = [m for m in members if _trading(m, now)]
    if len(members) > MAX_MEMBERS:
        # Keep the best of each shape before filling the remaining positions.
        ranked = sorted(
            members, key=lambda m: (-score_market_interestingness(m, now=now).score, m["id"])
        )
        representatives = {}
        for m in ranked:
            representatives.setdefault(display_shape(m), m["id"])
        first = set(representatives.values())
        members = sorted(ranked, key=lambda m: m["id"] not in first)[:MAX_MEMBERS]
        members.sort(key=lambda m: m["id"])
    if len(members) < CALL_239_MIN_TRADING_MEMBERS:
        return None
    names = {" ".join(m["name"].casefold().split()) for m in members}
    keys = [m["canonical_market_key"] for m in members if m.get("canonical_market_key")]
    if len(names) != len(members) or len(set(keys)) != len(keys):
        return None
    ids = tuple(m["id"] for m in members)
    family = Family("series_hub", key, title, ids, now)
    if family.fingerprint in excluded_keys or key.casefold() in excluded_keys:
        return None
    page = build_event_page(slug, title, members, now)
    if not page or not _verified(page, members, now, feedback):
        return None
    page.update(
        kind="event_hub",
        revision=roundup_revision([m["id"] for m in page["members"]]),
        family_fingerprint=family.fingerprint,
        interest_score=score_family_interest(family, {m["id"]: m for m in members}, now=now),
    )
    page["page_fingerprint"] = hashlib.sha256(
        json.dumps(page, sort_keys=True, allow_nan=False).encode()
    ).hexdigest()[:20]
    return page


def _page_order(page: dict) -> tuple[float, str]:
    return -page["interest_score"], page["slug"]


def propose_event_hubs(
    markets: Iterable[Market],
    *,
    now: datetime,
    covered: set[int],
    feedback: Feedback,
    excluded: Iterable[str] = (),
) -> list[dict]:
    """Rank disjoint, structurally related sets, independent of topic or input order."""
    pages = []
    excluded_keys = {key.casefold() for key in excluded}
    uncovered = (m for m in markets if m.get("id") not in covered)
    for key, title, members in event_groups(uncovered):
        try:
            page = _candidate(key, title, members, now, feedback, excluded_keys)
        except (KeyError, TypeError, ValueError, ArithmeticError):
            logger.warning("Invalid event hub candidate", exc_info=True)
            continue
        if page:
            pages.append(page)
    return sorted(pages, key=_page_order)[:MAX_HUBS]


def write_index(redis: Any, pages: list[dict], *, now: datetime, complete: bool) -> int:
    """One atomic replacement, including withdrawals. No reuse of a preview deck."""
    selected = (
        [page for page in pages if is_edition_released(page["slug"])]
        if complete and enabled()
        else []
    )
    index = {page["slug"]: page["covered_market_ids"] for page in selected}
    redis.set(INDEX_KEY, json.dumps({"at": now.isoformat(), "hubs": index}), ex=INDEX_TTL)
    return len(index)


async def _live_pages(db: Any, now: datetime, slug: str | None) -> list[dict]:
    index_client = await request_cache.get_shared_async_redis()
    if index_client is None:
        return []
    result = await request_cache.bounded_redis_call(lambda: index_client.get(INDEX_KEY))
    if not result.is_ok or not result.value:
        return []
    index = json.loads(result.value)
    at = _parse_iso_dt(index["at"])
    hubs = index["hubs"]
    if not at or not timedelta(0) <= now - at < timedelta(seconds=INDEX_TTL):
        return []
    if not isinstance(hubs, dict) or len(hubs) > MAX_HUBS:
        return []
    if slug is not None:
        hubs = {slug: hubs[slug]} if slug in hubs else {}
    ids: set[int] = set()
    for address, group in hubs.items():
        if (
            not SLUG.fullmatch(address)
            or not isinstance(group, list)
            or not CALL_239_MIN_TRADING_MEMBERS <= len(group) <= MAX_MEMBERS
            or not all(map(_positive, group))
            or len(set(group)) != len(group)
            or ids.intersection(group)
        ):
            return []
        ids.update(group)
    if not ids:
        return []
    stmt = (
        select(FuturesMarket)
        .where(FuturesMarket.id.in_(sorted(ids)))
        .options(selectinload(FuturesMarket.outcomes))
    )
    markets = [normalize_market_record(m) for m in (await db.execute(stmt)).scalars()]
    await enrich_event_relations(db, markets)
    feedback = await _query_killed_machinery_state(db)
    if not all(feedback[2:]):
        return []
    # Give each edition the same input as its direct page. A market moving
    # from A to B can withdraw A, but cannot join B until the next worker pass.
    pages = []
    for address, group in hubs.items():
        if not is_edition_released(address):
            continue
        member_ids = set(group)
        members = [market for market in markets if market["id"] in member_ids]
        if len(members) != len(group):
            continue
        for page in propose_event_hubs(members, now=now, covered=set(), feedback=feedback):
            if page["slug"] == address and page["covered_market_ids"] == group:
                pages.append({**page, "state": "published"})
    return sorted(pages, key=_page_order)


async def published_hubs(*, slug: str | None = None, budget: float = 0.3) -> list[dict]:
    """Keep a failed optional read off the feed/search transaction."""
    if not enabled() or budget <= 0:
        return []

    ok, pages = await _side_read(
        lambda db: _live_pages(db, _now(), slug),
        budget_seconds=budget,
        session_factory=None,
        what="event hubs",
    )
    return pages if ok else []


def summary(page: dict) -> dict:
    """Both surfaces link to the same verified edition via the approved writer."""
    slug = page["slug"]
    return build_collection_summary(
        card_id=roundup_container_id(slug),
        slug=slug,
        name=page["title"],
        revision=page["revision"],
        game_count=0,
        question_count=page["market_count"],
        edition={"kind": "event_hub"},
    )


# Render the verified edition with existing Kit v1 cards.
def _display(outcome: dict) -> str:
    return _pct_display(outcome["prob"], outcome["rendered_percent"])


def _row(market: dict, outcome: dict) -> dict:
    return {
        "id": f"{market['id']}-{outcome['id']}",
        "provenance": {"market_id": market["id"], "outcome_id": outcome["id"]},
        "route": {"kind": "market", "id": market["id"]},
    }


def _bar(market: dict, outcome: dict, label: str, *, hero=False, subtitle=None) -> dict:
    return {
        **_row(market, outcome),
        "marks": [
            _mark_word(label, width="flex", bold=hero, secondary_text=subtitle),
            _mark_bar_single(outcome["prob"]),
            _mark_number(
                outcome["rendered_percent"],
                _display(outcome),
                prominence="hero" if hero else "primary",
            ),
        ],
    }


def _start(market: dict) -> datetime | None:
    # A listing's commence_time can be the opening of trading, not the event.
    meta = market.get("market_metadata")
    game_start = meta.get("venue_game_start") if isinstance(meta, dict) else None
    return _parse_iso_dt(market.get("event_start") or game_start)


def _grid(markets: list[dict], width: int) -> dict:
    rows = []
    for market in markets:
        start = _start(market) if width == 2 else None
        time = None
        if start:
            time = start.astimezone(ZoneInfo("America/Los_Angeles")).strftime(
                "%b %-d · %-I:%M %p PT"
            )
        rows.append(
            {
                "id": str(market["id"]),
                "leading": [
                    _mark_word(market["name"], width="flex", bold=True, secondary_text=time)
                ],
                "cells": [
                    {
                        **_row(market, option),
                        "column_key": str(index),
                        "marks": [
                            _mark_tile(
                                shade=option["prob"],
                                top_label=option["name"],
                                center_label=_display(option),
                            )
                        ],
                    }
                    for index, option in enumerate(market["options"][:width])
                ],
            }
        )
    return {
        "row_layout": "stacked_cells",
        "show_column_headers": False,
        "columns": [{"key": str(i), "label": str(i + 1)} for i in range(width)],
        "rows": rows,
    }


def _comparison(market: dict, now: datetime) -> dict:
    options = market["options"]
    if market["shape"] == "quantity":
        keys = [_numeric_rung_sort_key(o["name"]) for o in options]
        if all(keys):
            options = [o for _, o in sorted(zip(keys, options), key=lambda pair: pair[0])]
        else:
            dates = [_parse_date_marker(o["name"], default_year=now.year) for o in options]
            if all(dates):
                options = [
                    o for _, o in sorted(zip(dates, options), key=lambda pair: pair[0]["sort_dt"])
                ]
    return {
        "scale": {
            "scale_kind": "percent",
            "unit": "%",
            "min": 0,
            "max": 100,
            "ticks": [{"x": x, "label": f"{x}%"} for x in (0, 50, 100)],
        },
        "series": [
            {
                **_row(market, o),
                "leading": [_mark_word(o["name"], width="flex")],
                "marks": [
                    _mark_bar_single(o["prob"], width="flex"),
                    _mark_number(o["rendered_percent"], _display(o)),
                ],
            }
            for o in options
        ],
    }


def _entities(market: dict, role: str):
    links = market.get("market_entities")
    for link in links if isinstance(links, (list, tuple)) else ():
        if not isinstance(link, dict) or link.get("role") != role:
            continue
        eid, name = link.get("id"), link.get("canonical_name")
        if type(eid) is int and eid > 0 and isinstance(name, str) and name.strip():
            yield eid, name.strip()


def _related(rows: list[dict], claims: list[dict]) -> list[dict]:
    # A #13903 link identifies a subject, never an option's position or price.
    appearances = defaultdict(dict)
    for m in rows:
        for key in _entities(m, "option"):
            appearances[key][m["id"]] = m["name"]
    items = []
    for m in claims:
        linked = sorted(
            (key[1], name)
            for key in _entities(m, "title")
            for mid, name in appearances.get(key, {}).items()
            if mid != m["id"]
        )
        subtitle = f"{linked[0][0]} also appears in {linked[0][1]}" if linked else None
        items.append(_bar(m, m["options"][0], m["name"], subtitle=subtitle))
    if claims:
        return items
    # With no separate claims, index recurring subjects without counting the
    # same markets twice. The bars show counts, never inferred probabilities.
    for (eid, name), refs in sorted(appearances.items(), key=lambda p: (-len(p[1]), p[0])):
        if len(refs) > 1:
            items.append(
                {
                    "id": f"entity-{eid}",
                    "referenced_market_ids": sorted(refs),
                    "marks": [
                        _mark_word(
                            name, width="flex", secondary_text=" · ".join(list(refs.values())[:2])
                        ),
                        _mark_bar_single(len(refs) / len(rows)),
                        _mark_word(f"{len(refs)} of {len(rows)}"),
                    ],
                }
            )
    return items[:6]


def build_event_page(slug: str, title: str, markets: list[dict], now: datetime) -> dict | None:
    """Use only verified market and option identities. Each market owns one place."""
    rows = []
    for market in markets:
        shape = display_shape(market)
        if shape == "unshaped":
            return None
        if shape == "participation":
            market = {**market, "mutually_exclusive": False}
        options = _sorted_outcomes(market)
        names = {" ".join(o["name"].casefold().split()) for o in options}
        if "" in names or len(names) != len(market["outcomes"]):
            return None
        if shape != "claim" and names.intersection({"yes", "no"}):
            return None
        if shape == "claim":
            options = [o for o in options if o["name"].casefold() == "yes"]
            if len(options) != 1:
                return None
        rows.append({**market, "shape": shape, "options": options})

    if len({m["id"] for m in rows}) != len(markets) or len(rows) < 2:
        return None

    def rank(m):
        inputs = {
            **m,
            "probability": m["options"][0]["prob"],
            "source_count": _sources_count(m),
            "movement_24h": m.get("max_movement_24h") or m.get("movement_24h"),
        }
        interest = score_market_interestingness(inputs, now=now).score
        return m["shape"] != "field", -len(m["options"]), -interest, m["id"]

    rows.sort(key=rank)
    headline, *others = rows
    sections = []
    members = []

    def add(level, variant, layout, heading, caption, group, body):
        sources = {m.get("source") for m in group or rows if m.get("source")}
        card = _make_kit_card(
            card_id=f"{slug}-{level}-{len(sections)}",
            layout=layout,
            variant=variant,
            kicker={
                "headline": "Featured market",
                "fields": "Fields",
                "comparisons": "Compare",
                "schedule": "Head to head",
                "related": "Related",
            }[level],
            common_headline=heading,
            stat_caption=caption,
            route_slug=slug,
            source_count=max(len(sources), *(_sources_count(m) for m in group or rows)),
            body=body,
        )
        sections.append({**card, "level": level, "market_ids": [m["id"] for m in group]})
        for m in group:
            top = m["options"][0]
            members.append(
                {
                    "id": m["id"],
                    "href": market_destination(m["id"])["web"],
                    "name": f"{m['name']} · {top['name']}",
                    "outcome_id": top["id"],
                    "probability": top["prob"],
                    "rendered_percent": top["rendered_percent"],
                }
            )

    lead = headline["options"][0]
    add(
        "headline",
        "field_leaders" if headline["shape"] == "field" else "featured_market",
        "stack",
        headline["name"],
        f"{lead['name']} at {_display(lead)}",
        [headline],
        {
            "items": [
                _bar(headline, o, o["name"], hero=i == 0)
                for i, o in enumerate(headline["options"][:3])
            ],
        },
    )
    fields = [m for m in others if m["shape"] == "field"]
    if fields:
        add(
            "fields",
            "field_podiums",
            "grid",
            "Top three by market",
            "Each row shows a separate market.",
            fields,
            _grid(fields, 3),
        )
    for m in others:
        if m["shape"] in ("quantity", "participation"):
            multi = m["shape"] == "participation"
            add(
                "comparisons",
                "shared_scale",
                "axis",
                m["name"],
                "Chance for each outcome." if multi else "Chance at each level.",
                [m],
                _comparison(m, now),
            )
    duels = [m for m in others if m["shape"] == "duel"]
    if duels:
        duels.sort(key=lambda m: (_start(m) is None, _start(m), m["id"]))
        add(
            "schedule",
            "matchup_strip",
            "grid",
            "Matchups side by side",
            "Both sides of each market.",
            duels,
            _grid(duels, 2),
        )
    claims = [m for m in others if m["shape"] == "claim"]
    items = _related(rows, claims)
    if claims:
        add(
            "related",
            "related_claims",
            "stack",
            "Related markets",
            "Chance of a yes for each market.",
            claims,
            {"items": items},
        )
    elif items:
        add(
            "related",
            "recurring_entities",
            "stack",
            "Across the markets",
            "How many markets list each name.",
            [],
            {"items": items},
        )
    if len(members) != len(markets) or any(not validate_kit_v1_card(s)[0] for s in sections):
        return None
    return {
        "kit_page_version": 1,
        "state": "preview",
        "slug": slug,
        "title": title,
        "kicker": "Event",
        "caption": f"{len(members)} open markets",
        "snapshot_captured_at": now.isoformat(),
        "covered_market_ids": sorted(m["id"] for m in members),
        "members": members,
        "market_count": len(members),
        "section_count": len(sections),
        "sections": sections,
        "variants": list(dict.fromkeys(s["variant"] for s in sections)),
    }
