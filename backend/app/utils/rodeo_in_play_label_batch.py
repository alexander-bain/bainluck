"""Dynamic ``Rodeo cards in play`` labeling batch (#15868, Call 378 item 3).

Walks the exact live bank served to players (`load_served_rodeo_cards`) using
Keep, Fix, Dull, and Drop triage buttons stored in ``ranking_grades``
(``surface="label_triage"``, ``slate_id="label-rodeo-in-play-v1"``). Answers
act immediately on the served bank with no new stored schema:

- Drop (``neither``) and Dull (``dull``) remove the card at once.
- Fix (``interesting``) hides the card until its wording is rewritten
  (``version`` incremented past the graded version, returning with ``:v<n>``).
- Keep (``shareable``) leaves the card in play.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Mapping, Sequence

from sqlalchemy.exc import DBAPIError, OperationalError
from sqlalchemy.ext.asyncio import AsyncSession

from app.utils.daily_label_set import is_placeholder_card_text, item_lacks_card_words
from app.utils.game_cards_label_batch import _game_card_triage_item
from app.utils.guess_rodeo_bank import (
    RODEO_MIN_LIVE_CARDS,
    RODEO_MIN_PER_TOPIC,
    RodeoBankUnavailableError,
    load_served_rodeo_cards,
    rodeo_card_item_key,
)

BATCH_RODEO_IN_PLAY = "label-rodeo-in-play-v1"
RODEO_IN_PLAY_SURFACE = "label_triage"
RODEO_IN_PLAY_QUESTION_KIND = "keep_fix_drop"
RODEO_IN_PLAY_BATCH_TITLE = "Rodeo cards in play"
RODEO_IN_PLAY_BATCH_SHORT_LABEL = "Rodeo in play"
RODEO_IN_PLAY_USED_FOR = (
    "Your answers change what stays in Rodeo: Drop takes a card out of play, Dull and Fix "
    "take a card out of play once Rodeo has enough cards without it, and Great and Keep leave it in. "
    "Fix notes go to the card writer review."
)
RODEO_IN_PLAY_INTRO = (
    "Cards players can be dealt in Rodeo right now. Judge each card on its own: "
    "Great and Keep leave it in play, Drop takes it out of play, and Fix or Dull takes it out of "
    "play once Rodeo has enough cards without it (Fix notes go to the card writer review)."
)
RODEO_IN_PLAY_INSTRUCTIONS: tuple[str, ...] = (
    "Great: One of the best. A card you would show a friend; leaves it in play.",
    "Keep: Good as it is; leaves the card in play.",
    "Fix: Good subject, wrong words. Takes it out of play once Rodeo has enough cards without it; say what to change in the note for the card writer.",
    "Dull: Accurate, not fun or surprising enough to play; takes it out of play once Rodeo has enough cards without it.",
    "Drop: Wrong, broken, or not worth fixing; takes it out of play.",
)
RODEO_IN_PLAY_CHOICES: tuple[dict[str, str], ...] = (
    {
        "value": "great",
        "label": "Great",
        "hint": "One of the best. A card you would show a friend; leaves it in play.",
    },
    {"value": "keep", "label": "Keep", "hint": "Good as it is; leaves it in play."},
    {
        "value": "fix",
        "label": "Fix",
        "hint": "Good subject, wrong words; takes it out of play once Rodeo has enough cards without it and logs your note.",
    },
    {
        "value": "dull",
        "label": "Dull",
        "hint": "Not fun or surprising enough; takes it out of play once Rodeo has enough cards without it.",
    },
    {"value": "drop", "label": "Drop", "hint": "Not worth fixing; takes it out of play."},
)
RODEO_IN_PLAY_MAX_ITEMS = 120


def _is_missing_table_error(exc: Exception) -> bool:
    msg = str(exc).lower()
    return "no such table" in msg or "undefinedtable" in msg or "does not exist" in msg


def _card_status_display(
    *,
    waiting_reason: str | None = None,
    retired_reason: str | None = None,
) -> str:
    if waiting_reason in ("dull", "fix"):
        grade_word = "Dull" if waiting_reason == "dull" else "Fix"
        return f"In play · your {grade_word} is saved"
    if retired_reason in ("drop", "dull", "fix"):
        grade_word = retired_reason.capitalize()
        return f"Out of play · you chose {grade_word}"
    return "In play"


def _waiting_footer_note(card_slug: str, ver_tag: str, source_word: str, *, waiting_reason: str | None) -> str:
    base = f"Card {card_slug}{ver_tag} ({source_word})"
    if waiting_reason in ("dull", "fix"):
        return (
            f"{base} · Rodeo keeps at least {RODEO_MIN_LIVE_CARDS} cards in play "
            f"and {RODEO_MIN_PER_TOPIC} in each topic, so this card stays until more are added."
        )
    return base


def _item_from_served_rodeo_card(
    card: Mapping[str, Any],
    *,
    waiting_reason: str | None = None,
    retired_reason: str | None = None,
) -> dict[str, Any] | None:
    prompt = str(card.get("prompt") or "").strip()
    if is_placeholder_card_text(prompt):
        return None
    card_id_num = card.get("card_id")
    if card_id_num is None:
        return None
    version = int(card.get("version") or 1)
    card_slug = str(card.get("id") or f"srv-{int(card_id_num)}")
    source = str(card.get("source") or "machine")
    topic = str(card.get("topic") or "Sports")
    sub = str(card.get("sub") or "").strip()
    clean_sub = "" if is_placeholder_card_text(sub) else sub
    ans = card.get("answer")
    pct = int(ans) if isinstance(ans, (int, float)) and not isinstance(ans, bool) else None
    source_word = "stock" if source == "daily_stock" else "machine"
    ver_tag = f" v{version}" if version > 1 else ""
    preview_rows: list[dict[str, Any]] = [
        {
            "label": "The answer",
            "percent": pct,
            "display_value": None if pct is not None else "Live at serve",
        },
        {
            "label": "Card status",
            "percent": None,
            "display_value": _card_status_display(
                waiting_reason=waiting_reason,
                retired_reason=retired_reason,
            ),
        },
    ]
    market_id = card.get("market_id")
    item = _game_card_triage_item(
        item_key=rodeo_card_item_key(int(card_id_num), version),
        category=f"Rodeo · {topic}",
        date_line=f"{card_slug}{ver_tag} · {source_word}",
        prompt_text=prompt,
        sub_text=clean_sub,
        preview_rows=preview_rows,
        footer_note=_waiting_footer_note(
            card_slug,
            ver_tag,
            source_word,
            waiting_reason=waiting_reason,
        ),
        source=f"guess_rodeo:{source}",
        issue_context=f"rodeo_id={card_slug}",
        market_ids=[int(market_id)] if market_id is not None else (),
    )
    item["prompt"] = "Great, keep, fix, dull, or drop this game card?"
    if item_lacks_card_words(item):
        return None
    return item


def build_rodeo_in_play_spec(items: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """Assemble the unified-labeling batch spec for live served Rodeo cards."""
    return {
        "batch_id": BATCH_RODEO_IN_PLAY,
        "surface": RODEO_IN_PLAY_SURFACE,
        "question_kind": RODEO_IN_PLAY_QUESTION_KIND,
        "title": RODEO_IN_PLAY_BATCH_TITLE,
        "short_label": RODEO_IN_PLAY_BATCH_SHORT_LABEL,
        "used_for": RODEO_IN_PLAY_USED_FOR,
        "intro": RODEO_IN_PLAY_INTRO,
        "instructions": list(RODEO_IN_PLAY_INSTRUCTIONS),
        "choices": [dict(c) for c in RODEO_IN_PLAY_CHOICES],
        "custom_mixer": "sequential",
        "skip_category_filter": True,
        "examples": [],
        "real_items": list(items),
        "planted_items": [],
        "known_clean_items": [],
    }


async def load_rodeo_in_play_spec(
    db: AsyncSession,
    *,
    now_utc: datetime | None = None,
    limit: int = RODEO_IN_PLAY_MAX_ITEMS,
    include_grade_retired: bool = False,
) -> dict[str, Any]:
    """Build ``label-rodeo-in-play-v1`` directly from live served Rodeo cards."""
    cards: list[dict[str, Any]] = []
    waiting_by_card: dict[int, str] = {}
    retired_by_card: dict[int, str] = {}
    try:
        if hasattr(db, "begin_nested"):
            async with db.begin_nested():
                payload = await load_served_rodeo_cards(
                    db,
                    now_utc=now_utc,
                    limit=limit,
                    include_all=False,
                    include_grade_retired=include_grade_retired,
                    include_waiting_reasons=True,
                )
        else:
            payload = await load_served_rodeo_cards(
                db,
                now_utc=now_utc,
                limit=limit,
                include_all=False,
                include_grade_retired=include_grade_retired,
                include_waiting_reasons=True,
            )
        cards = list(payload.get("cards") or ())
        waiting_by_card = {
            int(k): str(v) for k, v in (payload.get("waiting_behind_floor") or {}).items()
        }
        retired_by_card = {
            int(k): str(v) for k, v in (payload.get("retired_by_grade") or {}).items()
        }
    except RodeoBankUnavailableError:
        cards = []
    except (OperationalError, DBAPIError) as exc:
        if not _is_missing_table_error(exc):
            raise
        cards = []

    items: list[dict[str, Any]] = []
    for card in cards:
        cid_raw = card.get("card_id")
        cid = int(cid_raw) if cid_raw is not None else None
        item = _item_from_served_rodeo_card(
            card,
            waiting_reason=waiting_by_card.get(cid) if cid is not None else None,
            retired_reason=retired_by_card.get(cid) if cid is not None else None,
        )
        if item is not None:
            items.append(item)
    return build_rodeo_in_play_spec(items)
