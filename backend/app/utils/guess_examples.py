"""Live first-screen examples for Oddly Fun (/guess/start & Play Door, #15061, 695: A)."""

from __future__ import annotations

import inspect
import json
import re
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Optional, Sequence

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

import app.utils.guess_daily as guess_daily
from app.models.models import GuessDailyEdition

FIRST_SCREEN_EXAMPLES_PATH = (
    Path(__file__).resolve().parents[2] / "data" / "guess" / "first_screen_examples.json"
)
MIN_EXAMPLE_PERCENT = 3
MAX_EXAMPLE_PERCENT = 97
REQUIRED_EXAMPLE_COUNT = 3

_SPORT_EMOJI_EXACT: dict[str, str] = {
    "hockey": "🏒",
    "ice_hockey": "🏒",
    "nhl": "🏒",
    "basketball": "🏀",
    "nba": "🏀",
    "ncaab": "🏀",
    "wncaab": "🏀",
    "wnba": "🏀",
    "football": "🏈",
    "american_football": "🏈",
    "nfl": "🏈",
    "ncaaf": "🏈",
    "baseball": "⚾",
    "mlb": "⚾",
    "soccer": "⚽",
    "epl": "⚽",
    "mls": "⚽",
    "champions_league": "⚽",
    "la_liga": "⚽",
    "bundesliga": "⚽",
    "serie_a": "⚽",
    "ligue_1": "⚽",
    "golf": "⛳",
    "pga": "⛳",
    "tennis": "🎾",
    "atp": "🎾",
    "wta": "🎾",
}

_SPORT_EMOJI_PREFIXES: tuple[tuple[str, str], ...] = (
    ("icehockey", "🏒"),
    ("basketball", "🏀"),
    ("americanfootball", "🏈"),
    ("baseball", "⚾"),
    ("soccer", "⚽"),
    ("golf", "⛳"),
    ("tennis", "🎾"),
)

_SPECIFIC_CATEGORY_EMOJI: dict[str, str] = {
    "music": "🎵",
    "grammy": "🎵",
    "grammys": "🎵",
    "space": "🚀",
    "aerospace": "🚀",
    "nasa": "🚀",
    "weather": "⛅",
    "climate": "⛅",
    "meteorology": "⛅",
    "science": "🔬",
}

_GENERAL_CATEGORY_EMOJI: dict[str, str] = {
    "film": "🎬",
    "films": "🎬",
    "movie": "🎬",
    "movies": "🎬",
    "awards": "🎬",
    "oscar": "🎬",
    "oscars": "🎬",
    "emmys": "🎬",
    "entertainment": "🎬",
    "economy": "📊",
    "economics": "📊",
    "finance": "📊",
    "macro": "📊",
    "macroeconomics": "📊",
    "markets": "📊",
    "business": "📊",
    "election": "🗳️",
    "elections": "🗳️",
    "politics": "🗳️",
    "government": "🗳️",
    "us_politics": "🗳️",
    "tech": "💻",
    "technology": "💻",
    "ai": "💻",
    "artificial_intelligence": "💻",
}


def _match_sport_emoji(token: str) -> Optional[str]:
    if token in _SPORT_EMOJI_EXACT:
        return _SPORT_EMOJI_EXACT[token]
    for prefix, emoji in _SPORT_EMOJI_PREFIXES:
        if token.startswith(prefix):
            return emoji
    return None


def example_emoji_for_market(detail: Optional[Mapping[str, Any]]) -> Optional[str]:
    """Return one category/sport emoji character for a market detail, or None if none fits."""
    if not isinstance(detail, Mapping):
        return None

    tokens: list[str] = []
    for key in ("sport", "llm_sport_category", "category"):
        raw = detail.get(key)
        if isinstance(raw, str):
            norm = raw.strip().lower().replace("-", "_").replace(" ", "_")
            if norm and norm not in tokens:
                tokens.append(norm)
    raw_tags = detail.get("category_tags")
    if isinstance(raw_tags, Sequence) and not isinstance(raw_tags, (str, bytes)):
        for tag in raw_tags:
            if not isinstance(tag, str):
                continue
            cleaned = tag.strip().lower()
            if cleaned.startswith(("sport:", "category:")):
                cleaned = cleaned.split(":", 1)[1].strip()
            else:
                continue
            norm = cleaned.replace("-", "_").replace(" ", "_")
            if norm and norm not in tokens:
                tokens.append(norm)

    for tok in tokens:
        sport_hit = _match_sport_emoji(tok)
        if sport_hit is not None:
            return sport_hit

    # Check niche categories (music, space, weather) before broader buckets (entertainment, tech).
    niche_order = [
        tok for tok in tokens[1:] if tok
    ] + ([tokens[0]] if tokens else [])
    for tok in niche_order:
        if tok in _SPECIFIC_CATEGORY_EMOJI:
            return _SPECIFIC_CATEGORY_EMOJI[tok]

    for tok in niche_order:
        if tok in _GENERAL_CATEGORY_EMOJI:
            return _GENERAL_CATEGORY_EMOJI[tok]

    return None


def load_first_screen_examples_config(path: Optional[Path] = None) -> dict[str, Any]:
    """Load the static group-ordered first-screen example candidates JSON."""
    target = FIRST_SCREEN_EXAMPLES_PATH if path is None else path
    with target.open("r", encoding="utf-8") as fh:
        data = json.load(fh)
    if not isinstance(data, dict) or not isinstance(data.get("groups"), list):
        raise ValueError("Invalid first_screen_examples.json structure.")
    return data


def _collect_pack_market_ids(pack_json: Any) -> set[int]:
    ids: set[int] = set()
    if not isinstance(pack_json, Mapping):
        return ids
    for card in pack_json.get("cards") or ():
        if not isinstance(card, Mapping):
            continue
        raw_mid = card.get("market_id")
        if isinstance(raw_mid, int) and not isinstance(raw_mid, bool):
            ids.add(raw_mid)
        for target in card.get("follow_targets") or ():
            if isinstance(target, Mapping):
                mid = target.get("market_id")
                if isinstance(mid, int) and not isinstance(mid, bool):
                    ids.add(mid)
        src = card.get("source")
        if isinstance(src, Mapping):
            mid = src.get("market_id")
            if isinstance(mid, int) and not isinstance(mid, bool):
                ids.add(mid)
        for opt in card.get("options") or ():
            if isinstance(opt, Mapping):
                mid = opt.get("market_id")
                if isinstance(mid, int) and not isinstance(mid, bool):
                    ids.add(mid)
    return ids


def _collect_snapshot_market_ids(snapshot_json: Any) -> set[int]:
    ids: set[int] = set()
    if not isinstance(snapshot_json, Sequence) or isinstance(snapshot_json, (str, bytes)):
        return ids
    for row in snapshot_json:
        if not isinstance(row, Mapping):
            continue
        mid = row.get("market_id")
        if isinstance(mid, int) and not isinstance(mid, bool):
            ids.add(mid)
    return ids


def collect_excluded_market_ids(
    day_pt: date,
    *,
    schedule: Optional[Mapping[str, Any]] = None,
    edition: Optional[GuessDailyEdition] = None,
) -> set[int]:
    """Return market IDs in today's frozen edition or any scheduled day >= day_pt."""
    excluded: set[int] = set()
    sched = schedule if schedule is not None else guess_daily.load_daily_schedule()
    days = sched.get("days") if isinstance(sched, Mapping) else None
    if isinstance(days, Mapping):
        for raw_day, raw_entry in days.items():
            if not isinstance(raw_day, str) or not isinstance(raw_entry, Mapping):
                continue
            try:
                entry_day = date.fromisoformat(raw_day)
            except ValueError:
                continue
            if entry_day >= day_pt:
                excluded.update(guess_daily._schedule_market_ids(raw_entry))

    if edition is not None:
        excluded.update(_collect_snapshot_market_ids(getattr(edition, "source_snapshot", None)))
        excluded.update(_collect_pack_market_ids(getattr(edition, "pack_json", None)))
    return excluded


def _extract_card_texts(card: Mapping[str, Any]) -> list[str]:
    texts: list[str] = []
    for key in ("prompt", "statement", "short", "sub"):
        val = card.get(key)
        if isinstance(val, str) and val.strip():
            texts.append(val)
    for opt in card.get("options") or ():
        if not isinstance(opt, Mapping):
            continue
        for key in ("label", "short"):
            val = opt.get(key)
            if isinstance(val, str) and val.strip():
                texts.append(val)
    return texts


def collect_excluded_subject_text(
    day_pt: date,
    *,
    schedule: Optional[Mapping[str, Any]] = None,
    edition: Optional[GuessDailyEdition] = None,
) -> str:
    """Gather lowercased card/choice text from today's frozen edition and scheduled days >= day_pt."""
    parts: list[str] = []
    sched = schedule if schedule is not None else guess_daily.load_daily_schedule()
    days = sched.get("days") if isinstance(sched, Mapping) else None
    if isinstance(days, Mapping):
        for raw_day, raw_entry in days.items():
            if not isinstance(raw_day, str) or not isinstance(raw_entry, Mapping):
                continue
            try:
                entry_day = date.fromisoformat(raw_day)
            except ValueError:
                continue
            if entry_day < day_pt:
                continue
            for bucket_name in ("step_cards", "spares"):
                bucket = raw_entry.get(bucket_name)
                if not isinstance(bucket, Mapping):
                    continue
                for tmpls in bucket.values():
                    for tmpl in tmpls or ():
                        if isinstance(tmpl, Mapping):
                            parts.extend(_extract_card_texts(tmpl))

    if edition is not None and isinstance(getattr(edition, "pack_json", None), Mapping):
        for card in edition.pack_json.get("cards") or ():
            if isinstance(card, Mapping):
                parts.extend(_extract_card_texts(card))

    return "\n".join(parts).lower()


def _entry_matches_excluded_subjects(entry: Mapping[str, Any], excluded_text: str) -> bool:
    if not excluded_text:
        return False
    raw_words = entry.get("subject_words")
    if not isinstance(raw_words, Sequence) or isinstance(raw_words, (str, bytes)):
        return False
    for raw in raw_words:
        if not isinstance(raw, str):
            continue
        term = raw.strip().lower()
        if not term:
            continue
        if re.search(rf"(?<!\w){re.escape(term)}(?!\w)", excluded_text):
            return True
    return False


async def _load_today_edition(db: Optional[AsyncSession], day_pt: date) -> Optional[GuessDailyEdition]:
    if db is None:
        return None
    res = db.execute(select(GuessDailyEdition).where(GuessDailyEdition.day_pt == day_pt))
    if inspect.isawaitable(res):
        res = await res
    return res.scalars().first()


async def resolve_first_screen_examples(
    db: Optional[AsyncSession],
    *,
    today_pt: Optional[date] = None,
    now: Optional[datetime] = None,
    config: Optional[Mapping[str, Any]] = None,
    schedule: Optional[Mapping[str, Any]] = None,
    market_details: Optional[Mapping[int, Mapping[str, Any]]] = None,
) -> list[dict[str, Any]]:
    """Resolve up to three live `{percent, clause}` examples, or return `[]`.

    Picks the first usable candidate from each of the three groups in
    ``first_screen_examples.json``. Never returns 1 or 2 items, never fabricates
    a price, never makes an LLM call, and skips markets that are not open, have
    whole percent outside ``[3, 97]``, or appear in today's frozen edition or
    any hand-written day from today on.
    """
    target_day = today_pt or guess_daily.today_pt()
    ref_utc = now or datetime.now(timezone.utc)
    if ref_utc.tzinfo is None:
        ref_utc = ref_utc.replace(tzinfo=timezone.utc)

    cfg = config if config is not None else load_first_screen_examples_config()
    groups = cfg.get("groups") if isinstance(cfg, Mapping) else None
    if not isinstance(groups, Sequence) or len(groups) != REQUIRED_EXAMPLE_COUNT:
        return []

    edition = await _load_today_edition(db, target_day)
    excluded_ids = collect_excluded_market_ids(
        target_day,
        schedule=schedule,
        edition=edition,
    )
    excluded_subject_text = collect_excluded_subject_text(
        target_day,
        schedule=schedule,
        edition=edition,
    )

    picked: list[dict[str, Any]] = []
    chosen_market_ids: set[int] = set()

    for group in groups:
        if not isinstance(group, Mapping):
            return []
        entries = group.get("entries")
        if not isinstance(entries, Sequence):
            return []

        picked_for_group: Optional[dict[str, Any]] = None
        for entry in entries:
            if not isinstance(entry, Mapping):
                continue
            raw_mid = entry.get("market_id")
            outcome_name = entry.get("outcome")
            clause = entry.get("clause")
            from app.utils.daily_label_set import is_placeholder_card_text

            if (
                isinstance(raw_mid, bool)
                or not isinstance(raw_mid, int)
                or not isinstance(outcome_name, str)
                or not outcome_name.strip()
                or not isinstance(clause, str)
                or is_placeholder_card_text(clause)
            ):
                continue
            if raw_mid in excluded_ids or raw_mid in chosen_market_ids:
                continue
            if _entry_matches_excluded_subjects(entry, excluded_subject_text):
                continue

            if market_details is not None:
                details = market_details
            else:
                if db is None:
                    continue
                details = await guess_daily.load_site_market_details(db, [raw_mid])

            resolved = guess_daily._read_outcome_percent(details, raw_mid, outcome_name, ref_utc)
            if resolved is None:
                continue
            pct = int(resolved[0])
            if not (MIN_EXAMPLE_PERCENT <= pct <= MAX_EXAMPLE_PERCENT):
                continue
            if pct <= 0 or pct >= 100:
                continue

            chosen_market_ids.add(raw_mid)
            picked_for_group = {
                "percent": pct,
                "clause": clause.strip(),
            }
            emoji = example_emoji_for_market(details.get(raw_mid))
            if emoji is not None:
                picked_for_group["emoji"] = emoji
            break

        if picked_for_group is None:
            return []
        picked.append(picked_for_group)

    return picked if len(picked) == REQUIRED_EXAMPLE_COUNT else []
