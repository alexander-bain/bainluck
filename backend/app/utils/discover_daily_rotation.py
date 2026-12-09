"""Discover first-page day-to-day rotation (Call 238, #15196 Job B).

Keeps Discover's signed-out first page fresh from one Pacific-time day to the
next while preserving Call 239's grouping seat share:

1. At least ``12`` of the first ``20`` cards were not in yesterday's first ``20``.
2. A card or grouping from yesterday's first ``20`` stays in today's first
   ``20`` only if something about it changed since yesterday:
   - its leading outcome/team chance moved by ``>= 3`` percentage points,
   - its leading outcome/team changed,
   - it settles within ``48`` hours, or
   - its game is today (or currently live).
3. Seat ``1`` (index ``0``) is never the same card two days running.
4. Public groupings (hand-made round-ups, theme bundles, and Call-239 machine-
   made groupings) stay within ``MAX_GROUPINGS_IN_FIRST_20`` (``9``) seats on the
   first page whenever non-grouping singles exist to fill beside them.

Pure, zero DB/model calls in the request path, never mutates input items, and
never shrinks or empties the deck.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime, timezone
import logging
import math
from typing import Any
from zoneinfo import ZoneInfo

from app.utils.feed_cache import feed_edition_member

logger = logging.getLogger(__name__)

DISCOVER_FIRST_PAGE_SIZE = 20
MIN_NEW_CARDS_IN_FIRST_20 = 12
SIGNIFICANT_PROB_MOVE_THRESHOLD = 0.03
_PROB_EPSILON = 1e-9
IMMINENT_SETTLEMENT_HOURS = 48.0
MAX_GROUPINGS_IN_FIRST_20 = 9
DAILY_SNAPSHOT_TTL_SECONDS = 72 * 3600
DAILY_SNAPSHOT_KEY_PREFIX = "discover:daily_first_page:v1"

_PT_TZ = ZoneInfo("America/Los_Angeles")
_GROUPING_TYPES = frozenset({"bundle", "roundup", "collection"})


def _ensure_utc(now: datetime) -> datetime:
    if now.tzinfo is None:
        return now.replace(tzinfo=timezone.utc)
    return now.astimezone(timezone.utc)


def daily_rotation_day_keys(now: datetime) -> tuple[str, str]:
    """Return ``(today_redis_key, yesterday_redis_key)`` on the PT calendar."""
    from datetime import timedelta

    pt_now = _ensure_utc(now).astimezone(_PT_TZ)
    today = pt_now.date()
    yesterday = today - timedelta(days=1)
    return (
        f"{DAILY_SNAPSHOT_KEY_PREFIX}:{today.isoformat()}",
        f"{DAILY_SNAPSHOT_KEY_PREFIX}:{yesterday.isoformat()}",
    )


def daily_rotation_card_key(item: Any) -> str | None:
    """Stable deterministic identity key for any Discover feed card."""
    try:
        member = feed_edition_member(item)
        if member and member != "?":
            return member
        if not isinstance(item, dict):
            return None
        kind = item.get("type")
        data = item.get("data")
        if not kind or not isinstance(data, dict):
            return None
        for fallback in ("slug", "bundle_id", "roundup_id", "card_key"):
            val = data.get(fallback)
            if val is not None and str(val).strip():
                return f"{kind}:{str(val).strip()}"
    except Exception:
        return None
    return None


def is_grouping_card(item: Any) -> bool:
    """True for hand-made roundups, theme bundles, collections, and Call-239 groupings."""
    if not isinstance(item, dict):
        return False
    if (item.get("type") or "").lower() in _GROUPING_TYPES:
        return True
    data = item.get("data")
    if isinstance(data, dict):
        if data.get("is_roundup") or data.get("is_bundle") or data.get("bundle_type"):
            return True
    return False


def _parse_iso_utc(raw: Any) -> datetime | None:
    if raw is None:
        return None
    if isinstance(raw, datetime):
        return _ensure_utc(raw)
    if not isinstance(raw, str):
        return None
    text = raw.strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    return _ensure_utc(dt)


def _to_unit_prob(raw: Any) -> float | None:
    if raw is None or isinstance(raw, bool):
        return None
    try:
        val = float(raw)
    except (TypeError, ValueError):
        return None
    if math.isnan(val):
        return None
    if val > 1.0 and val <= 100.0:
        val = val / 100.0
    if 0.0 <= val <= 1.0:
        return val
    return None


def _to_float(raw: Any) -> float | None:
    if raw is None or isinstance(raw, bool):
        return None
    try:
        val = float(raw)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(val) else val


def _pick_leading_outcome(outcomes: Any) -> tuple[str | None, float | None, float | None]:
    if not isinstance(outcomes, Sequence) or isinstance(outcomes, (str, bytes)):
        return None, None, None
    best_name: str | None = None
    best_prob: float | None = None
    best_delta: float | None = None
    for row in outcomes:
        if not isinstance(row, dict):
            continue
        prob = _to_unit_prob(
            row.get("current_probability")
            if row.get("current_probability") is not None
            else (
                row.get("probability")
                if row.get("probability") is not None
                else row.get("rendered_percent")
            )
        )
        if prob is None:
            continue
        if best_prob is None or prob > best_prob:
            name = (
                row.get("name")
                or row.get("outcome_name")
                or row.get("title")
                or row.get("label")
            )
            best_name = str(name).strip() if name else None
            best_prob = prob
            best_delta = _to_float(row.get("probability_change_24h"))
    return best_name, best_prob, best_delta


def _date_settles_within_48h(dt: datetime | None, now_utc: datetime) -> bool:
    if dt is None:
        return False
    delta_s = (dt - now_utc).total_seconds()
    return 0.0 <= delta_s <= IMMINENT_SETTLEMENT_HOURS * 3600.0


def extract_card_rotation_state(item: Any, now: datetime) -> dict[str, Any]:
    """Safely extract key, grouping flag, leader state, and timing cues."""
    now_utc = _ensure_utc(now)
    now_pt_date = now_utc.astimezone(_PT_TZ).date()
    fallback = {
        "key": daily_rotation_card_key(item),
        "is_grouping": is_grouping_card(item),
        "leader_name": None,
        "leader_prob": None,
        "prob_change_24h": None,
        "settles_within_48h": False,
        "game_is_today": False,
    }
    if not isinstance(item, dict):
        return fallback
    data = item.get("data")
    if not isinstance(data, dict):
        return fallback

    kind = (item.get("type") or "").lower()
    leader_name: str | None = None
    leader_prob: float | None = None
    prob_change_24h: float | None = None
    settles_within_48h = False
    game_is_today = False

    try:
        if kind == "event":
            status = (data.get("status") or "").strip().lower()
            home_p = _to_unit_prob(data.get("home_win_probability"))
            away_p = _to_unit_prob(data.get("away_win_probability"))
            if home_p is not None or away_p is not None:
                if away_p is not None and (home_p is None or away_p > home_p):
                    leader_name = data.get("away_team") or data.get("away_team_name")
                    leader_prob = away_p
                else:
                    leader_name = data.get("home_team") or data.get("home_team_name")
                    leader_prob = home_p
            if status == "live":
                game_is_today = True
            commence = _parse_iso_utc(data.get("commence_time"))
            if commence is not None and commence.astimezone(_PT_TZ).date() == now_pt_date:
                game_is_today = True
        else:
            # Explicit grouping / futures / concept / tournament leader & deadlines
            leader_name, leader_prob, prob_change_24h = _pick_leading_outcome(
                data.get("top_outcomes") or data.get("outcomes")
            )
            if leader_name is None and data.get("leader"):
                leader_name = str(data.get("leader")).strip() or None
            if leader_prob is None:
                leader_prob = _to_unit_prob(data.get("leader_probability"))
            if prob_change_24h is None:
                prob_change_24h = _to_float(data.get("probability_change_24h"))

            for df in ("resolution_date", "close_time", "end_date", "start_date"):
                if _date_settles_within_48h(_parse_iso_utc(data.get(df)), now_utc):
                    settles_within_48h = True
                    break

            roundup_obj = data.get("roundup") if isinstance(data.get("roundup"), dict) else None
            machinery_card = (
                roundup_obj.get("machinery_card")
                if roundup_obj and isinstance(roundup_obj.get("machinery_card"), dict)
                else None
            )
            members = (
                data.get("items")
                or data.get("markets")
                or data.get("members")
                or data.get("rows")
                or (machinery_card.get("rows") if machinery_card else None)
            )
            if isinstance(members, Sequence) and not isinstance(members, (str, bytes)):
                best_m_name = leader_name
                best_m_prob = leader_prob
                best_m_delta = prob_change_24h
                for m in members:
                    if not isinstance(m, dict):
                        continue
                    m_data = m.get("data") if isinstance(m.get("data"), dict) else m
                    m_name, m_prob, m_delta = _pick_leading_outcome(
                        m_data.get("top_outcomes") or m_data.get("outcomes")
                    )
                    if m_prob is None:
                        m_prob = _to_unit_prob(
                            m_data.get("probability")
                            if m_data.get("probability") is not None
                            else (
                                m_data.get("current_probability")
                                if m_data.get("current_probability") is not None
                                else (
                                    m_data.get("leader_probability")
                                    if m_data.get("leader_probability") is not None
                                    else m_data.get("rendered_percent")
                                )
                            )
                        )
                        if m_name is None:
                            raw_m_name = (
                                m_data.get("leader")
                                or m_data.get("name")
                                or m_data.get("question")
                                or m_data.get("title")
                            )
                            m_name = str(raw_m_name).strip() if raw_m_name else None
                        if m_delta is None:
                            m_delta = _to_float(m_data.get("probability_change_24h"))
                    if m_prob is not None and (best_m_prob is None or m_prob > best_m_prob):
                        best_m_name = m_name
                        best_m_prob = m_prob
                        best_m_delta = m_delta

                    for df in ("resolution_date", "close_time", "end_date"):
                        if _date_settles_within_48h(_parse_iso_utc(m_data.get(df)), now_utc):
                            settles_within_48h = True
                    m_commence = _parse_iso_utc(m_data.get("commence_time"))
                    if (
                        m_commence is not None
                        and m_commence.astimezone(_PT_TZ).date() == now_pt_date
                    ) or (m_data.get("status") or "").strip().lower() == "live":
                        game_is_today = True

                leader_name = best_m_name
                leader_prob = best_m_prob
                prob_change_24h = best_m_delta
    except Exception:
        logger.debug("daily_rotation: failed extracting card state", exc_info=True)

    return {
        "key": fallback["key"],
        "is_grouping": fallback["is_grouping"],
        "leader_name": str(leader_name).strip() if leader_name else None,
        "leader_prob": leader_prob,
        "prob_change_24h": prob_change_24h,
        "settles_within_48h": settles_within_48h,
        "game_is_today": game_is_today,
    }


def build_daily_first_page_snapshot(
    items: Sequence[dict],
    *,
    now: datetime,
    page_size: int = DISCOVER_FIRST_PAGE_SIZE,
) -> dict[str, Any]:
    """Serialize today's served first page so tomorrow can rotate against it."""
    now_utc = _ensure_utc(now)
    pt_day = now_utc.astimezone(_PT_TZ).date().isoformat()
    cards: dict[str, dict[str, Any]] = {}
    first_key: str | None = None
    for idx, item in enumerate(items[:page_size]):
        state = extract_card_rotation_state(item, now_utc)
        key = state.get("key")
        if not key:
            continue
        if idx == 0:
            first_key = key
        cards[key] = {
            "rank": idx,
            "leader_name": state.get("leader_name"),
            "leader_prob": state.get("leader_prob"),
        }
    return {
        "version": 1,
        "day": pt_day,
        "first_key": first_key,
        "cards": cards,
    }


def card_changed_since_yesterday(state: dict[str, Any], yesterday_entry: dict[str, Any]) -> bool:
    """True when a yesterday first-page card qualifies to keep a seat today (Call 238)."""
    if state.get("settles_within_48h") or state.get("game_is_today"):
        return True

    cur_name = (state.get("leader_name") or "").strip().lower()
    prev_name = (yesterday_entry.get("leader_name") or "").strip().lower()
    if cur_name and prev_name and cur_name != prev_name:
        return True

    cur_prob = state.get("leader_prob")
    prev_prob = yesterday_entry.get("leader_prob")
    if cur_prob is not None and prev_prob is not None:
        if abs(float(cur_prob) - float(prev_prob)) + _PROB_EPSILON >= SIGNIFICANT_PROB_MOVE_THRESHOLD:
            return True
    elif state.get("prob_change_24h") is not None:
        delta = abs(float(state["prob_change_24h"]))
        if delta > 1.0 and delta <= 100.0:
            delta /= 100.0
        if delta + _PROB_EPSILON >= SIGNIFICANT_PROB_MOVE_THRESHOLD:
            return True

    return False


def apply_first_page_grouping_cap(
    items: list[dict],
    *,
    page_size: int = DISCOVER_FIRST_PAGE_SIZE,
    max_groupings: int = MAX_GROUPINGS_IN_FIRST_20,
) -> tuple[list[dict], dict[str, Any]]:
    """Enforce Call 239's <= ``max_groupings`` cap in the first page cleanly.

    Preserves ranked order when capping groupings if single-market cards exist
    beside them, and keeps groupings in place if no single-market cards remain
    so the first page never shrinks or empties.
    """
    if not items:
        return list(items), {"applied": False, "groupings_in_first_page": 0}

    target = min(page_size, len(items))
    selected_indices: list[int] = []
    selected_set: set[int] = set()
    groupings_used = 0
    item_is_grouping = [is_grouping_card(item) for item in items]

    for idx in range(len(items)):
        if len(selected_indices) >= target:
            break
        if item_is_grouping[idx] and groupings_used >= max_groupings:
            continue
        selected_indices.append(idx)
        selected_set.add(idx)
        if item_is_grouping[idx]:
            groupings_used += 1

    # Backfill remaining seats if fewer than `target` single-market cards exist.
    for idx in range(len(items)):
        if len(selected_indices) >= target:
            break
        if idx in selected_set:
            continue
        selected_indices.append(idx)
        selected_set.add(idx)
        if item_is_grouping[idx]:
            groupings_used += 1

    remainder_indices = [idx for idx in range(len(items)) if idx not in selected_set]
    capped = [items[idx] for idx in selected_indices] + [
        items[idx] for idx in remainder_indices
    ]
    return capped, {
        "applied": selected_indices != list(range(len(selected_indices))),
        "groupings_in_first_page": groupings_used,
    }


def apply_discover_daily_rotation(
    items: list[dict],
    *,
    now: datetime,
    yesterday_snapshot: dict[str, Any] | None,
    page_size: int = DISCOVER_FIRST_PAGE_SIZE,
    min_new_cards: int = MIN_NEW_CARDS_IN_FIRST_20,
    max_groupings: int = MAX_GROUPINGS_IN_FIRST_20,
) -> tuple[list[dict], dict[str, Any]]:
    """Reorder ``items`` to meet Call 238's daily rotation + Call 239 seat cap."""
    if not items:
        return list(items), {"applied": False, "reason": "empty_items"}
    yesterday_cards = (
        yesterday_snapshot.get("cards")
        if isinstance(yesterday_snapshot, dict)
        else None
    )
    if not isinstance(yesterday_cards, dict) or not yesterday_cards:
        capped, cap_meta = apply_first_page_grouping_cap(
            items, page_size=page_size, max_groupings=max_groupings
        )
        return capped, {
            "applied": False,
            "reason": "no_yesterday_snapshot",
            "grouping_cap_applied": cap_meta["applied"],
            "groupings_in_first_page": cap_meta["groupings_in_first_page"],
        }

    now_utc = _ensure_utc(now)
    target = min(page_size, len(items))
    yesterday_first_key = yesterday_snapshot.get("first_key")

    states: list[dict[str, Any]] = []
    classifications: list[str] = []  # "fresh" | "changed" | "unchanged"
    fresh_count = 0
    for item in items:
        state = extract_card_rotation_state(item, now_utc)
        states.append(state)
        key = state.get("key")
        prev = yesterday_cards.get(key) if key else None
        if isinstance(prev, dict):
            if card_changed_since_yesterday(state, prev):
                classifications.append("changed")
            else:
                classifications.append("unchanged")
        else:
            classifications.append("fresh")
            fresh_count += 1

    min_new_target = min(target, min_new_cards, fresh_count)
    max_carryovers = max(0, target - min_new_target)

    selected_indices: list[int] = []
    selected_set: set[int] = set()
    carryovers_used = 0
    groupings_used = 0
    fresh_used = 0

    def _can_take(idx: int, *, respect_grouping_cap: bool, allow_unchanged: bool) -> bool:
        if idx in selected_set or len(selected_indices) >= target:
            return False
        cls = classifications[idx]
        if cls == "unchanged" and not allow_unchanged:
            return False
        if respect_grouping_cap and states[idx]["is_grouping"] and groupings_used >= max_groupings:
            return False
        if cls == "changed" and carryovers_used >= max_carryovers:
            return False
        return True

    def _take(idx: int) -> None:
        nonlocal carryovers_used, groupings_used, fresh_used
        selected_indices.append(idx)
        selected_set.add(idx)
        if classifications[idx] == "fresh":
            fresh_used += 1
        elif classifications[idx] == "changed":
            carryovers_used += 1
        if states[idx]["is_grouping"]:
            groupings_used += 1

    # Pass 1: natural ranked order over fresh + changed carryovers within caps.
    for idx in range(len(items)):
        if len(selected_indices) >= target:
            break
        if _can_take(idx, respect_grouping_cap=True, allow_unchanged=False):
            _take(idx)

    # Pass 2: fill any remaining first-page slots cleanly without shrinking.
    for cls_filter, respect_cap in (
        (("fresh",), True),
        (("changed",), True),
        (("unchanged",), True),
        (("fresh", "changed"), False),
        (("unchanged",), False),
    ):
        if len(selected_indices) >= target:
            break
        for idx in range(len(items)):
            if len(selected_indices) >= target:
                break
            if idx in selected_set or classifications[idx] not in cls_filter:
                continue
            if respect_cap and states[idx]["is_grouping"] and groupings_used >= max_groupings:
                continue
            selected_indices.append(idx)
            selected_set.add(idx)
            if classifications[idx] == "fresh":
                fresh_used += 1
            elif classifications[idx] == "changed":
                carryovers_used += 1
            if states[idx]["is_grouping"]:
                groupings_used += 1

    # Rule 3: #1 never repeats two days running when an alternative exists.
    first_card_rotated = False
    if (
        len(selected_indices) >= 2
        and yesterday_first_key
        and states[selected_indices[0]]["key"] == yesterday_first_key
    ):
        for pos in range(1, len(selected_indices)):
            cand_idx = selected_indices[pos]
            if states[cand_idx]["key"] != yesterday_first_key:
                selected_indices.pop(pos)
                selected_indices.insert(0, cand_idx)
                first_card_rotated = True
                break

    remainder_indices = [idx for idx in range(len(items)) if idx not in selected_set]
    rotated = [items[idx] for idx in selected_indices] + [items[idx] for idx in remainder_indices]

    return rotated, {
        "applied": True,
        "new_in_first_20": fresh_used,
        "carryovers_in_first_20": sum(
            1 for idx in selected_indices if classifications[idx] != "fresh"
        ),
        "groupings_in_first_20": groupings_used,
        "first_card_rotated": first_card_rotated,
    }
