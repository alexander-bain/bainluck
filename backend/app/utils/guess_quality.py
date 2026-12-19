"""Pure Layer 1 & Layer 3 /guess game quality aggregation (#14495).

Privacy invariant: strictly aggregate per-day and per-card metrics only.
Never outputs nicknames, group codes, emails, user IDs, raw answers, or any
individual player's score.
"""

from __future__ import annotations

import json
import statistics
from datetime import date, datetime, timedelta
from typing import Any, Mapping, Optional, Sequence

from app.utils.guess_daily import (
    DUO_BASE,
    extract_edition_writer_meta,
    full_guess,
    is_tap,
    is_valid_guess,
)
from app.utils.guess_daily_writer import is_our_card_design
from app.utils.owner_card_ratings import (
    OWNER_CARD_RATINGS_PATH,
    load_owner_card_ratings_rows,
    summarize_owner_card_grades,
)


def _row_field(row: Any, key: str, default: Any = None) -> Any:
    if isinstance(row, Mapping):
        return row.get(key, default)
    return getattr(row, key, default)


def _is_int(val: Any) -> bool:
    return isinstance(val, int) and not isinstance(val, bool)


def _share(num: int, den: int) -> Optional[float]:
    return round(num / den, 4) if den > 0 else None


def _normalize_rejections(raw: Any) -> dict[str, int]:
    """Return sorted ``{reason: positive_count}`` from stored ``writer_metrics['rejections']``."""
    if not isinstance(raw, Mapping):
        return {}
    counts: dict[str, int] = {}
    for k, v in raw.items():
        if not isinstance(k, str):
            continue
        reason = k.strip()
        if not reason:
            continue
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            continue
        n = int(v)
        if n > 0:
            counts[reason] = counts.get(reason, 0) + n
    return dict(sorted(counts.items(), key=lambda kv: (-kv[1], kv[0])))


def _has_tap_answer(card: Mapping[str, Any]) -> bool:
    kind = card.get("kind")
    if kind == "side":
        return _is_int(card.get("answer"))
    if kind == "four":
        opts = card.get("options")
        return isinstance(opts, Sequence) and not isinstance(opts, (str, bytes)) and card.get("answer") in opts
    if kind in ("versus", "leader"):
        opts = card.get("options")
        return (
            isinstance(opts, Sequence)
            and not isinstance(opts, (str, bytes))
            and len(opts) > 0
            and all(isinstance(o, Mapping) and _is_int(o.get("percent")) for o in opts)
        )
    return False


def _step_for_frozen_index(idx: int, per_round: int) -> str:
    if idx < per_round:
        return "easy"
    if idx < per_round * 2:
        return "medium"
    return "hard"


def _compute_restatement_from_cards(cards: Sequence[tuple[str, Mapping[str, Any]]]) -> tuple[Optional[float], int, int]:
    if not cards:
        return None, 0, 0
    ours = sum(1 for _, c in cards if is_our_card_design(c))
    total = len(cards)
    return round((total - ours) / total, 4), ours, total


def _extract_cards_with_steps(pack_json: Optional[Mapping[str, Any]]) -> tuple[str, list[tuple[str, Mapping[str, Any]]]]:
    if not isinstance(pack_json, Mapping):
        return "missing", []
    if pack_json.get("status") == "draft":
        draft_entry = pack_json.get("draft_day_entry")
        cards_out: list[tuple[str, Mapping[str, Any]]] = []
        if isinstance(draft_entry, Mapping):
            step_cards = draft_entry.get("step_cards")
            if isinstance(step_cards, Mapping):
                for step_key in ("easy", "medium", "hard"):
                    for c in step_cards.get(step_key) or ():
                        if isinstance(c, Mapping):
                            cards_out.append((step_key, c))
        return "draft", cards_out

    per_round = int(pack_json.get("perRound") or 5)
    raw_cards = pack_json.get("cards") or ()
    cards_out = [
        (_step_for_frozen_index(idx, per_round), c)
        for idx, c in enumerate(raw_cards)
        if isinstance(c, Mapping)
    ]
    return "frozen", cards_out


def _infer_writer_version(
    writer_metrics: Mapping[str, Any],
    *,
    draft_used: bool,
    fallback_used: bool,
    status: str,
) -> str:
    explicit = writer_metrics.get("writer_version")
    if isinstance(explicit, str) and explicit.strip():
        return explicit.strip()
    if "second_look_calls" in writer_metrics:
        return "v1-sonnet+second-look"
    if draft_used or writer_metrics:
        return "v1-sonnet"
    if fallback_used:
        return "bank-fallback"
    if status == "frozen":
        return "scheduled"
    return "unknown"


def build_guess_quality_table(
    editions: Sequence[Any],
    entries: Sequence[Any],
    *,
    end_day: date,
    days: int = 14,
    card_ratings: Sequence[Any] = (),
    owner_ratings_by_day: Optional[Mapping[date, int]] = None,
    owner_card_ratings_rows: Optional[Sequence[Mapping[str, Any]]] = None,
    owner_card_ratings_path: Optional[Any] = None,
) -> dict[str, Any]:
    """Build one-row-per-day Layer 1 + Layer 3 quality rows newest-first (#14495)."""
    safe_days = max(1, min(90, int(days)))
    start_day = end_day - timedelta(days=safe_days - 1)
    max_draft_day = end_day + timedelta(days=1)

    editions_by_day: dict[date, Any] = {}
    for ed in editions:
        d = _row_field(ed, "day_pt", None)
        if isinstance(d, date) and start_day <= d <= max_draft_day:
            editions_by_day[d] = ed

    entries_by_day: dict[date, list[Any]] = {}
    boards_by_day: dict[date, dict[str, int]] = {}
    pairs_by_day: dict[date, set[tuple[str, str]]] = {}
    for row in entries:
        if _row_field(row, "hidden_at", None) is not None:
            continue
        d = _row_field(row, "day_pt", None)
        if not isinstance(d, date) or d < start_day or d > max_draft_day:
            continue
        entries_by_day.setdefault(d, []).append(row)
        gc = str(_row_field(row, "group_code", "") or "")
        if gc:
            boards = boards_by_day.setdefault(d, {})
            boards[gc] = boards.get(gc, 0) + 1
            nl = str(_row_field(row, "nickname_lower", "") or "").strip().lower()
            if nl:
                pairs_by_day.setdefault(d, set()).add((gc, nl))

    ratings_by_day_card: dict[date, dict[str, dict[str, int]]] = {}
    for r_row in card_ratings:
        d = _row_field(r_row, "day_pt", None)
        cid = str(_row_field(r_row, "card_id", "") or "").strip()
        if not isinstance(d, date) or not cid or d < start_day or d > max_draft_day:
            continue
        ratings_by_day_card.setdefault(d, {})[cid] = {
            "card_up": max(0, int(_row_field(r_row, "card_up", 0) or 0)),
            "card_down": max(0, int(_row_field(r_row, "card_down", 0) or 0)),
            "roast_no": max(0, int(_row_field(r_row, "roast_no", 0) or 0)),
            "roast_okay": max(0, int(_row_field(r_row, "roast_okay", 0) or 0)),
            "roast_good": max(0, int(_row_field(r_row, "roast_good", 0) or 0)),
            "roast_funny": max(0, int(_row_field(r_row, "roast_funny", 0) or 0)),
            "roast_too_good": max(0, int(_row_field(r_row, "roast_too_good", 0) or 0)),
            "down_unknown_subject": max(0, int(_row_field(r_row, "down_unknown_subject", 0) or 0)),
            "down_too_hard": max(0, int(_row_field(r_row, "down_too_hard", 0) or 0)),
            "down_too_obvious": max(0, int(_row_field(r_row, "down_too_obvious", 0) or 0)),
            "down_confusing": max(0, int(_row_field(r_row, "down_confusing", 0) or 0)),
            "down_not_interesting": max(0, int(_row_field(r_row, "down_not_interesting", 0) or 0)),
        }

    candidate_days = {
        d
        for d in (
            set(editions_by_day.keys())
            | {d for d in entries_by_day if d <= end_day}
            | {d for d in ratings_by_day_card if d <= end_day}
        )
        if start_day <= d <= max_draft_day
    }
    ordered_days = sorted(candidate_days, reverse=True)

    rows: list[dict[str, Any]] = []
    agg_finished = 0
    agg_writer_days = 0
    agg_fallback_days = 0
    agg_tap_correct = 0
    agg_tap_total = 0
    agg_within10 = 0
    agg_slider_total = 0
    agg_card_up = 0
    agg_card_down = 0
    agg_down_unknown_subject = 0
    agg_down_too_hard = 0
    agg_down_too_obvious = 0
    agg_down_confusing = 0
    agg_down_not_interesting = 0
    agg_roast_no = 0
    agg_roast_okay = 0
    agg_roast_good = 0
    agg_roast_funny = 0
    agg_roast_too_good = 0
    agg_owner_ratings = 0
    agg_rejections_total = 0
    agg_rejections: dict[str, int] = {}

    for d in ordered_days:
        ed = editions_by_day.get(d)
        pack = _row_field(ed, "pack_json", None) if ed is not None else None
        meta = extract_edition_writer_meta(ed) if ed is not None else {}
        status, stepped_cards = _extract_cards_with_steps(pack)

        if status == "draft" and isinstance(pack, Mapping):
            raw_wm = pack.get("writer_metrics")
            if not isinstance(raw_wm, Mapping):
                raw_wm = meta.get("writer_metrics")
        else:
            raw_wm = meta.get("writer_metrics")
            if not isinstance(raw_wm, Mapping) and isinstance(pack, Mapping):
                raw_wm = pack.get("writer_metrics")
        writer_metrics: Mapping[str, Any] = raw_wm if isinstance(raw_wm, Mapping) else {}

        fallback_used = bool(meta.get("fallback_used"))
        fallback_reason = meta.get("fallback_reason")
        draft_failed_reason: Optional[str] = None
        if status == "draft" and isinstance(pack, Mapping) and not isinstance(pack.get("draft_day_entry"), Mapping):
            raw_fail = pack.get("writer_failure_reason") or meta.get("writer_failure_reason")
            if isinstance(raw_fail, str) and raw_fail.strip():
                draft_failed_reason = f"writer_failed:{raw_fail.strip()}"
            draft_used = False
        else:
            draft_used = bool(meta.get("draft_used")) or status == "draft"
        if not fallback_reason and draft_failed_reason:
            fallback_reason = draft_failed_reason

        if fallback_used:
            source_kind = "bank_fallback"
            agg_fallback_days += 1
        elif draft_used or (writer_metrics and not draft_failed_reason):
            source_kind = "writer"
            agg_writer_days += 1
        elif status == "frozen":
            source_kind = "scheduled"
        else:
            source_kind = "missing"

        writer_version = _infer_writer_version(
            writer_metrics,
            draft_used=draft_used,
            fallback_used=fallback_used,
            status=status,
        )

        comp_share, comp_ours, comp_total = _compute_restatement_from_cards(stepped_cards)
        wm_share = writer_metrics.get("plain_restatement_share")
        plain_restatement_share = (
            round(float(wm_share), 4)
            if isinstance(wm_share, (int, float))
            else comp_share
        )
        our_cards_count = (
            int(writer_metrics["our_cards_count"])
            if _is_int(writer_metrics.get("our_cards_count"))
            else comp_ours
        )
        cards_written = (
            int(writer_metrics["cards_written"])
            if _is_int(writer_metrics.get("cards_written"))
            else comp_total
        )
        rejections = _normalize_rejections(writer_metrics.get("rejections"))
        rejections_total = sum(rejections.values())
        for reason_key, reason_count in rejections.items():
            agg_rejections[reason_key] = agg_rejections.get(reason_key, 0) + reason_count
        agg_rejections_total += rejections_total

        layer1 = {
            "cards_written": cards_written,
            "spares_written": int(writer_metrics.get("spares_written") or 0),
            "our_cards_count": our_cards_count,
            "plain_restatement_share": plain_restatement_share,
            "llm_calls": int(writer_metrics.get("llm_calls") or 0),
            "second_look_calls": int(writer_metrics.get("second_look_calls") or 0),
            "second_look_refused": int(writer_metrics.get("second_look_refused") or 0),
            "second_look_errors": int(writer_metrics.get("second_look_errors") or 0),
            "rejections_total": rejections_total,
            "rejections": rejections,
            "fallback_used": fallback_used,
            "fallback_reason": str(fallback_reason) if fallback_reason else None,
            "estimated_cost_usd": writer_metrics.get("estimated_cost_usd"),
        }

        day_entries = entries_by_day.get(d, [])
        board_counts = boards_by_day.get(d, {})
        day_ratings = ratings_by_day_card.get(d, {})

        total_times: list[int] = []
        per_card_stats: list[dict[str, Any]] = []
        day_tap_correct = 0
        day_tap_total = 0
        day_within10 = 0
        day_slider_total = 0

        for idx, (step_key, card) in enumerate(stepped_cards):
            cid = str(card.get("id") or f"card_{idx}")
            kind = str(card.get("kind") or "unknown")
            topic = str(card.get("topic") or "unknown")
            prompt = str(card.get("short") or card.get("prompt") or "")[:120]

            responses = 0
            c_tap_correct = 0
            c_tap_total = 0
            c_within10 = 0
            c_slider_total = 0

            if status == "frozen":
                for row in day_entries:
                    answers = _row_field(row, "answers", None)
                    if (
                        not isinstance(answers, Sequence)
                        or isinstance(answers, (str, bytes))
                        or idx >= len(answers)
                    ):
                        continue
                    guess_val = answers[idx]
                    if not is_valid_guess(card, guess_val):
                        continue
                    responses += 1
                    if is_tap(card) and _has_tap_answer(card):
                        c_tap_total += 1
                        if guess_val == full_guess(card):
                            c_tap_correct += 1
                    elif kind == "chance" and _is_int(card.get("answer")):
                        c_slider_total += 1
                        if abs(int(guess_val) - int(card["answer"])) <= 10:
                            c_within10 += 1
                    elif kind == "duo":
                        parts = card.get("parts")
                        if (
                            isinstance(parts, Sequence)
                            and not isinstance(parts, (str, bytes))
                            and len(parts) >= 2
                            and isinstance(parts[0], Mapping)
                            and isinstance(parts[1], Mapping)
                            and _is_int(parts[0].get("answer"))
                            and _is_int(parts[1].get("answer"))
                        ):
                            a, b = divmod(int(guess_val), DUO_BASE)
                            c_slider_total += 2
                            if abs(a - int(parts[0]["answer"])) <= 10:
                                c_within10 += 1
                            if abs(b - int(parts[1]["answer"])) <= 10:
                                c_within10 += 1

            day_tap_correct += c_tap_correct
            day_tap_total += c_tap_total
            day_within10 += c_within10
            day_slider_total += c_slider_total

            c_ratings = day_ratings.get(cid, {})
            c_roast_no = int(c_ratings.get("roast_no", 0))
            c_roast_okay = int(c_ratings.get("roast_okay", 0))
            c_roast_good = int(c_ratings.get("roast_good", 0))
            c_roast_funny = int(c_ratings.get("roast_funny", 0))
            c_roast_too_good = int(c_ratings.get("roast_too_good", 0))
            c_roast_good_plus = c_roast_good + c_roast_funny + c_roast_too_good
            c_roast_total = c_roast_no + c_roast_okay + c_roast_good_plus
            per_card_stats.append(
                {
                    "card_id": cid,
                    "step": step_key,
                    "kind": kind,
                    "topic": topic,
                    "prompt": prompt,
                    "responses": responses,
                    "correct_share": _share(c_tap_correct, c_tap_total),
                    "within_10_share": _share(c_within10, c_slider_total),
                    "card_up": int(c_ratings.get("card_up", 0)),
                    "card_down": int(c_ratings.get("card_down", 0)),
                    "down_unknown_subject": int(c_ratings.get("down_unknown_subject", 0)),
                    "down_too_hard": int(c_ratings.get("down_too_hard", 0)),
                    "down_too_obvious": int(c_ratings.get("down_too_obvious", 0)),
                    "down_confusing": int(c_ratings.get("down_confusing", 0)),
                    "down_not_interesting": int(c_ratings.get("down_not_interesting", 0)),
                    "roast_no": c_roast_no,
                    "roast_okay": c_roast_okay,
                    "roast_good": c_roast_good,
                    "roast_funny": c_roast_funny,
                    "roast_too_good": c_roast_too_good,
                    "roast_good_plus": c_roast_good_plus,
                    "roast_total": c_roast_total,
                    "roast_good_plus_share": _share(c_roast_good_plus, c_roast_total),
                }
            )

        for row in day_entries:
            step_times = _row_field(row, "step_times", None)
            if isinstance(step_times, Sequence) and not isinstance(step_times, (str, bytes)):
                valid_times = [int(t) for t in step_times if _is_int(t) and int(t) >= 0]
                if valid_times and len(valid_times) == len(step_times):
                    total_times.append(sum(valid_times))

        day_card_up = sum(c["card_up"] for c in day_ratings.values())
        day_card_down = sum(c["card_down"] for c in day_ratings.values())
        day_down_unknown_subject = sum(c["down_unknown_subject"] for c in day_ratings.values())
        day_down_too_hard = sum(c["down_too_hard"] for c in day_ratings.values())
        day_down_too_obvious = sum(c["down_too_obvious"] for c in day_ratings.values())
        day_down_confusing = sum(c["down_confusing"] for c in day_ratings.values())
        day_down_not_interesting = sum(c["down_not_interesting"] for c in day_ratings.values())
        day_roast_no = sum(c["roast_no"] for c in day_ratings.values())
        day_roast_okay = sum(c["roast_okay"] for c in day_ratings.values())
        day_roast_good = sum(c["roast_good"] for c in day_ratings.values())
        day_roast_funny = sum(c["roast_funny"] for c in day_ratings.values())
        day_roast_too_good = sum(c["roast_too_good"] for c in day_ratings.values())
        day_roast_good_plus = day_roast_good + day_roast_funny + day_roast_too_good
        day_roast_total = day_roast_no + day_roast_okay + day_roast_good_plus
        day_owner_ratings = max(0, int((owner_ratings_by_day or {}).get(d, 0) or 0))

        cur_pairs = pairs_by_day.get(d, set())
        next_pairs = pairs_by_day.get(d + timedelta(days=1), set())
        next_day_floor = _share(len(cur_pairs & next_pairs), len(cur_pairs))

        agg_finished += len(day_entries)
        agg_tap_correct += day_tap_correct
        agg_tap_total += day_tap_total
        agg_within10 += day_within10
        agg_slider_total += day_slider_total
        agg_card_up += day_card_up
        agg_card_down += day_card_down
        agg_down_unknown_subject += day_down_unknown_subject
        agg_down_too_hard += day_down_too_hard
        agg_down_too_obvious += day_down_too_obvious
        agg_down_confusing += day_down_confusing
        agg_down_not_interesting += day_down_not_interesting
        agg_roast_no += day_roast_no
        agg_roast_okay += day_roast_okay
        agg_roast_good += day_roast_good
        agg_roast_funny += day_roast_funny
        agg_roast_too_good += day_roast_too_good
        agg_owner_ratings += day_owner_ratings

        rows.append(
            {
                "day": d.isoformat(),
                "status": status,
                "source_kind": source_kind,
                "writer_version": writer_version,
                "layer1": layer1,
                "layer2": {
                    "judge_score": None,
                    "status": "pending_gold_set",
                    "note": "Waiting on 5 mornings of owner ratings",
                },
                "layer3": {
                    "finished_games": len(day_entries),
                    "total_boards": len(board_counts),
                    "boards_with_two_or_more": sum(1 for c in board_counts.values() if c >= 2),
                    "finish_rate": None,
                    "finish_rate_note": "Starts count begins once daily start telemetry is enabled",
                    "avg_correct_share": _share(day_tap_correct, day_tap_total),
                    "slider_within_10_share": _share(day_within10, day_slider_total),
                    "median_total_seconds": (
                        round(float(statistics.median(total_times)), 1) if total_times else None
                    ),
                    "next_day_return_floor_share": next_day_floor,
                    "card_up": day_card_up,
                    "card_down": day_card_down,
                    "card_up_share": _share(day_card_up, day_card_up + day_card_down),
                    "down_unknown_subject": day_down_unknown_subject,
                    "down_too_hard": day_down_too_hard,
                    "down_too_obvious": day_down_too_obvious,
                    "down_confusing": day_down_confusing,
                    "down_not_interesting": day_down_not_interesting,
                    "roast_no": day_roast_no,
                    "roast_okay": day_roast_okay,
                    "roast_good": day_roast_good,
                    "roast_funny": day_roast_funny,
                    "roast_too_good": day_roast_too_good,
                    "roast_good_plus": day_roast_good_plus,
                    "roast_total": day_roast_total,
                    "roast_good_plus_share": _share(day_roast_good_plus, day_roast_total),
                    "owner_ratings_count": day_owner_ratings,
                    "per_card": per_card_stats,
                },
            }
        )

    agg_roast_good_plus = agg_roast_good + agg_roast_funny + agg_roast_too_good
    agg_roast_total = agg_roast_no + agg_roast_okay + agg_roast_good_plus

    grade_rows = (
        owner_card_ratings_rows
        if owner_card_ratings_rows is not None
        else load_owner_card_ratings_rows(
            owner_card_ratings_path or OWNER_CARD_RATINGS_PATH
        )
    )
    owner_grades = summarize_owner_card_grades(grade_rows)

    return {
        "window_days": safe_days,
        "start_day": start_day.isoformat(),
        "end_day": end_day.isoformat(),
        "summary": {
            "days_shown": len(rows),
            "writer_days": agg_writer_days,
            "fallback_days": agg_fallback_days,
            "finished_games": agg_finished,
            "avg_correct_share": _share(agg_tap_correct, agg_tap_total),
            "slider_within_10_share": _share(agg_within10, agg_slider_total),
            "card_up": agg_card_up,
            "card_down": agg_card_down,
            "card_up_share": _share(agg_card_up, agg_card_up + agg_card_down),
            "owner_grades": owner_grades,
            "down_unknown_subject": agg_down_unknown_subject,
            "down_too_hard": agg_down_too_hard,
            "down_too_obvious": agg_down_too_obvious,
            "down_confusing": agg_down_confusing,
            "down_not_interesting": agg_down_not_interesting,
            "roast_no": agg_roast_no,
            "roast_okay": agg_roast_okay,
            "roast_good": agg_roast_good,
            "roast_funny": agg_roast_funny,
            "roast_too_good": agg_roast_too_good,
            "roast_good_plus": agg_roast_good_plus,
            "roast_total": agg_roast_total,
            "roast_good_plus_share": _share(agg_roast_good_plus, agg_roast_total),
            "owner_ratings_total": agg_owner_ratings,
            "rejections_total": agg_rejections_total,
            "rejections": dict(sorted(agg_rejections.items(), key=lambda kv: (-kv[1], kv[0]))),
        },
        "rows": rows,
    }


def _parse_rodeo_tags(raw: Any) -> dict[str, Any]:
    """Decode GuessRodeoCard.tags from either Mapping or raw JSON string."""
    if isinstance(raw, Mapping):
        return dict(raw)
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, Mapping):
                return dict(parsed)
        except ValueError:
            return {}
    return {}


def _coerce_rodeo_card_id(raw_id: Any) -> Optional[int]:
    """Extract integer card id from either int or 'srv-<id>' string."""
    if isinstance(raw_id, int) and not isinstance(raw_id, bool):
        return int(raw_id) if raw_id > 0 else None
    text_val = str(raw_id or "").strip()
    if text_val.startswith("srv-"):
        text_val = text_val[4:]
    if text_val.isdigit():
        parsed = int(text_val)
        return parsed if parsed > 0 else None
    return None


def _coerce_rating_day(raw_day: Any) -> Optional[date]:
    if isinstance(raw_day, datetime):
        return raw_day.date()
    if isinstance(raw_day, date):
        return raw_day
    if isinstance(raw_day, str) and raw_day.strip():
        try:
            return date.fromisoformat(raw_day.strip()[:10])
        except ValueError:
            return None
    return None


def build_rodeo_bank_quality_summary(
    cards: Sequence[Any],
    rodeo_ratings: Sequence[Any],
) -> dict[str, Any]:
    """Summarize Rodeo bank cards by source, thumbs-up/down, retired ids, and weekly machine share.

    Call 308 (#14919) & Call 309 (#15141): returns counts, topics, archetypes,
    sources, weekly buckets, and retired srv-<id> identifiers only — never card wording.
    """
    cards_by_id: dict[int, dict[str, Any]] = {}
    active_by_source: dict[str, int] = {}
    active_by_topic: dict[str, int] = {}
    active_by_topic_and_source: dict[str, dict[str, int]] = {}
    active_total = 0

    for row in cards:
        cid = _coerce_rodeo_card_id(_row_field(row, "id", None))
        if cid is None:
            continue
        tags = _parse_rodeo_tags(_row_field(row, "tags", None))
        source = str(tags.get("source") or "").strip() or "machine"
        topic = str(_row_field(row, "topic", "") or "").strip() or "unknown"
        archetype = str(tags.get("archetype") or "").strip() or "unspecified"
        active = bool(_row_field(row, "active", False))
        cards_by_id[cid] = {
            "id": cid,
            "card_id": f"srv-{cid}",
            "source": source,
            "topic": topic,
            "archetype": archetype,
            "active": active,
        }
        if active:
            active_total += 1
            active_by_source[source] = active_by_source.get(source, 0) + 1
            active_by_topic[topic] = active_by_topic.get(topic, 0) + 1
            t_sources = active_by_topic_and_source.setdefault(topic, {})
            t_sources[source] = t_sources.get(source, 0) + 1

    totals_by_cid: dict[int, dict[str, int]] = {}
    ratings_by_source_acc: dict[str, dict[str, Any]] = {}
    machine_weekly_acc: dict[date, dict[str, int]] = {}
    topic_archetype_acc: dict[tuple[str, str], dict[str, int]] = {}

    def _empty_rating_acc() -> dict[str, Any]:
        return {
            "card_ids": set(),
            "card_up": 0,
            "card_down": 0,
            "down_unknown_subject": 0,
            "down_too_hard": 0,
            "down_too_obvious": 0,
            "down_confusing": 0,
            "down_not_interesting": 0,
        }

    for r_row in rodeo_ratings:
        cid = _coerce_rodeo_card_id(_row_field(r_row, "card_id", None))
        if cid is None:
            continue
        meta = cards_by_id.get(cid)
        source = meta["source"] if meta is not None else "unknown"
        topic = meta["topic"] if meta is not None else "unknown"
        archetype = meta["archetype"] if meta is not None else "unspecified"

        c_up = max(0, int(_row_field(r_row, "card_up", 0) or 0))
        c_down = max(0, int(_row_field(r_row, "card_down", 0) or 0))
        d_unknown = max(0, int(_row_field(r_row, "down_unknown_subject", 0) or 0))
        d_hard = max(0, int(_row_field(r_row, "down_too_hard", 0) or 0))
        d_obvious = max(0, int(_row_field(r_row, "down_too_obvious", 0) or 0))
        d_confusing = max(0, int(_row_field(r_row, "down_confusing", 0) or 0))
        d_boring = max(0, int(_row_field(r_row, "down_not_interesting", 0) or 0))

        c_tot = totals_by_cid.setdefault(cid, {"card_up": 0, "card_down": 0})
        c_tot["card_up"] += c_up
        c_tot["card_down"] += c_down

        s_acc = ratings_by_source_acc.setdefault(source, _empty_rating_acc())
        if c_up > 0 or c_down > 0:
            s_acc["card_ids"].add(cid)
        s_acc["card_up"] += c_up
        s_acc["card_down"] += c_down
        s_acc["down_unknown_subject"] += d_unknown
        s_acc["down_too_hard"] += d_hard
        s_acc["down_too_obvious"] += d_obvious
        s_acc["down_confusing"] += d_confusing
        s_acc["down_not_interesting"] += d_boring

        if meta is not None and (c_up > 0 or c_down > 0):
            ta_acc = topic_archetype_acc.setdefault(
                (topic, archetype),
                {
                    "card_up": 0,
                    "card_down": 0,
                    "down_unknown_subject": 0,
                    "down_too_hard": 0,
                    "down_too_obvious": 0,
                    "down_confusing": 0,
                    "down_not_interesting": 0,
                },
            )
            ta_acc["card_up"] += c_up
            ta_acc["card_down"] += c_down
            ta_acc["down_unknown_subject"] += d_unknown
            ta_acc["down_too_hard"] += d_hard
            ta_acc["down_too_obvious"] += d_obvious
            ta_acc["down_confusing"] += d_confusing
            ta_acc["down_not_interesting"] += d_boring

        if source not in ("daily_stock", "unknown") and (c_up > 0 or c_down > 0):
            r_day = _coerce_rating_day(_row_field(r_row, "day_pt", None))
            if r_day is not None:
                week_start = r_day - timedelta(days=r_day.weekday())
                w_acc = machine_weekly_acc.setdefault(week_start, {"card_up": 0, "card_down": 0})
                w_acc["card_up"] += c_up
                w_acc["card_down"] += c_down

    ratings_by_source: dict[str, dict[str, Any]] = {}
    for source in sorted(set(active_by_source.keys()) | set(ratings_by_source_acc.keys())):
        acc = ratings_by_source_acc.get(source, _empty_rating_acc())
        total_votes = acc["card_up"] + acc["card_down"]
        ratings_by_source[source] = {
            "active_cards": active_by_source.get(source, 0),
            "rated_cards": len(acc["card_ids"]),
            "card_up": acc["card_up"],
            "card_down": acc["card_down"],
            "ratings": total_votes,
            "card_up_share": _share(acc["card_up"], total_votes),
            "down_unknown_subject": acc["down_unknown_subject"],
            "down_too_hard": acc["down_too_hard"],
            "down_too_obvious": acc["down_too_obvious"],
            "down_confusing": acc["down_confusing"],
            "down_not_interesting": acc["down_not_interesting"],
        }

    retired_cards: list[dict[str, Any]] = []
    for cid in sorted(totals_by_cid.keys()):
        meta = cards_by_id.get(cid)
        if meta is None or meta["source"] == "daily_stock":
            continue
        tot = totals_by_cid[cid]
        if tot["card_down"] > tot["card_up"]:
            retired_cards.append(
                {
                    "card_id": meta["card_id"],
                    "source": meta["source"],
                    "topic": meta["topic"],
                    "active": meta["active"],
                    "card_up": tot["card_up"],
                    "card_down": tot["card_down"],
                }
            )

    machine_weekly_rows: list[dict[str, Any]] = []
    machine_up_total = 0
    machine_down_total = 0
    for week_start in sorted(machine_weekly_acc.keys(), reverse=True):
        w_acc = machine_weekly_acc[week_start]
        w_up = w_acc["card_up"]
        w_down = w_acc["card_down"]
        w_total = w_up + w_down
        machine_up_total += w_up
        machine_down_total += w_down
        share = _share(w_up, w_total)
        machine_weekly_rows.append(
            {
                "week_start": week_start.isoformat(),
                "card_up": w_up,
                "card_down": w_down,
                "ratings": w_total,
                "thumbs_up_share": share,
                "meets_90pct_bar": (share >= 0.9) if share is not None else None,
            }
        )

    machine_total_votes = machine_up_total + machine_down_total
    ratings_by_topic_and_archetype = [
        {
            "topic": topic,
            "archetype": archetype,
            **counts,
            "ratings": counts["card_up"] + counts["card_down"],
            "card_up_share": _share(counts["card_up"], counts["card_up"] + counts["card_down"]),
        }
        for (topic, archetype), counts in sorted(
            topic_archetype_acc.items(),
            key=lambda kv: (kv[0][0], -(kv[1]["card_down"] - kv[1]["card_up"]), kv[0][1]),
        )
    ]

    return {
        "active_total": active_total,
        "active_by_source": dict(sorted(active_by_source.items())),
        "active_by_topic": dict(sorted(active_by_topic.items())),
        "active_by_topic_and_source": {
            topic: dict(sorted(src_counts.items()))
            for topic, src_counts in sorted(active_by_topic_and_source.items())
        },
        "ratings_by_source": ratings_by_source,
        "retired_cards_count": len(retired_cards),
        "retired_card_ids": [c["card_id"] for c in retired_cards],
        "retired_cards": retired_cards,
        "machine_all_time": {
            "card_up": machine_up_total,
            "card_down": machine_down_total,
            "ratings": machine_total_votes,
            "thumbs_up_share": _share(machine_up_total, machine_total_votes),
        },
        "machine_weekly_thumbs_up": machine_weekly_rows,
        "ratings_by_topic_and_archetype": ratings_by_topic_and_archetype,
    }
