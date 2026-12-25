"""Your Probability Radar: one person's saved picks in, their editions out (#16662).

The numbers come from ``app.utils.probability_radar``. This file reads the rows they
are worked out from, keeps each edition once it is earned, and asks a model for the
two or three sentences on top.

What it holds to:

* Every read is by the account number of the person asking. Nobody's row but their
  own is ever selected, and nothing about the person is sent to a model: only the
  finished numbers of one edition.
* An edition is kept as it was when it was earned, in one small document per person.
  Reading the radar is one document and four counts. A model is asked at most twice
  per edition, only from ``refresh``, never from a read and never from the feed.
* The plain report is written before any model is asked, so the card is complete
  whether the model answers, refuses, times out or says something it should not.
* "Could not be read" is never "has not played yet".
"""

from __future__ import annotations

import asyncio
import logging
import os
import time
from collections.abc import Awaitable, Callable, Iterable, Mapping
from datetime import UTC, date, datetime
from typing import Any, TypeVar

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.models import (
    FuturesMarket,
    GuessRodeoCard,
    GuessUserAnswer,
    GuessUserGame,
    RankingGrade,
)
from app.services import friends_round_service as rounds
from app.services.durable_snapshots import (
    STATUS_CAS_MISS,
    STATUS_OK,
    publish_cas_snapshot_in_txn,
    read_snapshot,
)
from app.services.llm_request import complete_chat
from app.services.taste_arena_service import TASTE_ARENA_SURFACE
from app.tasks.enrich_markets import DISCOVER_LLM_METADATA_KEY
from app.utils import probability_radar as radar
from app.utils import guess_skill_profile as skill_profile
from app.utils.async_llm import run_llm_off_loop
from app.utils.discover_llm_view import get_cu_v2_profile
from app.utils.durable_state import DurableEnvelope, generation_for
from app.utils.event_taxonomy import NON_SPORT_CATEGORIES
from app.utils.fun_flag import _parse_real_arena_market_id
from app.utils.guess_daily import today_pt

logger = logging.getLogger(__name__)

IDENTITY_PREFIX = "probability-radar:"
SCHEMA_VERSION = "probability-radar/v1"
MAX_AGE_S = 50 * 365 * 86_400

#: The newest rows an edition is worked out from.
MAX_ANSWERS = 2000
MAX_PICKS = 800
#: Editions kept: the newest to show, the one before it to say what moved.
KEPT_EDITIONS = 3
#: Markets a person has already played, kept so they are not offered again.
MAX_SEEN = 400
#: Times a model is asked for one edition's report, however often the page is opened.
MAX_SCOUT_ATTEMPTS = 2
SCOUT_TIMEOUT_S = 6.0
_CAS_TRIES = 4

MODEL, PLAIN = "model", "plain"

State = dict[str, Any]
T = TypeVar("T")


class RadarUnavailable(RuntimeError):
    """The radar could not be read or saved. Never the same as an empty one."""


class _Unchanged(Exception):
    """Raised by an edit that found nothing to change, so nothing is written."""


def identity(user_id: int) -> str:
    return f"{IDENTITY_PREFIX}{int(user_id)}"


def _grader(user_id: int) -> str:
    """The name every saved pair carries for the account that picked (#16556, 3A)."""
    return f"user:{int(user_id)}"


# ── One person's rows ───────────────────────────────────────────────────────


async def load_counts(
    db: AsyncSession, user_id: int, *, today: date
) -> tuple[dict[str, int], bool]:
    """How much this person has played and graded, and whether today's Daily is done."""
    games = (
        await db.execute(
            select(
                GuessUserGame.game_kind,
                func.count(),
                func.max(GuessUserGame.day_pt),
            )
            .where(GuessUserGame.user_id == user_id)
            .group_by(GuessUserGame.game_kind)
        )
    ).all()
    by_kind = {str(kind): (int(count), newest) for kind, count, newest in games}
    daily_rounds, newest_daily = by_kind.get("daily", (0, None))
    picks = await db.scalar(
        select(func.count())
        .select_from(GuessUserAnswer)
        .where(GuessUserAnswer.user_id == user_id)
    )
    pairs = await db.scalar(
        select(func.count())
        .select_from(RankingGrade)
        .where(
            RankingGrade.surface == TASTE_ARENA_SURFACE,
            RankingGrade.grader == _grader(user_id),
        )
    )
    counts = {
        "game_rounds": sum(count for count, _newest in by_kind.values()),
        "daily_rounds": daily_rounds,
        "game_picks": int(picks or 0),
        "graded_pairs": int(pairs or 0),
    }
    return counts, newest_daily is not None and newest_daily >= today


async def load_answers(db: AsyncSession, user_id: int) -> list[dict[str, Any]]:
    rows = (
        await db.execute(
            select(
                GuessUserAnswer.card_kind,
                GuessUserAnswer.topic,
                GuessUserAnswer.guess_value,
                GuessUserAnswer.answer_value,
                GuessUserAnswer.abs_error,
                GuessUserAnswer.is_correct,
                GuessUserAnswer.market_id,
                GuessUserAnswer.card_id,
            )
            .where(GuessUserAnswer.user_id == user_id)
            .order_by(GuessUserAnswer.answered_at.desc(), GuessUserAnswer.id.desc())
            .limit(MAX_ANSWERS)
        )
    ).all()
    return [
        {
            "card_kind": kind,
            "topic": topic,
            "guess_value": guess,
            "answer_value": answer,
            "abs_error": miss,
            "is_correct": right,
            "market_id": market_id,
            "card_id": card_id,
        }
        for kind, topic, guess, answer, miss, right, market_id, card_id in rows
    ]


async def load_played_markets(
    db: AsyncSession, answers: Iterable[Mapping[str, Any]]
) -> list[int]:
    """The markets this person has already played, newest first.

    A Rodeo or Showdown answer is saved under its card number, so its market is
    read from the card bank here (see ``radar.played_refs``). One read by key.
    """
    refs = radar.played_refs(answers)
    cards = sorted({number for kind, number in refs if kind == "card"})
    market_of_card: dict[int, int | None] = {}
    if cards:
        rows = (
            await db.execute(
                select(GuessRodeoCard.id, GuessRodeoCard.market_id).where(
                    GuessRodeoCard.id.in_(cards)
                )
            )
        ).all()
        market_of_card = {int(card): market for card, market in rows}
    return radar.played_markets(refs, market_of_card)


async def load_picks(db: AsyncSession, user_id: int) -> list[dict[str, Any]]:
    """This person's saved pairs: which cards, and which of them they called fun."""
    rows = (
        await db.execute(
            select(RankingGrade.served_card_json)
            .where(
                RankingGrade.surface == TASTE_ARENA_SURFACE,
                RankingGrade.grader == _grader(user_id),
            )
            .order_by(RankingGrade.graded_at.desc(), RankingGrade.id.desc())
            .limit(MAX_PICKS)
        )
    ).scalars()
    picks = []
    for saved in rows:
        if not isinstance(saved, Mapping):
            continue
        picks.append(
            {
                "verdict": saved.get("verdict"),
                # Only a live public market has a topic. A card from a private set
                # has a made-up number here and stays a card without one.
                "market_a": _parse_real_arena_market_id(saved.get("card_a_id")),
                "market_b": _parse_real_arena_market_id(saved.get("card_b_id")),
            }
        )
    return picks


async def load_market_topics(
    db: AsyncSession, market_ids: Iterable[int]
) -> dict[int, str]:
    """The radar topic of each of these markets, from what is stored with them."""
    ids = sorted({int(i) for i in market_ids})
    if not ids:
        return {}
    rows = (
        await db.execute(
            select(
                FuturesMarket.id,
                FuturesMarket.llm_sport_category,
                FuturesMarket.category,
                FuturesMarket.market_metadata[DISCOVER_LLM_METADATA_KEY],
            ).where(FuturesMarket.id.in_(ids))
        )
    ).all()
    topics: dict[int, str] = {}
    for market_id, llm_category, category, stored in rows:
        profile = get_cu_v2_profile({DISCOVER_LLM_METADATA_KEY: stored})
        key = radar.market_topic_key(
            (profile or {}).get("topic"),
            llm_category or category,
            non_sport_categories=NON_SPORT_CATEGORIES,
        )
        if key is not None:
            topics[int(market_id)] = key
    return topics


# ── The one document per person ─────────────────────────────────────────────


def _blank_state() -> State:
    return {"count": 0, "editions": []}


async def load_state(db: AsyncSession, user_id: int) -> tuple[State, int | None]:
    read = await read_snapshot(
        db, identity(user_id), expected_version=SCHEMA_VERSION, max_age_s=MAX_AGE_S
    )
    if read.missing:
        return _blank_state(), None
    if not read.ok or read.envelope is None:
        raise RadarUnavailable(read.status)
    return {**_blank_state(), **read.envelope.payload}, read.envelope.generation


async def _change(
    db: AsyncSession, user_id: int, edit: Callable[[State], Awaitable[T]]
) -> T | None:
    """Apply ``edit`` to one person's document and save it.

    An edit that raises ``_Unchanged`` writes nothing and gives None.
    """
    for _ in range(_CAS_TRIES):
        state, generation = await load_state(db, user_id)
        try:
            result = await edit(state)
        except _Unchanged:
            await db.rollback()
            return None
        now = datetime.now(UTC)
        saved = await publish_cas_snapshot_in_txn(
            db,
            DurableEnvelope.build(
                identity=identity(user_id),
                schema_version=SCHEMA_VERSION,
                payload=state,
                generated_at=now,
                source="probability_radar",
                generation=max(generation_for(now), (generation or 0) + 1),
            ),
            expected_generation=generation,
        )
        if saved["status"] == STATUS_OK:
            await db.commit()
            return result
        await db.rollback()
        if saved["status"] != STATUS_CAS_MISS:
            raise RadarUnavailable(saved["status"])
    raise RadarUnavailable("too many changes at once")


def _latest(state: State) -> dict[str, Any] | None:
    return state["editions"][-1] if state["editions"] else None


# ── What the page is sent ───────────────────────────────────────────────────


def _edition_view(edition: Mapping[str, Any]) -> dict[str, Any]:
    summary, number = edition["summary"], int(edition["number"])
    scout = edition["scout"]
    return {
        "number": number,
        "unlocked_at": edition["unlocked_at"],
        "scout": {"text": scout["text"], "written_by": scout["source"]},
        "accuracy": summary["accuracy"],
        "bias": summary["bias"],
        "taste": summary["taste"],
        "headline": radar.headline_facts(summary),
        "delta": summary.get("delta") or [],
        "delta_line": radar.delta_line(number, summary.get("delta") or []),
        "counts": radar.clean_counts(edition.get("counts")),
    }


#: The model's two or three sentences are OFF unless this setting says otherwise.
#: Without it no provider is ever asked: every edition carries the report written
#: by plain rules, whole and at once. Turning it on is the owner's line (a setting).
#: Editions made while it was off get their model report on the next visit after.
SCOUT_MODEL_ENV = "RADAR_SCOUT_MODEL_ENABLED"


def scout_model_on() -> bool:
    return os.getenv(SCOUT_MODEL_ENV, "").strip().lower() in {"1", "true", "yes", "on"}


def _scout_owed(edition: Mapping[str, Any] | None) -> bool:
    if edition is None or not scout_model_on():
        return False
    scout = edition["scout"]
    return scout["source"] == PLAIN and int(scout["attempts"]) < MAX_SCOUT_ATTEMPTS


def _wheelhouse(edition: Mapping[str, Any] | None) -> list[dict[str, Any]]:
    """Three live markets for this person's topics, from cards already in hand.

    Never waits for the cards: a pool that is not in hand yet is read in the
    background for the next visit, and this visit goes without.
    """
    if edition is None:
        return []
    pool = rounds.pool_in_hand()
    if pool is None:
        _warm_pool()
        return []
    cards = []
    for entry in pool:
        card = entry.card
        key = radar.market_topic_key(
            entry.leg.topic,
            card.get("llm_sport_category") or card.get("category"),
            non_sport_categories=NON_SPORT_CATEGORIES,
        )
        if key is None:
            continue
        lead = max(card["options"], key=lambda option: option["percent"])
        yes_no = card["kind"] == "yes_no"
        cards.append(
            {
                "market_id": card["market_id"],
                "topic": key,
                "title": card["title"],
                # A Yes-or-No card is its title and the chance of Yes.
                "answer": None if yes_no else lead["label"],
                "percent": (
                    next(o["percent"] for o in card["options"] if o["id"] == "yes")
                    if yes_no
                    else lead["percent"]
                ),
            }
        )
    return radar.pick_wheelhouse(
        cards,
        radar.wheelhouse_topics(edition["summary"]),
        seen=edition.get("seen") or (),
    )


#: After a try for the cards, no other try for this long, whether it worked or not.
WARM_EVERY_S = 60.0


def _now() -> float:
    return time.monotonic()


class _Warm:
    """The one background read of the live cards, and when it was last tried."""

    task: asyncio.Task | None = None
    tried_at: float | None = None


def _warm_pool() -> None:
    if _Warm.task is not None and not _Warm.task.done():
        return
    now = _now()
    if _Warm.tried_at is not None and now - _Warm.tried_at < WARM_EVERY_S:
        return
    _Warm.tried_at = now

    async def read() -> None:
        try:
            await rounds.load_pool()
        except Exception as exc:  # the card goes without its three markets, nothing else
            logger.info(
                "probability radar: live cards are not ready yet (%s)",
                type(exc).__name__,
            )

    _Warm.task = asyncio.get_running_loop().create_task(read())


def _page(
    state: State, counts: Mapping[str, int], *, can_grade: bool, daily_played: bool
) -> dict[str, Any]:
    latest = _latest(state)
    steps = radar.progress(
        counts,
        latest["counts"] if latest else None,
        editions=int(state["count"]),
        can_grade=can_grade,
        daily_played_today=daily_played,
    )
    return {
        "edition": _edition_view(latest) if latest else None,
        "progress": steps,
        # The page asks for a refresh when an edition is earned, or when the newest
        # one still has no report from a model and one may still be asked for.
        "refresh": bool(steps["earned"] or _scout_owed(latest)),
        "wheelhouse": _wheelhouse(latest),
    }


async def read_radar(
    db: AsyncSession, *, user_id: int, can_grade: bool, today: date | None = None
) -> dict[str, Any]:
    """The radar as it stands. Changes nothing and asks no model."""
    counts, daily_played = await _counts(db, user_id, today)
    state, _generation = await load_state(db, user_id)
    return _page(state, counts, can_grade=can_grade, daily_played=daily_played)


async def read_skill_profile(db: AsyncSession, *, user_id: int) -> dict[str, Any]:
    """Read this person's hierarchical game skill profile (#16674).

    Read-only: writes nothing and asks no model. Backfills missing row topics
    from stored market profiles only when an answer row has a blank topic.
    """
    try:
        answers = await load_answers(db, user_id)
        missing_topic_rows = [
            row for row in answers if not str(row.get("topic") or "").strip()
        ]
        if missing_topic_rows:
            refs = radar.played_refs(missing_topic_rows)
            cards = sorted({num for kind, num in refs if kind == "card"})
            market_of_card: dict[int, int | None] = {}
            if cards:
                rows = (
                    await db.execute(
                        select(GuessRodeoCard.id, GuessRodeoCard.market_id).where(
                            GuessRodeoCard.id.in_(cards)
                        )
                    )
                ).all()
                market_of_card = {int(card): market for card, market in rows}
            market_ids: set[int] = set()
            for row in missing_topic_rows:
                raw_mid = row.get("market_id")
                raw_cid = row.get("card_id")
                mid: int | None = None
                if isinstance(raw_mid, int) and raw_mid > 0:
                    mid = raw_mid
                elif isinstance(raw_cid, int) and raw_cid in market_of_card:
                    mid = market_of_card[raw_cid]
                if mid is not None and mid > 0:
                    market_ids.add(int(mid))
            topic_by_market = await load_market_topics(db, market_ids)
            if topic_by_market:
                for row in missing_topic_rows:
                    raw_mid = row.get("market_id")
                    raw_cid = row.get("card_id")
                    mid = (
                        raw_mid
                        if isinstance(raw_mid, int) and raw_mid > 0
                        else market_of_card.get(raw_cid)
                        if isinstance(raw_cid, int)
                        else None
                    )
                    if mid is not None and int(mid) in topic_by_market:
                        row["topic"] = topic_by_market[int(mid)]
    except Exception as exc:
        raise RadarUnavailable("skill") from exc
    return skill_profile.build_skill_profile(answers)


async def _counts(
    db: AsyncSession, user_id: int, today: date | None
) -> tuple[dict[str, int], bool]:
    """Read first, before the document: reading that puts a short time limit on the
    rest of its transaction, and these counts must not be cut off by it."""
    try:
        return await load_counts(db, user_id, today=today or today_pt())
    except Exception as exc:
        raise RadarUnavailable("counts") from exc


# ── Earning an edition, and its report ──────────────────────────────────────


async def _new_edition(
    db: AsyncSession, user_id: int, counts: Mapping[str, int]
) -> Callable[[State], Awaitable[None]]:
    """Work an edition out now, and return the edit that adds it if it is still earned."""
    answers = await load_answers(db, user_id)
    picks = await load_picks(db, user_id)
    markets = {
        market
        for pick in picks
        for market in (pick["market_a"], pick["market_b"])
        if market is not None
    }
    topics = await load_market_topics(db, markets)
    summary = radar.build_summary(
        answers,
        [
            {
                "verdict": pick["verdict"],
                "topic_a": topics.get(pick["market_a"]),
                "topic_b": topics.get(pick["market_b"]),
            }
            for pick in picks
        ],
        counts,
    )
    seen = await load_played_markets(db, answers) + sorted(markets)
    # Reading is done. Nothing is held open while the document is changed.
    await db.rollback()

    async def edit(state: State) -> None:
        latest = _latest(state)
        # Asked again, by a second tab or a second tap: the edition is already there.
        if latest is not None and not radar.progress(
            counts,
            latest["counts"],
            editions=int(state["count"]),
            can_grade=True,
            daily_played_today=True,
        )["earned"]:
            raise _Unchanged
        number = int(state["count"]) + 1
        made = dict(summary)
        made["delta"] = radar.edition_delta(latest["summary"] if latest else None, made)
        state["count"] = number
        state["editions"] = [
            *state["editions"],
            {
                "number": number,
                "unlocked_at": datetime.now(UTC).isoformat(),
                "counts": radar.clean_counts(counts),
                "summary": made,
                "seen": list(dict.fromkeys(seen))[:MAX_SEEN],
                "scout": {
                    "text": radar.fallback_scout_report(made, number=number),
                    "source": PLAIN,
                    "attempts": 0,
                },
            },
        ][-KEPT_EDITIONS:]

    return edit


def _ask_model(messages: list[dict[str, str]]) -> str | None:
    """One request, off the event loop. None when no model can be asked."""
    from app.services.llm import _get_client

    client = _get_client()
    if client is None:
        return None
    try:
        client = client.with_options(timeout=SCOUT_TIMEOUT_S)
    except Exception:  # pragma: no cover - an SDK without per-call options
        pass
    response = complete_chat(
        "radar_scout_report",
        client,
        max_output_tokens=180,
        temperature=0.4,
        max_retries=0,
        messages=messages,
    )
    return response.choices[0].message.content


async def write_scout_report(summary: Mapping[str, Any], *, number: int) -> str | None:
    """A model's two or three sentences about these numbers, or None.

    None for every way it can go wrong: no model, no budget, too slow, an error, or
    words that break a rule. The plain report stays in that case. While the
    setting is off it asks nobody, whoever calls it.
    """
    if not scout_model_on():
        return None
    try:
        text = await asyncio.wait_for(
            run_llm_off_loop(_ask_model, radar.scout_prompt(summary, number=number)),
            timeout=SCOUT_TIMEOUT_S + 1.0,
        )
    except Exception as exc:  # noqa: BLE001 - the report is extra, the card is not
        logger.info("probability radar: no report from a model (%s)", type(exc).__name__)
        return None
    return radar.clean_scout_text(text, summary, number=number)


async def _scout(db: AsyncSession, user_id: int) -> None:
    """Ask a model for the newest edition's report, if one may still be asked for."""

    async def take_a_turn(state: State) -> tuple[int, dict[str, Any]]:
        latest = _latest(state)
        if latest is None or not _scout_owed(latest):
            raise _Unchanged
        # Counted before the model is asked, so two tabs cannot both ask.
        latest["scout"]["attempts"] = int(latest["scout"]["attempts"]) + 1
        return int(latest["number"]), latest["summary"]

    turn = await _change(db, user_id, take_a_turn)
    if turn is None:
        return
    number, summary = turn
    text = await write_scout_report(summary, number=number)
    if text is None:
        return

    async def keep(state: State) -> None:
        latest = _latest(state)
        if latest is None or int(latest["number"]) != number:
            raise _Unchanged
        latest["scout"]["text"] = text
        latest["scout"]["source"] = MODEL

    await _change(db, user_id, keep)


async def refresh_radar(
    db: AsyncSession, *, user_id: int, can_grade: bool, today: date | None = None
) -> dict[str, Any]:
    """Add the edition this person has earned, then try for a model's report on it.

    Safe to call at any time and any number of times: an edition is added once, and
    a model is asked at most ``MAX_SCOUT_ATTEMPTS`` times for it.
    """
    counts, daily_played = await _counts(db, user_id, today)
    state, _generation = await load_state(db, user_id)
    latest = _latest(state)
    earned = radar.progress(
        counts,
        latest["counts"] if latest else None,
        editions=int(state["count"]),
        can_grade=can_grade,
        daily_played_today=daily_played,
    )["earned"]
    # The document's read put a short time limit on this transaction. End it, so
    # the longer reads below get the usual one.
    await db.rollback()
    if earned:
        try:
            edit = await _new_edition(db, user_id, counts)
        except Exception as exc:
            raise RadarUnavailable("rows") from exc
        await _change(db, user_id, edit)
        state, _generation = await load_state(db, user_id)
        await db.rollback()
    if _scout_owed(_latest(state)):
        try:
            await _scout(db, user_id)
        except RadarUnavailable:
            # The edition is saved with its plain report. The model's can come later.
            logger.warning("probability radar: report for account %d not saved", user_id)
            await db.rollback()
    state, _generation = await load_state(db, user_id)
    return _page(state, counts, can_grade=can_grade, daily_played=daily_played)


async def read_skill_profile(db: AsyncSession, *, user_id: int) -> dict[str, Any]:
    """Read this person's hierarchical game skill profile (#16674).

    Read-only: writes nothing and asks no model. Backfills missing row topics
    from stored market profiles only when an answer row has a blank topic.
    """
    try:
        answers = await load_answers(db, user_id)
        missing_topic_rows = [
            row for row in answers if not str(row.get("topic") or "").strip()
        ]
        if missing_topic_rows:
            refs = radar.played_refs(missing_topic_rows)
            cards = sorted({num for kind, num in refs if kind == "card"})
            market_of_card: dict[int, int | None] = {}
            if cards:
                rows = (
                    await db.execute(
                        select(GuessRodeoCard.id, GuessRodeoCard.market_id).where(
                            GuessRodeoCard.id.in_(cards)
                        )
                    )
                ).all()
                market_of_card = {int(card): market for card, market in rows}
            market_ids: set[int] = set()
            for row in missing_topic_rows:
                raw_mid = row.get("market_id")
                raw_cid = row.get("card_id")
                mid: int | None = None
                if isinstance(raw_mid, int) and raw_mid > 0:
                    mid = raw_mid
                elif isinstance(raw_cid, int) and raw_cid in market_of_card:
                    mid = market_of_card[raw_cid]
                if mid is not None and mid > 0:
                    market_ids.add(int(mid))
            topic_by_market = await load_market_topics(db, market_ids)
            if topic_by_market:
                for row in missing_topic_rows:
                    raw_mid = row.get("market_id")
                    raw_cid = row.get("card_id")
                    mid = (
                        raw_mid
                        if isinstance(raw_mid, int) and raw_mid > 0
                        else market_of_card.get(raw_cid)
                        if isinstance(raw_cid, int)
                        else None
                    )
                    if mid is not None and int(mid) in topic_by_market:
                        row["topic"] = topic_by_market[int(mid)]
    except Exception as exc:
        raise RadarUnavailable("skill") from exc
    return skill_profile.build_skill_profile(answers)
