"""Unified read-only export of all grader grades across all surfaces (861: A)."""

from __future__ import annotations

from collections import Counter
from datetime import date, datetime, time, timedelta, timezone
import hashlib
import re
from typing import Any, Iterable, Mapping
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.models import RankingGrade, RankingJudgment, RankingSlateSnapshot, User
from app.utils import cu_label_inbox as cu_inbox
from app.utils import fun_choices, game_cards_label_batch as game_cards
from app.utils.discover_round import reconstruct_discover_judgment_as_of
from app.utils.ranking_eval import SURFACE_DISCOVER, slate_row_dict
from app.utils.search_eval_batch import SEARCH_EVAL_SURFACE, decode_search_eval_grade_row
from app.utils.unified_labeling import (
    BATCH_OUTSIDE_TEST_100,
    LABEL_SURFACES,
    SURFACE_LABEL_OUTSIDE_100,
    SURFACE_LABEL_TRIAGE,
    decode_label_grade,
    get_batch_spec,
    get_mixed_batch_items,
)

# Shared DB-to-human grade decoders for surfaces multiplexed through RankingGrade.
DB_TO_GROUPING_GRADE: dict[str, str] = {
    "shareable": "amazing",
    "interesting": "fine",
    "neither": "no",
    "amazing": "amazing",
    "fine": "fine",
    "no": "no",
}
DB_TO_PAIR_PICK: dict[str, str] = {
    "shareable": "candidate",
    "interesting": "none",
    "neither": "served",
}
DB_TO_SIZE_PAIR_PICK: dict[str, str] = {
    "shareable": "a",
    "interesting": "same",
    "neither": "b",
}
DB_TO_SCREEN_GRADE: dict[str, str] = {
    "shareable": "fun",
    "interesting": "fine",
    "neither": "wall",
}
DB_TO_GAME_NUGGET_GRADE: dict[str, str] = {
    "shareable": "yes",
    "neither": "no",
    "yes": "yes",
    "no": "no",
}

GROUPING_SURFACE = "grouping"
MACHINERY_PROPOSAL_SURFACE = "machinery_proposal"
SCOUT_DECK_SURFACES: frozenset[str] = frozenset(
    {
        "grade_scout_morning_deck",
        "grade_sets_v2_deck",
        "grade_sets_deck",
    }
)
CU_SURFACES: frozenset[str] = frozenset(
    {
        cu_inbox.SURFACE,
        cu_inbox.PASS,
        cu_inbox.PLAYED_UP,
        cu_inbox.PLAYED_DOWN,
    }
)
PRIVATE_DRAFT_SURFACE = "label_private_draft"
FUN_CHOICE_SURFACE = fun_choices.SURFACE
DISCOVER_JUDGMENT_SURFACES: frozenset[str] = frozenset({"discover", "feed", "sports"})

_SURFACE_GROUP_BY_EXACT_GRADE_SURFACE: dict[str, str] = {
    **{s: "fun_or_not" for s in LABEL_SURFACES},
    SURFACE_DISCOVER: "discover",
    FUN_CHOICE_SURFACE: "comparisons",
    PRIVATE_DRAFT_SURFACE: "card_drafts",
    GROUPING_SURFACE: "groupings",
    SEARCH_EVAL_SURFACE: "search",
    "pair": "fun_or_not",
    "size_pairs": "fun_or_not",
    "size_pairs_undone": "fun_or_not",
    "screens": "fun_or_not",
    "screens_undone": "fun_or_not",
    "game_nuggets": "fun_or_not",
}

_LOGICAL_SURFACE_ALIASES: dict[str, str] = {
    "fun_or_not": "fun_or_not",
    "fun-or-not": "fun_or_not",
    "fun": "fun_or_not",
    "comparisons": "comparisons",
    "comparison": "comparisons",
    "compare": "comparisons",
    "card_drafts": "card_drafts",
    "card-drafts": "card_drafts",
    "drafts": "card_drafts",
    "groupings": "groupings",
    "grouping": "groupings",
    "search": "search",
    "search_eval": "search",
    "search-eval": "search",
    "scout_deck": "scout_deck",
    "scout-deck": "scout_deck",
    "scout": "scout_deck",
    "the_scout_deck": "scout_deck",
    "discover": "discover",
}

_USER_ID_RE = re.compile(r"^user:(\d+)$")
_DATE_ONLY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_PACIFIC_TZ = ZoneInfo("America/Los_Angeles")
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_GRADER_HASH_SALT = "bainluck-grader-id-v1"

_PII_KEYS: frozenset[str] = frozenset(
    {
        "email",
        "user_email",
        "account_email",
        "reviewer",
        "reviewer_email",
        "reviewer_name",
        "reviewer_tier",
        "grader",
        "grader_name",
        "grader_email",
        "display_name",
        "full_name",
        "first_name",
        "last_name",
        "firebase_uid",
    }
)

_GUIDE_TO_CU_PURPOSE: dict[str, str] = {
    guide: purpose
    for purpose, guide in cu_inbox.GUIDE.items()
}


def _to_utc(dt: datetime | None) -> datetime:
    if dt is None:
        return datetime.fromtimestamp(0, tz=timezone.utc)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _parse_bound(raw: str, *, end_of_day_if_date_only: bool) -> datetime:
    text = raw.strip()
    if _DATE_ONLY_RE.match(text):
        try:
            parsed_day = date.fromisoformat(text)
        except ValueError as bad_date:
            raise HTTPException(422, f"Invalid date: {raw!r}") from bad_date
        target_day = parsed_day + timedelta(days=1) if end_of_day_if_date_only else parsed_day
        return datetime.combine(target_day, time.min, tzinfo=_PACIFIC_TZ).astimezone(timezone.utc)
    normalized = text[:-1] + "+00:00" if text.endswith("Z") else text
    try:
        parsed_dt = datetime.fromisoformat(normalized)
    except ValueError as bad_dt:
        raise HTTPException(422, f"Invalid date/datetime: {raw!r}") from bad_dt
    if parsed_dt.tzinfo is None:
        parsed_dt = parsed_dt.replace(tzinfo=timezone.utc)
    else:
        parsed_dt = parsed_dt.astimezone(timezone.utc)
    return parsed_dt + timedelta(microseconds=1) if end_of_day_if_date_only else parsed_dt


def parse_date_window(
    *,
    day: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    days: int | None = None,
    now: datetime | None = None,
) -> tuple[datetime | None, datetime | None]:
    """Return ``(start_utc_inclusive, end_utc_exclusive)`` (plain dates are Pacific days)."""
    clean_day = day.strip() if isinstance(day, str) and day.strip() else None
    clean_from = date_from.strip() if isinstance(date_from, str) and date_from.strip() else None
    clean_to = date_to.strip() if isinstance(date_to, str) and date_to.strip() else None
    if days is not None and (clean_day or clean_from or clean_to):
        raise HTTPException(422, "Cannot combine days with date, date_from, or date_to.")
    if clean_day and (clean_from or clean_to):
        raise HTTPException(422, "Cannot combine date with date_from or date_to.")
    if clean_day is not None:
        if not _DATE_ONLY_RE.match(clean_day):
            raise HTTPException(422, "date must match YYYY-MM-DD.")
        start = _parse_bound(clean_day, end_of_day_if_date_only=False)
        end = _parse_bound(clean_day, end_of_day_if_date_only=True)
        return start, end
    if days is not None:
        ref_now = _to_utc(now or datetime.now(timezone.utc))
        return ref_now - timedelta(days=days), None
    start = _parse_bound(clean_from, end_of_day_if_date_only=False) if clean_from else None
    end = _parse_bound(clean_to, end_of_day_if_date_only=True) if clean_to else None
    if start is not None and end is not None and start >= end:
        raise HTTPException(422, "date_from must be on or before date_to.")
    return start, end


def _cu_purpose_from_shown(shown: Any) -> str | None:
    if not isinstance(shown, Mapping):
        return None
    card = shown.get("card") if isinstance(shown.get("card"), Mapping) else {}
    guides = card.get("what_to_check")
    if isinstance(guides, list):
        for guide in guides:
            if guide in _GUIDE_TO_CU_PURPOSE:
                return _GUIDE_TO_CU_PURPOSE[guide]
    kind = str(shown.get("kind") or "")
    if kind == "keep_fix_drop":
        return "group"
    if kind == "claim_truth":
        return "fact"
    if kind == "compare_pair":
        card_b = card.get("card_b") if isinstance(card.get("card_b"), Mapping) else {}
        if card_b.get("layout") == "bars":
            return "visual"
        return "search"
    return None


def classify_grade_surface_group(surface: str, shown: Any = None) -> str:
    """Return canonical logical surface group for any stored grade/judgment row."""
    if surface in SCOUT_DECK_SURFACES:
        return "scout_deck"
    if surface == MACHINERY_PROPOSAL_SURFACE:
        return "groupings"
    if surface in DISCOVER_JUDGMENT_SURFACES:
        return "discover"
    if surface in CU_SURFACES:
        purpose = _cu_purpose_from_shown(shown)
        if purpose in ("lookup", "search", "words"):
            return "search"
        if purpose == "group":
            return "groupings"
        return "fun_or_not"
    return _SURFACE_GROUP_BY_EXACT_GRADE_SURFACE.get(surface, "other")


def _resolve_surface_filter(surface: str | None) -> tuple[str | None, str | None]:
    """Return ``(logical_group, exact_surface)`` for ``surface`` query param."""
    if surface is None:
        return None, None
    cleaned = surface.strip()
    if not cleaned:
        return None, None
    logical = _LOGICAL_SURFACE_ALIASES.get(cleaned.lower())
    if logical is not None:
        return logical, None
    return None, cleaned


def _decode_cu_grade(surface: str, raw_grade: str, shown: Any) -> str:
    if surface == cu_inbox.PASS:
        if raw_grade in cu_inbox.CODES:
            return cu_inbox.OTHER[cu_inbox.CODES.index(raw_grade)]
        return raw_grade
    if surface == cu_inbox.PLAYED_UP:
        if raw_grade in cu_inbox.CODES[:2]:
            return cu_inbox.MAIN["played"][cu_inbox.CODES.index(raw_grade)]
        return raw_grade
    if surface == cu_inbox.PLAYED_DOWN:
        if raw_grade in cu_inbox.CODES[:2]:
            return cu_inbox.MAIN["played"][2 + cu_inbox.CODES.index(raw_grade)]
        return raw_grade
    purpose = _cu_purpose_from_shown(shown)
    if purpose == "group":
        return decode_label_grade(SURFACE_LABEL_TRIAGE, raw_grade)
    if purpose and purpose in cu_inbox.MAIN and raw_grade in cu_inbox.CODES:
        idx = cu_inbox.CODES.index(raw_grade)
        options = cu_inbox.MAIN[purpose]
        if idx < len(options):
            return options[idx]
    return raw_grade


def decode_grade_value(
    surface: str,
    raw_grade: str,
    row: Any,
    *,
    shown: Any = None,
    candidate_by_key: Mapping[str, Mapping[str, Any]] | None = None,
    outside_item_kinds: Mapping[str, str] | None = None,
) -> tuple[str, dict[str, Any] | None]:
    """Return ``(decoded_grade, extra_detail)`` across every stored grade surface."""
    detail: dict[str, Any] | None = None
    if surface == FUN_CHOICE_SURFACE:
        decoded = fun_choices.DECODE.get(raw_grade, raw_grade)
        if isinstance(shown, Mapping) and isinstance(shown.get("comparison"), Mapping):
            omit = shown["comparison"].get("comparison_omit")
            if omit is not None:
                detail = {"comparison_omit": omit}
        return decoded, detail
    if surface == PRIVATE_DRAFT_SURFACE:
        return decode_label_grade(game_cards.GAME_CARDS_SURFACE, raw_grade), None
    if surface == SEARCH_EVAL_SURFACE:
        parsed = decode_search_eval_grade_row(row, candidate_by_key or {})
        extra: dict[str, Any] = {}
        if parsed.get("chosen_card_id") is not None:
            extra["chosen_card_id"] = parsed["chosen_card_id"]
        if parsed.get("pre_call388_empty"):
            extra["pre_call388_empty"] = True
        return str(parsed.get("answer") or raw_grade), (extra or None)
    if surface == GROUPING_SURFACE:
        return DB_TO_GROUPING_GRADE.get(raw_grade, raw_grade), None
    if surface == "pair":
        return DB_TO_PAIR_PICK.get(raw_grade, raw_grade), None
    if surface in ("size_pairs", "size_pairs_undone"):
        return DB_TO_SIZE_PAIR_PICK.get(raw_grade, raw_grade), None
    if surface in ("screens", "screens_undone"):
        return DB_TO_SCREEN_GRADE.get(raw_grade, raw_grade), None
    if surface == "game_nuggets":
        return DB_TO_GAME_NUGGET_GRADE.get(raw_grade, raw_grade), None
    if surface in CU_SURFACES:
        return _decode_cu_grade(surface, raw_grade, shown), None
    if surface in LABEL_SURFACES:
        item_kind = None
        if isinstance(shown, Mapping) and shown.get("kind"):
            item_kind = str(shown.get("kind"))
        elif surface == SURFACE_LABEL_OUTSIDE_100 and outside_item_kinds:
            item_kind = outside_item_kinds.get(str(getattr(row, "item_key", "")))
        return decode_label_grade(surface, raw_grade, item_kind=item_kind), None
    return raw_grade, None


def _redact_email_strings(text: str, forbidden: Iterable[str]) -> str:
    cleaned = _EMAIL_RE.sub("[redacted-email]", text)
    for lit in forbidden:
        if lit and lit in cleaned:
            cleaned = cleaned.replace(lit, "[redacted]")
    return cleaned


def _sanitize_payload(value: Any, *, forbidden_literals: tuple[str, ...] = ()) -> Any:
    """Recursively strip PII keys and email literals without altering card copy."""
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        return _redact_email_strings(value, forbidden_literals)
    if isinstance(value, list):
        return [_sanitize_payload(item, forbidden_literals=forbidden_literals) for item in value]
    if isinstance(value, Mapping):
        out: dict[str, Any] = {}
        for key, raw_val in value.items():
            key_str = str(key)
            if key_str.lower() in _PII_KEYS:
                continue
            out[key_str] = _sanitize_payload(raw_val, forbidden_literals=forbidden_literals)
        return out
    return str(value)


def _hash_legacy_grader(raw: str) -> str:
    cleaned = " ".join(raw.split()).strip()
    if not cleaned:
        return "grader:unknown"
    digest = hashlib.sha256(
        f"{_GRADER_HASH_SALT}:{cleaned.lower()}".encode("utf-8")
    ).hexdigest()[:12]
    return f"grader:{digest}"


async def resolve_grader_ids(
    db: AsyncSession, raw_identifiers: Iterable[str | None]
) -> tuple[dict[str, str], tuple[str, ...]]:
    """Map every raw grader/reviewer string to a non-PII ID (`user:<id>` or `grader:<hash>`)."""
    resolved: dict[str, str] = {}
    lookup_raw: list[str] = []
    for raw in raw_identifiers:
        text = str(raw or "").strip()
        if not text:
            resolved[""] = "grader:unknown"
            continue
        match = _USER_ID_RE.fullmatch(text)
        if match:
            resolved[text] = f"user:{int(match.group(1))}"
        elif text not in resolved:
            lookup_raw.append(text)

    if lookup_raw:
        lower_candidates = sorted({s.lower() for s in lookup_raw})
        exact_candidates = sorted(set(lookup_raw))
        rows = (
            await db.execute(
                select(User.id, func.lower(User.email), User.firebase_uid).where(
                    or_(
                        func.lower(User.email).in_(lower_candidates),
                        User.firebase_uid.in_(exact_candidates),
                    )
                )
            )
        ).all()
        by_email: dict[str, int] = {}
        by_uid: dict[str, int] = {}
        for uid, email_lower, firebase_uid in rows:
            if email_lower:
                by_email[str(email_lower)] = int(uid)
            if firebase_uid:
                by_uid[str(firebase_uid)] = int(uid)
        for text in lookup_raw:
            matched_uid = by_email.get(text.lower()) or by_uid.get(text)
            if matched_uid is not None:
                resolved[text] = f"user:{matched_uid}"
            else:
                resolved[text] = _hash_legacy_grader(text)

    forbidden_literals = tuple(
        sorted(
            {s for s in lookup_raw if "@" in s},
            key=len,
            reverse=True,
        )
    )
    return resolved, forbidden_literals


def _is_missing_snapshot(shown: Any) -> bool:
    return shown is None or (
        isinstance(shown, Mapping) and shown.get("snapshot") == "missing"
    )


def _outside_item_kinds() -> dict[str, str]:
    try:
        items = get_mixed_batch_items(BATCH_OUTSIDE_TEST_100)
    except Exception:
        return {}
    return {
        str(it["item_key"]): str(it.get("kind") or "")
        for it in items
        if isinstance(it, Mapping) and it.get("item_key")
    }


async def _load_snapshot_maps(
    db: AsyncSession, keys: set[tuple[str, str]]
) -> tuple[dict[tuple[str, str], dict[str, Any]], dict[tuple[str, str], dict[str, dict[str, Any]]]]:
    """Batch-load slate cards + search-eval candidates for rows lacking served_card_json."""
    if not keys:
        return {}, {}
    surfaces = sorted({s for s, _ in keys})
    slate_ids = sorted({sid for _, sid in keys})
    snaps = (
        (
            await db.execute(
                select(RankingSlateSnapshot)
                .where(
                    RankingSlateSnapshot.surface.in_(surfaces),
                    RankingSlateSnapshot.slate_id.in_(slate_ids),
                )
                .order_by(RankingSlateSnapshot.captured_at.desc())
            )
        )
        .scalars()
        .all()
    )
    slate_cards: dict[tuple[str, str], dict[str, Any]] = {}
    search_candidates: dict[tuple[str, str], dict[str, dict[str, Any]]] = {}
    for snap in snaps:
        pair = (str(snap.surface), str(snap.slate_id))
        if pair not in keys or pair in slate_cards:
            continue
        if snap.surface == SEARCH_EVAL_SURFACE:
            cand_map = {
                str(c.get("item_key")): dict(c)
                for c in (snap.candidates or [])
                if isinstance(c, Mapping) and c.get("item_key")
            }
            search_candidates[pair] = cand_map
            slate_cards[pair] = cand_map
            continue
        slate_doc = slate_row_dict(snap)
        item_map: dict[str, Any] = {}
        for entry in slate_doc.get("candidates") or ():
            if not isinstance(entry, Mapping):
                continue
            ikey = str(entry.get("item_key") or "")
            if ikey:
                item_map[ikey] = entry.get("card") if entry.get("card") is not None else dict(entry)
        slate_cards[pair] = item_map
    return slate_cards, search_candidates


def _fallback_label_batch_card(slate_id: str, item_key: str, cache: dict[str, dict[str, Any]]) -> Any:
    if slate_id not in cache:
        spec = get_batch_spec(slate_id)
        if spec:
            items = get_mixed_batch_items(slate_id, spec_override=spec)
            cache[slate_id] = {
                str(it["item_key"]): dict(it)
                for it in items
                if isinstance(it, Mapping) and it.get("item_key")
            }
        else:
            cache[slate_id] = {}
    return cache[slate_id].get(item_key)


def _shown_for_judgment(row: RankingJudgment) -> dict[str, Any]:
    meta = dict(row.label_metadata) if isinstance(row.label_metadata, Mapping) else {}
    surface = str(row.surface or "discover")
    card_snapshot = meta.get("card_snapshot")
    shown: dict[str, Any] = dict(card_snapshot) if isinstance(card_snapshot, Mapping) else {}
    if surface == MACHINERY_PROPOSAL_SURFACE:
        shown.setdefault("grouping_id", meta.get("grouping_id") or row.market_name)
        if meta.get("title") is not None:
            shown.setdefault("title", meta.get("title"))
        if meta.get("member_ids") is not None:
            shown.setdefault("member_ids", meta.get("member_ids"))
        if meta.get("member_names") is not None:
            shown.setdefault("member_names", meta.get("member_names"))
        if meta.get("review_day") is not None:
            shown.setdefault("review_day", meta.get("review_day"))
        return shown
    if surface in SCOUT_DECK_SURFACES:
        shown.setdefault("item_id", meta.get("item_id") or row.market_name)
        if meta.get("deck_date") is not None:
            shown.setdefault("deck_date", meta.get("deck_date"))
        if row.headline_at_review is not None:
            shown.setdefault("title", row.headline_at_review)
        if row.category_at_review is not None:
            shown.setdefault("category", row.category_at_review)
        if meta.get("sealed_key_sha256") is not None:
            shown.setdefault("sealed_key_sha256", meta.get("sealed_key_sha256"))
        shown.setdefault("item_type", row.item_type)
        return shown
    for key, val in (
        ("market_id", row.market_id),
        ("event_id", row.event_id),
        ("item_type", row.item_type),
        ("market_name", row.market_name),
        ("headline_at_review", row.headline_at_review),
        ("category_at_review", row.category_at_review),
        ("archetype_at_review", row.archetype_at_review),
        ("quality_class_at_review", row.quality_class_at_review),
        ("score_at_review", row.score_at_review),
        ("rank_seen", row.rank_seen),
        ("better_than", row.better_than),
        ("worse_than", row.worse_than),
    ):
        if val is not None:
            shown.setdefault(key, val)
    return shown


def _judgment_expert_flag(row: RankingJudgment) -> bool:
    meta = row.label_metadata if isinstance(row.label_metadata, Mapping) else {}
    tier = str(meta.get("reviewer_tier") or "").strip().lower()
    return tier != "kid"


def _grade_sql_filter(logical_surface: str | None, exact_surface: str | None):
    if exact_surface is not None:
        return [RankingGrade.surface == exact_surface]
    if logical_surface == "comparisons":
        return [RankingGrade.surface == FUN_CHOICE_SURFACE]
    if logical_surface == "card_drafts":
        return [RankingGrade.surface == PRIVATE_DRAFT_SURFACE]
    if logical_surface == "scout_deck":
        return [RankingGrade.id < 0]
    if logical_surface == "discover":
        return [RankingGrade.surface == SURFACE_DISCOVER]
    if logical_surface == "search":
        return [RankingGrade.surface.in_([SEARCH_EVAL_SURFACE, *CU_SURFACES])]
    if logical_surface == "groupings":
        return [RankingGrade.surface.in_([GROUPING_SURFACE, *CU_SURFACES])]
    if logical_surface == "fun_or_not":
        excluded = {FUN_CHOICE_SURFACE, PRIVATE_DRAFT_SURFACE, GROUPING_SURFACE, SEARCH_EVAL_SURFACE, SURFACE_DISCOVER}
        return [RankingGrade.surface.notin_(sorted(excluded))]
    return []


def _judgment_sql_filter(logical_surface: str | None, exact_surface: str | None):
    if exact_surface is not None:
        return [RankingJudgment.surface == exact_surface]
    if logical_surface in ("comparisons", "card_drafts", "search", "fun_or_not"):
        return [RankingJudgment.id < 0]
    if logical_surface == "scout_deck":
        return [RankingJudgment.surface.in_(sorted(SCOUT_DECK_SURFACES))]
    if logical_surface == "groupings":
        return [RankingJudgment.surface == MACHINERY_PROPOSAL_SURFACE]
    if logical_surface == "discover":
        return [RankingJudgment.surface.in_(sorted(DISCOVER_JUDGMENT_SURFACES))]
    return []


async def query_all_grades(
    db: AsyncSession,
    *,
    day: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    days: int | None = None,
    surface: str | None = None,
    include_shown: bool = True,
    limit: int = 500,
    offset: int = 0,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Return paginated, ID-only grades across every surface with what was shown."""
    start_utc, end_utc = parse_date_window(
        day=day,
        date_from=date_from,
        date_to=date_to,
        days=days,
        now=now,
    )
    logical_surface, exact_surface = _resolve_surface_filter(surface)

    grade_filters = _grade_sql_filter(logical_surface, exact_surface)
    judgment_filters = _judgment_sql_filter(logical_surface, exact_surface)
    if start_utc is not None:
        grade_filters.append(RankingGrade.graded_at >= start_utc)
        # Keep revised judgments created before start_utc eligible so a
        # post-midnight correction appears on its real day (#16314 / 905 A).
        judgment_filters.append(
            or_(
                RankingJudgment.created_at >= start_utc,
                RankingJudgment.label_metadata.is_not(None),
            )
        )
    if end_utc is not None:
        grade_filters.append(RankingGrade.graded_at < end_utc)
        judgment_filters.append(RankingJudgment.created_at < end_utc)

    # Fetch lightweight index columns first so JSONB blobs load only for the requested page.
    index_items: list[tuple[datetime, str, int, str, str]] = []
    g_rows = (
        await db.execute(
            select(
                RankingGrade.id,
                RankingGrade.surface,
                RankingGrade.graded_at,
            ).where(*grade_filters)
        )
    ).all()
    cu_ids = [int(gid) for gid, gsurf, _ in g_rows if str(gsurf) in CU_SURFACES]
    cu_shown_by_id: dict[int, Any] = {}
    if cu_ids:
        for cid, cshown in (
            await db.execute(
                select(RankingGrade.id, RankingGrade.served_card_json).where(
                    RankingGrade.id.in_(cu_ids)
                )
            )
        ).all():
            cu_shown_by_id[int(cid)] = cshown
    for gid, gsurf, gts in g_rows:
        surf_str = str(gsurf)
        group_name = classify_grade_surface_group(
            surf_str, cu_shown_by_id.get(int(gid))
        )
        if logical_surface and group_name != logical_surface:
            continue
        index_items.append((_to_utc(gts), "ranking_grades", int(gid), surf_str, group_name))

    j_rows = (
        await db.execute(
            select(
                RankingJudgment.id,
                RankingJudgment.surface,
                RankingJudgment.created_at,
                RankingJudgment.label,
                RankingJudgment.label_metadata,
            ).where(*judgment_filters)
        )
    ).all()
    judgment_reconstructed: dict[int, dict[str, Any]] = {}
    for jid, jsurf, jts, jlabel, jmeta in j_rows:
        reconstructed = reconstruct_discover_judgment_as_of(
            label=str(jlabel or ""),
            created_at=jts,
            label_metadata=jmeta,
            before=end_utc,
        )
        if reconstructed is None:
            continue
        eff_ts = _to_utc(reconstructed["effective_at"] or jts)
        if start_utc is not None and eff_ts < start_utc:
            continue
        if end_utc is not None and eff_ts >= end_utc:
            continue
        judgment_reconstructed[int(jid)] = reconstructed
        surf_str = str(jsurf or "discover")
        group_name = classify_grade_surface_group(surf_str)
        index_items.append((eff_ts, "ranking_judgments", int(jid), surf_str, group_name))

    surface_counts = Counter(item[3] for item in index_items)
    group_counts = Counter(item[4] for item in index_items)
    index_items.sort(key=lambda item: (item[0], item[1], item[2]), reverse=True)

    total = len(index_items)
    page_items = index_items[offset : offset + limit]
    page_grade_ids = [item[2] for item in page_items if item[1] == "ranking_grades"]
    page_judgment_ids = [item[2] for item in page_items if item[1] == "ranking_judgments"]

    grades_by_id: dict[int, RankingGrade] = {}
    if page_grade_ids:
        for row in (
            await db.execute(
                select(RankingGrade).where(RankingGrade.id.in_(page_grade_ids))
            )
        ).scalars().all():
            grades_by_id[int(row.id)] = row

    judgments_by_id: dict[int, RankingJudgment] = {}
    if page_judgment_ids:
        for row in (
            await db.execute(
                select(RankingJudgment).where(RankingJudgment.id.in_(page_judgment_ids))
            )
        ).scalars().all():
            judgments_by_id[int(row.id)] = row

    snapshot_keys: set[tuple[str, str]] = set()
    for r in grades_by_id.values():
        if r.surface == SEARCH_EVAL_SURFACE or _is_missing_snapshot(r.served_card_json):
            snapshot_keys.add((str(r.surface), str(r.slate_id)))

    slate_cards, search_candidates = await _load_snapshot_maps(db, snapshot_keys)
    raw_identities: list[str | None] = [
        *(r.grader for r in grades_by_id.values()),
        *(r.reviewer for r in judgments_by_id.values()),
    ]
    grader_map, forbidden_literals = await resolve_grader_ids(db, raw_identities)
    outside_kinds = (
        _outside_item_kinds()
        if any(r.surface == SURFACE_LABEL_OUTSIDE_100 for r in grades_by_id.values())
        else {}
    )
    batch_spec_cache: dict[str, dict[str, Any]] = {}

    out_rows: list[dict[str, Any]] = []
    for _, source, row_id, _, group_name in page_items:
        if source == "ranking_grades":
            r = grades_by_id[row_id]
            raw_grader = str(r.grader or "").strip()
            grader_id = grader_map.get(raw_grader, "grader:unknown")
            pair = (str(r.surface), str(r.slate_id))
            shown_raw: Any = r.served_card_json
            if _is_missing_snapshot(shown_raw):
                fallback = (
                    search_candidates.get(pair, {}).get(str(r.item_key))
                    if r.surface == SEARCH_EVAL_SURFACE
                    else slate_cards.get(pair, {}).get(str(r.item_key))
                )
                if fallback is None and r.surface in LABEL_SURFACES:
                    fallback = _fallback_label_batch_card(
                        str(r.slate_id), str(r.item_key), batch_spec_cache
                    )
                if fallback is not None:
                    shown_raw = fallback
            decoded_grade, detail = decode_grade_value(
                str(r.surface),
                str(r.grade or ""),
                r,
                shown=shown_raw,
                candidate_by_key=search_candidates.get(pair),
                outside_item_kinds=outside_kinds,
            )
            note_val: str | None = None
            if r.note and r.surface != SEARCH_EVAL_SURFACE:
                note_val = _redact_email_strings(str(r.note), forbidden_literals)
            entry: dict[str, Any] = {
                "source": "ranking_grades",
                "row_id": int(r.id),
                "surface": str(r.surface),
                "surface_group": group_name,
                "slate_id": str(r.slate_id),
                "item_key": str(r.item_key),
                "position": int(r.position),
                "grader_id": grader_id,
                "expert": bool(r.expert),
                "grade": decoded_grade,
                "raw_grade": str(r.grade or ""),
                "note": note_val,
                "graded_at": _to_utc(r.graded_at).isoformat(),
            }
            if include_shown:
                entry["shown"] = _sanitize_payload(
                    shown_raw, forbidden_literals=forbidden_literals
                )
            if detail is not None:
                entry["detail"] = _sanitize_payload(
                    detail, forbidden_literals=forbidden_literals
                )
            out_rows.append(entry)
        else:
            j = judgments_by_id[row_id]
            raw_reviewer = str(j.reviewer or "").strip()
            grader_id = grader_map.get(raw_reviewer, "grader:unknown")
            reconstructed = judgment_reconstructed.get(row_id) or reconstruct_discover_judgment_as_of(
                label=str(j.label or ""),
                created_at=j.created_at,
                label_metadata=j.label_metadata,
                before=end_utc,
            )
            eff_label = reconstructed["label"] if reconstructed else str(j.label)
            eff_at = (
                _to_utc(reconstructed["effective_at"] or j.created_at)
                if reconstructed
                else _to_utc(j.created_at)
            )
            meta = (
                reconstructed["label_metadata"]
                if reconstructed
                else (j.label_metadata if isinstance(j.label_metadata, Mapping) else {})
            )
            surf = str(j.surface or "discover")
            item_key = (
                str(meta.get("item_id"))
                if meta.get("item_id")
                else str(meta.get("grouping_id"))
                if meta.get("grouping_id")
                else f"market:{j.market_id}"
                if j.market_id is not None
                else f"event:{j.event_id}"
                if j.event_id is not None
                else str(j.market_name or f"judgment:{j.id}")
            )
            slate_id = (
                f"scout-morning-{meta['deck_date']}"
                if surf in SCOUT_DECK_SURFACES and meta.get("deck_date")
                else str(meta.get("slate_id") or j.date or surf)
            )
            detail_j: dict[str, Any] = {}
            if j.reason_tags:
                detail_j["reason_tags"] = list(j.reason_tags)
            if j.fixable_interesting:
                detail_j["fixable_interesting"] = True
            if j.repair_type:
                detail_j["repair_type"] = j.repair_type
            if isinstance(meta.get("discover_answer"), str):
                detail_j["discover_answer"] = meta["discover_answer"]
            if reconstructed and reconstructed.get("revised"):
                detail_j["first_answered_at"] = (
                    _to_utc(reconstructed["first_answered_at"]).isoformat()
                    if reconstructed.get("first_answered_at")
                    else _to_utc(j.created_at).isoformat()
                )
                detail_j["revised_at"] = eff_at.isoformat()
                if meta.get("earlier_answers"):
                    detail_j["earlier_answers"] = list(meta["earlier_answers"])
            entry = {
                "source": "ranking_judgments",
                "row_id": int(j.id),
                "surface": surf,
                "surface_group": group_name,
                "slate_id": slate_id,
                "item_key": item_key,
                "position": j.rank_seen,
                "grader_id": grader_id,
                "expert": _judgment_expert_flag(j),
                "grade": str(eff_label),
                "raw_grade": str(eff_label),
                "note": (
                    _redact_email_strings(str(j.notes), forbidden_literals)
                    if j.notes
                    else None
                ),
                "graded_at": eff_at.isoformat(),
            }
            if include_shown:
                entry["shown"] = _sanitize_payload(
                    _shown_for_judgment(j), forbidden_literals=forbidden_literals
                )
            if detail_j:
                entry["detail"] = _sanitize_payload(
                    detail_j, forbidden_literals=forbidden_literals
                )
            out_rows.append(entry)

    return {
        "count": len(out_rows),
        "total": total,
        "offset": offset,
        "limit": limit,
        "has_more": (offset + len(out_rows)) < total,
        "filters": {
            "date": day,
            "date_from": start_utc.isoformat() if start_utc else None,
            "date_to": end_utc.isoformat() if end_utc else None,
            "days": days,
            "surface": surface,
        },
        "surfaces": dict(sorted(surface_counts.items())),
        "surface_groups": dict(sorted(group_counts.items())),
        "grades": out_rows,
    }


__all__ = [
    "DB_TO_GAME_NUGGET_GRADE",
    "DB_TO_GROUPING_GRADE",
    "DB_TO_PAIR_PICK",
    "DB_TO_SCREEN_GRADE",
    "DB_TO_SIZE_PAIR_PICK",
    "classify_grade_surface_group",
    "decode_grade_value",
    "parse_date_window",
    "query_all_grades",
    "resolve_grader_ids",
]
