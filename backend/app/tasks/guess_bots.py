"""The AI bots play today's Daily, once, just after its cards are set (#15273).

Each bot answers all fifteen cards in one request, with nothing to look things up in. One that has no
key, is refused, fails or gives an answer no player could give is left out for the day. The later runs
of the night ask only the bots that are still missing. ``MAX_USD_PER_NIGHT`` holds for all of them
together: what earlier runs spent is stored with the games. Nothing here runs while a reader waits.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import logging
import os
from typing import Any, Optional

from celery.exceptions import SoftTimeLimitExceeded

from app.services.durable_snapshots import publish_cas_snapshot, read_snapshot
from app.services.llm_request import JobBudget, complete_chat_detailed
from app.tasks.base import get_task_session
from app.utils.durable_state import DurableEnvelope, generation_for
from app.utils.guess_bots import (
    BOTS,
    SCHEMA_VERSION,
    Bot,
    build_messages,
    cards_fingerprint,
    games_for,
    pack_cards,
    read_game,
    snapshot_identity,
    spent_in,
)
from app.utils.guess_daily import (
    GuessEditionUnavailableError,
    get_or_freeze_daily_edition,
    today_pt,
)

logger = logging.getLogger(__name__)

#: The most one night's games may cost, every bot and every run together.
MAX_USD_PER_NIGHT = 1.00
#: Thinking and the fifteen answers together. An answer cut off here is no game.
MAX_OUTPUT_TOKENS = 8_000
REQUEST_TIMEOUT_S = 240.0
#: Google's own address for requests in the shape the OpenAI library sends.
GEMINI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai/"


def build_client(bot: Bot) -> Optional[Any]:
    """The bot's own provider, or None when this server has no key for it."""
    api_key = (os.getenv(bot.key_env) or "").strip()
    if not api_key:
        return None
    if bot.key == "fable":
        import anthropic

        return anthropic.Anthropic(api_key=api_key, timeout=REQUEST_TIMEOUT_S, max_retries=0)
    import openai

    if bot.key == "gemini":
        return openai.OpenAI(
            api_key=api_key, base_url=GEMINI_BASE_URL, timeout=REQUEST_TIMEOUT_S, max_retries=0
        )
    return openai.OpenAI(api_key=api_key, timeout=REQUEST_TIMEOUT_S, max_retries=0)


def play(bot: Bot, client: Any, cards: list[Any], day_iso: str, budget: JobBudget) -> Optional[dict]:
    """One request, one game. None when the reply is not a whole game."""
    from app.utils.guess_daily_writer import _extract_response_text

    result = complete_chat_detailed(
        "guess_bot_play",
        client,
        messages=build_messages(cards, day_iso),
        max_output_tokens=MAX_OUTPUT_TOKENS,
        temperature=0.0,
        max_retries=0,
        job_budget=budget,
        model_override=bot.model,
        **({"effort_override": "low"} if bot.key == "fable" else {}),
    )
    game = read_game(cards, _extract_response_text(result.response))
    logger.info(
        "guess_bot_played day_pt=%s bot=%s cost_usd=%s whole_game=%s",
        day_iso,
        bot.key,
        "unknown" if result.cost_usd is None else f"{result.cost_usd:.4f}",
        game is not None,
    )
    return game


async def _store(day_iso: str, cards: list[Any], key: Optional[str], game: Optional[dict], spent: float) -> bool:
    """Adds one bot's game, and what asking for it cost, to the day's row."""
    identity = snapshot_identity(day_iso)
    async with get_task_session() as db:
        read = await read_snapshot(
            db, identity, expected_version=SCHEMA_VERSION, max_age_s=float("inf")
        )
        if not read.ok and not read.missing:
            return False
        held = read.envelope
        payload = held.payload if held is not None else None
        games = games_for(payload, cards)
        if key is not None and game is not None:
            games[key] = game
        now = datetime.now(timezone.utc)
        generation = generation_for(now)
        if held is not None:
            generation = max(generation, held.generation + 1)
        result = await publish_cas_snapshot(
            db,
            DurableEnvelope.build(
                identity=identity,
                schema_version=SCHEMA_VERSION,
                payload={
                    "cards": cards_fingerprint(cards),
                    "games": games,
                    "spent_usd": round(spent_in(payload) + spent, 6),
                },
                generated_at=now,
                generation=generation,
                complete=True,
                source="guess_bots",
            ),
            expected_generation=held.generation if held is not None else None,
        )
    return result.get("status") == "ok"


async def run_play_guess_bots(*, now_utc: Optional[datetime] = None) -> dict[str, Any]:
    """Ask every bot that has no game yet on today's cards."""
    now = now_utc or datetime.now(timezone.utc)
    day = today_pt(now)
    day_iso = day.isoformat()
    async with get_task_session() as db:
        try:
            edition = await get_or_freeze_daily_edition(db, day, now_utc=now)
        except GuessEditionUnavailableError as exc:
            return {"terminal": "failed", "reason": f"no_cards:{exc}", "day_pt": day_iso}
        cards = pack_cards(edition.pack_json)
    if cards is None:
        return {"terminal": "failed", "reason": "not_fifteen_cards", "day_pt": day_iso}
    async with get_task_session() as db:
        read = await read_snapshot(
            db, snapshot_identity(day_iso), expected_version=SCHEMA_VERSION, max_age_s=float("inf")
        )
    if not read.ok and not read.missing:
        # What was spent tonight can't be read, so nothing more is.
        return {"terminal": "failed", "reason": f"unreadable:{read.status}", "day_pt": day_iso}
    payload = read.envelope.payload if read.envelope is not None else None
    played = list(games_for(payload, cards))
    before = spent_in(payload)
    budget = JobBudget(max(0.0, MAX_USD_PER_NIGHT - before))
    left_out: dict[str, str] = {}
    for bot in BOTS:
        if bot.key in played:
            continue
        client = build_client(bot)
        if client is None:
            left_out[bot.key] = f"no_key:{bot.key_env}"
            continue
        held = budget.spent_usd
        game: Optional[dict] = None
        try:
            game = await asyncio.to_thread(play, bot, client, cards, day_iso, budget)
            if game is None:
                left_out[bot.key] = "not_a_whole_game"
        except SoftTimeLimitExceeded:
            raise
        except Exception as exc:  # noqa: BLE001 - one bot's failure never costs the others their game
            from app.utils.guess_daily_writer import _sanitize_provider_error

            left_out[bot.key] = _sanitize_provider_error(exc)
        # Stored bot by bot, so a run cut short keeps what it paid for.
        stored = await _store(day_iso, cards, bot.key, game, budget.spent_usd - held)
        if game is not None and stored:
            played.append(bot.key)
        elif game is not None:
            left_out[bot.key] = "not_stored"
        if not stored:
            # What this run spent isn't written down, so a later bot could pass the night's limit.
            break
    for key, why in left_out.items():
        logger.warning("guess_bot_left_out day_pt=%s bot=%s why=%s", day_iso, key, why)
    logger.info(
        "guess_bots_night day_pt=%s played=%s spent_usd=%.4f",
        day_iso,
        ",".join(played) or "none",
        before + budget.spent_usd,
    )
    return {
        "terminal": "complete" if len(played) == len(BOTS) else "partial" if played else "failed",
        "day_pt": day_iso,
        "played": played,
        "left_out": left_out,
        "spent_usd": round(before + budget.spent_usd, 4),
    }
