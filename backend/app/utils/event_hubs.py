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
import re
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.models.models import FuturesMarket
from app.utils import grouping_licence_registry, request_cache
from app.utils.container_presentation import container_destination, market_destination
from app.utils.container_proposer import (
    _passes_scout_taste_and_harm,
    normalize_market_record,
    score_family_interest,
)
from app.utils.event_hub_kit import build_event_page, display_shape
from app.utils.event_relations import enrich_event_relations, event_groups
from app.utils.futures_liveness import market_reads_settled
from app.utils.grouping_families import Family
from app.utils.kit_container_page_builder import _parse_iso_dt, is_settled_market
from app.utils.machinery_auto_promote import (
    CALL_239_FRESHNESS_MAX_AGE_S,
    CALL_239_MIN_TRADING_MEMBERS,
    evaluate_machinery_promotion_gate,
)
from app.utils.machinery_proposal_feedback import _query_killed_machinery_state
from app.utils.market_interestingness import score_market_interestingness
from app.utils.roundup_containers import roundup_container_id, roundup_revision

logger = logging.getLogger(__name__)
INDEX_KEY = "containers:event-hubs:v1"
INDEX_TTL = 26 * 3600
MAX_HUBS = 6
MAX_MEMBERS = 32
SLUG = re.compile(r"event-[0-9a-f]{20}")
Market = dict[str, Any]
Feedback = tuple[frozenset[str], dict[str, frozenset[int]], bool, bool]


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
            "type": "collection",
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
    selected = pages if complete and enabled() else []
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
    from app.utils.theme_collection_ref import _side_read

    ok, pages = await _side_read(
        lambda db: _live_pages(db, _now(), slug),
        budget_seconds=budget,
        session_factory=None,
        what="event hubs",
    )
    return pages if ok else []


def summary(page: dict) -> dict:
    """Both surfaces link to the same verified edition."""
    slug = page["slug"]
    return {
        "type": "collection",
        "id": roundup_container_id(slug),
        "slug": slug,
        "name": page["title"],
        "text": page["title"],
        "state": "published",
        "revision": page["revision"],
        "edition": {"kind": "event_hub"},
        "game_count": 0,
        "question_count": page["market_count"],
        "destination": container_destination(slug),
    }
