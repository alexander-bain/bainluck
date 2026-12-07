"""Stage 2 Rodeo bank maintenance and live-serve query logic (#14919, 671: A).

Separates:
1. ``refresh_guess_rodeo_cards_bank`` — background-only task that retires stale,
   started, settling-soon, or off-contract cards and writes new cards (max 40
   per run, one small LLM call per new card with the DB transaction closed
   before each call, up to 50 active cards per topic).
2. ``load_served_rodeo_cards`` — read-only route loader that reads every served
   card's integer percent from the SAME market-detail code as ``GET /api/futures/{id}``
   and enforces event-start / resolution-date retirement at serve time.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import json
import logging
import math
from pathlib import Path
import re
import time
from typing import Any, Callable, Mapping, Optional, Sequence

from celery.exceptions import SoftTimeLimitExceeded
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
from sqlalchemy.orm.attributes import set_committed_value

from app.models.models import (
    Event,
    FuturesMarket,
    FuturesOutcome,
    GuessDailyEdition,
    GuessRodeoCard,
)
from app.services.llm_request import complete_chat_detailed
from app.utils.discover_llm_view import get_discover_llm_view
from app.utils.futures_price_screen import withheld_price_outcome_ids_for_markets
from app.utils.graded_card import rendered_percent as graded_rendered_percent
from app.utils.guess_daily import MAX_OUTCOME_AGE, PT_TZ, SCHEDULE_PATH, _is_draft_edition
from app.utils.guess_rodeo_rules import (
    RODEO_MAX_NEW_CARDS_PER_RUN,
    RODEO_MAX_PERCENT,
    RODEO_MAX_PER_TOPIC,
    RODEO_MIN_LIVE_CARDS,
    RODEO_MIN_PERCENT,
    RODEO_MIN_PER_TOPIC,
    RODEO_STATEMENT_MAX_CHARS,
    RODEO_TOPICS,
    is_dealable,
    rodeo_topic,
    statement_faults,
    statement_market_faults,
)
from app.utils.ladder_monotonicity import cumulative_outcome_ladder
from app.utils.owner_card_ratings import owner_card_rating_for_statement

logger = logging.getLogger(__name__)

RODEO_REFRESH_WALL_BUDGET_S: float = 90.0
RODEO_NEXT_RUN_WINDOW: timedelta = timedelta(hours=2)
DAILY_STOCK_TAG_SOURCE = "daily_stock"
DEFAULT_MACHINE_CARD_SOURCE = "machine"
#: Named switch gating machine-written Rodeo cards on GET /api/guess/rodeo/cards (#14919).
#: Remains False until machine cards pass Call 175 / Call 177 Checker clearance.
RODEO_MACHINE_CARDS_CLEARED: bool = False

_TRAILING_PERIOD_ABBREV_RE = re.compile(r"\b(?:U\.S|U\.K|D\.C|St|Dr|Mr|Ms)\.$", re.I)
_SPACE_AND_TECH_STOCK_RE = re.compile(
    r"\b(?:moon|nasa|space|mars|orbit|rocket|starship|falcon|ai|openai|anthropic|llm|fusion|tech|robot|apple|iphone|computer|chip)\b",
    re.I,
)


class RodeoBankUnavailableError(RuntimeError):
    """Raised when no valid live Rodeo cards can be served cleanly."""


def _as_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _strip_trailing_period(text: str) -> str:
    cleaned = re.sub(r"\s+", " ", (text or "").strip())
    if cleaned.endswith(".") and not _TRAILING_PERIOD_ABBREV_RE.search(cleaned):
        return cleaned[:-1].rstrip()
    return cleaned


def _market_is_live_or_settling_soon(
    market: FuturesMarket,
    event: Optional[Event],
    *,
    now: datetime,
    buffer: timedelta,
) -> bool:
    """True when a game is already under way (from Event) or settles within ``buffer``.

    Always reads ``Event.commence_time`` / ``Event.status`` when ``market.event_id``
    is set (gotcha #14: ``FuturesMarket.commence_time`` on game props can lag hours
    past kickoff).
    """
    if getattr(market, "event_id", None) is not None:
        if event is None:
            return True
        if str(getattr(event, "status", "") or "").strip().lower() != "scheduled":
            return True
        ev_commence = _as_utc(getattr(event, "commence_time", None))
        if ev_commence is None or ev_commence <= now + buffer:
            return True

    res_dt = _as_utc(getattr(market, "resolution_date", None))
    if res_dt is not None and res_dt <= now + buffer:
        return True

    if str(getattr(market, "group_type", "") or "").strip().lower() == "game":
        # Gotcha #14: never trust FuturesMarket.commence_time when event_id is absent.
        if getattr(market, "event_id", None) is None:
            return True

    return False


def _market_row_whole_percent(
    row: Mapping[str, Any],
    *,
    withheld_ids: set[int],
    lone_id: Any,
) -> Optional[int]:
    """Whole percent for one market-route outcome row, matching ``formatProbabilityPercent`` (#14962).

    Uses ``row["rendered_percent"]`` when computed by the market route, and falls back to
    ``graded_card.rendered_percent(probability)`` when omitted on one-outcome or partial
    boards unless withheld, lone-quote-withheld, ``kalshi_no_bid``, unpriced, or ``<1%`` / ``>99%``.
    """
    oid = row.get("id")
    if oid is None or oid == lone_id or int(oid) in withheld_ids:
        return None
    if row.get("kalshi_no_bid"):
        return None

    rp = row.get("rendered_percent")
    if isinstance(rp, int) and not isinstance(rp, bool):
        return int(rp)

    raw_prob = row.get("probability")
    if raw_prob is None or isinstance(raw_prob, bool):
        return None
    try:
        prob = float(raw_prob)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(prob):
        return None

    pct = graded_rendered_percent(prob)
    if not isinstance(pct, int) or isinstance(pct, bool):
        return None
    if pct <= 0 and prob > 0.0:
        return None
    if pct >= 100 and prob < 1.0:
        return None
    return int(pct)


def _market_route_outcome_percents(
    market: FuturesMarket,
    outcomes: Sequence[FuturesOutcome],
    *,
    now: datetime,
    extra_withheld_ids: Optional[set[int]] = None,
) -> dict[int, int]:
    """Compute displayed integer percents using the market route's exact code (#14919, #14962).

    Withholds stale legs, withheld-price screen legs, lone quotes on 3+ outcome
    boards, ``kalshi_no_bid`` legs, scaled/complement ties, and ``<1%`` / ``>99%``.
    """
    if not outcomes:
        return {}

    from app.routes.futures import _format_market_detail  # noqa: PLC0415

    stale_or_unpriced_ids: set[int] = set()
    for out in outcomes:
        updated = _as_utc(getattr(out, "last_updated", None))
        raw_prob = getattr(out, "current_probability", None)
        if updated is None or (now - updated) > MAX_OUTCOME_AGE or raw_prob is None:
            stale_or_unpriced_ids.add(int(out.id))

    withheld_ids = stale_or_unpriced_ids | {
        int(oid) for oid in (extra_withheld_ids or ())
    }

    set_committed_value(market, "outcomes", list(outcomes))
    detail = _format_market_detail(
        market,
        unsupported_price_outcome_ids=withheld_ids,
        # Using now can only withhold more (never less) and matches MAX_OUTCOME_AGE above.
        fleet_newest_observation=now,
    )
    lone_id = detail.get("lone_quote_withheld_outcome_id")
    percents: dict[int, int] = {}
    for row in detail.get("outcomes") or ():
        pct = _market_row_whole_percent(
            row, withheld_ids=withheld_ids, lone_id=lone_id
        )
        if pct is not None and is_dealable(pct):
            percents[int(row["id"])] = pct
    return percents


def _select_market_outcome(
    market: FuturesMarket,
    outcomes: list[FuturesOutcome],
    *,
    now: datetime,
    extra_withheld_ids: Optional[set[int]] = None,
) -> Optional[tuple[FuturesOutcome, int]]:
    """Pick the dealable outcome and its market-route percent without inverting Yes/No."""
    percents = _market_route_outcome_percents(
        market, outcomes, now=now, extra_withheld_ids=extra_withheld_ids
    )
    if not percents:
        return None

    by_lower_name = {
        str(out.name or "").strip().lower(): out for out in outcomes
    }
    if "yes" in by_lower_name and "no" in by_lower_name:
        yes_out = by_lower_name["yes"]
        pct = percents.get(int(yes_out.id))
        if pct is None:
            return None
        return yes_out, pct

    for out in outcomes:
        pct = percents.get(int(out.id))
        if pct is not None:
            return out, pct
    return None


def _market_edition_year(market: FuturesMarket, *, now: datetime) -> Optional[str]:
    """Return the verified anchor year for `odds_api` rows when fresh (#14992)."""
    if (getattr(market, "source", "") or "").lower() != "odds_api":
        return None
    try:
        from app.utils.futures_verified_title import read_odds_api_anchor  # noqa: PLC0415

        anchor_read = read_odds_api_anchor(
            getattr(market, "market_metadata", None),
            getattr(market, "external_id", None),
            now,
        )
        if isinstance(anchor_read, tuple):
            return str(anchor_read[0].year)
    except Exception:
        return None
    return None


def _is_cumulative_date_ladder(
    market: FuturesMarket, outcomes: Sequence[FuturesOutcome]
) -> bool:
    return bool(
        cumulative_outcome_ladder(
            [{"name": str(o.name or "")} for o in outcomes],
            dates=True,
            question=str(market.name or ""),
        )
    )


def _describe_market_kind(
    *,
    market: FuturesMarket,
    outcome_name: str,
    event: Optional[Event],
    is_cum_ladder: bool,
) -> str:
    mname = str(market.name or "")
    combined = f"{mname} {outcome_name}".lower()
    if re.search(r"\bnominees?\b|\bnominated\b", mname, re.I) and not re.search(
        r"\bwins?\b|\bwinner\b", mname, re.I
    ):
        return "nomination market (state only being nominated, NEVER winning)"
    if is_cum_ladder:
        return "cumulative date rung (outcome is a 'by <date>' deadline, NEVER 'on <date>')"
    if re.search(r"\b(?:at\s+least|before|by)\b|\b\d+\+\b", combined, re.I):
        return "threshold or deadline rung (preserve exact 'at least', 'before', or 'by' word)"
    if event is not None or str(getattr(market, "group_type", "") or "").lower() == "game":
        return "single game on a date (do not add playoff/final/championship unless named)"
    return "season, award, or dated futures market"


def _card_tags_from_profile(profile: dict[str, Any]) -> dict[str, Any]:
    tags: dict[str, Any] = {}
    for key in ("subtopic", "archetype", "audience_scope"):
        val = profile.get(key)
        if isinstance(val, str) and val.strip():
            tags[key] = val.strip()[:60]
    entities = profile.get("entities")
    if isinstance(entities, list) and entities:
        clean_entities = [str(e).strip()[:60] for e in entities if str(e).strip()][:5]
        if clean_entities:
            tags["entities"] = clean_entities
    return tags


def _load_daily_stock_chance_cards(
    schedule_path: Path = SCHEDULE_PATH,
    *,
    today_pt: Optional[date] = None,
) -> list[dict[str, Any]]:
    """Load unique Daily ``kind == 'chance'`` stock templates from ``daily_schedule.json`` (#15001).

    Only schedule days strictly before ``today_pt`` contribute to the Rodeo stock so
    cards from today or upcoming scheduled days are never surfaced before they finish.
    """
    if not schedule_path.exists():
        return []
    try:
        payload = json.loads(schedule_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        logger.warning("Could not load daily_schedule.json (%s): %s", schedule_path, exc)
        return []

    days = payload.get("days") if isinstance(payload, Mapping) else None
    if not isinstance(days, Mapping):
        return []

    cutoff_day = today_pt if today_pt is not None else datetime.now(PT_TZ).date()
    seen_keys: set[tuple[int, str]] = set()
    entries: list[dict[str, Any]] = []
    for day_key, day_obj in sorted(days.items()):
        try:
            day_date = date.fromisoformat(str(day_key).strip())
        except ValueError:
            continue
        if day_date >= cutoff_day:
            continue
        if not isinstance(day_obj, Mapping):
            continue
        for bucket in ("step_cards", "spares"):
            by_step = day_obj.get(bucket)
            if not isinstance(by_step, Mapping):
                continue
            for step in ("easy", "medium", "hard"):
                cards = by_step.get(step)
                if not isinstance(cards, Sequence) or isinstance(cards, (str, bytes)):
                    continue
                for card in cards:
                    if not isinstance(card, Mapping) or card.get("kind") != "chance":
                        continue
                    src = card.get("source")
                    if not isinstance(src, Mapping):
                        continue
                    mid = src.get("market_id")
                    oname = str(src.get("outcome_name") or "").strip()
                    if isinstance(mid, bool) or not isinstance(mid, int) or not oname:
                        continue
                    key = (int(mid), oname.lower())
                    if key in seen_keys:
                        continue
                    seen_keys.add(key)
                    entries.append(
                        {
                            "market_id": int(mid),
                            "outcome_name": oname,
                            "prompt": _strip_trailing_period(str(card.get("prompt") or "")),
                            "sub": re.sub(r"\s+", " ", str(card.get("context") or "").strip()),
                            "daily_topic": str(card.get("topic") or "").strip(),
                        }
                    )
    return entries


def _stock_rodeo_topic(daily_topic: str, prompt: str, market_name: str) -> str:
    """Map Daily stock topic + copy into one of the four ``RODEO_TOPICS`` buckets."""
    if daily_topic == "Sports":
        return "Sports"
    if daily_topic == "Stars":
        return "Screen and music"
    if _SPACE_AND_TECH_STOCK_RE.search(f"{prompt} {market_name}"):
        return "Space and tech"
    return "World and money"


def _match_outcome_by_name(
    outcomes: Sequence[FuturesOutcome],
    outcome_name: str,
) -> Optional[FuturesOutcome]:
    target = outcome_name.strip()
    if not target:
        return None
    for out in outcomes:
        if str(getattr(out, "name", "") or "").strip() == target:
            return out
    target_lower = target.lower()
    for out in outcomes:
        if str(getattr(out, "name", "") or "").strip().lower() == target_lower:
            return out
    return None


def _daily_edition_source_market_ids(
    edition: Optional[GuessDailyEdition],
) -> set[int]:
    """Extract `market_id`s frozen in a non-draft Daily edition (#15001)."""
    if edition is None or _is_draft_edition(edition):
        return set()
    snapshot = getattr(edition, "source_snapshot", None)
    if not isinstance(snapshot, Sequence) or isinstance(snapshot, (str, bytes)):
        return set()
    market_ids: set[int] = set()
    for item in snapshot:
        if not isinstance(item, Mapping) or item.get("_writer_meta"):
            continue
        mid = item.get("market_id")
        if isinstance(mid, bool) or not isinstance(mid, int):
            continue
        market_ids.add(int(mid))
    return market_ids


def _daily_edition_source_pairs(
    edition: Optional[GuessDailyEdition],
) -> set[tuple[int, int]]:
    """Extract `(market_id, outcome_id)` pairs frozen in a non-draft Daily edition."""
    if edition is None or _is_draft_edition(edition):
        return set()
    snapshot = getattr(edition, "source_snapshot", None)
    if not isinstance(snapshot, Sequence) or isinstance(snapshot, (str, bytes)):
        return set()
    pairs: set[tuple[int, int]] = set()
    for item in snapshot:
        if not isinstance(item, Mapping) or item.get("_writer_meta"):
            continue
        mid = item.get("market_id")
        oid = item.get("outcome_id")
        if (
            isinstance(mid, bool)
            or isinstance(oid, bool)
            or not isinstance(mid, int)
            or not isinstance(oid, int)
        ):
            continue
        pairs.add((int(mid), int(oid)))
    return pairs


def _parse_writer_json(text: str) -> tuple[str, str]:
    cleaned = (text or "").strip()
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.I)
    cleaned = re.sub(r"\s*```$", "", cleaned)
    try:
        data = json.loads(cleaned)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", cleaned, flags=re.S)
        if not match:
            raise
        data = json.loads(match.group(0))
    if not isinstance(data, dict):
        raise ValueError("Rodeo card writer must return a JSON object")
    prompt = _strip_trailing_period(str(data.get("prompt") or ""))
    sub = re.sub(r"\s+", " ", str(data.get("sub") or "").strip())
    return prompt, sub


def _build_writer_prompt(
    *,
    market: FuturesMarket,
    outcome_name: str,
    topic: str,
    tags: dict[str, Any],
    now: datetime,
    event: Optional[Event] = None,
    is_cum_ladder: bool = False,
) -> str:
    context = tags.get("subtopic") or topic
    market_kind = _describe_market_kind(
        market=market,
        outcome_name=outcome_name,
        event=event,
        is_cum_ladder=is_cum_ladder,
    )
    res_dt = _as_utc(getattr(market, "resolution_date", None))
    ev_dt = _as_utc(getattr(event, "commence_time", None)) if event is not None else None
    today_line = now.strftime("%B %-d, %Y")
    res_line = res_dt.strftime("%B %-d, %Y") if res_dt is not None else "not specified"
    game_start_line = (
        ev_dt.strftime("%B %-d, %Y %H:%M UTC") if ev_dt is not None else "none"
    )
    return (
        "Write one short, plain, grammatical English statement of what happens if this "
        "market resolves for the named outcome, plus a short 2-to-5-word context line.\n"
        "Rules:\n"
        "- Return compact JSON with exact keys `prompt` and `sub`.\n"
        f"- `prompt` MUST be one grammatical sentence without a trailing period, <= {RODEO_STATEMENT_MAX_CHARS} chars, "
        "present or near-future tense (e.g. 'The Kansas City Chiefs win the Super Bowl', "
        "'Apple releases a foldable phone').\n"
        "- Add NOTHING that is not in the market name, outcome name, or facts below: "
        "no invented year, round ('playoffs', 'final', 'championship'), reason, or consequence.\n"
        "- Keep any date in the market or outcome name, and keep rung words ('at least', 'before', 'by').\n"
        "- Keep every word that narrows the claim ('first', 'again', 'another', 'only', a named version or model, or a threshold).\n"
        "- No relative time words ('this season', 'next game', 'tonight', 'this week').\n"
        "- Never write 'wins' on a nomination market.\n"
        "- No question marks, no percentages or non-version decimals "
        "(keep a named model/software version like 'Opus 5.6' when in the market), no em/en dashes, no leading "
        "'Not:', no 'Name: label' colons, and no prediction-market/betting venue or jargon words.\n"
        f"Today's date: {today_line}\n"
        f"Market kind: {market_kind}\n"
        f"Resolution date: {res_line}\n"
        f"Game start: {game_start_line}\n"
        f"Topic: {topic} ({context})\n"
        f"Market: {market.name}\n"
        f"Outcome: {outcome_name}\n"
    )


async def refresh_guess_rodeo_cards_bank(
    db: AsyncSession,
    *,
    now_utc: Optional[datetime] = None,
    client: Any = None,
    max_per_topic: int = RODEO_MAX_PER_TOPIC,
    max_new_cards: int = RODEO_MAX_NEW_CARDS_PER_RUN,
    market_scan_limit: int = 1500,
    wall_budget_s: float = RODEO_REFRESH_WALL_BUDGET_S,
    monotonic: Callable[[], float] = time.monotonic,
    stock_cards: Optional[Sequence[Mapping[str, Any]]] = None,
    schedule_path: Optional[Path] = None,
) -> dict[str, Any]:
    """Maintain ``guess_rodeo_cards`` and write up to ``max_new_cards`` via small LLM calls."""
    started_mono = monotonic()
    now = _as_utc(now_utc) or datetime.now(timezone.utc)

    markets = (
        await db.scalars(
            select(FuturesMarket)
            .options(selectinload(FuturesMarket.sport))
            .where(
                FuturesMarket.status.in_(("open",)),
                or_(
                    FuturesMarket.llm_sport_category.is_(None),
                    FuturesMarket.llm_sport_category != "crypto",
                ),
            )
            .order_by(
                FuturesMarket.volume_24h.desc().nullslast(),
                FuturesMarket.market_tier.asc().nullslast(),
                FuturesMarket.id.asc(),
            )
            .limit(market_scan_limit)
        )
    ).all()

    resolved_stock_cards = (
        list(stock_cards)
        if stock_cards is not None
        else _load_daily_stock_chance_cards(
            schedule_path=schedule_path or SCHEDULE_PATH,
            today_pt=now.astimezone(PT_TZ).date(),
        )
    )
    scanned_market_ids = {int(m.id) for m in markets}
    stock_market_ids = sorted(
        {
            int(c["market_id"])
            for c in resolved_stock_cards
            if isinstance(c.get("market_id"), int)
            and not isinstance(c.get("market_id"), bool)
        }
    )
    missing_stock_ids = [
        mid for mid in stock_market_ids if mid not in scanned_market_ids
    ]
    extra_stock_markets: Sequence[FuturesMarket] = ()
    if missing_stock_ids:
        extra_stock_markets = (
            await db.scalars(
                select(FuturesMarket)
                .options(selectinload(FuturesMarket.sport))
                .where(
                    FuturesMarket.id.in_(missing_stock_ids),
                    FuturesMarket.status.in_(("open",)),
                )
            )
        ).all()

    all_markets = list(markets) + list(extra_stock_markets)
    markets_by_id = {int(m.id): m for m in all_markets}

    all_market_ids = [int(m.id) for m in all_markets]
    outcomes_by_market: dict[int, list[FuturesOutcome]] = {}
    if all_market_ids:
        all_outcomes = (
            await db.scalars(
                select(FuturesOutcome)
                .where(FuturesOutcome.market_id.in_(all_market_ids))
                .order_by(
                    FuturesOutcome.market_id.asc(),
                    FuturesOutcome.current_probability.desc().nullslast(),
                    FuturesOutcome.id.asc(),
                )
            )
        ).all()
        for out in all_outcomes:
            outcomes_by_market.setdefault(int(out.market_id), []).append(out)

    markets_with_outcomes: list[FuturesMarket] = []
    for market in all_markets:
        m_outcomes = outcomes_by_market.get(int(market.id))
        if m_outcomes:
            set_committed_value(market, "outcomes", m_outcomes)
            markets_with_outcomes.append(market)

    withheld_by_market = (
        await withheld_price_outcome_ids_for_markets(db, markets_with_outcomes)
        if markets_with_outcomes
        else {}
    )

    event_ids = sorted(
        {
            int(m.event_id)
            for m in all_markets
            if getattr(m, "event_id", None) is not None
        }
    )
    events_by_id: dict[int, Event] = {}
    if event_ids:
        ev_rows = (
            await db.scalars(select(Event).where(Event.id.in_(event_ids)))
        ).all()
        events_by_id = {int(ev.id): ev for ev in ev_rows}

    existing_rows = (await db.scalars(select(GuessRodeoCard))).all()
    existing_by_pair: dict[tuple[int, int], GuessRodeoCard] = {
        (int(row.market_id), int(row.outcome_id)): row for row in existing_rows
    }

    by_topic: dict[str, int] = {topic: 0 for topic in RODEO_TOPICS}
    keep_pairs: set[tuple[int, int]] = set()
    seen_groups: set[str] = set()
    seen_canonical_keys: set[str] = set()
    upserted = 0
    stock_cards_synced = 0
    new_by_topic: dict[str, list[dict[str, Any]]] = {t: [] for t in RODEO_TOPICS}

    for stock_cand in resolved_stock_cards:
        raw_mid = stock_cand.get("market_id")
        if isinstance(raw_mid, bool) or not isinstance(raw_mid, int):
            continue
        market = markets_by_id.get(int(raw_mid))
        if market is None or str(getattr(market, "status", "") or "") != "open":
            continue
        outcomes = outcomes_by_market.get(int(market.id), [])
        if not outcomes:
            continue
        selected = _match_outcome_by_name(
            outcomes, str(stock_cand.get("outcome_name") or "")
        )
        if selected is None:
            continue

        event = (
            events_by_id.get(int(market.event_id))
            if getattr(market, "event_id", None) is not None
            else None
        )
        set_committed_value(market, "event", event)
        if _market_is_live_or_settling_soon(
            market, event, now=now, buffer=RODEO_NEXT_RUN_WINDOW
        ):
            continue
        if int(market.id) not in withheld_by_market:
            continue

        percents = _market_route_outcome_percents(
            market,
            outcomes,
            now=now,
            extra_withheld_ids=withheld_by_market[int(market.id)],
        )
        if percents.get(int(selected.id)) is None:
            continue

        stock_prompt = _strip_trailing_period(str(stock_cand.get("prompt") or ""))
        stock_sub = re.sub(r"\s+", " ", str(stock_cand.get("sub") or "").strip())
        is_cum_ladder = _is_cumulative_date_ladder(market, outcomes)
        ev_commence = getattr(event, "commence_time", None) if event is not None else None
        ed_year = _market_edition_year(market, now=now)
        if statement_faults(
            stock_prompt,
            stock_sub,
            market_name=str(market.name or ""),
            outcome_name=str(selected.name or ""),
        ) or statement_market_faults(
            stock_prompt,
            market_name=str(market.name or ""),
            outcome_name=str(selected.name or ""),
            resolution_date=getattr(market, "resolution_date", None),
            event_commence_time=ev_commence,
            edition_year=ed_year,
            is_cumulative_date_ladder=is_cum_ladder,
        ):
            continue

        pair = (int(market.id), int(selected.id))
        group_key = (market.group_id or "").strip()
        if pair in keep_pairs or (group_key and group_key in seen_groups):
            continue

        outcome_names = [out.name for out in outcomes]
        profile = get_discover_llm_view(
            market.market_metadata, outcome_names=outcome_names
        )
        daily_topic = str(stock_cand.get("daily_topic") or "").strip()
        topic = rodeo_topic(profile) or _stock_rodeo_topic(
            daily_topic, stock_prompt, str(market.name or "")
        )
        if by_topic[topic] >= max_per_topic:
            continue

        tags = _card_tags_from_profile(profile) if isinstance(profile, Mapping) else {}
        tags["source"] = DAILY_STOCK_TAG_SOURCE
        if daily_topic:
            tags["daily_topic"] = daily_topic[:40]

        if group_key:
            seen_groups.add(group_key)
        keep_pairs.add(pair)
        by_topic[topic] += 1
        stock_cards_synced += 1

        existing = existing_by_pair.get(pair)
        if existing is not None:
            copy_changed = (
                existing.prompt != stock_prompt or existing.sub != stock_sub
            )
            if (
                not existing.active
                or copy_changed
                or existing.topic != topic
                or existing.tags != tags
            ):
                existing.prompt = stock_prompt
                existing.sub = stock_sub
                existing.topic = topic
                existing.tags = tags
                if copy_changed:
                    existing.version = int(existing.version or 1) + 1
                existing.active = True
                existing.updated_at = now
                upserted += 1
        else:
            card = GuessRodeoCard(
                market_id=pair[0],
                outcome_id=pair[1],
                prompt=stock_prompt,
                sub=stock_sub,
                topic=topic,
                tags=tags,
                active=True,
                version=1,
                created_at=now,
                updated_at=now,
            )
            db.add(card)
            existing_by_pair[pair] = card
            upserted += 1

    for market in markets:
        outcomes = outcomes_by_market.get(int(market.id), [])
        if not outcomes:
            continue
        event = (
            events_by_id.get(int(market.event_id))
            if getattr(market, "event_id", None) is not None
            else None
        )
        set_committed_value(market, "event", event)
        if _market_is_live_or_settling_soon(
            market, event, now=now, buffer=RODEO_NEXT_RUN_WINDOW
        ):
            continue

        outcome_names = [out.name for out in outcomes]
        profile = get_discover_llm_view(
            market.market_metadata, outcome_names=outcome_names
        )
        topic = rodeo_topic(profile)
        if topic is None or profile is None:
            continue

        if int(market.id) not in withheld_by_market:
            continue

        selection = _select_market_outcome(
            market,
            outcomes,
            now=now,
            extra_withheld_ids=withheld_by_market[int(market.id)],
        )
        if selection is None:
            continue
        selected, _ = selection

        group_key = (market.group_id or "").strip()
        canonical_key = (getattr(market, "canonical_market_key", None) or "").strip()
        if (group_key and group_key in seen_groups) or (
            canonical_key and canonical_key in seen_canonical_keys
        ):
            continue

        pair = (int(market.id), int(selected.id))
        if pair in keep_pairs:
            continue
        existing = existing_by_pair.get(pair)
        tags = _card_tags_from_profile(profile)
        is_cum_ladder = _is_cumulative_date_ladder(market, outcomes)
        ev_commence = getattr(event, "commence_time", None) if event is not None else None
        ed_year = _market_edition_year(market, now=now)

        if existing is not None:
            if (
                (existing.tags or {}).get("rejected_faults")
                or statement_faults(
                    existing.prompt,
                    existing.sub,
                    market_name=str(market.name or ""),
                    outcome_name=str(selected.name or ""),
                )
                or statement_market_faults(
                    existing.prompt,
                    market_name=str(market.name or ""),
                    outcome_name=str(selected.name or ""),
                    resolution_date=getattr(market, "resolution_date", None),
                    event_commence_time=ev_commence,
                    edition_year=ed_year,
                    is_cumulative_date_ladder=is_cum_ladder,
                )
            ):
                continue
            if by_topic[topic] >= max_per_topic:
                continue
            if group_key:
                seen_groups.add(group_key)
            if canonical_key:
                seen_canonical_keys.add(canonical_key)
            keep_pairs.add(pair)
            by_topic[topic] += 1
            if (
                not existing.active
                or existing.topic != topic
                or existing.tags != tags
            ):
                # Statement wording stays write-once; only active/topic/tags sync.
                existing.topic = topic
                existing.tags = tags
                existing.active = True
                existing.updated_at = now
                upserted += 1
            continue

        if by_topic[topic] + len(new_by_topic[topic]) >= max_per_topic:
            continue
        if group_key:
            seen_groups.add(group_key)
        if canonical_key:
            seen_canonical_keys.add(canonical_key)
        new_by_topic[topic].append(
            {
                "market": market,
                "event": event,
                "is_cum_ladder": is_cum_ladder,
                "market_id": int(market.id),
                "outcome_id": int(selected.id),
                "market_name": str(market.name or ""),
                "outcome_name": str(selected.name or ""),
                "topic": topic,
                "tags": tags,
            }
        )

    deactivated = 0
    for pair, row in existing_by_pair.items():
        if row.active and pair not in keep_pairs:
            row.active = False
            row.updated_at = now
            deactivated += 1

    # Close the read/maintenance transaction BEFORE calling any LLM.
    await db.commit()

    # Round-robin across the 4 topics so a bounded 40-card batch advances every topic.
    new_queue: list[dict[str, Any]] = []
    topic_cursors = {t: 0 for t in RODEO_TOPICS}
    while len(new_queue) < max_new_cards:
        progressed = False
        for topic in RODEO_TOPICS:
            idx = topic_cursors[topic]
            bucket = new_by_topic[topic]
            if idx < len(bucket) and (by_topic[topic] < max_per_topic):
                new_queue.append(bucket[idx])
                topic_cursors[topic] = idx + 1
                progressed = True
                if len(new_queue) >= max_new_cards:
                    break
        if not progressed:
            break

    cards_written_new = 0
    llm_calls = 0
    llm_rejected = 0
    llm_errors = 0
    budget_exhausted = False
    soft_limit_hit = False

    if client is not None and new_queue:
        for cand in new_queue:
            if (monotonic() - started_mono) >= wall_budget_s:
                budget_exhausted = True
                break
            topic = cand["topic"]
            if by_topic[topic] >= max_per_topic:
                continue
            llm_calls += 1
            prompt_text = _build_writer_prompt(
                market=cand["market"],
                outcome_name=cand["outcome_name"],
                topic=topic,
                tags=cand["tags"],
                now=now,
                event=cand["event"],
                is_cum_ladder=cand["is_cum_ladder"],
            )
            try:
                result = complete_chat_detailed(
                    "guess_rodeo_writer",
                    client,
                    max_output_tokens=160,
                    temperature=0.1,
                    messages=[{"role": "user", "content": prompt_text}],
                    response_format={"type": "json_object"},
                )
                content = result.response.choices[0].message.content or "{}"
                card_prompt, card_sub = _parse_writer_json(content)
            except SoftTimeLimitExceeded:
                soft_limit_hit = True
                logger.warning(
                    "Rodeo card writer hit Celery SoftTimeLimitExceeded after %s calls; ending partial",
                    llm_calls,
                )
                try:
                    await db.rollback()
                except Exception as rb_exc:
                    logger.debug("Rollback after SoftTimeLimitExceeded: %s", rb_exc)
                break
            except Exception as exc:
                llm_errors += 1
                logger.warning(
                    "Rodeo card writer failed for market=%s outcome=%s: %s",
                    cand["market_id"],
                    cand["outcome_id"],
                    exc,
                )
                try:
                    await db.rollback()
                except Exception as rb_exc:
                    logger.debug("Rollback after Rodeo card writer error: %s", rb_exc)
                continue

            ev = cand["event"]
            ev_commence = getattr(ev, "commence_time", None) if ev is not None else None
            faults = statement_faults(
                card_prompt,
                card_sub,
                market_name=cand["market_name"],
                outcome_name=cand["outcome_name"],
            ) + statement_market_faults(
                card_prompt,
                market_name=cand["market_name"],
                outcome_name=cand["outcome_name"],
                resolution_date=getattr(cand["market"], "resolution_date", None),
                event_commence_time=ev_commence,
                edition_year=_market_edition_year(cand["market"], now=now),
                is_cumulative_date_ladder=cand["is_cum_ladder"],
            )
            if faults:
                llm_rejected += 1
                # Persist rejected wording as inactive with its fault codes so future runs skip
                # retrying the same failing market forever while leaving API errors retryable.
                db.add(
                    GuessRodeoCard(
                        market_id=cand["market_id"],
                        outcome_id=cand["outcome_id"],
                        prompt=(card_prompt or "<empty>")[:120],
                        sub=card_sub[:200],
                        topic=topic,
                        tags={**cand["tags"], "rejected_faults": faults},
                        active=False,
                        version=1,
                        created_at=now,
                        updated_at=now,
                    )
                )
                await db.commit()
                logger.debug(
                    "Rejected Rodeo card market=%s outcome=%s faults=%s prompt=%r",
                    cand["market_id"],
                    cand["outcome_id"],
                    faults,
                    card_prompt,
                )
                continue

            db.add(
                GuessRodeoCard(
                    market_id=cand["market_id"],
                    outcome_id=cand["outcome_id"],
                    prompt=card_prompt,
                    sub=card_sub,
                    topic=topic,
                    tags=cand["tags"],
                    active=True,
                    version=1,
                    created_at=now,
                    updated_at=now,
                )
            )
            await db.commit()
            by_topic[topic] += 1
            cards_written_new += 1
            upserted += 1

    cards_active = sum(by_topic.values())
    if soft_limit_hit:
        terminal = "partial"
        reason = "soft_time_limit"
    elif budget_exhausted:
        terminal = "partial"
        reason = f"wall_budget:{int(wall_budget_s)}s"
    elif new_queue and client is None:
        terminal = "failed" if cards_active == 0 else "partial"
        reason = "llm_client_unavailable"
    elif llm_calls > 0 and cards_written_new == 0 and llm_errors > 0:
        terminal = "failed"
        reason = "writer_failed"
    elif llm_errors > 0:
        terminal = "partial"
        reason = f"llm_errors:{llm_errors}/{llm_calls}"
    else:
        terminal = "complete"
        reason = "ok"

    return {
        "terminal": terminal,
        "reason": reason,
        "markets_scanned": len(markets),
        "cards_active": cards_active,
        "cards_upserted": upserted,
        "cards_written_new": cards_written_new,
        "stock_cards_synced": stock_cards_synced,
        "cards_deactivated": deactivated,
        "llm_calls": llm_calls,
        "llm_rejected": llm_rejected,
        "llm_errors": llm_errors,
        "by_topic": by_topic,
    }


async def load_served_rodeo_cards(
    db: AsyncSession,
    *,
    now_utc: Optional[datetime] = None,
    limit: int = 120,
    include_all: bool = False,
) -> dict[str, Any]:
    """Load active Rodeo cards paired with market-route whole percents and live status."""
    now = _as_utc(now_utc) or datetime.now(timezone.utc)

    stmt = (
        select(GuessRodeoCard, FuturesMarket)
        .options(selectinload(FuturesMarket.sport))
        .join(FuturesMarket, FuturesMarket.id == GuessRodeoCard.market_id)
        .where(
            GuessRodeoCard.active.is_(True),
            FuturesMarket.status.in_(("open",)),
        )
        .order_by(
            FuturesMarket.volume_24h.desc().nullslast(),
            GuessRodeoCard.id.asc(),
        )
        .limit(max(limit * 5, 500))
    )
    rows = (await db.execute(stmt)).all()
    if not rows:
        raise RodeoBankUnavailableError("no_live_rodeo_cards")

    market_ids = sorted({int(market.id) for _, market in rows})
    outcomes_by_market: dict[int, list[FuturesOutcome]] = {}
    all_outcomes = (
        await db.scalars(
            select(FuturesOutcome)
            .where(FuturesOutcome.market_id.in_(market_ids))
            .order_by(
                FuturesOutcome.market_id.asc(),
                FuturesOutcome.current_probability.desc().nullslast(),
                FuturesOutcome.id.asc(),
            )
        )
    ).all()
    for out in all_outcomes:
        outcomes_by_market.setdefault(int(out.market_id), []).append(out)

    markets_with_outcomes: list[FuturesMarket] = []
    seen_market_ids: set[int] = set()
    for _, market in rows:
        mid = int(market.id)
        if mid in seen_market_ids:
            continue
        seen_market_ids.add(mid)
        m_outcomes = outcomes_by_market.get(mid)
        if m_outcomes:
            set_committed_value(market, "outcomes", m_outcomes)
            markets_with_outcomes.append(market)

    withheld_by_market = (
        await withheld_price_outcome_ids_for_markets(db, markets_with_outcomes)
        if markets_with_outcomes
        else {}
    )

    event_ids = sorted(
        {int(m.event_id) for _, m in rows if getattr(m, "event_id", None) is not None}
    )
    events_by_id: dict[int, Event] = {}
    if event_ids:
        ev_rows = (
            await db.scalars(select(Event).where(Event.id.in_(event_ids)))
        ).all()
        events_by_id = {int(ev.id): ev for ev in ev_rows}

    route_percents_by_market: dict[int, dict[int, int]] = {}
    today_pt = now.astimezone(PT_TZ).date()
    daily_edition = await db.scalar(
        select(GuessDailyEdition).where(GuessDailyEdition.day_pt == today_pt)
    )
    blocked_daily_market_ids = _daily_edition_source_market_ids(daily_edition)
    cards: list[dict[str, Any]] = []
    by_topic: dict[str, int] = {topic: 0 for topic in RODEO_TOPICS}

    for card, market in rows:
        if len(cards) >= limit:
            break
        if card.topic not in RODEO_TOPICS:
            continue

        mid = int(market.id)
        if mid in blocked_daily_market_ids:
            continue
        card_source = str((card.tags or {}).get("source") or DEFAULT_MACHINE_CARD_SOURCE)
        if not include_all:
            # Call 189 (#14971): drop any card rated meh/bad; allow machine cards rated good even before global clearance.
            owner_verdict = owner_card_rating_for_statement(card.prompt)
            if owner_verdict in ("meh", "bad"):
                continue
            if (
                not RODEO_MACHINE_CARDS_CLEARED
                and card_source != DAILY_STOCK_TAG_SOURCE
                and owner_verdict != "good"
            ):
                continue
        outcomes = outcomes_by_market.get(mid, [])
        if not outcomes:
            continue

        event = (
            events_by_id.get(int(market.event_id))
            if getattr(market, "event_id", None) is not None
            else None
        )
        set_committed_value(market, "event", event)
        if _market_is_live_or_settling_soon(
            market, event, now=now, buffer=timedelta(0)
        ):
            continue

        out_by_id = {int(o.id): o for o in outcomes}
        outcome = out_by_id.get(int(card.outcome_id))
        if outcome is None:
            continue

        ev_commence = getattr(event, "commence_time", None) if event is not None else None
        if statement_faults(
            card.prompt,
            card.sub,
            market_name=str(market.name or ""),
            outcome_name=str(outcome.name or ""),
        ) or statement_market_faults(
            card.prompt,
            market_name=str(market.name or ""),
            outcome_name=str(outcome.name or ""),
            resolution_date=getattr(market, "resolution_date", None),
            event_commence_time=ev_commence,
            edition_year=_market_edition_year(market, now=now),
            is_cumulative_date_ladder=_is_cumulative_date_ladder(market, outcomes),
        ):
            continue

        if mid not in withheld_by_market:
            continue

        if mid not in route_percents_by_market:
            route_percents_by_market[mid] = _market_route_outcome_percents(
                market,
                outcomes,
                now=now,
                extra_withheld_ids=withheld_by_market[mid],
            )
        pct = route_percents_by_market[mid].get(int(outcome.id))
        if pct is None:
            continue

        by_topic[card.topic] += 1
        cards.append(
            {
                "id": f"srv-{int(card.id)}",
                "card_id": int(card.id),
                "market_id": mid,
                "outcome_id": int(outcome.id),
                "topic": card.topic,
                "prompt": card.prompt,
                "sub": card.sub,
                "answer": pct,
                "source": card_source,
                "tags": dict(card.tags or {}),
                "version": int(card.version or 1),
            }
        )

    if not cards:
        raise RodeoBankUnavailableError("no_live_rodeo_cards")

    ready_for_switch = len(cards) >= RODEO_MIN_LIVE_CARDS and all(
        by_topic[t] >= RODEO_MIN_PER_TOPIC for t in RODEO_TOPICS
    )
    return {
        "cards": cards,
        "read_at": now.isoformat(),
        "count": len(cards),
        "by_topic": by_topic,
        "min_percent": RODEO_MIN_PERCENT,
        "max_percent": RODEO_MAX_PERCENT,
        "ready_for_switch": ready_for_switch,
    }
