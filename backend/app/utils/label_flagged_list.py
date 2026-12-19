"""Daily helper Drop & Fix worklist and resolved-flag helper banner (#14562 Item 3).

Pure module (zero DB or FastAPI imports): turns helper ``drop`` / ``fix``
answers on real daily Discover cards into a deduplicated per-day worklist for
the owner and GitHub issue body text, and counts previously flagged cards that
were updated or removed on the latest Discover slate.
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any, Iterable, Mapping
from zoneinfo import ZoneInfo

from app.utils.daily_label_set import (
    feed_candidate_to_triage_card,
    item_matches_allowed_categories,
)
from app.utils.label_wording import has_label_text

_NUMBER_RE = re.compile(r"[+-]?\d+(?:\.\d+)?\s*%?")
_HEADLINE_PERCENT = re.compile(
    r"(?<![\w.])\d+(?:\.\d+)?(?=\s*(?:%|percent\b))", re.IGNORECASE
)
_THRESHOLD = re.compile(
    r"(?:\b(?:at least|at most|over|under|above|below|more than|less than)|[<>≤≥]=?)\s*$",
    re.IGNORECASE,
)

# Only a leading quote of the displayed chance can move without an edit.
# Keep every threshold, date and other part of the title in the comparison.
_TITLE_CHANCE = re.compile(
    r"^(?:an? )?(100|[0-9]{1,2})(?:%| percent) (?:chance|probability) (?:of|that)\b",
    re.IGNORECASE,
)

_ANSWER_ALIASES: dict[str, str] = {
    "drop": "drop",
    "neither": "drop",
    "skip": "drop",
    "fix": "fix",
    "interesting": "fix",
    "needs_work": "fix",
    "keep": "keep",
    "shareable": "keep",
    "great": "keep",
    "dull": "dull",
}

_CHECK_KEY_PREFIXES: tuple[str, ...] = ("triage:", "chk-")

STATUS_LABELS: dict[str, str] = {
    "left_discover": "Left Discover",
    "updated": "Card updated on Discover",
    "still_live": "Still on Discover",
}


def normalize_triage_flag_answer(raw: Any) -> str:
    """Normalize decoded or DB-encoded triage grades to ``drop``, ``fix``, or ``keep``."""
    cleaned = str(raw or "").strip().lower()
    return _ANSWER_ALIASES.get(cleaned, cleaned)


def _is_check_item_key(item_key: str, check_keys: Iterable[str]) -> bool:
    if item_key in check_keys:
        return True
    return item_key.startswith(_CHECK_KEY_PREFIXES)


def _safe_helper_label(raw_label: str | None, grader: str) -> str:
    label = " ".join(str(raw_label or "").split()).strip()
    if label and "@" not in label:
        return label
    clean_grader = str(grader or "").strip()
    if clean_grader and "@" not in clean_grader and not clean_grader.startswith("user:"):
        return clean_grader
    return "Helper"


def _parse_captured_at(
    slate: Mapping[str, Any] | None, *, require_time: bool = False
) -> datetime | None:
    if not isinstance(slate, Mapping):
        return None
    return _parse_timestamp(slate.get("captured_at"), require_time=require_time)


def _parse_timestamp(raw: Any, *, require_time: bool) -> datetime | None:
    if isinstance(raw, datetime):
        return raw
    if isinstance(raw, str) and raw.strip():
        text = raw.strip().replace("Z", "+00:00")
        if require_time and not re.match(r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}", text):
            return None
        try:
            return datetime.fromisoformat(text)
        except ValueError:
            return None
    return None


def _personal_flag_day(
    original: datetime | None, vote: datetime | None, latest: datetime | None
) -> str | None:
    """A fallback set can be answered well after its slate was captured."""
    if original is None or vote is None or latest is None:
        return None
    # PostgreSQL returns offsets. SQLite drops them from all three UTC columns.
    # Never compare mixed clock conventions or infer the order of tied events.
    if len({t.tzinfo is None for t in (original, vote, latest)}) != 1:
        return None
    if not original <= vote < latest:
        return None
    if vote.tzinfo is None:
        vote = vote.replace(tzinfo=timezone.utc)
    return vote.astimezone(ZoneInfo("America/Los_Angeles")).date().isoformat()


def _slate_candidate_map(slate: Mapping[str, Any] | None) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    if not isinstance(slate, Mapping):
        return out
    for cand in slate.get("candidates") or ():
        if not isinstance(cand, Mapping):
            continue
        item_key = str(cand.get("item_key") or "").strip()
        if item_key and item_key not in out:
            out[item_key] = dict(cand)
    return out


def _card_from_slate_candidate(cand: Mapping[str, Any] | None) -> dict[str, Any] | None:
    if not isinstance(cand, Mapping):
        return None
    converted = feed_candidate_to_triage_card(cand)
    if isinstance(converted, Mapping) and isinstance(converted.get("card"), Mapping):
        return dict(converted["card"])
    raw_card = cand.get("card")
    if isinstance(raw_card, Mapping):
        return dict(raw_card)
    title = str(cand.get("title") or "").strip()
    if not title:
        return None
    return {
        "title": title,
        "headline": str(cand.get("headline") or "").strip() or None,
        "category": str(cand.get("category") or "General").strip() or "General",
        "date_line": str(cand.get("date_line") or "").strip(),
        "source": str(cand.get("source") or "").strip(),
    }


def _strip_numbers(text: Any) -> str:
    """Mask numeric/percentage tokens so normal price movement does not look like a fix."""
    return " ".join(_NUMBER_RE.sub("<N>", str(text or "")).split())


def _personal_headline(value: Any) -> str:
    """Keep dates, quantities and explicit percentage thresholds in feedback."""
    text = " ".join(str(value or "").split())
    return _HEADLINE_PERCENT.sub(
        lambda m: m[0] if _THRESHOLD.search(text[: m.start()]) else "<N>", text
    )


def _card_snapshot(
    card: Mapping[str, Any] | None, *, personal: bool = False
) -> tuple[Any, ...]:
    if not isinstance(card, Mapping):
        return ()
    row_labels: list[str] = []
    for row in card.get("preview_rows") or ():
        if isinstance(row, Mapping):
            row_labels.append(" ".join(str(row.get("label") or "").split()))
    return (
        " ".join(str(card.get("title") or "").split()),
        (_personal_headline if personal else _strip_numbers)(card.get("headline")),
        str(card.get("category") or ""),
        str(card.get("source") or ""),
        str(card.get("layout") or ""),
        " ".join(str(card.get("footer_note") or "").split()),
        tuple(row_labels),
    )


def _compare_card_discover_status(
    item_key: str,
    *,
    flagged_day: str,
    flagged_card: Mapping[str, Any] | None,
    flagged_slate: Mapping[str, Any] | None,
    latest_slate: Mapping[str, Any] | None,
    latest_day: str | None,
    latest_cand_map: Mapping[str, Mapping[str, Any]] | None = None,
    latest_served: set[str] | None = None,
    personal: bool = False,
) -> tuple[str, str]:
    """Compare one flagged card against the newest Discover slate."""
    if not isinstance(latest_slate, Mapping):
        return "still_live", STATUS_LABELS["still_live"]

    newer_by_day = bool(latest_day and flagged_day and latest_day > flagged_day)
    flagged_ts = _parse_captured_at(flagged_slate)
    latest_ts = _parse_captured_at(latest_slate)
    newer_by_ts = bool(flagged_ts and latest_ts and latest_ts > flagged_ts)
    if not (newer_by_day or newer_by_ts):
        return "still_live", STATUS_LABELS["still_live"]

    cand_map = latest_cand_map if latest_cand_map is not None else _slate_candidate_map(latest_slate)
    served_set = (
        latest_served
        if latest_served is not None
        else {str(k).strip() for k in (latest_slate.get("served_order") or ()) if str(k).strip()}
    )

    if item_key not in cand_map and item_key not in served_set:
        return "left_discover", STATUS_LABELS["left_discover"]

    latest_card = _card_from_slate_candidate(cand_map.get(item_key))
    if flagged_card is not None and latest_card is not None:
        if _card_snapshot(flagged_card, personal=personal) != _card_snapshot(
            latest_card, personal=personal
        ):
            return "updated", STATUS_LABELS["updated"]

    return "still_live", STATUS_LABELS["still_live"]


def _majority_label(drop_count: int, fix_count: int, dull_count: int = 0) -> str:
    top = max(drop_count, fix_count, dull_count)
    if top <= 0:
        return "Drop & Fix"
    winners = [
        label
        for label, count in (("Drop", drop_count), ("Fix", fix_count), ("Dull", dull_count))
        if count == top
    ]
    return " & ".join(winners)


def _plural_cards(n: int) -> str:
    return "card" if n == 1 else "cards"


def build_daily_flagged_list(
    day_str: str,
    decoded_grades: Iterable[Mapping[str, Any]],
    flagged_slate: Mapping[str, Any] | None,
    latest_slate: Mapping[str, Any] | None,
    *,
    latest_day: str | None = None,
    check_keys: Iterable[str] = (),
    user_labels: Mapping[str, str] | None = None,
    include_expert: bool = False,
) -> dict[str, Any]:
    """Build one day's deduplicated Drop & Fix worklist and copyable GitHub issue body."""
    check_key_set = {str(k) for k in check_keys}
    labels_by_grader = dict(user_labels or {})
    flagged_cand_map = _slate_candidate_map(flagged_slate)
    latest_cand_map = _slate_candidate_map(latest_slate)
    latest_served = {
        str(k).strip()
        for k in ((latest_slate or {}).get("served_order") or ())
        if str(k).strip()
    }

    buckets: dict[str, dict[str, Any]] = {}
    for entry in decoded_grades:
        if not isinstance(entry, Mapping):
            continue
        if not include_expert and entry.get("expert"):
            continue
        item_key = str(entry.get("item_key") or "").strip()
        if not item_key or _is_check_item_key(item_key, check_key_set):
            continue
        answer = normalize_triage_flag_answer(entry.get("grade"))
        if answer not in ("drop", "fix", "keep", "dull"):
            continue

        grader = str(entry.get("grader") or "").strip()
        note = " ".join(str(entry.get("note") or "").split()).strip()
        bucket = buckets.setdefault(
            item_key,
            {
                "item_key": item_key,
                "drop_graders": set(),
                "fix_graders": set(),
                "keep_graders": set(),
                "dull_graders": set(),
                "notes": [],
                "latest_at": None,
            },
        )
        graded_at = str(entry.get("graded_at") or "").strip() or None
        if graded_at and (bucket["latest_at"] is None or graded_at > bucket["latest_at"]):
            bucket["latest_at"] = graded_at

        who = grader or f"anon:{len(bucket['drop_graders']) + len(bucket['fix_graders']) + len(bucket['keep_graders']) + len(bucket['dull_graders'])}"
        if answer == "drop":
            bucket["drop_graders"].add(who)
        elif answer == "fix":
            bucket["fix_graders"].add(who)
        elif answer == "dull":
            bucket["dull_graders"].add(who)
        else:
            bucket["keep_graders"].add(who)

        if answer in ("drop", "fix", "dull") and note:
            bucket["notes"].append(
                {
                    "answer": {"drop": "Drop", "fix": "Fix", "dull": "Dull"}[answer],
                    "display_name": _safe_helper_label(labels_by_grader.get(grader), grader),
                    "_helper_key": who,
                    "note": note,
                }
            )

    items: list[dict[str, Any]] = []
    for item_key, bucket in buckets.items():
        drop_count = len(bucket["drop_graders"])
        fix_count = len(bucket["fix_graders"])
        keep_count = len(bucket["keep_graders"])
        dull_count = len(bucket["dull_graders"])
        flag_count = drop_count + fix_count + dull_count
        if flag_count <= 0:
            continue

        flagged_card = _card_from_slate_candidate(flagged_cand_map.get(item_key))
        status, status_label = _compare_card_discover_status(
            item_key,
            flagged_day=day_str,
            flagged_card=flagged_card,
            flagged_slate=flagged_slate,
            latest_slate=latest_slate,
            latest_day=latest_day,
            latest_cand_map=latest_cand_map,
            latest_served=latest_served,
        )
        title = str((flagged_card or {}).get("title") or item_key)
        headline = (flagged_card or {}).get("headline")
        category = str((flagged_card or {}).get("category") or "General")
        date_line = str((flagged_card or {}).get("date_line") or "")
        source = str((flagged_card or {}).get("source") or "")

        items.append(
            {
                "item_key": item_key,
                "title": title,
                "headline": headline,
                "category": category,
                "date_line": date_line,
                "source": source,
                "drop_count": drop_count,
                "fix_count": fix_count,
                "dull_count": dull_count,
                "keep_count": keep_count,
                "flag_count": flag_count,
                "helpers_agreed": max(drop_count, fix_count, dull_count),
                "majority_answer": _majority_label(drop_count, fix_count, dull_count),
                "notes": bucket["notes"],
                "status": status,
                "status_label": status_label,
                "last_flagged_at": bucket["latest_at"],
            }
        )

    items.sort(key=lambda row: (-row["flag_count"], -row["drop_count"], -row["dull_count"], row["item_key"]))
    helper_aliases: dict[str, str] = {}
    for row in items:
        clean_notes: list[dict[str, Any]] = []
        for n in row.get("notes") or ():
            helper_key = str(n.get("_helper_key") or "")
            if helper_key not in helper_aliases:
                helper_aliases[helper_key] = f"Helper {len(helper_aliases) + 1}"
            clean_notes.append(
                {
                    "answer": n["answer"],
                    "display_name": n["display_name"],
                    "helper_label": helper_aliases[helper_key],
                    "note": n["note"],
                }
            )
        row["notes"] = clean_notes

    issue_title = f"Helper-flagged cards — {day_str} ({len(items)} {_plural_cards(len(items))})"
    issue_markdown = format_daily_flagged_issue_markdown(day_str, items)
    return {
        "day": day_str,
        "flagged_count": len(items),
        "items": items,
        "issue_title": issue_title,
        "issue_markdown": issue_markdown,
    }


def format_daily_flagged_issue_markdown(
    day_str: str,
    items: Iterable[Mapping[str, Any]],
) -> str:
    """Format one day's helper Drop & Fix rows into markdown for GitHub issues.

    Helper display names are never emitted into GitHub markdown — anonymous labels
    (``Helper 1``, ``Helper 2``, ...) are used instead.
    """
    item_list = list(items)
    if not item_list:
        return f"### Helper-flagged Discover cards — {day_str}\n\nNo real cards flagged Drop or Fix."

    helper_aliases: dict[str, str] = {}
    lines = [
        f"### Helper-flagged Discover cards — {day_str} ({len(item_list)} {_plural_cards(len(item_list))})",
        "",
    ]
    for idx, item in enumerate(item_list, start=1):
        meta = " · ".join(
            part
            for part in (
                str(item.get("category") or "").strip(),
                str(item.get("date_line") or "").strip(),
                str(item.get("source") or "").strip(),
            )
            if part
        )
        counts_parts: list[str] = []
        if int(item.get("drop_count") or 0) > 0:
            counts_parts.append(f"Drop: {item['drop_count']}")
        if int(item.get("fix_count") or 0) > 0:
            counts_parts.append(f"Fix: {item['fix_count']}")
        if int(item.get("dull_count") or 0) > 0:
            counts_parts.append(f"Dull: {item['dull_count']}")
        if int(item.get("keep_count") or 0) > 0:
            counts_parts.append(f"Keep: {item['keep_count']}")
        counts_str = ", ".join(counts_parts)
        helper_noun = "helper" if int(item.get("flag_count") or 0) == 1 else "helpers"
        lines.append(
            f"{idx}. **{item.get('title') or item.get('item_key')}**"
            + (f" ({meta})" if meta else "")
            + f" — `{item.get('item_key')}`"
        )
        lines.append(
            f"   - Flagged by {item.get('flag_count', 0)} {helper_noun} ({counts_str}) · Status: {item.get('status_label', 'Still on Discover')}"
        )
        headline = str(item.get("headline") or "").strip()
        if headline:
            lines.append(f"   - Headline: {headline}")
        for note_idx, n in enumerate(item.get("notes") or (), start=1):
            helper_label = str(n.get("helper_label") or "").strip()
            if not helper_label:
                raw_key = str(n.get("grader") or n.get("display_name") or f"row-{idx}-{note_idx}")
                helper_label = helper_aliases.setdefault(
                    raw_key, f"Helper {len(helper_aliases) + 1}"
                )
            lines.append(
                f"   - Note ({n.get('answer', 'Flag')} · {helper_label}): {n.get('note', '')}"
            )
    return "\n".join(lines)


def _only_chance_moved(
    before: Mapping[str, Any], after: Mapping[str, Any], *, personal: bool
) -> bool:
    prior, *old_fields = _card_snapshot(before, personal=personal)
    current, *new_fields = _card_snapshot(after, personal=personal)
    old, new = _TITLE_CHANCE.match(prior), _TITLE_CHANCE.match(current)
    if not old or not new or old_fields != new_fields:
        return False
    if (
        prior[: old.start(1)] != current[: new.start(1)]
        or prior[old.end(1) :] != current[new.end(1) :]
    ):
        return False
    # Match the same row on both slates. Quoting a different outcome is an edit.
    return any(
        isinstance(a, Mapping)
        and isinstance(b, Mapping)
        and a.get("percent") == int(old[1])
        and b.get("percent") == int(new[1])
        for a, b in zip(
            before.get("preview_rows") or (), after.get("preview_rows") or ()
        )
    )


def _feedback_title(
    card: Mapping[str, Any] | None, allowed_categories: tuple[str, ...]
) -> str | None:
    if not card or not item_matches_allowed_categories(
        {"card": card}, allowed_categories
    ):
        return None
    value = card.get("title")
    title = " ".join(value.split()) if isinstance(value, str) else ""
    if not has_label_text(title):
        return None
    return title


def count_helper_resolved_flags(
    helper_daily_grades_by_day: Mapping[str, Iterable[Mapping[str, Any]]],
    slates_by_day: Mapping[str, Mapping[str, Any] | None],
    latest_slate: Mapping[str, Any] | None,
    *,
    latest_day: str,
    check_keys: Iterable[str] = (),
    grader: str | None = None,
    allowed_categories: Iterable[str] | None = None,
) -> dict[str, Any]:
    """Compare the last flag on each card with a newer Discover snapshot.

    Only an explicit grader can receive titles from the flagged day’s slate.
    The comparison cannot establish the reason for a change.
    """
    if not isinstance(latest_slate, Mapping) or not helper_daily_grades_by_day:
        return {
            "resolved_count": 0,
            "fixed_count": 0,
            "removed_count": 0,
            "banner_message": None,
            "flagged_changes": [],
        }

    check_key_set = {str(k) for k in check_keys}
    latest_cand_map = _slate_candidate_map(latest_slate)
    latest_served = {
        str(k).strip()
        for k in (latest_slate.get("served_order") or ())
        if str(k).strip()
    }
    personal = bool(grader)
    latest_ts = _parse_captured_at(latest_slate, require_time=personal)
    allowed = tuple(allowed_categories or ())
    latest_flag_by_key: dict[str, tuple[str, str, dict[str, Any] | None, str | None]] = {}
    for day_str in sorted(helper_daily_grades_by_day.keys()):
        flagged_slate = slates_by_day.get(day_str)
        flagged_ts = _parse_captured_at(flagged_slate, require_time=personal)
        is_older_day = bool(latest_day and day_str < latest_day)
        is_older_ts = bool(
            flagged_ts
            and latest_ts
            and (flagged_ts.tzinfo is None) == (latest_ts.tzinfo is None)
            and latest_ts > flagged_ts
        )
        if not (is_older_day or is_older_ts):
            continue
        flagged_cands = _slate_candidate_map(flagged_slate)
        for entry in helper_daily_grades_by_day.get(day_str) or ():
            if not isinstance(entry, Mapping):
                continue
            if grader is not None and (not grader or entry.get("grader") != grader):
                continue
            item_key = str(entry.get("item_key") or "").strip()
            if not item_key or _is_check_item_key(item_key, check_key_set):
                continue
            # The owner queue may group Dull and Skip with Drop. Neither
            # tells a helper that they asked for a change or removal.
            grade = str(entry.get("grade") or "").strip().lower()
            if grade in ("skip", "dull"):
                continue
            answer = normalize_triage_flag_answer(grade)
            if answer not in ("drop", "fix"):
                continue
            vote_day = day_str
            if personal:
                voted = _parse_timestamp(entry.get("graded_at"), require_time=True)
                vote_day = _personal_flag_day(flagged_ts, voted, latest_ts)
            latest_flag_by_key[item_key] = (
                day_str,
                answer,
                flagged_cands.get(item_key),
                vote_day,
            )

    fixed_count = 0
    removed_count = 0
    changes: list[dict[str, str]] = []
    for item_key, (day_str, action, flagged_cand, vote_day) in latest_flag_by_key.items():
        if vote_day is None:
            continue
        flagged_card = _card_from_slate_candidate(flagged_cand)
        title = _feedback_title(flagged_card, allowed)
        if title is None:
            continue
        status, _ = _compare_card_discover_status(
            item_key,
            flagged_day=day_str,
            flagged_card=flagged_card,
            flagged_slate=slates_by_day.get(day_str),
            latest_slate=latest_slate,
            latest_day=latest_day,
            latest_cand_map=latest_cand_map,
            latest_served=latest_served,
            personal=personal,
        )
        if status == "updated":
            current = _card_from_slate_candidate(latest_cand_map.get(item_key))
            if _feedback_title(current, allowed) is None:
                continue
            if flagged_card and current and _only_chance_moved(
                flagged_card, current, personal=personal
            ):
                continue
            fixed_count += 1
            change = "changed"
        elif status == "left_discover" and latest_cand_map:
            # An empty capture cannot prove that every card disappeared.
            removed_count += 1
            change = "removed"
        else:
            continue
        if grader:
            changes.append(
                {"day": vote_day, "title": title, "action": action, "change": change}
            )

    resolved_count = fixed_count
    if fixed_count <= 0:
        banner_message = None
    elif fixed_count == 1:
        banner_message = "1 card you flagged was changed this week"
    else:
        banner_message = f"{fixed_count} cards you flagged were changed this week"

    return {
        "resolved_count": resolved_count,
        "fixed_count": fixed_count,
        "removed_count": removed_count,
        "banner_message": banner_message,
        "flagged_changes": sorted(changes, key=lambda row: row["day"], reverse=True),
    }
