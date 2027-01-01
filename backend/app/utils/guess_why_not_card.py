"""Read-only "why isn't this a card?" diagnostic for Daily and Rodeo (#15676, Call 389).

Calls the Daily and Rodeo writers' own predicates/functions in order and emits
ONLY step statuses (``passed`` / ``dropped`` / ``not_reached``), safe reason codes,
topic, and volume-rank place/cut — never card words, outcome names, prices, or
anything about today's or a coming Daily set.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Mapping, Optional

from sqlalchemy import and_, case, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.models.models import (
    Event,
    FuturesMarket,
    FuturesOutcome,
    GuessDailyEdition,
    GuessRodeoCard,
)
from app.utils.discover_llm_view import get_discover_llm_view
from app.utils.fun_flag import load_fun_flagged_market_ids
from app.utils.futures_price_screen import withheld_price_outcome_ids_for_markets
from app.utils.guess_daily import MAX_OUTCOME_AGE, today_pt
from app.utils.guess_daily_writer import (
    DAILY_WRITER_PER_KIND_LIMIT,
    DAILY_WRITER_POOL_LIMIT,
    _MATURE_MARKET_CATEGORIES,
    _SINGLE_GAME_MARKET_TYPES,
    _classify_market_topic,
    _is_numeric_middle_bracket,
    _parse_utc_datetime,
    _target_day_cutoff_utc,
    is_disallowed_daily_subject,
)
from app.utils.guess_rodeo_bank import (
    RODEO_MARKET_SCAN_LIMIT,
    RODEO_NEXT_RUN_WINDOW,
    _is_parked_rodeo_card_row,
    _load_grade_block_entries,
    _load_thumbs_down_retired_card_ids,
    _market_is_live_or_settling_soon,
    _select_market_outcome,
)
from app.utils.guess_rodeo_rules import (
    RODEO_TOPICS,
    is_disallowed_rodeo_subject,
    rodeo_topic,
)

DAILY_PER_KIND_VOLUME_CUT = DAILY_WRITER_PER_KIND_LIMIT
DAILY_GLOBAL_VOLUME_CUT = DAILY_WRITER_POOL_LIMIT
RODEO_GLOBAL_VOLUME_CUT = RODEO_MARKET_SCAN_LIMIT

STEP_ORDER = (
    "open_in_catalog",
    "content_rules",
    "band_and_horizon",
    "topic",
    "volume_rank",
    "parked_or_refused",
    "already_a_card",
)


def _finalize_steps(raw_steps: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """Ensure every step after first ``dropped`` is ``not_reached`` and compute ``first_drop``."""
    steps: dict[str, dict[str, Any]] = {}
    first_drop: Optional[str] = None
    first_reason: Optional[str] = None
    dropped_seen = False

    for name in STEP_ORDER:
        if dropped_seen:
            steps[name] = {"status": "not_reached"}
            continue
        entry = dict(raw_steps.get(name) or {"status": "not_reached"})
        status = entry.get("status", "not_reached")
        steps[name] = entry
        if status == "dropped":
            dropped_seen = True
            first_drop = name
            first_reason = entry.get("reason")

    return {
        "eligible": first_drop is None,
        "first_drop": first_drop,
        "first_reason": first_reason,
        "steps": steps,
    }


def _rodeo_profile_drop_reason(profile: Any, topic: Optional[str]) -> str:
    if profile is None:
        return "missing_discover_llm"
    get = profile.get if isinstance(profile, Mapping) else lambda k, d=None: getattr(profile, k, d)
    if get("junk_flags"):
        return "discover_llm_junk_flags"
    scope = str(get("audience_scope") or "").strip().lower()
    if scope in {"niche", "local", "specialist"}:
        return "discover_llm_audience_scope"
    if str(get("geography") or "").strip().lower() == "local":
        return "discover_llm_local_geography"
    if not scope and int(get("breadth") or 0) <= 2:
        return "discover_llm_narrow_breadth"
    if topic is None or topic not in RODEO_TOPICS:
        return "unmapped_rodeo_topic"
    return "no_rodeo_topic"


async def _daily_fun_cap_drop_reason(
    db: AsyncSession,
    market_id: int,
    *,
    fun_ids: set[int],
    market_topic: str,
    now_utc: datetime,
    target_day: Any,
    daily_per_kind_limit: int,
    daily_pool_limit: int,
) -> Optional[str]:
    """Return Call 399 Daily cap drop reason by reading the Daily writer's own pool."""
    if not fun_ids or int(market_id) not in fun_ids:
        return None
    from app.utils.guess_daily_writer import (
        collect_all_played_fingerprints,
        load_candidate_markets_for_writer,
    )

    played_fps = await collect_all_played_fingerprints(db, target_day)
    # Both cuts affect which flags re-enter ahead of the pool on a tie.
    # Let the writer apply the active taste order before the fun caps.
    cands, _details = await load_candidate_markets_for_writer(
        db,
        reference_time=now_utc,
        target_day=target_day,
        played_fps=played_fps,
        per_kind_limit=daily_per_kind_limit,
        limit=daily_pool_limit,
        only_market_ids=set(fun_ids),
    )
    kept_fun = {int(c["id"]): str(c.get("t") or "") for c in cands if int(c["id"]) in fun_ids}
    if int(market_id) in kept_fun:
        return None
    if any(t == market_topic for t in kept_fun.values()):
        return "fun_flag_per_topic_cap"
    if len(kept_fun) >= 3:
        return "fun_flag_total_cap"
    return None


def _daily_kind_expr(model: Any = FuturesMarket):
    return func.coalesce(
        func.nullif(func.trim(model.llm_sport_category), ""),
        func.nullif(func.trim(model.category), ""),
        "other",
    )


async def _daily_volume_rank(
    db: AsyncSession,
    market: FuturesMarket,
    *,
    per_kind_cut: int = DAILY_PER_KIND_VOLUME_CUT,
) -> tuple[int, int]:
    """Return 1-based ``(place_in_kind, cut)`` for Daily's per-kind volume cut."""
    cat_low = str(getattr(market, "category", "") or "").lower()
    mtype_low = str(getattr(market, "market_type", "") or "").lower()
    my_maturity = 0 if (cat_low in _MATURE_MARKET_CATEGORIES and mtype_low not in _SINGLE_GAME_MARKET_TYPES) else 1
    my_vol = getattr(market, "volume_24h", None)
    my_id = int(market.id)

    kind_expr = _daily_kind_expr(FuturesMarket)
    target_fm = aliased(FuturesMarket)
    target_kind_expr = (
        select(_daily_kind_expr(target_fm))
        .where(target_fm.id == my_id)
        .scalar_subquery()
    )
    m_cat = func.lower(func.coalesce(FuturesMarket.category, ""))
    m_type = func.lower(func.coalesce(FuturesMarket.market_type, ""))
    maturity_expr = case(
        (and_(m_cat.in_(_MATURE_MARKET_CATEGORIES), m_type.not_in(_SINGLE_GAME_MARKET_TYPES)), 0),
        else_=1,
    )
    ahead_filters = [
        maturity_expr < my_maturity,
    ]
    if my_vol is not None:
        ahead_filters.append(
            and_(
                maturity_expr == my_maturity,
                or_(
                    FuturesMarket.volume_24h > float(my_vol),
                    and_(FuturesMarket.volume_24h == float(my_vol), FuturesMarket.id < my_id),
                ),
            )
        )
    else:
        ahead_filters.append(
            and_(
                maturity_expr == my_maturity,
                or_(
                    FuturesMarket.volume_24h.is_not(None),
                    and_(FuturesMarket.volume_24h.is_(None), FuturesMarket.id < my_id),
                ),
            )
        )

    ahead_count = (
        await db.execute(
            select(func.count(FuturesMarket.id)).where(
                FuturesMarket.status == "open",
                kind_expr == target_kind_expr,
                or_(*ahead_filters),
            )
        )
    ).scalar_one()
    return int(ahead_count or 0) + 1, int(per_kind_cut)


async def _daily_global_pool_rank(
    db: AsyncSession,
    market: FuturesMarket,
    *,
    per_kind_cut: int = DAILY_PER_KIND_VOLUME_CUT,
    global_cut: int = DAILY_GLOBAL_VOLUME_CUT,
    my_rn: int,
) -> tuple[int, int]:
    """Return 1-based ``(place_in_pool, global_cut)`` for Daily's global pool cap."""
    cat_low = str(getattr(market, "category", "") or "").lower()
    mtype_low = str(getattr(market, "market_type", "") or "").lower()
    my_maturity = 0 if (cat_low in _MATURE_MARKET_CATEGORIES and mtype_low not in _SINGLE_GAME_MARKET_TYPES) else 1
    my_vol = getattr(market, "volume_24h", None)
    my_id = int(market.id)

    kind_expr = _daily_kind_expr(FuturesMarket)
    m_cat = func.lower(func.coalesce(FuturesMarket.category, ""))
    m_type = func.lower(func.coalesce(FuturesMarket.market_type, ""))
    maturity_expr = case(
        (and_(m_cat.in_(_MATURE_MARKET_CATEGORIES), m_type.not_in(_SINGLE_GAME_MARKET_TYPES)), 0),
        else_=1,
    )
    ranked = (
        select(
            FuturesMarket.id.label("id"),
            FuturesMarket.volume_24h.label("volume_24h"),
            maturity_expr.label("_maturity_rank"),
            func.row_number()
            .over(
                partition_by=kind_expr,
                order_by=[
                    maturity_expr.asc(),
                    FuturesMarket.volume_24h.desc().nullslast(),
                    FuturesMarket.id.asc(),
                ],
            )
            .label("_rn"),
        )
        .where(FuturesMarket.status == "open")
        .subquery()
    )
    vol_ahead = (
        or_(
            ranked.c.volume_24h > float(my_vol),
            and_(ranked.c.volume_24h == float(my_vol), ranked.c.id < my_id),
        )
        if my_vol is not None
        else or_(
            ranked.c.volume_24h.is_not(None),
            and_(ranked.c.volume_24h.is_(None), ranked.c.id < my_id),
        )
    )
    ahead_count = (
        await db.execute(
            select(func.count(ranked.c.id)).where(
                ranked.c._rn <= int(per_kind_cut),
                or_(
                    ranked.c._rn < int(my_rn),
                    and_(ranked.c._rn == int(my_rn), ranked.c._maturity_rank < my_maturity),
                    and_(
                        ranked.c._rn == int(my_rn),
                        ranked.c._maturity_rank == my_maturity,
                        vol_ahead,
                    ),
                ),
            )
        )
    ).scalar_one()
    return int(ahead_count or 0) + 1, int(global_cut)


async def _rodeo_volume_rank(
    db: AsyncSession,
    market: FuturesMarket,
    *,
    scan_cut: int = RODEO_GLOBAL_VOLUME_CUT,
) -> tuple[int, int]:
    """Return 1-based ``(place, cut)`` for Rodeo's global volume scan cut."""
    my_vol = getattr(market, "volume_24h", None)
    my_tier = getattr(market, "market_tier", None)
    my_id = int(market.id)

    tier_tie = (
        or_(
            FuturesMarket.market_tier < int(my_tier),
            and_(FuturesMarket.market_tier == int(my_tier), FuturesMarket.id < my_id),
        )
        if my_tier is not None
        else or_(
            FuturesMarket.market_tier.is_not(None),
            and_(FuturesMarket.market_tier.is_(None), FuturesMarket.id < my_id),
        )
    )
    vol_ahead = (
        or_(
            FuturesMarket.volume_24h > float(my_vol),
            and_(FuturesMarket.volume_24h == float(my_vol), tier_tie),
        )
        if my_vol is not None
        else or_(
            FuturesMarket.volume_24h.is_not(None),
            and_(FuturesMarket.volume_24h.is_(None), tier_tie),
        )
    )

    ahead_count = (
        await db.execute(
            select(func.count(FuturesMarket.id)).where(
                FuturesMarket.status.in_(("open",)),
                or_(
                    FuturesMarket.llm_sport_category.is_(None),
                    FuturesMarket.llm_sport_category != "crypto",
                ),
                vol_ahead,
            )
        )
    ).scalar_one()
    return int(ahead_count or 0) + 1, int(scan_cut)


async def _past_daily_market_ids(db: AsyncSession, *, before_day_pt: Any) -> set[int]:
    """Load market IDs played in PAST Daily editions only (never today or coming days)."""
    editions = (
        await db.execute(
            select(GuessDailyEdition.pack_json).where(
                GuessDailyEdition.day_pt < before_day_pt,
            )
        )
    ).scalars().all()
    played: set[int] = set()
    for pack in editions:
        if not isinstance(pack, Mapping):
            continue
        for card in pack.get("cards") or ():
            if not isinstance(card, Mapping):
                continue
            src = card.get("source")
            if isinstance(src, Mapping):
                parsed = _parse_optional_int(src.get("market_id"))
                if parsed is not None:
                    played.add(parsed)
            for opt in card.get("options") or ():
                if isinstance(opt, Mapping):
                    parsed = _parse_optional_int(opt.get("market_id"))
                    if parsed is not None:
                        played.add(parsed)
    return played


def _parse_optional_int(raw: Any) -> int | None:
    if raw is None:
        return None
    try:
        return int(raw)
    except (TypeError, ValueError):
        return None


async def diagnose_market_why_not_card(
    db: AsyncSession,
    market_id: int,
    *,
    now_utc: Optional[datetime] = None,
    daily_per_kind_limit: int = DAILY_PER_KIND_VOLUME_CUT,
    daily_pool_limit: int = DAILY_GLOBAL_VOLUME_CUT,
    rodeo_scan_limit: int = RODEO_GLOBAL_VOLUME_CUT,
) -> dict[str, Any]:
    """Return read-only Daily and Rodeo step-by-step eligibility for ``market_id``."""
    now = now_utc if now_utc is not None else datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    cur_day_pt = today_pt(now)
    target_day = cur_day_pt + timedelta(days=1)
    day_end_utc = _target_day_cutoff_utc(target_day)
    fresh_cutoff = now - MAX_OUTCOME_AGE

    market = (
        await db.execute(select(FuturesMarket).where(FuturesMarket.id == int(market_id)))
    ).scalar_one_or_none()

    if market is None:
        missing = _finalize_steps({"open_in_catalog": {"status": "dropped", "reason": "market_not_found"}})
        return {"market_id": int(market_id), "daily": missing, "rodeo": missing}

    is_open = str(getattr(market, "status", "") or "").lower() == "open" and not bool(
        getattr(market, "is_archived", False)
    )
    is_crypto = str(getattr(market, "category", "") or "").strip().lower() == "crypto"

    outcomes = (
        await db.execute(
            select(FuturesOutcome)
            .where(FuturesOutcome.market_id == int(market_id))
            .order_by(FuturesOutcome.current_probability.desc().nullslast(), FuturesOutcome.id.asc())
        )
    ).scalars().all()

    # ---------------- DAILY ----------------
    fun_ids = await load_fun_flagged_market_ids(db)
    daily_steps: dict[str, dict[str, Any]] = {}
    if not is_open:
        daily_steps["open_in_catalog"] = {"status": "dropped", "reason": "not_open_in_catalog"}
    else:
        daily_steps["open_in_catalog"] = {"status": "passed"}

        daily_cat = f"{getattr(market, 'llm_sport_category', '') or ''} {getattr(market, 'category', '') or ''}"
        if is_disallowed_daily_subject(
            str(market.name or ""),
            category=daily_cat,
            skip_category_label=(int(market.id) in fun_ids),
        ) or _is_numeric_middle_bracket(
            str(market.name or "")
        ):
            daily_steps["content_rules"] = {"status": "dropped", "reason": "disallowed_daily_subject"}
        else:
            daily_steps["content_rules"] = {"status": "passed"}

            res_dt = _parse_utc_datetime(getattr(market, "resolution_date", None))
            fresh_outs = [
                o
                for o in outcomes
                if getattr(o, "current_probability", None) is not None
                and 0.0 < float(o.current_probability) < 1.0
                and getattr(o, "last_updated", None) is not None
                and _parse_utc_datetime(o.last_updated) >= fresh_cutoff
            ]
            if res_dt is not None and res_dt <= day_end_utc:
                daily_steps["band_and_horizon"] = {"status": "dropped", "reason": "resolves_before_target_day_end"}
            elif not fresh_outs:
                daily_steps["band_and_horizon"] = {"status": "dropped", "reason": "no_fresh_bounded_outcomes"}
            else:
                daily_steps["band_and_horizon"] = {"status": "passed"}

                d_topic = _classify_market_topic(
                    str(market.name or ""),
                    str(getattr(market, "category", "") or ""),
                    str(getattr(market, "llm_sport_category", "") or ""),
                )
                daily_steps["topic"] = {"status": "passed", "topic": d_topic}

                past_played = await _past_daily_market_ids(db, before_day_pt=cur_day_pt)
                place, cut = await _daily_volume_rank(db, market, per_kind_cut=daily_per_kind_limit)
                fun_cap_reason = (
                    await _daily_fun_cap_drop_reason(
                        db,
                        int(market_id),
                        fun_ids=fun_ids,
                        market_topic=d_topic,
                        now_utc=now,
                        target_day=target_day,
                        daily_per_kind_limit=daily_per_kind_limit,
                        daily_pool_limit=daily_pool_limit,
                    )
                    if int(market_id) in fun_ids and int(market_id) not in past_played
                    else None
                )
                if fun_cap_reason is not None:
                    daily_steps["volume_rank"] = {
                        "status": "dropped",
                        "reason": fun_cap_reason,
                        "place": place,
                        "cut": cut,
                    }
                elif place > cut and int(market_id) in fun_ids:
                    daily_steps["volume_rank"] = {
                        "status": "passed",
                        "reason": "skipped_cut_fun_flag",
                        "place": place,
                        "cut": cut,
                    }
                elif place > cut:
                    daily_steps["volume_rank"] = {
                        "status": "dropped",
                        "reason": "below_volume_cut",
                        "place": place,
                        "cut": cut,
                    }
                else:
                    global_place, global_cut = await _daily_global_pool_rank(
                        db,
                        market,
                        per_kind_cut=daily_per_kind_limit,
                        global_cut=daily_pool_limit,
                        my_rn=place,
                    )
                    if global_place > global_cut and int(market_id) in fun_ids:
                        daily_steps["volume_rank"] = {
                            "status": "passed",
                            "reason": "skipped_cut_fun_flag",
                            "place": place,
                            "cut": cut,
                            "global_place": global_place,
                            "global_cut": global_cut,
                        }
                    elif global_place > global_cut:
                        daily_steps["volume_rank"] = {
                            "status": "dropped",
                            "reason": "below_volume_cut",
                            "place": global_place,
                            "cut": global_cut,
                        }
                    else:
                        daily_steps["volume_rank"] = {"status": "passed", "place": place, "cut": cut}
                if daily_steps["volume_rank"]["status"] == "passed":
                    daily_steps["parked_or_refused"] = {"status": "not_applicable"}

                    if int(market_id) in past_played:
                        daily_steps["already_a_card"] = {"status": "dropped", "reason": "played_in_past_daily"}
                    else:
                        daily_steps["already_a_card"] = {"status": "passed"}

    # ---------------- RODEO ----------------
    rodeo_steps: dict[str, dict[str, Any]] = {}
    if not is_open or is_crypto:
        rodeo_steps["open_in_catalog"] = {
            "status": "dropped",
            "reason": "crypto_excluded" if is_crypto else "not_open_in_catalog",
        }
    else:
        rodeo_steps["open_in_catalog"] = {"status": "passed"}

        outcome_names = [str(o.name) for o in outcomes]
        profile = get_discover_llm_view(getattr(market, "market_metadata", None), outcome_names=outcome_names)
        r_topic = rodeo_topic(profile)
        rodeo_cat = f"{getattr(market, 'llm_sport_category', '') or ''} {getattr(market, 'category', '') or ''}"

        if is_disallowed_rodeo_subject(
            str(market.name or ""),
            "",
            str(getattr(market, "description", "") or ""),
            category=rodeo_cat,
        ):
            rodeo_steps["content_rules"] = {"status": "dropped", "reason": "disallowed_rodeo_subject"}
        elif profile is None or r_topic is None:
            reason = _rodeo_profile_drop_reason(profile, r_topic)
            if reason == "unmapped_rodeo_topic":
                rodeo_steps["content_rules"] = {"status": "passed"}
                rodeo_steps["band_and_horizon"] = {"status": "passed"}
                rodeo_steps["topic"] = {"status": "dropped", "reason": reason, "topic": None}
            else:
                rodeo_steps["content_rules"] = {"status": "dropped", "reason": reason}
        else:
            rodeo_steps["content_rules"] = {"status": "passed"}

            ev = None
            if getattr(market, "event_id", None) is not None:
                ev = (
                    await db.execute(select(Event).where(Event.id == int(market.event_id)))
                ).scalar_one_or_none()
            withheld_map = await withheld_price_outcome_ids_for_markets(db, [market])
            withheld_ids = withheld_map.get(int(market_id), set())

            if _market_is_live_or_settling_soon(market, ev, now=now, buffer=RODEO_NEXT_RUN_WINDOW):
                rodeo_steps["band_and_horizon"] = {"status": "dropped", "reason": "live_or_settling_soon"}
            else:
                selection = _select_market_outcome(
                    market,
                    outcomes,
                    now=now,
                    extra_withheld_ids=withheld_ids,
                )
                if selection is None:
                    rodeo_steps["band_and_horizon"] = {"status": "dropped", "reason": "no_dealable_outcome"}
                else:
                    selected_out, _ = selection
                    if is_disallowed_rodeo_subject(
                        str(market.name or ""),
                        str(selected_out.name or ""),
                        str(getattr(market, "description", "") or ""),
                        category=rodeo_cat,
                    ):
                        rodeo_steps["band_and_horizon"] = {"status": "dropped", "reason": "disallowed_rodeo_subject"}
                    else:
                        rodeo_steps["band_and_horizon"] = {"status": "passed"}
                        rodeo_steps["topic"] = {"status": "passed", "topic": r_topic}

                        fun_ids = await load_fun_flagged_market_ids(db)
                        place, cut = await _rodeo_volume_rank(db, market, scan_cut=rodeo_scan_limit)
                        if place > cut and int(market_id) in fun_ids:
                            rodeo_steps["volume_rank"] = {
                                "status": "passed",
                                "reason": "skipped_cut_fun_flag",
                                "place": place,
                                "cut": cut,
                            }
                        elif place > cut:
                            rodeo_steps["volume_rank"] = {
                                "status": "dropped",
                                "reason": "below_volume_cut",
                                "place": place,
                                "cut": cut,
                            }
                        else:
                            rodeo_steps["volume_rank"] = {"status": "passed", "place": place, "cut": cut}
                        if rodeo_steps["volume_rank"]["status"] == "passed":

                            existing_cards = (
                                await db.execute(
                                    select(GuessRodeoCard).where(GuessRodeoCard.market_id == int(market_id))
                                )
                            ).scalars().all()
                            card_ids = [int(c.id) for c in existing_cards]
                            grade_blocks = (
                                await _load_grade_block_entries(db, existing_cards) if existing_cards else {}
                            )
                            retired_ids = (
                                await _load_thumbs_down_retired_card_ids(db, card_ids) if card_ids else set()
                            )
                            parked_or_refused = any(
                                _is_parked_rodeo_card_row(c)
                                or int(c.id) in retired_ids
                                or (
                                    int(c.id) in grade_blocks
                                    and (grade_blocks[int(c.id)][0] == "drop" or not c.active)
                                )
                                for c in existing_cards
                            )
                            if parked_or_refused:
                                rodeo_steps["parked_or_refused"] = {
                                    "status": "dropped",
                                    "reason": "parked_refused_or_retired",
                                }
                            else:
                                rodeo_steps["parked_or_refused"] = {"status": "passed"}

                                active_self = any(bool(c.active) for c in existing_cards)
                                sibling_taken = False
                                group_key = (getattr(market, "group_id", None) or "").strip()
                                canon_key = (getattr(market, "canonical_market_key", None) or "").strip()
                                if not active_self and (group_key or canon_key):
                                    sib_filters = []
                                    if group_key:
                                        sib_filters.append(FuturesMarket.group_id == group_key)
                                    if canon_key:
                                        sib_filters.append(FuturesMarket.canonical_market_key == canon_key)
                                    sib_row = (
                                        await db.execute(
                                            select(GuessRodeoCard.id)
                                            .join(FuturesMarket, FuturesMarket.id == GuessRodeoCard.market_id)
                                            .where(
                                                GuessRodeoCard.active.is_(True),
                                                GuessRodeoCard.market_id != int(market_id),
                                                or_(*sib_filters),
                                            )
                                            .limit(1)
                                        )
                                    ).first()
                                    sibling_taken = sib_row is not None

                                if active_self or sibling_taken:
                                    rodeo_steps["already_a_card"] = {
                                        "status": "dropped",
                                        "reason": "already_in_rodeo_bank" if active_self else "sibling_group_or_key_taken",
                                    }
                                else:
                                    rodeo_steps["already_a_card"] = {"status": "passed"}

    return {
        "market_id": int(market_id),
        "daily": _finalize_steps(daily_steps),
        "rodeo": _finalize_steps(rodeo_steps),
    }
