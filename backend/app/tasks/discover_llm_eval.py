"""Daily Discover LLM evaluation runner separated from CU writer module (#14183)."""

from __future__ import annotations

import asyncio
import json
import logging
import math
import re
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select

from app.services.llm_request import complete_chat
from app.tasks.base import get_task_session
from app.tasks.enrich_markets import (
    _assemble_judge_prompt as _base_assemble_judge_prompt,
    _format_judge_few_shots,
    _format_live_sports_context,
    _get_cu_v2_profile,
    _json_from_llm_response,
)

logger = logging.getLogger(__name__)


def _finite_float_or_none(value: Any) -> float | None:
    """Convert numeric values to finite float, returning None for non-finite or invalid values."""
    if value is None or isinstance(value, bool):
        return None
    try:
        numeric = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return numeric if math.isfinite(numeric) else None


def _sanitize_for_prompt_json(value: Any) -> Any:
    """Coerce Decimal, non-finite floats, and dates so strict json.dumps never fails."""
    if value is None or isinstance(value, (bool, str, int)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, Decimal):
        return _finite_float_or_none(value)
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(k): _sanitize_for_prompt_json(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_sanitize_for_prompt_json(v) for v in value]
    return value


def _compact_feed_item_for_llm(
    item: dict[str, Any], profile: dict[str, Any] | None = None
) -> dict[str, Any]:
    """Build a JSON-safe compact card dict for the Discover daily LLM judge."""
    data = item.get("data") or {}
    top = data.get("top_outcomes") or []
    leader_prob = _finite_float_or_none(top[0].get("probability") if top else None)

    is_extreme = False
    if leader_prob is not None:
        is_extreme = leader_prob < 0.02 or leader_prob > 0.98

    compact: dict[str, Any] = {
        "id": data.get("id"),
        "name": data.get("name"),
        "category": data.get("llm_sport_category"),
        "score": item.get("score"),
        "headline": item.get("headline"),
        "context_summary": item.get("context_summary"),
        "top_outcomes": top,
        "status": data.get("status"),
        "leader_probability": round(leader_prob, 3) if leader_prob is not None else None,
        "probability_extreme": is_extreme,
        "resolution_date": data.get("resolution_date"),
    }
    if profile:
        compact["temporal_class"] = profile.get("temporal_class")
        compact["liveness"] = profile.get("liveness")
        compact["cu_profile"] = True
    else:
        compact["cu_profile"] = False
    return _sanitize_for_prompt_json(compact)


def _assemble_judge_prompt(
    date_str: str,
    sports_context: str,
    few_shots: str,
    compact: list[dict[str, Any]],
    email_misses: list[dict[str, Any]],
) -> str:
    """Sanitize cards and misses into strict JSON before delegating prompt assembly."""
    clean_compact = _sanitize_for_prompt_json(compact)
    clean_misses = _sanitize_for_prompt_json(email_misses[:10])
    json.dumps(clean_compact, separators=(",", ":"), allow_nan=False)
    json.dumps(clean_misses, separators=(",", ":"), allow_nan=False)
    return _base_assemble_judge_prompt(
        date_str,
        sports_context,
        few_shots,
        clean_compact,
        clean_misses,
    )


async def evaluate_discover_with_llm(limit: int = 50):
    """Daily LLM review of top Discover futures plus email-highlight misses."""
    from app.models.models import DiscoverReviewDecision, Event, FuturesMarket, Sport
    from app.routes.feed import _score_futures
    from app.services.llm import _get_client
    from app.utils.feed_quality_debug import find_missing_ground_truth_items
    from app.utils.personalization import PersonalizationContext
    from app.utils.polymarket_email_ground_truth import (
        load_polymarket_email_ground_truth_report_from_env,
    )

    client = _get_client()
    if not client:
        logger.info("OpenAI not available - skipping Discover LLM eval")
        return {"skipped": True}

    now = datetime.now(timezone.utc)
    stats = {"graded": 0, "proposals": 0, "email_misses": 0, "errors": 0}

    async with get_task_session() as session:
        items = await _score_futures(
            session,
            now,
            sport_filter=None,
            ctx=PersonalizationContext(),
            my_teams_only=False,
        )
        items = sorted(items, key=lambda item: item.get("score") or 0, reverse=True)[:limit]

        market_ids = [
            int((it.get("data") or {}).get("id"))
            for it in items
            if (it.get("data") or {}).get("id") is not None
        ]
        profiles_by_id: dict[int, dict] = {}
        if market_ids:
            prof_rows = await session.execute(
                select(FuturesMarket.id, FuturesMarket.market_metadata).where(
                    FuturesMarket.id.in_(market_ids)
                )
            )
            for mid, meta in prof_rows.all():
                prof = _get_cu_v2_profile(meta)
                if prof:
                    profiles_by_id[mid] = prof
        cu_hits = len(profiles_by_id)
        if market_ids and cu_hits < len(market_ids):
            logger.info(
                "Judge CU v2 coverage: %d/%d profiles present (%d missing — judged on prob/status)",
                cu_hits,
                len(market_ids),
                len(market_ids) - cu_hits,
            )

        compact = []
        for it in items:
            mid = (it.get("data") or {}).get("id")
            prof = profiles_by_id.get(int(mid)) if mid is not None else None
            compact.append(_compact_feed_item_for_llm(it, prof))

        week_ahead = now + timedelta(days=7)
        sport_rows = await session.execute(
            select(Sport.key, func.count(Event.id))
            .join(Event)
            .where(
                Event.status.in_(["scheduled", "live"]),
                Event.commence_time >= now - timedelta(hours=6),
                Event.commence_time <= week_ahead,
            )
            .group_by(Sport.key)
            .order_by(func.count(Event.id).desc())
        )
        sports_context = _format_live_sports_context(sport_rows.all())

        fs_rows = await session.execute(
            select(DiscoverReviewDecision.item_name, DiscoverReviewDecision.decision)
            .where(
                DiscoverReviewDecision.decision.in_(
                    [
                        "rejected_promote",
                        "rejected_downrank",
                        "accepted_promote",
                        "accepted_downrank",
                    ]
                )
            )
            .order_by(DiscoverReviewDecision.created_at.desc())
            .limit(60)
        )
        _human = [{"name": n, "decision": d} for n, d in fs_rows.all() if n]
        _human.sort(key=lambda r: 0 if str(r["decision"]).startswith("rejected_") else 1)
        few_shots = _format_judge_few_shots(_human)

        diagnosed = [
            {
                "name": card.get("name"),
                "archetype": None,
                "story_key": None,
            }
            for card in compact
        ]
        email_report = await asyncio.to_thread(
            load_polymarket_email_ground_truth_report_from_env,
            now=now,
        )
        email_items = email_report.get("items") or []
        email_misses = find_missing_ground_truth_items(diagnosed, email_items, limit=20)
        stats["email_misses"] = len(email_misses)

        date_str = now.strftime("%B %d, %Y")
        prompt = _assemble_judge_prompt(
            date_str, sports_context, few_shots, compact, email_misses
        )

        try:
            response = complete_chat(
                "discover_eval",
                client,
                max_output_tokens=2200,
                temperature=0.2,
                messages=[{"role": "user", "content": prompt}],
                response_format={"type": "json_object"},
            )
            raw = _json_from_llm_response(response.choices[0].message.content or "{}")
            reviews = raw.get("reviews") if isinstance(raw.get("reviews"), list) else []
            by_id = {
                int((item.get("data") or {}).get("id")): item
                for item in items
                if (item.get("data") or {}).get("id") is not None
            }
            for review in reviews:
                if not isinstance(review, dict):
                    continue
                try:
                    market_id = int(review.get("id"))
                except (TypeError, ValueError):
                    continue
                item = by_id.get(market_id)
                if not item:
                    continue
                action = str(review.get("action") or "keep").lower()
                if action not in {"promote", "downrank", "investigate"}:
                    continue
                data = item.get("data") or {}
                decision = f"llm_proposed_{action}"
                existing = await session.execute(
                    select(DiscoverReviewDecision)
                    .where(
                        DiscoverReviewDecision.item_type == "futures",
                        DiscoverReviewDecision.item_id == str(market_id),
                        DiscoverReviewDecision.decision == decision,
                    )
                    .order_by(DiscoverReviewDecision.created_at.desc())
                    .limit(1)
                )
                row = existing.scalars().first()
                notes = (
                    f"LLM daily eval grade={review.get('grade')}; "
                    f"reason={str(review.get('reason') or '')[:400]}"
                )
                if row:
                    row.admin_notes = notes
                else:
                    gen = now.isoformat()
                    session.add(
                        DiscoverReviewDecision(
                            item_type="futures",
                            item_id=str(market_id),
                            item_name=data.get("name"),
                            category=data.get("llm_sport_category"),
                            surface="llm_eval",
                            auth_segment="anonymous",
                            decision=decision,
                            admin_notes=notes,
                            features={"generation": gen, "evidence_generation": gen},
                        )
                    )
                stats["proposals"] += 1
            stats["graded"] = len(reviews)

            for miss in email_misses[:10]:
                key = re.sub(r"[^a-z0-9]+", "-", str(miss.get("name") or "").lower()).strip("-")[
                    :90
                ]
                if not key:
                    continue
                notes = (
                    "Polymarket email highlight missing from top Discover. "
                    f"triage={miss.get('triage_bucket')}; action={miss.get('recommended_action')}"
                )[:5000]
                existing = await session.execute(
                    select(DiscoverReviewDecision)
                    .where(
                        DiscoverReviewDecision.item_type == "email",
                        DiscoverReviewDecision.item_id == key,
                        DiscoverReviewDecision.decision == "llm_proposed_promote",
                    )
                    .order_by(DiscoverReviewDecision.created_at.desc())
                    .limit(1)
                )
                row = existing.scalars().first()
                if row:
                    row.admin_notes = notes
                else:
                    gen = now.isoformat()
                    session.add(
                        DiscoverReviewDecision(
                            item_type="email",
                            item_id=key,
                            item_name=miss.get("name"),
                            category=miss.get("category"),
                            surface="llm_eval",
                            auth_segment="ground_truth",
                            family_key=miss.get("family_key"),
                            archetype=miss.get("archetype"),
                            decision="llm_proposed_promote",
                            admin_notes=notes,
                            features={"generation": gen, "evidence_generation": gen},
                        )
                    )
                stats["proposals"] += 1

            await session.commit()
        except Exception as exc:
            logger.warning("Discover LLM eval failed: %s", exc)
            stats["errors"] += 1

    logger.info("Discover LLM eval: %s", stats)
    return stats
