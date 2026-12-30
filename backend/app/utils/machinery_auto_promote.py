"""#15196 Slice 1 — Call 239 auto-promotion gate & Discover seat-share guard.

PILLAR: DISCOVER · SHIP: many more kinds of grouping on Discover, arriving without a hand step.

Pure Python, zero LLM calls in the request/prewarm path.
Every machine-made grouping passes through one fail-closed gate function
(``evaluate_machinery_promotion_gate``) enforcing Call 239's six checks:
1. Enough to compare: >=3 trading members (settled dropped; explicit writes >24h old dropped).
2. Not lopsided (Calls 217 & 228): visible rows not dominated by a single trait not in title.
3. Says it our way: standing language rules (no venue names, no 'question', no % in title, Call 237 round spelling).
4. Not a near-copy: shares <= half its members with any grouping already public.
5. Not killed: not owner-killed and not a killed grouping returning under another slug (same/majority members).
6. It composes cleanly: composer produced a valid card without error and with non-empty rows (or paired metric set).
"""

from __future__ import annotations

import copy
import logging
import math
import re
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from app.utils.card_surfaces import discover_refusal
from app.utils.lopsided_group_guard import ALL_CALL_217_TRAITS, find_lopsided_trait
from app.utils.settled_hero import FINISHED_STATUSES

logger = logging.getLogger(__name__)

CALL_239_MIN_TRADING_MEMBERS = 3
CALL_239_FRESHNESS_MAX_AGE_S = 86_400
CALL_239_NEAR_COPY_MAX_SHARE = 0.5
FIRST_PAGE_GROUPING_CAP = 9

# A finished game keeps its score on the round page. Its result cannot count
# toward the three open members a Discover card must still have.
_SETTLED_STATUSES: frozenset[str] = FINISHED_STATUSES | frozenset(
    {"settled", "resolved", "final", "finished", "ended"}
)
_VENUE_NAME_RE = re.compile(
    r"\b(?:kalshi|polymarket|draftkings|fanduel|betmgm|caesars|bovada)\b",
    re.IGNORECASE,
)
_FORBIDDEN_QUESTION_WORD_RE = re.compile(r"\bquestions?\b", re.IGNORECASE)
_PERCENT_TITLE_RE = re.compile(
    r"(?:%|\b\d+(?:\.\d+)?\s*percent\b)",
    re.IGNORECASE,
)
_ROUND_SHORTHAND_RE = re.compile(
    r"\b(?:R(?:16|32|64|128)|QF|SF|Rd\s*\d+)\b",
)
_BETTING_WORD_RE = re.compile(
    r"\b(?:bets?|betting|bettor\w*|wagers?|wagering|gambl\w*)\b",
    re.IGNORECASE,
)

_TIMESTAMP_KEYS: tuple[str, ...] = (
    "newest_outcome_updated_at",
    "price_observed_at",
    "hero_probability_observed_at",
    "prices_updated_at",
    "price_updated_at",
    "odds_updated_at",
    "last_price_at",
    "observed_at",
    "updated_at",
    "last_updated",
)

_GATE_REFUSAL_COUNTS: Counter[str] = Counter()


@dataclass(frozen=True)
class MachineryGateDecision:
    """Result of evaluating one machine-made grouping against Call 239."""

    public: bool
    slug: str
    reason: str | None
    detail: str | None
    stage: str


def get_machinery_gate_refusal_counts() -> dict[str, int]:
    """Return a snapshot copy of per-check refusal counts since process start/reset."""
    return dict(_GATE_REFUSAL_COUNTS)


def reset_machinery_gate_refusal_counts() -> None:
    """Clear per-check refusal counters (primarily for tests)."""
    _GATE_REFUSAL_COUNTS.clear()


def _refuse(slug: str, reason: str, detail: str | None = None) -> MachineryGateDecision:
    _GATE_REFUSAL_COUNTS[reason] += 1
    logger.info(
        "machinery_auto_promote_gate refused slug=%s reason=%s detail=%s",
        slug,
        reason,
        detail or "",
    )
    return MachineryGateDecision(
        public=False,
        slug=slug,
        reason=reason,
        detail=detail,
        stage="preview",
    )


def _extract_slug(feed_item: Mapping[str, Any], override: str | None = None) -> str:
    if override and str(override).strip():
        return str(override).strip()
    data = feed_item.get("data") if isinstance(feed_item.get("data"), Mapping) else {}
    roundup = data.get("roundup") if isinstance(data.get("roundup"), Mapping) else {}
    card = (
        roundup.get("machinery_card")
        if isinstance(roundup.get("machinery_card"), Mapping)
        else {}
    )
    cref = (
        data.get("collection_ref")
        if isinstance(data.get("collection_ref"), Mapping)
        else {}
    )
    raw = (
        card.get("slug")
        or cref.get("slug")
        or str(data.get("id") or "").removeprefix("roundup:")
        or ""
    )
    return str(raw).strip()


def _unwrap_member(raw: Any) -> Mapping[str, Any] | None:
    if not isinstance(raw, Mapping):
        return None
    cur: Mapping[str, Any] = raw
    inner = cur.get("data")
    if isinstance(inner, Mapping):
        cur = inner
    card = cur.get("card")
    if isinstance(card, Mapping):
        return {**cur, **card}
    return cur


def _extract_member_ids(feed_item: Mapping[str, Any]) -> frozenset[int]:
    data = feed_item.get("data") if isinstance(feed_item.get("data"), Mapping) else {}
    mids: set[int] = set()
    for mid in data.get("member_ids") or ():
        if isinstance(mid, int) and not isinstance(mid, bool):
            mids.add(mid)
    for raw_member in data.get("items") or ():
        member = _unwrap_member(raw_member)
        if member is None:
            continue
        mid = member.get("id")
        if isinstance(mid, int) and not isinstance(mid, bool):
            mids.add(mid)
    return frozenset(mids)


def _row_display_label(row: Any) -> str:
    if not isinstance(row, Mapping):
        return ""
    for key in ("label", "title", "name", "headline", "market_name"):
        val = str(row.get(key) or "").strip()
        if val:
            return val
    away = str(row.get("away_team") or row.get("away_short") or "").strip()
    home = str(row.get("home_team") or row.get("home_short") or "").strip()
    if away and home:
        return f"{away} at {home}"
    return ""


def _parse_utc_dt(raw: Any) -> datetime | None:
    if raw is None or raw == "":
        return None
    if isinstance(raw, datetime):
        return raw if raw.tzinfo is not None else raw.replace(tzinfo=timezone.utc)
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        return datetime.fromtimestamp(float(raw), tz=timezone.utc)
    if isinstance(raw, str):
        cleaned = raw.strip()
        if not cleaned:
            return None
        try:
            dt = datetime.fromisoformat(cleaned.replace("Z", "+00:00"))
            return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)
        except ValueError:
            return None
    return None


def _is_member_settled(member: Mapping[str, Any]) -> bool:
    status = str(member.get("status") or "").strip().lower()
    if status in _SETTLED_STATUSES:
        return True
    if member.get("settled_at") is not None:
        return True
    return False


def _is_finite_number(val: Any) -> bool:
    return (
        isinstance(val, (int, float))
        and not isinstance(val, bool)
        and math.isfinite(float(val))
    )


def _member_has_shown_number(member: Mapping[str, Any]) -> bool:
    """Return True if the member carries at least one valid numeric probability/percent."""
    outcomes = member.get("top_outcomes") or member.get("outcomes")
    if isinstance(outcomes, Sequence) and not isinstance(outcomes, (str, bytes)):
        outcome_mappings = [o for o in outcomes if isinstance(o, Mapping)]
        if outcome_mappings:
            for out in outcome_mappings:
                prob = out.get("probability")
                if _is_finite_number(prob) and 0.0 <= float(prob) <= 1.0:
                    return True
                if _is_finite_number(out.get("rendered_percent")) or _is_finite_number(out.get("unfloored_percent")):
                    return True
            return False

    for key in (
        "probability",
        "yes_probability",
        "rendered_percent",
        "hero_probability",
        "hero_probability_away",
        "home_prob",
        "away_prob",
        "home_win_probability",
        "away_win_probability",
    ):
        if _is_finite_number(member.get(key)):
            return True

    odds = member.get("current_odds")
    if isinstance(odds, Mapping):
        for key in (
            "home_probability",
            "away_probability",
            "home_win_probability",
            "away_win_probability",
            "home_rendered_percent",
            "away_rendered_percent",
        ):
            if _is_finite_number(odds.get(key)):
                return True
    return False


def _extract_member_price_timestamp(member: Mapping[str, Any]) -> datetime | None:
    """Return the freshest valid price-write timestamp carried on a member card, or None."""
    stamps: list[datetime] = []

    def _collect(raw: Any) -> None:
        parsed = _parse_utc_dt(raw)
        if parsed is not None:
            stamps.append(parsed)

    for key in _TIMESTAMP_KEYS:
        _collect(member.get(key))

    odds = member.get("current_odds")
    if isinstance(odds, Mapping):
        for key in ("updated_at", "captured_at", "observed_at"):
            _collect(odds.get(key))

    wps = member.get("win_probability_sources")
    if isinstance(wps, Mapping):
        for src in wps.values():
            if isinstance(src, Mapping):
                _collect(src.get("updated_at"))
                _collect(src.get("observed_at"))

    for list_key in ("top_outcomes", "outcomes", "division_all_outcomes"):
        outs = member.get(list_key)
        if not isinstance(outs, Sequence) or isinstance(outs, (str, bytes)):
            continue
        for out in outs:
            if not isinstance(out, Mapping):
                continue
            for key in ("last_updated", "observed_at", "updated_at"):
                _collect(out.get(key))
            smark = out.get("source_mark")
            sources = smark.get("sources") if isinstance(smark, Mapping) else None
            if isinstance(sources, Sequence) and not isinstance(sources, (str, bytes)):
                for src in sources:
                    if isinstance(src, Mapping):
                        _collect(src.get("observed_at"))

    if not stamps:
        return None
    return max(stamps)


def evaluate_machinery_promotion_gate(
    feed_item: Mapping[str, Any],
    *,
    slug: str | None = None,
    existing_public_member_sets: Iterable[Iterable[int]] = (),
    killed_slugs: frozenset[str] | set[str] = frozenset(),
    killed_member_sets: Mapping[str, Iterable[int]] | Iterable[Iterable[int]] | None = None,
    killed_state_ok: bool = True,
    now: datetime | None = None,
    compose_error: Any = None,
) -> MachineryGateDecision:
    """Evaluate one machine-made grouping against Call 239 (fail-closed)."""
    resolved_slug = _extract_slug(feed_item, slug)
    try:
        ref_now = _parse_utc_dt(now) or datetime.now(timezone.utc)
        data = feed_item.get("data") if isinstance(feed_item.get("data"), Mapping) else {}
        roundup = data.get("roundup") if isinstance(data.get("roundup"), Mapping) else {}
        card = (
            roundup.get("machinery_card")
            if isinstance(roundup.get("machinery_card"), Mapping)
            else None
        )
        mids = _extract_member_ids(feed_item)

        # Check 5: Not killed (+ fail closed when kill state could not be read).
        if not killed_state_ok:
            return _refuse(resolved_slug, "check_5_killed_state_unavailable")
        if resolved_slug and resolved_slug in killed_slugs:
            return _refuse(resolved_slug, "check_5_killed", f"slug={resolved_slug}")
        if killed_member_sets:
            iter_ksets = (
                killed_member_sets.items()
                if isinstance(killed_member_sets, Mapping)
                else ((str(i), s) for i, s in enumerate(killed_member_sets))
            )
            if mids:
                for k_label, raw_kset in iter_ksets:
                    kmids = frozenset(
                        int(x) for x in raw_kset if isinstance(x, int) and not isinstance(x, bool)
                    )
                    if not kmids:
                        continue
                    overlap = len(mids & kmids)
                    if mids == kmids or (len(mids) >= 2 and overlap * 2 > len(mids)):
                        return _refuse(
                            resolved_slug,
                            "check_5_killed",
                            f"killed_members:{k_label}({overlap}/{len(mids)})",
                        )

        # Discover or the games (#16373): a group of strangers is never promoted.
        strangers = discover_refusal(feed_item)
        if strangers is not None:
            return _refuse(resolved_slug, "game_only", strangers.reason.value)

        # Check 6: It composes cleanly (with error check and non-empty rows/paired metric).
        if compose_error:
            return _refuse(resolved_slug, "check_6_compose_failed", f"compose_error={compose_error}")
        if not card:
            return _refuse(resolved_slug, "check_6_compose_failed", "missing_machinery_card")
        title = str(card.get("title") or data.get("title") or "").strip()
        if not title:
            return _refuse(resolved_slug, "check_6_compose_failed", "empty_title")
        form_id = str(card.get("form_id") or "").strip()
        card_rows = card.get("rows")
        if form_id == "paired_stage_bars":
            pms = roundup.get("paired_metric_set")
            if not isinstance(pms, Mapping) or not pms:
                return _refuse(resolved_slug, "check_6_compose_failed", "empty_paired_metric_set")
        else:
            if not isinstance(card_rows, Sequence) or isinstance(card_rows, (str, bytes)) or len(card_rows) == 0:
                return _refuse(resolved_slug, "check_6_compose_failed", "empty_rows")
            if any(not _row_display_label(r) for r in card_rows):
                return _refuse(resolved_slug, "check_6_compose_failed", "empty_row_label")

        # Check 1: Enough to compare (>=3 trading members, each priced with a valid write time <=24h old).
        # Derived week rows carry their selected prop readings for the same
        # checks as cards with fully hydrated market members.
        raw_members = data.get("items") or data.get("_week_prop_members") or ()
        trading_members: list[Mapping[str, Any]] = []
        settled_count = 0
        unpriced_count = 0
        missing_time_count = 0
        stale_count = 0
        for raw_member in raw_members:
            member = _unwrap_member(raw_member)
            if member is None:
                continue
            if _is_member_settled(member):
                settled_count += 1
                continue
            if not _member_has_shown_number(member):
                unpriced_count += 1
                continue
            obs_dt = _extract_member_price_timestamp(member)
            if obs_dt is None:
                missing_time_count += 1
                continue
            if (ref_now - obs_dt).total_seconds() > CALL_239_FRESHNESS_MAX_AGE_S:
                stale_count += 1
                continue
            trading_members.append(member)
        if len(trading_members) < CALL_239_MIN_TRADING_MEMBERS:
            cause_parts = [
                f"{name}={cnt}"
                for name, cnt in (
                    ("missing_time", missing_time_count),
                    ("stale", stale_count),
                    ("unpriced", unpriced_count),
                    ("settled", settled_count),
                )
                if cnt > 0
            ]
            cause_suffix = f" ({','.join(cause_parts)})" if cause_parts else ""
            return _refuse(
                resolved_slug,
                "check_1_too_few_trading_members",
                f"trading={len(trading_members)}<{CALL_239_MIN_TRADING_MEMBERS}{cause_suffix}",
            )

        # Check 2: Not lopsided (Calls 217 & 228).
        vis_rows: list[dict[str, Any]] = []
        if isinstance(card_rows, Sequence) and not isinstance(card_rows, (str, bytes)) and len(card_rows) > 0:
            for r in list(card_rows)[:3]:
                if isinstance(r, Mapping):
                    row_copy = dict(r)
                    if not (row_copy.get("label") or row_copy.get("title") or row_copy.get("name")):
                        lbl = _row_display_label(r)
                        if lbl:
                            row_copy["label"] = lbl
                    vis_rows.append(row_copy)
        else:
            for m in trading_members[:3]:
                lbl = str(m.get("name") or m.get("title") or "").strip()
                if lbl:
                    vis_rows.append({"label": lbl, "market_name": lbl})
        if len(vis_rows) >= 3:
            hit = find_lopsided_trait(vis_rows, traits=ALL_CALL_217_TRAITS)
            if hit is not None:
                title_l = title.lower()
                h_name = str(
                    getattr(hit, "display_name", "")
                    or getattr(hit, "value", "")
                    or getattr(hit, "key", "")
                ).lower()
                h_key = str(getattr(hit, "key", "")).lower()
                if not ((h_name and h_name in title_l) or (h_key and h_key in title_l)):
                    return _refuse(
                        resolved_slug,
                        "check_2_lopsided",
                        f"{getattr(hit, 'trait', 'trait')}:{getattr(hit, 'key', '')}",
                    )

        # Check 3: Says it our way (language rules + Call 237 round spelling).
        written_lines: list[str] = []
        for raw_line in (
            title,
            card.get("kicker"),
            roundup.get("kicker"),
            card.get("subtitle"),
            card.get("footer"),
            roundup.get("footer"),
        ):
            line = str(raw_line or "").strip()
            if line and line not in written_lines:
                written_lines.append(line)

        texts_to_check: list[str] = list(written_lines)
        for m in trading_members:
            txt = str(m.get("name") or m.get("title") or "").strip()
            if txt:
                texts_to_check.append(txt)
        if isinstance(card_rows, Sequence) and not isinstance(card_rows, (str, bytes)):
            for r in card_rows:
                lbl = _row_display_label(r)
                if lbl:
                    texts_to_check.append(lbl)
        if _PERCENT_TITLE_RE.search(title):
            return _refuse(resolved_slug, "check_3_language_rules", "percent_in_title")
        for line in written_lines:
            if _BETTING_WORD_RE.search(line):
                return _refuse(resolved_slug, "check_3_language_rules", "betting_language")
        for txt in texts_to_check:
            if _VENUE_NAME_RE.search(txt):
                return _refuse(resolved_slug, "check_3_language_rules", "venue_name")
            if _FORBIDDEN_QUESTION_WORD_RE.search(txt):
                return _refuse(resolved_slug, "check_3_language_rules", "forbidden_question_word")
            if _ROUND_SHORTHAND_RE.search(txt):
                return _refuse(resolved_slug, "check_3_language_rules", "round_shorthand")

        # Check 4: Not a near-copy (shares <= half its members with any grouping already public).
        if mids:
            for other_raw in existing_public_member_sets:
                other = frozenset(
                    int(x) for x in other_raw if isinstance(x, int) and not isinstance(x, bool)
                )
                if not other:
                    continue
                overlap = len(mids & other)
                if overlap > len(mids) * CALL_239_NEAR_COPY_MAX_SHARE:
                    return _refuse(
                        resolved_slug,
                        "check_4_near_copy",
                        f"overlap={overlap}/{len(mids)}",
                    )

        return MachineryGateDecision(
            public=True,
            slug=resolved_slug,
            reason=None,
            detail=None,
            stage="public",
        )
    except Exception as exc:  # noqa: BLE001 — fail closed so a broken check never promotes
        _GATE_REFUSAL_COUNTS["gate_error"] += 1
        logger.warning(
            "machinery_auto_promote_gate failed closed slug=%s err=%s",
            resolved_slug,
            exc,
            exc_info=True,
        )
        return MachineryGateDecision(
            public=False,
            slug=resolved_slug,
            reason="gate_error",
            detail=str(exc),
            stage="preview",
        )


def _is_machinery_bundle(item: Any) -> bool:
    if not isinstance(item, Mapping) or item.get("type") != "bundle":
        return False
    data = item.get("data")
    if not isinstance(data, Mapping):
        return False
    gid = str(data.get("id") or "")
    slug = str(((data.get("collection_ref") or {}) if isinstance(data.get("collection_ref"), Mapping) else {}).get("slug") or "")
    if gid.startswith("roundup:machinery-") or slug.startswith("machinery-"):
        return True
    roundup = data.get("roundup")
    return isinstance(roundup, Mapping) and isinstance(roundup.get("machinery_card"), Mapping)


def _promote_item_stage_to_public(item: Mapping[str, Any]) -> dict[str, Any]:
    promoted = dict(item)
    data = promoted.get("data")
    if isinstance(data, Mapping):
        data_copy = dict(data)
        roundup = data_copy.get("roundup")
        if isinstance(roundup, Mapping):
            roundup_copy = dict(roundup)
            card = roundup_copy.get("machinery_card")
            if isinstance(card, Mapping):
                card_copy = dict(card)
                card_copy["stage"] = "public"
                roundup_copy["machinery_card"] = card_copy
            data_copy["roundup"] = roundup_copy
        promoted["data"] = data_copy
    return promoted


def _item_machinery_stage(item: Mapping[str, Any]) -> str:
    data = item.get("data") if isinstance(item.get("data"), Mapping) else {}
    roundup = data.get("roundup") if isinstance(data.get("roundup"), Mapping) else {}
    card = (
        roundup.get("machinery_card")
        if isinstance(roundup.get("machinery_card"), Mapping)
        else {}
    )
    return str(card.get("stage") or "public").strip().lower()


def filter_machinery_groupings_by_gate(
    produced_items: Sequence[Mapping[str, Any]],
    *,
    existing_feed_items: Sequence[Mapping[str, Any]] = (),
    killed_slugs: frozenset[str] | set[str] = frozenset(),
    killed_member_sets: Mapping[str, Iterable[int]] | Iterable[Iterable[int]] | None = None,
    killed_state_ok: bool = True,
    now: datetime | None = None,
) -> tuple[list[dict[str, Any]], list[MachineryGateDecision]]:
    """Run Call 239 across ``produced_items``, promoting passing groupings and dropping failures.

    One bad grouping never empties a pass. Evaluates already-public machinery items
    before ``preview`` candidates so an older public grouping stays public if a newer
    candidate shares more than half its members. Passing items get ``stage='public'``
    and add their members to ``public_member_sets`` so near-copy duplicates later in
    the same batch are also refused.
    """
    public_member_sets: list[frozenset[int]] = []
    for existing in existing_feed_items:
        if not isinstance(existing, Mapping) or existing.get("type") != "bundle":
            continue
        if _is_machinery_bundle(existing):
            continue
        mids = _extract_member_ids(existing)
        if mids:
            public_member_sets.append(mids)

    indexed_items = list(enumerate(produced_items))
    # Evaluate non-preview (older/public) machinery items ahead of preview candidates.
    eval_order = sorted(
        indexed_items,
        key=lambda pair: (
            1
            if (_is_machinery_bundle(pair[1]) and _item_machinery_stage(pair[1]) == "preview")
            else 0,
            pair[0],
        ),
    )

    accepted_by_idx: dict[int, dict[str, Any]] = {}
    decisions_by_idx: dict[int, MachineryGateDecision] = {}
    for orig_idx, item in eval_order:
        if not isinstance(item, Mapping):
            continue
        if not _is_machinery_bundle(item):
            accepted_by_idx[orig_idx] = dict(item)
            continue
        try:
            decision = evaluate_machinery_promotion_gate(
                item,
                existing_public_member_sets=public_member_sets,
                killed_slugs=killed_slugs,
                killed_member_sets=killed_member_sets,
                killed_state_ok=killed_state_ok,
                now=now,
            )
        except Exception as exc:  # noqa: BLE001 — isolate broken item
            slug = _extract_slug(item)
            _GATE_REFUSAL_COUNTS["gate_error"] += 1
            logger.warning(
                "filter_machinery_groupings_by_gate isolated error slug=%s: %s",
                slug,
                exc,
                exc_info=True,
            )
            decisions_by_idx[orig_idx] = MachineryGateDecision(
                public=False,
                slug=slug,
                reason="gate_error",
                detail=str(exc),
                stage="preview",
            )
            continue

        decisions_by_idx[orig_idx] = decision
        if not decision.public:
            continue
        mids = _extract_member_ids(item)
        if mids:
            public_member_sets.append(mids)
        accepted_by_idx[orig_idx] = _promote_item_stage_to_public(item)

    accepted = [accepted_by_idx[i] for i in sorted(accepted_by_idx)]
    decisions = [decisions_by_idx[i] for i in sorted(decisions_by_idx)]
    if decisions:
        public_count = sum(1 for d in decisions if d.public)
        refused_count = len(decisions) - public_count
        reason_counts = Counter(
            d.reason for d in decisions if not d.public and d.reason
        )
        reason_str = (
            ",".join(f"{k}={reason_counts[k]}" for k in sorted(reason_counts))
            or "none"
        )
        logger.info(
            "machinery_auto_promote_pass_summary total=%d public=%d refused=%d by_reason=%s",
            len(decisions),
            public_count,
            refused_count,
            reason_str,
        )
    return accepted, decisions


def enforce_first_page_grouping_cap(
    items: Sequence[Mapping[str, Any]],
    *,
    page_window: int = 20,
    max_groupings: int = FIRST_PAGE_GROUPING_CAP,
    opening_size: int = 10,
) -> list[dict[str, Any]]:
    """Keep first-page grouping share at or below ``max_groupings``, preserving single-market cards.

    Defers excess bundles from the tail of ``items[:page_window]`` (preferring indices
    ``>= opening_size`` first so seats ``1..10`` keep their opening mix) to immediately
    after ``page_window``, pulling up the earliest non-bundle cards from ``items[page_window:]``.
    """
    deck = [copy.deepcopy(dict(it)) if not isinstance(it, dict) else it for it in items]
    if page_window <= 0 or max_groupings < 0 or len(deck) <= max_groupings:
        return deck

    head = list(deck[:page_window])
    tail = list(deck[page_window:])

    bundle_indices = [
        idx
        for idx, it in enumerate(head)
        if isinstance(it, Mapping) and it.get("type") == "bundle"
    ]
    if len(bundle_indices) <= max_groupings:
        return deck

    single_tail_indices = [
        idx
        for idx, it in enumerate(tail)
        if not (isinstance(it, Mapping) and it.get("type") == "bundle")
    ]
    if not single_tail_indices:
        return deck

    excess = len(bundle_indices) - max_groupings
    # Prefer deferring post-opening bundles first (indices >= opening_size), from tail backward,
    # then fallback to opening-region tail if still above max_groupings.
    post_opening = [i for i in reversed(bundle_indices) if i >= opening_size]
    in_opening = [i for i in reversed(bundle_indices) if i < opening_size]
    candidates_to_defer = [*post_opening, *in_opening]
    swaps = min(excess, len(candidates_to_defer), len(single_tail_indices))
    if swaps <= 0:
        return deck

    defer_head_idxs = candidates_to_defer[:swaps]
    promote_tail_idxs = single_tail_indices[:swaps]

    # Swap excess groupings into the front of `tail` (preserving their relative order)
    # and pull the promoted non-bundle single markets into the vacated head seats.
    deferred_bundles = [head[i] for i in sorted(defer_head_idxs)]
    promoted_singles = [tail[i] for i in promote_tail_idxs]

    for head_idx, single_card in zip(sorted(defer_head_idxs), promoted_singles):
        head[head_idx] = single_card

    promoted_set = set(promote_tail_idxs)
    remaining_tail = [it for idx, it in enumerate(tail) if idx not in promoted_set]
    return [*head, *deferred_bundles, *remaining_tail]
