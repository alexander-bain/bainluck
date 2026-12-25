"""Live Discover comparisons from intact venue fields, before story grouping."""

import os
import re
from datetime import UTC, datetime
from itertools import chain, zip_longest
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import FuturesMarket as Market
from app.models import FuturesOutcome as Outcome
from app.services import get_db
from app.utils.discover_award_counts import build_award_counts
from app.utils.discover_college_wins import build_college_wins
from app.utils.discover_comparison_inputs import instant
from app.utils.discover_football_wins import build_football_wins
from app.utils.discover_image_policy import _load_verified_register
from app.utils.discover_ladders import build_ladder_cards
from app.utils.discover_opening_weekends import build_opening_weekends
from app.utils.discover_podium import build_podium_cards
from app.utils.discover_score_lines import shared_score_lines
from app.utils.discover_season_totals import build_season_totals
from app.utils.futures_liveness import BOOK_REFUSED_KEY, VENUE_SETTLED_KEY

router = APIRouter()
_MAX_QUOTES = 8192
_MAX_CARDS = 12
_SHELF_SIZE = 16


def _quotes(
    now: datetime,
    *,
    extended: bool = False,
    awards: bool = False,
    seasons: bool = False,
    football: bool = False,
    college: bool = False,
):
    # One snapshot. Never limit a parent's outcomes, select a representative
    # group_id or collapse venue contracts that share a canonical market key.
    name = func.lower(Market.name)
    fields = and_(
        Market.market_type == "field",
        Market.mutually_exclusive.is_(True),
        or_(
            and_(extended, name.like("%ai agent%")),
            name.regexp_match(
                r"spotify|billboard|netflix|chart|leaderboard|standings|seed|division|"
                r"conference|box office|opening weekend|ai (lab|company|model)|top 10|largest company"
            ),
        ),
    )
    ladders = and_(
        Market.market_type == "quantity",
        Market.mutually_exclusive.is_(False),
        or_(
            name.like("%rotten tomatoes score%"),
            name.like("% revenue %"),
            and_(
                awards,
                Market.source == "kalshi",
                Market.category == "entertainment",
                or_(
                    Market.external_id.like("KXOSCARNOMSCOUNT-%"),
                    Market.external_id.like("KXGGCOUNT-%"),
                ),
            ),
            and_(
                extended,
                Market.source == "kalshi",
                Market.external_id.like("KXYTVIEWSHIGH-%"),
                name.like("%: highest daily view count (%"),
            ),
        ),
    )
    totals = and_(
        seasons,
        Market.source == "kalshi",
        Market.category == "championship",
        Market.market_type == "field",
        Market.mutually_exclusive.is_(False),
        or_(
            and_(college, Market.external_id.like("KXNCAAMBWINS-%")),
            and_(football, Market.external_id.like("KXNFLWINS-%")),
            Market.external_id.like("KXNBAWINS-%"),
            Market.external_id.like("KXNHLSEASONPTS-%"),
        ),
    )
    openings = and_(
        extended,
        Market.source == "polymarket",
        Market.market_type == "quantity",
        Market.mutually_exclusive.is_(True),
        name.like('"%" opening weekend box office'),
    )
    return (
        select(
            Market.id,
            Market.external_id,
            Market.name,
            Market.source,
            Market.category,
            Market.market_type,
            Market.mutually_exclusive,
            Market.status,
            Market.resolution_date,
            Market.expiration_time,
            Outcome.id.label("outcome_id"),
            Outcome.external_id.label("outcome_external_id"),
            Outcome.name.label("outcome_name"),
            Outcome.current_probability,
            Outcome.current_yes_bid,
            Outcome.current_yes_ask,
            Outcome.last_updated,
            Outcome.is_winner,
            Outcome.resolution_source,
        )
        .join(Outcome, Outcome.market_id == Market.id)
        .where(
            Market.source.in_(("kalshi", "polymarket")),
            Market.status == "open",
            Market.event_id.is_(None),
            Market.settled_at.is_(None),
            Market.resolution_date > now,
            or_(Market.expiration_time.is_(None), Market.expiration_time > now),
            Market.market_metadata[VENUE_SETTLED_KEY].astext.is_(None),
            Market.market_metadata[BOOK_REFUSED_KEY].astext.is_(None),
            or_(fields, ladders, openings, totals),
        )
        .limit(_MAX_QUOTES + 1)
    )


def _agent_marks(rows: list[dict]) -> None:
    # Only the exact AI lab question has this interpretation. A song or
    # film with the same title must never inherit an organization's mark.
    register = _load_verified_register()
    keys = {"Anthropic": "anthropic-pbc", "OpenAI": "openai-inc"}
    for row in rows:
        name = row["name"]
        if name not in keys:
            continue
        entry = register.get("key:" + keys[name])
        if (
            entry
            and register.get(name.lower()) is entry
            and entry["kind"] == "organization"
            and entry["url"].startswith(
                "https://thumb.wikimedia.org/wikipedia/commons/thumb/"
            )
        ):
            row["logo_url"] = entry["url"]


# Key-only records keep ambiguous names like Amazon out of title matching.
_REVENUE_MARKS = {
    "Amazon": "AMZN",
    "Broadcom": "AVGO",
    "Meta": "META",
    "Microsoft": "MSFT",
}


def _revenue_marks(card: dict, markets: list[dict]) -> None:
    if card["source"] != "kalshi":
        return
    match = re.fullmatch(r"q([1-4]) 20([0-9]{2})", card["period"])
    if not match:
        return
    quarter, year = match.groups()
    register = _load_verified_register()
    for row, market in zip(card["rows"], markets, strict=True):
        ticker = _REVENUE_MARKS.get(row["name"])
        if not ticker:
            continue
        if (
            market["category"] != "economics"
            or market["external_id"] != f"KX{ticker}REV-{year}Q{quarter}"
        ):
            continue
        entry = register.get("key:quarterly-revenue-" + ticker.lower())
        if (
            entry
            and entry["kind"] == "organization"
            and entry["url"].startswith(
                "https://thumb.wikimedia.org/wikipedia/commons/thumb/"
            )
        ):
            row["logo_url"] = entry["url"]


def _cards(
    quotes,
    now: datetime,
    *,
    include_awards: bool = False,
    include_seasons: bool = False,
    include_football: bool = False,
    include_college: bool = False,
) -> list[dict]:
    if len(quotes) > _MAX_QUOTES:
        # A partial result could omit a favorite or make a crossed curve look valid.
        return []
    parents = {}
    for q in quotes:
        key = (q["source"], str(q["id"]))
        if key not in parents:
            parents[key] = {
                k: q[k]
                for k in (
                    "id",
                    "source",
                    "name",
                    "category",
                    "market_type",
                    "mutually_exclusive",
                    "status",
                    "resolution_date",
                    "expiration_time",
                )
            }
            parents[key]["external_id"] = q.get("external_id")
            parents[key]["outcomes"] = []
        parent = parents[key]
        # FuturesOutcome defaults is_winner to False even before grading. A
        # known result on ANY leg disqualifies the whole field, including losses.
        if q["is_winner"] or q["resolution_source"] is not None:
            parent["resolved"] = True
        parent["outcomes"].append(
            {
                "id": q["outcome_id"],
                "external_id": q.get("outcome_external_id"),
                "name": q["outcome_name"],
                "last_updated": q["last_updated"],
                **{
                    k: float(q[k]) if q[k] is not None else None
                    for k in (
                        "current_probability",
                        "current_yes_bid",
                        "current_yes_ask",
                    )
                },
            }
        )

    rows = parents.values()
    podium = build_podium_cards(rows, as_of=now)["cards"]
    openings = build_opening_weekends(rows, as_of=now)
    scores, revenue, views = [], [], []
    for card in build_ladder_cards(rows, as_of=now):
        if card["measure"] == "rotten tomatoes score":
            scores.append(card)
        elif card["measure"] == "peak daily youtube views":
            views.append(card)
        elif card["measure"] == "revenue" and re.fullmatch(
            r"q[1-4] 20\d{2}", card["period"]
        ):
            revenue.append(card)
    # Keep split quarters distinct. Show the nearest settlement in each family first.
    awards = build_award_counts(rows, as_of=now) if include_awards else []
    families = (podium, scores, revenue, views, openings, awards)
    seasons = build_season_totals(rows, as_of=now) if include_seasons else []
    football = build_football_wins(rows, as_of=now) if include_football else []
    college = build_college_wins(rows, as_of=now) if include_college else []
    for card in chain.from_iterable((*families, seasons, football, college)):
        ids = card.get("market_ids") or [row["market_id"] for row in card["rows"]]
        markets = [parents[card["source"], mid] for mid in ids]
        if card["kind"] == "podium":
            card["title"] = markets[0]["name"]
            if card["list"].startswith("ai agent end of "):
                _agent_marks(card["rows"])
                month = card["list"].removeprefix("ai agent end of ").title()
                card["title"] = f"Who leads in AI agents at the end of {month}?"
        card["expires_at"] = min(
            instant(m[k])
            for m in markets
            for k in ("expiration_time", "resolution_date")
            if m[k] is not None
        ).isoformat()
        if card.get("measure") == "revenue":
            _revenue_marks(card, markets)
        if card.get("measure") == "rotten tomatoes score":
            if lines := shared_score_lines(card, markets, now):
                card["score_lines"] = lines
        if card["kind"] in (
            "award_count",
            "season_total",
            "football_wins",
            "college_wins",
        ):
            card["expires_at"] = min(card["expires_at"], card.pop("event_cutoff"))
        if card["kind"] in ("season_total", "football_wins", "college_wins"):
            # Builder already stamped the lines used for pricing.
            continue
        stamps = [instant(o["last_updated"]) for m in markets for o in m["outcomes"]]
        card["oldest_quote"] = min(stamps).isoformat() if all(stamps) else None
    for family in families:
        family.sort(key=lambda c: c["expires_at"])
    # The current shelf has 12 general places plus two season totals and
    # one table each for football and college. Append already eligible
    # comparisons in vacant sports places. Preserve older clients' limits.
    limit = _MAX_CARDS
    if include_awards and include_seasons and include_football and include_college:
        limit = _SHELF_SIZE - len(seasons) - len(football) - len(college)
    cards = [card for batch in zip_longest(*families) for card in batch if card][:limit]
    # Keep the existing order and space the sports cards three comparisons apart.
    return (
        cards[:3] + seasons + cards[3:6] + football + cards[6:9] + college + cards[9:]
    )


@router.get("/comparisons")
async def discover_comparisons(
    request: Request,
    response: Response,
    db: Annotated[AsyncSession, Depends(get_db)],
    kit: bool = False,
    extended: bool = False,
    awards: bool = False,
    seasons: bool = False,
    football: bool = False,
    college: bool = False,
):
    """Use the existing Kit preview access check until the public rollout."""
    if not kit:
        return {"cards": []}
    public = os.getenv("NEXT_PUBLIC_DISCOVER_COMPARISONS") == "1"
    if not public:
        from app.routes.admin_utils import _check_admin_auth

        if not await _check_admin_auth(None, request, db):
            raise HTTPException(status_code=403, detail="Admin authentication required")
        response.headers["Cache-Control"] = "private, no-store"
    # Only send the card kinds the requesting shelf can render.
    include_seasons = extended and seasons
    include_football = include_seasons and football
    include_college = include_seasons and college
    include_awards = extended and awards
    result = await db.execute(
        _quotes(
            datetime.now(UTC),
            extended=extended,
            awards=include_awards,
            seasons=include_seasons,
            football=include_football,
            college=include_college,
        )
    )
    now = datetime.now(UTC)
    cards = _cards(
        result.mappings().all(),
        now,
        include_awards=include_awards,
        include_seasons=include_seasons,
        include_football=include_football,
        include_college=include_college,
    )
    if public:
        ttl = min(
            [60]
            + [int((instant(c["expires_at"]) - now).total_seconds()) for c in cards]
        )
        response.headers["Cache-Control"] = f"public, max-age=0, s-maxage={max(0, ttl)}"
    return {"cards": cards}
