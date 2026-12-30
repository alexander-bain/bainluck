"""Dynamic ``long_shot_movers`` grouped-card producer (#12288 Wave 1, Idea #15).

PILLAR: DISCOVER · TRUTH
SHIP: Guarded 24-hour waking-long-shot container selecting open markets that sat
at ``<= 12%`` 24 hours ago, now trade at ``>= 8%``, and climbed at least
``+6 points`` (``>= +0.06``), with freshness and liquidity guards so un-traded
quotes never trigger a false move, cross-source twin blending via
``futures_source_merge.blend_with_verdict``, and ``group_id`` deduplication after
ranking so the strongest mover in a multi-market family always wins. Every shift
is formatted in points (never ``%``), with a dynamic ``context_line`` explaining
the exact filter.

Publication gate: candidate definition lives in ``backend/data/discover/candidates/``
and is NOT registered in ``ROUNDUP_PRODUCERS`` until licensed via the Discover
exam and ``/grade/groupings``.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Mapping, Optional, Sequence

from app.utils.candidate_editorial_copy import (
    BRACKET_RE,
    EDITORIAL_JARGON_RE,
    plain_market_subject,
)
from app.utils.container_presentation import market_destination
from app.utils.futures_source_merge import blend_with_verdict
from app.utils.lopsided_group_guard import ALL_CALL_217_TRAITS, repair_lopsided_group
from app.utils.roundup_containers import (
    RoundupMembers,
    RoundupProducer,
    RoundupRefusal,
    compose_roundup_container,
    compose_roundup_feed_item,
    validate_roundup_definition,
)
from app.utils.roundup_page_percent import (
    as_on_their_pages,
    book_columns,
    move_on_its_page,
    percent_text,
    whole_percent,
)
from app.utils.tonights_games import _parse_dt

__all__ = [
    "CANDIDATE_LONG_SHOT_MOVERS_PATH",
    "CANDIDATE_LONG_SHOT_MOVERS_ROWS_PATH",
    "PRODUCER_KIND_LONG_SHOT_MOVERS",
    "LongShotMover",
    "build_long_shot_movers_grading_candidate",
    "build_long_shot_movers_producer",
    "compose_long_shot_movers_card_and_container",
    "load_candidate_definition",
    "load_candidate_eval_rows",
    "produce_long_shot_movers",
    "select_long_shot_movers",
]

PRODUCER_KIND_LONG_SHOT_MOVERS = "long_shot_movers"

CANDIDATE_LONG_SHOT_MOVERS_PATH = (
    Path(__file__).resolve().parents[2]
    / "data"
    / "discover"
    / "candidates"
    / "roundup-long-shot-movers.json"
)

CANDIDATE_LONG_SHOT_MOVERS_ROWS_PATH = (
    Path(__file__).resolve().parents[2]
    / "data"
    / "discover"
    / "candidates"
    / "roundup-long-shot-movers-rows.json"
)

_FORBIDDEN_COPY_RE = re.compile(
    r"\b(?:questions?|stale|venues?|kalshi|polymarket|opened)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class LongShotMover:
    market_id: int
    label: str
    subject: str
    outcome_name: str
    prior_prob: float
    current_prob: float
    prior_pct: int
    current_pct: int
    gain_points: int
    source: str
    twin_key: str
    group_key: str
    contributing_market_ids: tuple[int, ...]
    card: dict[str, Any]


def _assert_clean_copy(text: str) -> str:
    cleaned = " ".join(str(text or "").split())
    if _FORBIDDEN_COPY_RE.search(cleaned):
        raise ValueError(f"Forbidden copy token in reader text: {cleaned!r}")
    return cleaned


def _norm_key(text: Any) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s]", " ", str(text or "").lower())).strip()


def _coerce_utc(now: Optional[datetime]) -> datetime:
    if isinstance(now, datetime):
        return now.replace(tzinfo=timezone.utc) if now.tzinfo is None else now.astimezone(timezone.utc)
    return datetime.now(timezone.utc)


def _is_recent_quote(
    market: Mapping[str, Any],
    now: datetime,
    max_quote_age_hours: float,
) -> bool:
    raw_ts = (
        market.get("prices_updated_at")
        or market.get("last_traded_at")
        or market.get("updated_at")
    )
    if raw_ts is None:
        return False
    dt = _parse_dt(raw_ts)
    if dt is None:
        return False
    age = now - dt.astimezone(timezone.utc)
    return timedelta(seconds=-300) <= age <= timedelta(hours=max_quote_age_hours)


def _passes_liquidity_guard(market: Mapping[str, Any], min_volume: float) -> bool:
    if min_volume <= 0:
        return True
    vol_raw = (
        market.get("volume")
        if market.get("volume") is not None
        else market.get("volume_24h")
    )
    if vol_raw is None:
        return False
    try:
        return float(vol_raw) >= min_volume
    except (TypeError, ValueError):
        return False


def _prior_reading(out: Mapping[str, Any]) -> Any:
    """The answer's reading a day ago, or the current one less the change since.

    Both are stored with six decimals, and so is their difference: 0.27 less 0.15 is 0.12,
    not the 0.12000000000000002 of a float, which is over the 12% limit (#14071).
    """
    for key in ("prior_24h_probability", "probability_24h_ago"):
        if out.get(key) is not None:
            return out[key]
    if out.get("probability") is None or out.get("probability_change_24h") is None:
        return None
    try:
        return round(
            float(out["probability"]) - float(out["probability_change_24h"]), 6
        )
    except (TypeError, ValueError):
        return None


def _answers_a_day_ago(outcomes: Sequence[Any]) -> list[dict[str, Any]]:
    """Every answer's reading a day ago, or nothing if one is unknown.

    Whether somebody bid on an answer a day ago is not stored here, so a list with an
    answer that nobody bids on now is not complete either.
    """
    answers = [
        {"id": out.get("id"), "name": out.get("name"), "probability": _prior_reading(out)}
        for out in outcomes
        if isinstance(out, Mapping)
    ]
    unknown = any(a["probability"] is None for a in answers) or any(
        isinstance(out, Mapping) and out.get("current_yes_bid") == 0 for out in outcomes
    )
    return [] if unknown else answers


def _extract_best_mover_from_market(
    market: Mapping[str, Any],
    *,
    now: datetime,
    max_prior_prob: float,
    min_current_prob: float,
    min_gain_points: int,
    max_quote_age_hours: float,
    min_volume: float,
) -> Optional[LongShotMover]:
    if not isinstance(market, Mapping) or not isinstance(market.get("id"), int):
        return None
    if str(market.get("status") or "").strip().lower() != "open":
        return None
    if not _is_recent_quote(market, now, max_quote_age_hours):
        return None
    if not _passes_liquidity_guard(market, min_volume):
        return None

    title = str(market.get("name") or market.get("title") or "").strip()
    if not title or _FORBIDDEN_COPY_RE.search(title):
        return None

    source = str(market.get("source") or "single").strip().lower() or "single"
    mkt_id = int(market["id"])
    grp_key = str(market.get("group_id") or f"id:{mkt_id}")

    outcomes = market.get("outcomes") or ()
    best: Optional[LongShotMover] = None
    for out in outcomes:
        if not isinstance(out, Mapping):
            continue
        out_name = " ".join(str(out.get("name") or "").split())
        if not out_name or out_name.lower() in {"no", "other", "none", "field"}:
            continue
        # Skip outcomes with forbidden copy tokens instead of crashing the batch (hot-list #42)
        if _FORBIDDEN_COPY_RE.search(out_name):
            continue
        cur_raw = out.get("probability")
        prior_raw = _prior_reading(out)
        if cur_raw is None or prior_raw is None:
            continue
        try:
            cur_p = float(cur_raw)
            prior_p = float(prior_raw)
        except (TypeError, ValueError):
            continue
        if not (0.0 < prior_p <= max_prior_prob and min_current_prob <= cur_p < 1.0):
            continue

        move = move_on_its_page(
            prior_p,
            cur_p,
            market,
            str(out.get("name") or "").__eq__,
            answers_then=_answers_a_day_ago(outcomes),
        )
        if move is None:
            continue
        prior_pct, cur_pct = move
        raw_gain_pts = (cur_p - prior_p) * 100.0
        gain_pts = cur_pct - prior_pct
        if raw_gain_pts < (min_gain_points - 1e-9) or gain_pts < min_gain_points:
            continue

        subject = plain_market_subject(title, out_name)
        if not subject or BRACKET_RE.search(subject) or EDITORIAL_JARGON_RE.search(subject):
            continue
        twin_key = f"{_norm_key(out_name)}::{_norm_key(title)}"
        candidate = LongShotMover(
            market_id=mkt_id,
            label=_assert_clean_copy(f"{subject} · +{gain_pts} pts"),
            subject=_assert_clean_copy(subject),
            outcome_name=_assert_clean_copy(out_name),
            prior_prob=prior_p,
            current_prob=cur_p,
            prior_pct=prior_pct,
            current_pct=cur_pct,
            gain_points=gain_pts,
            source=source,
            twin_key=twin_key,
            group_key=grp_key,
            contributing_market_ids=(mkt_id,),
            card=dict(market),
        )
        if best is None or (candidate.gain_points, candidate.current_prob) > (
            best.gain_points,
            best.current_prob,
        ):
            best = candidate
    return best


def _blend_cross_source_twins(
    raw_movers: Sequence[LongShotMover],
    *,
    max_prior_prob: float,
    min_current_prob: float,
    min_gain_points: int,
) -> tuple[list[LongShotMover], list[tuple[Any, ...]]]:
    by_twin: dict[str, dict[str, LongShotMover]] = {}
    for mv in raw_movers:
        src_map = by_twin.setdefault(mv.twin_key, {})
        existing = src_map.get(mv.source)
        if existing is None or (mv.gain_points, mv.current_prob, -mv.market_id) > (
            existing.gain_points,
            existing.current_prob,
            -existing.market_id,
        ):
            src_map[mv.source] = mv

    resolved: list[LongShotMover] = []
    drop_reasons: list[tuple[Any, ...]] = []
    for twin_key, src_map in by_twin.items():
        sources_sorted = sorted(src_map.keys())
        if len(sources_sorted) == 1:
            resolved.append(src_map[sources_sorted[0]])
            continue

        cur_val, cur_div, cur_rule = blend_with_verdict(
            [{"source": s, "probability": src_map[s].current_prob} for s in sources_sorted]
        )
        prior_val, prior_div, prior_rule = blend_with_verdict(
            [{"source": s, "probability": src_map[s].prior_prob} for s in sources_sorted]
        )
        if (
            cur_div is not None
            or cur_rule == "divergence_gate"
            or cur_val is None
            or prior_div is not None
            or prior_rule == "divergence_gate"
            or prior_val is None
        ):
            drop_reasons.append(("mover_divergence_gate", twin_key))
            continue

        cur_p = float(cur_val)
        prior_p = float(prior_val)
        if not (0.0 < prior_p <= max_prior_prob and min_current_prob <= cur_p < 1.0):
            continue
        prior_pct = whole_percent(prior_p)
        cur_pct = whole_percent(cur_p)
        raw_gain_pts = (cur_p - prior_p) * 100.0
        gain_pts = cur_pct - prior_pct
        if raw_gain_pts < (min_gain_points - 1e-9) or gain_pts < min_gain_points:
            continue

        primary_src = "kalshi" if "kalshi" in src_map else sources_sorted[0]
        primary = src_map[primary_src]
        contrib = tuple(sorted({mid for s in sources_sorted for mid in src_map[s].contributing_market_ids}))
        resolved.append(
            LongShotMover(
                market_id=primary.market_id,
                label=_assert_clean_copy(f"{primary.subject} · +{gain_pts} pts"),
                subject=primary.subject,
                outcome_name=primary.outcome_name,
                prior_prob=prior_p,
                current_prob=cur_p,
                prior_pct=prior_pct,
                current_pct=cur_pct,
                gain_points=gain_pts,
                source=primary.source,
                twin_key=twin_key,
                group_key=primary.group_key,
                contributing_market_ids=contrib,
                card=dict(primary.card),
            )
        )
    return resolved, drop_reasons


def select_long_shot_movers(
    markets: Sequence[Mapping[str, Any]],
    *,
    now: Optional[datetime] = None,
    max_prior_prob: float = 0.12,
    min_current_prob: float = 0.08,
    min_gain_points: int = 6,
    max_quote_age_hours: float = 6.0,
    min_volume: float = 1000.0,
    min_members: int = 3,
    max_card_rows: int = 4,
) -> RoundupMembers | RoundupRefusal:
    effective_now = _coerce_utc(now)
    raw_movers: list[LongShotMover] = []
    for m in as_on_their_pages(markets):
        mover = _extract_best_mover_from_market(
            m,
            now=effective_now,
            max_prior_prob=max_prior_prob,
            min_current_prob=min_current_prob,
            min_gain_points=min_gain_points,
            max_quote_age_hours=max_quote_age_hours,
            min_volume=min_volume,
        )
        if mover is not None:
            raw_movers.append(mover)

    blended_movers, drop_reasons = _blend_cross_source_twins(
        raw_movers,
        max_prior_prob=max_prior_prob,
        min_current_prob=min_current_prob,
        min_gain_points=min_gain_points,
    )
    # Rank BEFORE group_id deduplication so a smaller sibling never masks a larger mover!
    blended_movers.sort(key=lambda mv: (-mv.gain_points, -mv.current_prob, mv.market_id))

    movers: list[LongShotMover] = []
    seen_groups: set[str] = set()
    for mv in blended_movers:
        if mv.group_key in seen_groups:
            continue
        seen_groups.add(mv.group_key)
        movers.append(mv)

    if len(movers) < max(2, int(min_members)):
        return RoundupRefusal(
            [
                ("insufficient_long_shot_movers", len(movers), int(min_members)),
                *drop_reasons,
            ]
        )

    max_rows = max(2, int(max_card_rows))
    repaired_long, repaired_hit = repair_lopsided_group(
        movers[:max_rows],
        fallback_pool=movers[max_rows:],
        traits=ALL_CALL_217_TRAITS,
        min_members=max(2, int(min_members)),
        target_count=max_rows,
        id_fn=lambda mv: mv.market_id,
    )
    if repaired_long is None:
        assert repaired_hit is not None
        return RoundupRefusal(
            [("lopsided_group_unrepairable", repaired_hit.trait, repaired_hit.key)]
        )
    shown = repaired_long
    top = shown[0]
    if repaired_hit is not None:
        card_title = _assert_clean_copy(
            f"{repaired_hit.display_name} long shots waking up"
        )
    else:
        card_title = _assert_clean_copy("Long shots waking up")
    context_line = _assert_clean_copy(
        f"{top.subject} was {percent_text(top.prior_prob, top.prior_pct)} yesterday. "
        f"Now it is {percent_text(top.current_prob, top.current_pct)}, up {top.gain_points} points."
    )
    footer = _assert_clean_copy("24-hour move in points.")

    rows: list[dict[str, Any]] = []
    for mv in shown:
        rows.append(
            {
                "market_id": mv.market_id,
                "label": mv.label,
                "outcome": mv.outcome_name,
                "prior_percent": mv.prior_pct,
                "probability": round(mv.current_prob, 4),
                "rendered_percent": mv.current_pct,
                "delta_points": mv.gain_points,
                "delta_label": _assert_clean_copy(f"+{mv.gain_points} pts from {percent_text(mv.prior_prob, mv.prior_pct)}"),
                "destination": market_destination(mv.market_id),
            }
        )

    members = [
        {"id": mv.market_id, "type": "futures", "card": dict(mv.card)}
        for mv in movers
    ]
    rev_ids: list[int] = []
    for mv in movers:
        for mid in mv.contributing_market_ids:
            if mid not in rev_ids:
                rev_ids.append(mid)

    return RoundupMembers(
        members=members,
        rows=rows,
        footer=footer,
        count_line=f"{len(movers)} movers",
        title=card_title,
        kicker="MOVERS · LAST 24 HOURS",
        revision_ids=rev_ids,
        sections=(
            {
                "title": "Long shots waking up over the last 24 hours",
                "context_line": context_line,
                "member_ids": [mv.market_id for mv in movers],
            },
        ),
    )


async def produce_long_shot_movers(
    db: Any,
    *,
    rule: Optional[Mapping[str, Any]] = None,
    now: Optional[datetime] = None,
) -> RoundupMembers | RoundupRefusal:
    cfg_rule = dict(rule or {})
    max_prior = float(cfg_rule["max_prior_prob"] if "max_prior_prob" in cfg_rule else 0.12)
    min_curr = float(cfg_rule["min_current_prob"] if "min_current_prob" in cfg_rule else 0.08)
    min_gain = int(cfg_rule["min_gain_points"] if "min_gain_points" in cfg_rule else 6)
    max_q = float(cfg_rule["max_quote_age_hours"] if "max_quote_age_hours" in cfg_rule else 6.0)
    min_vol = float(cfg_rule["min_volume"] if "min_volume" in cfg_rule else 1000.0)
    min_m = int(cfg_rule.get("min_members") or 3)
    max_r = int(cfg_rule.get("max_card_rows") or 4)
    if isinstance(db, (list, tuple)):
        return select_long_shot_movers(
            db,
            now=now,
            max_prior_prob=max_prior,
            min_current_prob=min_curr,
            min_gain_points=min_gain,
            max_quote_age_hours=max_q,
            min_volume=min_vol,
            min_members=min_m,
            max_card_rows=max_r,
        )
    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import AsyncSession
    from sqlalchemy.orm import selectinload

    if not isinstance(db, AsyncSession):
        return RoundupRefusal([("live_session_requires_history_bank", type(db).__name__)])

    from app.models.models import FuturesMarket

    effective_now = now or datetime.now(timezone.utc)
    stmt = (
        select(FuturesMarket)
        .options(selectinload(FuturesMarket.outcomes))
        .where(
            FuturesMarket.status == "open",
            FuturesMarket.volume >= min_vol,
            FuturesMarket.max_movement_24h >= (min_gain / 100.0),
        )
        .order_by(FuturesMarket.max_movement_24h.desc().nullslast())
        .limit(80)
    )
    res = await db.execute(stmt)
    orm_rows = res.scalars().all()
    serialized = [
        {
            "id": int(m.id),
            "name": m.name,
            "mutually_exclusive": m.mutually_exclusive,
            "status": m.status,
            "source": m.source,
            "category": m.category,
            "group_id": m.group_id,
            "volume": m.volume,
            "volume_24h": m.volume_24h,
            "updated_at": m.updated_at.isoformat() if m.updated_at else None,
            "outcomes": [
                {
                    "id": int(o.id),
                    "name": o.name,
                    "probability": o.current_probability,
                    "probability_change_24h": o.probability_change_24h,
                    "price_changed_at": o.price_changed_at.isoformat() if o.price_changed_at else None,
                    **book_columns(m, o),
                }
                for o in (m.outcomes or [])
            ],
        }
        for m in orm_rows
    ]
    return select_long_shot_movers(
        serialized,
        now=effective_now,
        max_prior_prob=max_prior,
        min_current_prob=min_curr,
        min_gain_points=min_gain,
        max_quote_age_hours=max_q,
        min_volume=min_vol,
        min_members=min_m,
        max_card_rows=max_r,
    )


def load_candidate_definition(path: Path = CANDIDATE_LONG_SHOT_MOVERS_PATH) -> dict[str, Any]:
    defn = json.loads(path.read_text(encoding="utf-8"))
    validate_roundup_definition(defn)
    return defn


def load_candidate_eval_rows(
    path: Path = CANDIDATE_LONG_SHOT_MOVERS_ROWS_PATH,
) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def build_long_shot_movers_producer(
    defn: Optional[Mapping[str, Any]] = None,
) -> RoundupProducer:
    resolved = dict(defn) if defn is not None else load_candidate_definition()
    validate_roundup_definition(resolved)
    rule = dict(resolved.get("rule") or {})

    async def _produce(db: Any) -> RoundupMembers | RoundupRefusal:
        return await produce_long_shot_movers(db, rule=rule)

    return RoundupProducer(
        slug=str(resolved["slug"]),
        name=str(resolved["name"]),
        kind=str(resolved.get("kind") or "roundup"),
        category=str(resolved["category"]),
        section_title=str(resolved["section_title"]),
        footer=str(resolved["footer"]),
        produce=_produce,
        membership=str(resolved.get("membership") or PRODUCER_KIND_LONG_SHOT_MOVERS),
        relations=tuple(resolved["relations"]),
        level=str(resolved["level"]),
        rule=rule,
        tag=resolved.get("tag"),
        kicker=str(resolved.get("kicker") or "MOVERS · LAST 24 HOURS"),
        order=str(resolved.get("order") or "sequence"),
        score=float(resolved.get("score") or 91.0),
        enabled=(lambda: bool(resolved["enabled"])) if "enabled" in resolved else None,
    )


def compose_long_shot_movers_card_and_container(
    producer: RoundupProducer,
    members: RoundupMembers,
) -> tuple[dict[str, Any], dict[str, Any]]:
    feed_item = compose_roundup_feed_item(producer, members)
    container = compose_roundup_container(producer, members)
    if feed_item is None:
        raise ValueError("Expected non-empty RoundupMembers")
    context_line = _assert_clean_copy(str(members.sections[0].get("context_line") or ""))
    feed_item["context_summary"] = context_line
    feed_item["data"]["roundup"]["context_line"] = context_line
    feed_item["data"]["roundup"]["subtitle"] = context_line
    feed_item["data"]["roundup"]["order"] = "sequence"
    container["context_line"] = context_line
    return feed_item, container


def build_long_shot_movers_grading_candidate(
    producer: RoundupProducer,
    members: RoundupMembers,
) -> dict[str, Any]:
    feed_item, _ = compose_long_shot_movers_card_and_container(producer, members)
    roundup = feed_item["data"]["roundup"]
    rows = list(roundup["rows"])
    best_row = min(rows, key=lambda r: abs(float(r["probability"]) - 0.5))
    return {
        "item_key": producer.slug,
        "kind": PRODUCER_KIND_LONG_SHOT_MOVERS,
        "kind_verdict": "serve",
        "licence_status": "HELD",
        "reader_reachable": False,
        "proposed_card": {
            "slug": producer.slug,
            "title": feed_item["data"]["title"],
            "kicker": roundup["kicker"],
            "context_line": roundup["context_line"],
            "rows": rows,
            "footer": roundup["footer"],
        },
        "best_single": {
            "id": int(best_row["market_id"]),
            "name": str(best_row["label"]),
            "subject": str(best_row["outcome"]),
            "rendered_percent": int(best_row["rendered_percent"]),
        },
    }
