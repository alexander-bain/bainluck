"""Stage 2 Rodeo bank maintenance and live-serve query logic (#14919, 671: A).

Separates:
1. ``refresh_guess_rodeo_cards_bank`` — background-only task that retires stale or
   settled cards and writes new cards (max 40 per run, one small LLM call per new
   card with the DB transaction closed before each call, up to 50 active cards per
   topic). No template fallback is ever written.
2. ``load_served_rodeo_cards`` — read-only route loader that joins active
   ``guess_rodeo_cards`` rows with open ``futures_markets`` / ``futures_outcomes``
   to compute fresh live percentages (``5..95``) at serve time.
"""

from __future__ import annotations

import json
import logging
import re
import time
from datetime import datetime, timezone
from typing import Any, Callable, Optional

from celery.exceptions import SoftTimeLimitExceeded
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.models import FuturesMarket, FuturesOutcome, GuessRodeoCard
from app.services.llm_request import complete_chat_detailed
from app.utils.discover_llm_view import get_discover_llm_view
from app.utils.guess_daily import MAX_OUTCOME_AGE, site_rendered_percent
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
)

logger = logging.getLogger(__name__)

RODEO_REFRESH_WALL_BUDGET_S: float = 90.0


class RodeoBankUnavailableError(RuntimeError):
    """Raised when no valid live Rodeo cards can be served cleanly."""


def _as_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _fresh_outcome_percent(
    outcome: FuturesOutcome,
    *,
    now: datetime,
) -> Optional[int]:
    """Convert an outcome's live probability to a fresh dealable integer ``5..95``."""
    raw_prob = outcome.current_probability
    if raw_prob is None:
        return None
    try:
        prob = float(raw_prob)
    except (TypeError, ValueError):
        return None
    if not (0.0 < prob < 1.0):
        return None

    updated = _as_utc(getattr(outcome, "last_updated", None))
    if updated is None or (now - updated) > MAX_OUTCOME_AGE:
        return None

    pct = site_rendered_percent(prob)
    if not is_dealable(pct):
        return None
    return int(pct)


def _select_market_outcome(
    outcomes: list[FuturesOutcome],
    *,
    now: datetime,
) -> Optional[FuturesOutcome]:
    """Pick the dealable outcome for one market without inverting Yes/No cards.

    Binary Yes/No markets MUST always deal their ``"Yes"`` statement (even when
    below 50%) so players do not learn to slide right; if ``"Yes"`` is missing,
    stale, or outside ``5..95``, return ``None`` rather than flipping to ``"No"``.
    Multi-outcome markets select the highest-probability fresh dealable leader.
    """
    if not outcomes:
        return None
    by_lower_name = {
        str(out.name or "").strip().lower(): out for out in outcomes
    }
    if "yes" in by_lower_name and "no" in by_lower_name:
        yes_out = by_lower_name["yes"]
        if _fresh_outcome_percent(yes_out, now=now) is None:
            return None
        return yes_out

    for out in outcomes:
        if _fresh_outcome_percent(out, now=now) is not None:
            return out
    return None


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
    prompt = re.sub(r"\s+", " ", str(data.get("prompt") or "").strip())
    sub = re.sub(r"\s+", " ", str(data.get("sub") or "").strip())
    return prompt, sub


def _build_writer_prompt(
    *,
    market_name: str,
    outcome_name: str,
    topic: str,
    tags: dict[str, Any],
) -> str:
    context = tags.get("subtopic") or topic
    return (
        "Write one short, plain, grammatical English sentence stating the event that "
        "happens if this prediction market resolves for the named outcome, plus a short "
        "2-to-5-word context line.\n"
        "Rules:\n"
        "- Return compact JSON with exact keys `prompt` and `sub`.\n"
        f"- `prompt` MUST be one grammatical sentence, <= {RODEO_STATEMENT_MAX_CHARS} chars, "
        "present or near-future tense (e.g. 'Apple releases a foldable phone in 2027', "
        "'The Kansas City Chiefs win the Super Bowl').\n"
        "- No question marks, no percentages or decimals, no em/en dashes, no leading "
        "'Not:', no 'Name: label' colons, and no prediction-market/betting venue or "
        "jargon words.\n"
        f"Topic: {topic} ({context})\n"
        f"Market: {market_name}\n"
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
) -> dict[str, Any]:
    """Maintain ``guess_rodeo_cards`` and write up to ``max_new_cards`` via small LLM calls."""
    started_mono = monotonic()
    now = _as_utc(now_utc) or datetime.now(timezone.utc)

    markets = (
        await db.scalars(
            select(FuturesMarket)
            .where(
                FuturesMarket.status == "open",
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

    market_ids = [int(m.id) for m in markets]
    outcomes_by_market: dict[int, list[FuturesOutcome]] = {}
    if market_ids:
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

    existing_rows = (await db.scalars(select(GuessRodeoCard))).all()
    existing_by_pair: dict[tuple[int, int], GuessRodeoCard] = {
        (int(row.market_id), int(row.outcome_id)): row for row in existing_rows
    }

    by_topic: dict[str, int] = {topic: 0 for topic in RODEO_TOPICS}
    keep_pairs: set[tuple[int, int]] = set()
    seen_groups: set[str] = set()
    upserted = 0
    new_by_topic: dict[str, list[dict[str, Any]]] = {t: [] for t in RODEO_TOPICS}

    for market in markets:
        outcomes = outcomes_by_market.get(int(market.id), [])
        if not outcomes:
            continue
        outcome_names = [out.name for out in outcomes]
        profile = get_discover_llm_view(
            market.market_metadata, outcome_names=outcome_names
        )
        topic = rodeo_topic(profile)
        if topic is None or profile is None:
            continue

        selected = _select_market_outcome(outcomes, now=now)
        if selected is None:
            continue

        group_key = (market.group_id or "").strip()
        if group_key and group_key in seen_groups:
            continue

        pair = (int(market.id), int(selected.id))
        existing = existing_by_pair.get(pair)
        tags = _card_tags_from_profile(profile)

        if existing is not None:
            if (existing.tags or {}).get("rejected_faults") or statement_faults(
                existing.prompt, existing.sub
            ):
                continue
            if by_topic[topic] >= max_per_topic:
                continue
            if group_key:
                seen_groups.add(group_key)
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
        new_by_topic[topic].append(
            {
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
                market_name=cand["market_name"],
                outcome_name=cand["outcome_name"],
                topic=topic,
                tags=cand["tags"],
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

            faults = statement_faults(card_prompt, card_sub)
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
) -> dict[str, Any]:
    """Load active Rodeo cards paired with live market status and fresh percentages."""
    now = _as_utc(now_utc) or datetime.now(timezone.utc)

    stmt = (
        select(GuessRodeoCard, FuturesMarket, FuturesOutcome)
        .join(FuturesMarket, FuturesMarket.id == GuessRodeoCard.market_id)
        .join(FuturesOutcome, FuturesOutcome.id == GuessRodeoCard.outcome_id)
        .where(
            GuessRodeoCard.active.is_(True),
            FuturesMarket.status == "open",
            FuturesOutcome.market_id == FuturesMarket.id,
        )
        .order_by(
            FuturesMarket.volume_24h.desc().nullslast(),
            GuessRodeoCard.id.asc(),
        )
        .limit(max(limit * 2, limit))
    )
    rows = (await db.execute(stmt)).all()

    cards: list[dict[str, Any]] = []
    by_topic: dict[str, int] = {topic: 0 for topic in RODEO_TOPICS}

    for card, market, outcome in rows:
        if len(cards) >= limit:
            break
        if card.topic not in RODEO_TOPICS:
            continue
        if statement_faults(card.prompt, card.sub):
            continue
        pct = _fresh_outcome_percent(outcome, now=now)
        if pct is None:
            continue

        by_topic[card.topic] += 1
        cards.append(
            {
                "id": f"srv-{int(card.id)}",
                "card_id": int(card.id),
                "market_id": int(market.id),
                "outcome_id": int(outcome.id),
                "topic": card.topic,
                "prompt": card.prompt,
                "sub": card.sub,
                "answer": pct,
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
