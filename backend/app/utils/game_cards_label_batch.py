"""Dynamic ``keep_fix_drop`` batch builder for stored Daily & Rodeo game cards (#14989).

Serves Alex's existing unified labeling screen (``/grade/label`` on web and
``DailyLabelingView14562`` on iPhone) with zero new tables and zero client
changes:

- ``slate_id`` / ``batch_id``: ``"label-game-cards-v1"``
- ``surface``: ``"label_triage"`` (``keep`` -> ``shareable``, ``fix`` -> ``interesting``, ``drop`` -> ``neither``)
- Reuses ``ranking_grades``; ``item_key`` carries each card's id so evals can
  join labels cleanly, and ``note`` holds free text.
- Spoiler guard: cards of PT calendar days that have not ended
  (``day_pt >= today_pt``) NEVER enter the batch.
"""

from __future__ import annotations

import re
from datetime import date, datetime, timezone
from typing import Any, Mapping, Sequence

from sqlalchemy import select
from sqlalchemy.exc import DBAPIError, OperationalError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.models import FuturesOutcome, GuessDailyEdition, GuessRodeoCard
from app.utils.daily_label_set import is_placeholder_card_text, item_lacks_card_words
from app.utils.graded_card import rendered_percent as site_rendered_percent
from app.utils.guess_daily import PT_TZ, _is_draft_edition
from app.utils.guess_rodeo_bank import rodeo_card_item_key
from app.utils.owner_card_ratings import is_owner_rated_statement
from app.utils.outside_test_set import KEEP_FIX_DROP_CHOICES, KEEP_FIX_DROP_INSTRUCTIONS

BATCH_GAME_CARDS_TRIAGE = "label-game-cards-v1"
GAME_CARDS_SURFACE = "label_triage"
GAME_CARDS_QUESTION_KIND = "keep_fix_drop"
GAME_CARDS_BATCH_TITLE = "Game cards"
GAME_CARDS_BATCH_SHORT_LABEL = "Game cards"
GAME_CARDS_BATCH_INTRO = (
    "Cards from days that have ended, and stored cards nobody has been dealt. Your answers are what the card writers learn from."
)
GAME_CARDS_INSTRUCTIONS: tuple[str, ...] = KEEP_FIX_DROP_INSTRUCTIONS
GAME_CARDS_CHOICES: tuple[dict[str, str], ...] = KEEP_FIX_DROP_CHOICES
GAME_CARDS_WHAT_TO_CHECK = (
    "Would you want to guess this? Is it clear on one read? Is the reveal line fair and fun?"
)
GAME_CARDS_MAX_ITEMS = 200
OWNER_GAME_CARDS_MAX_ITEMS = 500  # Existing sequential mixer and answer position ceiling.

_DAILY_STOCK_SOURCE = "daily_stock"
_MAYA_PLAYER = {
    "n": "Maya",
    "has": "has",
    "is": "is",
    "s": "s",
}


def _fill_guess_line_tokens(text: str, *, guess_pct: int) -> str:
    """Fill stored Daily template tokens with a made-up player ('Maya') so no braces show."""
    out = text
    replacements = {
        "{n}": _MAYA_PLAYER["n"],
        "{g}": str(guess_pct),
        "{has}": _MAYA_PLAYER["has"],
        "{is}": _MAYA_PLAYER["is"],
        "{s}": _MAYA_PLAYER["s"],
    }
    for token, value in replacements.items():
        out = out.replace(token, value)
    return out


def _is_missing_table_error(exc: Exception) -> bool:
    msg = str(exc).lower()
    return "no such table" in msg or "undefinedtable" in msg or (
        "does not exist" in msg
        and ("guess_daily_editions" in msg or "guess_rodeo_cards" in msg or "futures_outcomes" in msg)
    )


def _clamp_item_key(raw: str) -> str:
    return raw[:120]


_RODEO_ITEM_KEY_RE = re.compile(r"^rodeo:srv-(\d+)(?::v(\d+))?$")


def parse_rodeo_item_key(raw: str) -> tuple[int, int | None] | None:
    """Parse ``(card_id, version_suffix)`` from a Rodeo label key, or ``None``."""
    match = _RODEO_ITEM_KEY_RE.match(str(raw or "").strip())
    if match is None:
        return None
    card_id = int(match.group(1))
    ver = int(match.group(2)) if match.group(2) is not None else None
    return card_id, ver


class _CanonicalGradeRow:
    """Read-only proxy overriding ``item_key`` without mutating a tracked ORM row."""

    __slots__ = ("_row", "item_key")

    def __init__(self, row: Any, *, item_key: str) -> None:
        self._row = row
        self.item_key = item_key

    def __getattr__(self, name: str) -> Any:
        return getattr(self._row, name)


def _as_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _card_render_fields(prompt_text: str, sub_text: str) -> tuple[str | None, str]:
    """Place prompt prominently as bold headline when sub is non-empty, or as title alone."""
    clean_prompt = prompt_text.strip()
    clean_sub = sub_text.strip()
    if clean_sub:
        return clean_prompt, clean_sub
    return None, clean_prompt


def _game_card_triage_item(
    *,
    item_key: str,
    category: str,
    date_line: str,
    prompt_text: str,
    sub_text: str,
    preview_rows: list[dict[str, Any]],
    footer_note: str | None = None,
    source: str = "guess",
    issue_context: str = "",
    market_ids: Sequence[int] = (),
) -> dict[str, Any]:
    headline, title = _card_render_fields(prompt_text, sub_text)
    item: dict[str, Any] = {
        "item_key": _clamp_item_key(item_key),
        "kind": GAME_CARDS_QUESTION_KIND,
        "prompt": "Great, keep, fix, dull, or drop this game card?",
        "card": {
            "title": title,
            "headline": headline,
            "source": source,
            "category": category,
            "date_line": date_line,
            "layout": "rows",
            "preview_rows": preview_rows,
            "footer_note": footer_note,
            "probability_text": None,
            "outcomes": [str(r["label"]) for r in preview_rows if r.get("label")],
            "issue_context": issue_context,
            "what_to_check": [GAME_CARDS_WHAT_TO_CHECK],
        },
    }
    clean_mids = [f"mid:{int(mid)}" for mid in dict.fromkeys(market_ids)]
    if clean_mids:
        item["_market_keys"] = clean_mids
    return item


def _safe_int(val: Any) -> int | None:
    if isinstance(val, bool) or val is None:
        return None
    if isinstance(val, (int, float)):
        return int(round(val))
    try:
        return int(round(float(str(val).strip())))
    except (TypeError, ValueError):
        return None


def _daily_preview_rows(card: Mapping[str, Any], *, is_draft: bool = False) -> list[dict[str, Any]]:
    kind = str(card.get("kind") or "").strip().lower()
    rows: list[dict[str, Any]] = []

    if is_draft:
        if kind in ("versus", "leader"):
            for opt in card.get("options") or ():
                if isinstance(opt, Mapping):
                    label = str(opt.get("label") or opt.get("outcome_name") or "").strip()
                    if label:
                        rows.append({"label": label, "percent": None, "display_value": "Unresolved option"})
        elif kind == "side":
            rows.append({"label": "What the player does", "percent": None, "display_value": "Higher or lower than 50%"})
        elif kind == "four":
            rows.append({"label": "What the player does", "percent": None, "display_value": "Pick one of 4 numbers (draft)"})
        elif kind == "chance":
            rows.append({"label": "What the player does", "percent": None, "display_value": "Slide 0–100% (draft)"})
        if not rows:
            rows.append({"label": "What the player does", "percent": None, "display_value": kind or "draft"})
        return rows

    if kind == "side":
        ans = _safe_int(card.get("answer"))
        rows.append({"label": "What the player does", "percent": None, "display_value": "Higher or lower than 50%"})
        if ans is not None:
            rows.append({"label": "The answer", "percent": ans, "display_value": None})
    elif kind in ("versus", "leader"):
        for opt in card.get("options") or ():
            if not isinstance(opt, Mapping):
                continue
            label = str(opt.get("label") or "").strip()
            pct = _safe_int(opt.get("percent"))
            if label:
                rows.append({"label": label, "percent": pct, "display_value": None})
    elif kind == "four":
        opts = [_safe_int(o) for o in (card.get("options") or ())]
        clean_opts = [f"{o}%" for o in opts if o is not None]
        if clean_opts:
            rows.append({"label": "What the player does", "percent": None, "display_value": " · ".join(clean_opts)})
        ans = _safe_int(card.get("answer"))
        if ans is not None:
            rows.append({"label": "The answer", "percent": ans, "display_value": None})
    elif kind == "chance":
        ans = _safe_int(card.get("answer"))
        rows.append({"label": "What the player does", "percent": None, "display_value": "Slide 0–100%"})
        if ans is not None:
            rows.append({"label": "The answer", "percent": ans, "display_value": None})

    if not rows:
        ans = _safe_int(card.get("answer"))
        rows.append(
            {
                "label": "The answer" if ans is not None else "What the player does",
                "percent": ans,
                "display_value": None if ans is not None else (kind or "Stored card"),
            }
        )
    return rows


def _daily_footer_note(card: Mapping[str, Any], *, card_id: str, is_draft: bool = False) -> str:
    """Build wrapped reveal text with all lines intact and tokens filled for Maya."""
    parts: list[str] = []
    ans = _safe_int(card.get("answer"))
    context = str(card.get("context") or "").strip()
    if context:
        parts.append(f"At the reveal: {_fill_guess_line_tokens(context, guess_pct=ans if ans is not None else 50)}")

    roast_high = str(card.get("roastHigh") or "").strip()
    if roast_high:
        parts.append(f"If the guess was too high: {_fill_guess_line_tokens(roast_high, guess_pct=80)}")

    roast_low = str(card.get("roastLow") or "").strip()
    if roast_low:
        parts.append(f"If the guess was too low: {_fill_guess_line_tokens(roast_low, guess_pct=20)}")

    extras = [str(e).strip() for e in (card.get("extras") or ()) if str(e).strip()]
    if extras:
        filled_extras = [
            _fill_guess_line_tokens(e, guess_pct=ans if ans is not None else 50) for e in extras
        ]
        parts.append("Extras: " + " · ".join(filled_extras))

    parts.append(f"Card {card_id}" + (" (unserved draft)" if is_draft else ""))
    return " · ".join(parts)


def _edition_draft_candidates(edition: GuessDailyEdition) -> list[dict[str, Any]]:
    """Extract unserved draft card entries from an ended edition's pack or snapshot."""
    draft_entries: list[Mapping[str, Any]] = []
    if isinstance(edition.pack_json, Mapping) and isinstance(
        edition.pack_json.get("draft_day_entry"), Mapping
    ):
        draft_entries.append(edition.pack_json["draft_day_entry"])
    for snap in edition.source_snapshot or ():
        if (
            isinstance(snap, Mapping)
            and snap.get("_writer_meta") is True
            and isinstance(snap.get("kept_draft_day_entry"), Mapping)
        ):
            draft_entries.append(snap["kept_draft_day_entry"])

    out: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for draft in draft_entries:
        for bucket_key in ("step_cards", "spares"):
            bucket = draft.get(bucket_key)
            if not isinstance(bucket, Mapping):
                continue
            for cards in bucket.values():
                if not isinstance(cards, Sequence) or isinstance(cards, (str, bytes)):
                    continue
                for card in cards:
                    if not isinstance(card, Mapping):
                        continue
                    cid = str(card.get("id") or "").strip()
                    prompt = str(card.get("prompt") or "").strip()
                    if not cid or is_placeholder_card_text(prompt) or cid in seen_ids:
                        continue
                    seen_ids.add(cid)
                    out.append(dict(card))
    return out


def _unended_daily_market_ids(editions: Sequence[GuessDailyEdition], today: date) -> set[int]:
    """Return source market ids referenced by editions whose day has NOT ended (day_pt >= today)."""
    blocked: set[int] = set()
    for edition in editions:
        if edition.day_pt < today:
            continue
        for entry in edition.source_snapshot or ():
            if not isinstance(entry, Mapping):
                continue
            mid = _safe_int(entry.get("market_id"))
            if mid is not None:
                blocked.add(mid)
    return blocked


def _daily_card_market_ids(
    card: Mapping[str, Any],
    *,
    provenance_mids: Sequence[int] = (),
) -> list[int]:
    """Collect distinct integer market IDs referenced by a Daily card or draft."""
    mids: list[int] = []
    seen: set[int] = set()

    def _add(raw: Any) -> None:
        mid = _safe_int(raw)
        if mid is not None and mid not in seen:
            seen.add(mid)
            mids.append(mid)

    _add(card.get("market_id"))
    source = card.get("source")
    if isinstance(source, Mapping):
        _add(source.get("market_id"))
    for bucket_key in ("options", "follow_targets"):
        entries = card.get(bucket_key)
        if isinstance(entries, Sequence) and not isinstance(entries, (str, bytes)):
            for entry in entries:
                if isinstance(entry, Mapping):
                    _add(entry.get("market_id"))
    for mid in provenance_mids:
        _add(mid)
    return mids


def _items_from_ended_daily_editions(
    editions: Sequence[GuessDailyEdition],
    *,
    today: date,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Return ``(machine_items, hand_items)`` newest-first (`w_` cards first)."""
    machine_items: list[dict[str, Any]] = []
    hand_items: list[dict[str, Any]] = []
    seen_keys: set[str] = set()

    for edition in sorted(editions, key=lambda e: e.day_pt, reverse=True):
        # Hard guard: cards of a PT day that has not ended NEVER enter the batch.
        if edition.day_pt >= today:
            continue
        day_iso = edition.day_pt.isoformat()
        snapshot_mids_by_cid: dict[str, list[int]] = {}
        for entry in edition.source_snapshot or ():
            if not isinstance(entry, Mapping) or entry.get("_writer_meta"):
                continue
            row_cid = str(entry.get("card_id") or "").strip()
            row_mid = _safe_int(entry.get("market_id"))
            if row_cid and row_mid is not None:
                snapshot_mids_by_cid.setdefault(row_cid, []).append(row_mid)

        if not _is_draft_edition(edition) and isinstance(edition.pack_json, Mapping):
            for card in edition.pack_json.get("cards") or ():
                if not isinstance(card, Mapping):
                    continue
                cid = str(card.get("id") or "").strip()
                prompt = str(card.get("prompt") or "").strip()
                if not cid or is_placeholder_card_text(prompt) or is_owner_rated_statement(prompt):
                    continue
                item_key = _clamp_item_key(f"daily:{day_iso}:{cid}")
                if item_key in seen_keys:
                    continue
                seen_keys.add(item_key)
                topic = str(card.get("topic") or "Daily").strip() or "Daily"
                kind = str(card.get("kind") or "").strip()
                sub = str(card.get("sub") or "").strip()
                item = _game_card_triage_item(
                    item_key=item_key,
                    category=f"Daily · {topic}",
                    date_line=f"{day_iso} · {kind}" if kind else day_iso,
                    prompt_text=prompt,
                    sub_text=sub,
                    preview_rows=_daily_preview_rows(card, is_draft=False),
                    footer_note=_daily_footer_note(card, card_id=cid, is_draft=False),
                    source="guess_daily",
                    issue_context=f"daily_id={cid} day={day_iso}",
                    market_ids=_daily_card_market_ids(
                        card, provenance_mids=snapshot_mids_by_cid.get(cid, ())
                    ),
                )
                if cid.startswith("w_"):
                    machine_items.append(item)
                else:
                    hand_items.append(item)

        for draft_card in _edition_draft_candidates(edition):
            cid = str(draft_card.get("id") or "").strip()
            prompt = str(draft_card.get("prompt") or "").strip()
            if not cid or is_placeholder_card_text(prompt) or is_owner_rated_statement(prompt):
                continue
            item_key = _clamp_item_key(f"daily-draft:{day_iso}:{cid}")
            if item_key in seen_keys:
                continue
            seen_keys.add(item_key)
            topic = str(draft_card.get("topic") or "Daily").strip() or "Daily"
            kind = str(draft_card.get("kind") or "").strip()
            sub = str(draft_card.get("sub") or "").strip()
            item = _game_card_triage_item(
                item_key=item_key,
                category=f"Daily · {topic}",
                date_line=f"{day_iso} · unserved draft" + (f" · {kind}" if kind else ""),
                prompt_text=prompt,
                sub_text=sub,
                preview_rows=_daily_preview_rows(draft_card, is_draft=True),
                footer_note=_daily_footer_note(draft_card, card_id=cid, is_draft=True),
                source="guess_daily_draft",
                issue_context=f"daily_draft_id={cid} day={day_iso}",
                market_ids=_daily_card_market_ids(
                    draft_card, provenance_mids=snapshot_mids_by_cid.get(cid, ())
                ),
            )
            if cid.startswith("w_"):
                machine_items.append(item)
            else:
                hand_items.append(item)
    return machine_items, hand_items


def is_excluded_rodeo_label_row(row: Any) -> bool:
    """Return True for Rodeo rows that are empty/placeholder or writer-rejected (Call 372)."""
    tags = row.tags if isinstance(row.tags, Mapping) else {}
    return bool(
        is_placeholder_card_text(getattr(row, "prompt", None))
        or tags.get("rejected_faults")
        or tags.get("skip_reason")
    )


async def load_excluded_game_card_item_keys(db: AsyncSession) -> set[str]:
    """Return ``rodeo:srv-<id>`` keys excluded by Call 372 when reading back answers."""
    try:
        rows = (
            await db.execute(
                select(
                    GuessRodeoCard.id,
                    GuessRodeoCard.prompt,
                    GuessRodeoCard.tags,
                )
            )
        ).all()
    except (OperationalError, DBAPIError) as err:
        if _is_missing_table_error(err):
            return set()
        raise
    return {
        rodeo_card_item_key(int(row.id))
        for row in rows
        if is_excluded_rodeo_label_row(row)
    }


async def filter_valid_game_card_grade_rows(
    db: AsyncSession,
    rows: Sequence[Any],
) -> list[Any]:
    """Keep valid grades by Rodeo card key version, with legacy bare-key fallback (#15824).

    Rules:
    - Current key (`rodeo:srv-<id>` at v1, `rodeo:srv-<id>:v<n>` at v>=2) ALWAYS counts.
    - Any older explicit version (`:v<k>` != current version) NEVER counts.
    - Bare `rodeo:srv-<id>` on `version >= 2` (pre-versioning answers) counts for
      the current version ONLY when `graded_at >= updated_at`, mapped to `:v<n>`.
    """
    if not rows:
        return []
    parsed_rows = [
        (grade_row, parse_rodeo_item_key(str(getattr(grade_row, "item_key", "") or "")))
        for grade_row in rows
    ]
    card_ids = {parsed[0] for _row, parsed in parsed_rows if parsed is not None}
    if not card_ids:
        return list(rows)
    try:
        card_rows = (
            await db.execute(
                select(
                    GuessRodeoCard.id,
                    GuessRodeoCard.version,
                    GuessRodeoCard.prompt,
                    GuessRodeoCard.tags,
                    GuessRodeoCard.updated_at,
                ).where(GuessRodeoCard.id.in_(card_ids))
            )
        ).all()
    except (OperationalError, DBAPIError) as err:
        if _is_missing_table_error(err):
            return list(rows)
        raise

    by_id: dict[int, tuple[bool, int, str, datetime | None]] = {}
    for card in card_rows:
        cid = int(card.id)
        cur_ver = max(1, int(getattr(card, "version", 1) or 1))
        by_id[cid] = (
            is_excluded_rodeo_label_row(card),
            cur_ver,
            rodeo_card_item_key(cid, version=cur_ver),
            _as_utc(getattr(card, "updated_at", None)),
        )

    valid_rows: list[Any] = []
    for grade_row, parsed in parsed_rows:
        if parsed is None:
            valid_rows.append(grade_row)
            continue
        card_id, key_ver = parsed
        info = by_id.get(card_id)
        if info is None:
            continue
        excluded, cur_ver, cur_key, updated_at = info
        if excluded:
            continue
        # Rule 2: answer stored under the row's current key always counts (no clock).
        if (cur_ver <= 1 and key_ver is None) or (cur_ver >= 2 and key_ver == cur_ver):
            valid_rows.append(grade_row)
            continue
        # Rule 4: legacy bare-key answer on version >= 2 counts iff graded_at >= updated_at.
        if key_ver is None and cur_ver >= 2:
            graded_at = _as_utc(getattr(grade_row, "graded_at", None))
            if updated_at is not None and graded_at is not None and graded_at >= updated_at:
                valid_rows.append(_CanonicalGradeRow(grade_row, item_key=cur_key))
            continue
        # Rule 3: answer under any other explicit version never counts.
    return valid_rows


def _items_from_rodeo_cards(
    rodeo_rows: Sequence[tuple[GuessRodeoCard, float | None]],
    *,
    today: date,
    blocked_daily_market_ids: set[int],
    machine_cards_cleared: bool,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Return ``(machine_rodeo_items, stock_rodeo_items)`` newest-first."""
    machine_items: list[dict[str, Any]] = []
    stock_items: list[dict[str, Any]] = []
    today_iso = today.isoformat()

    for card, current_prob in rodeo_rows:
        prompt = str(card.prompt or "").strip()
        tags = card.tags if isinstance(card.tags, Mapping) else {}
        # Empty/placeholder rows, writer-rejected rows (Call 372), skipped sentinels,
        # and owner-rated cards (#14971, Call 189) never enter the owner's batch.
        if (
            is_placeholder_card_text(prompt)
            or tags.get("rejected_faults")
            or tags.get("skip_reason")
            or is_owner_rated_statement(prompt)
        ):
            continue
        # Never leak cards belonging to an active or future PT day.
        tag_day = str(tags.get("day_pt") or "").strip()
        if tag_day and tag_day >= today_iso:
            continue
        if card.market_id is not None and int(card.market_id) in blocked_daily_market_ids:
            continue

        card_source = str(tags.get("source") or "machine")
        is_unserved_candidate = (not card.active) or (
            card_source != _DAILY_STOCK_SOURCE and not machine_cards_cleared
        )
        # Only unserved stored candidates (plus daily_stock derived from ended days) enter.
        if not is_unserved_candidate and card_source != _DAILY_STOCK_SOURCE:
            continue

        card_id = f"srv-{int(card.id)}"
        source_word = "stock" if card_source == _DAILY_STOCK_SOURCE else "machine candidate"
        pct = site_rendered_percent(float(current_prob)) if current_prob is not None else None
        preview_rows: list[dict[str, Any]] = [
            {
                "label": "The answer",
                "percent": pct,
                "display_value": None if pct is not None else "Live at serve",
            },
        ]
        footer = f"Card {card_id} ({source_word})"
        clean_sub = "" if is_placeholder_card_text(card.sub) else str(card.sub or "")

        card_version = max(1, int(getattr(card, "version", 1) or 1))
        item = _game_card_triage_item(
            item_key=rodeo_card_item_key(int(card.id), version=card_version),
            category=f"Rodeo · {card.topic}",
            date_line=f"{card_id} · {source_word}",
            prompt_text=prompt,
            sub_text=clean_sub,
            preview_rows=preview_rows,
            footer_note=footer,
            source=f"guess_rodeo:{card_source}",
            issue_context=f"rodeo_id={card_id}",
            market_ids=[int(card.market_id)] if card.market_id is not None else (),
        )
        if item_lacks_card_words(item):
            continue
        if card_source == _DAILY_STOCK_SOURCE:
            stock_items.append(item)
        else:
            machine_items.append(item)
    return machine_items, stock_items


def build_game_cards_triage_spec(items: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """Assemble the unified-labeling batch spec for game cards."""
    return {
        "batch_id": BATCH_GAME_CARDS_TRIAGE,
        "surface": GAME_CARDS_SURFACE,
        "question_kind": GAME_CARDS_QUESTION_KIND,
        "title": GAME_CARDS_BATCH_TITLE,
        "short_label": GAME_CARDS_BATCH_SHORT_LABEL,
        "used_for": "Your answers tell us which game cards are ready for players, which need new words, and which to drop.",
        "intro": GAME_CARDS_BATCH_INTRO,
        "instructions": list(GAME_CARDS_INSTRUCTIONS),
        "choices": [dict(c) for c in GAME_CARDS_CHOICES],
        "custom_mixer": "sequential",
        "skip_category_filter": True,
        "real_items": list(items),
        "planted_items": [],
        "known_clean_items": [],
    }


async def load_game_cards_triage_spec(
    db: AsyncSession,
    *,
    now_utc: datetime | None = None,
    limit: int = GAME_CARDS_MAX_ITEMS,
    machine_cards_cleared: bool | None = None,
) -> dict[str, Any]:
    """Build the ``label-game-cards-v1`` batch live from DB Daily editions and Rodeo cards."""
    now = now_utc or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    today = now.astimezone(PT_TZ).date()

    if machine_cards_cleared is None:
        from app.utils.guess_rodeo_bank import RODEO_MACHINE_CARDS_CLEARED

        cleared = RODEO_MACHINE_CARDS_CLEARED
    else:
        cleared = machine_cards_cleared

    editions: list[GuessDailyEdition] = []
    try:
        editions = list(
            (
                await db.execute(
                    select(GuessDailyEdition).order_by(GuessDailyEdition.day_pt.desc())
                )
            )
            .scalars()
            .all()
        )
    except (OperationalError, DBAPIError) as err:
        if not _is_missing_table_error(err):
            raise

    blocked_daily_market_ids = _unended_daily_market_ids(editions, today)
    machine_daily_items, hand_daily_items = _items_from_ended_daily_editions(
        editions, today=today
    )

    rodeo_rows: list[tuple[GuessRodeoCard, float | None]] = []
    try:
        raw_rows = (
            await db.execute(
                select(GuessRodeoCard, FuturesOutcome.current_probability)
                .outerjoin(FuturesOutcome, GuessRodeoCard.outcome_id == FuturesOutcome.id)
                .order_by(GuessRodeoCard.id.desc())
            )
        ).all()
        rodeo_rows = [
            (row[0], float(row[1]) if row[1] is not None else None) for row in raw_rows
        ]
    except (OperationalError, DBAPIError) as err:
        if not _is_missing_table_error(err):
            raise

    machine_rodeo_items, stock_rodeo_items = _items_from_rodeo_cards(
        rodeo_rows,
        today=today,
        blocked_daily_market_ids=blocked_daily_market_ids,
        machine_cards_cleared=cleared,
    )

    ranked = machine_daily_items + machine_rodeo_items + hand_daily_items + stock_rodeo_items
    # Keep the normal mix. Extra owner slots are for played, ended Daily cards
    # only. All day, spoiler, placeholder and prior statement checks ran above.
    cap = min(OWNER_GAME_CARDS_MAX_ITEMS, max(0, int(limit)))
    combined = ranked[:min(cap, GAME_CARDS_MAX_ITEMS)]
    if cap > GAME_CARDS_MAX_ITEMS:
        for item in ranked[GAME_CARDS_MAX_ITEMS:]:
            if item["item_key"].startswith("daily:"):
                combined.append(item)
                if len(combined) == cap:
                    break
    return build_game_cards_triage_spec(combined)
