"""Your Probability Radar: one person's saved picks in, their editions out (#16662).

The numbers and the first sentence come from ``app.utils.probability_radar``. This file
reads the rows they are worked out from, keeps each edition once it is earned, and may
ask a model for two or three more sentences.

What it holds to:

* Every read is by the account number of the person asking. Nobody's row but their
  own is ever selected, and nothing about the person is sent to a model: only the
  finished numbers of one edition.
* Only the first guess on a market counts, in every number and every sentence: after
  it the market's number was shown. An edition saved before this rule is put right once.
* An edition is otherwise kept as it was when it was earned, in one small document per
  person. Reading the radar is that document, four counts, what was played since and
  what is waiting to be played. A model is asked at most twice per edition, only from
  ``refresh``, never from a read and never from the feed.
* A market this person has played is never offered to them, whichever game it was in,
  and neither is one that waits in a game they have open: the card prints its number.
  When that cannot be read, no market is offered.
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
from datetime import UTC, date, datetime, timedelta
from typing import Any, TypeVar

from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.models import (
    FuturesMarket,
    GuessDailyEdition,
    GuessRodeoCard,
    GuessUserAnswer,
    GuessUserGame,
    RankingGrade,
)
from app.services import friends_round_service as rounds
from app.services import radar_niches_service as niche_facts
from app.services import taste_arena_service as arena
from app.services.guess_markets import daily_card_markets, markets_behind
from app.services.durable_snapshots import (
    STATUS_CAS_MISS,
    STATUS_OK,
    publish_cas_snapshot_in_txn,
    read_snapshot,
)
from app.services.llm_request import complete_chat, finished_text
from app.services.taste_arena_service import TASTE_ARENA_SURFACE
from app.tasks.enrich_markets import DISCOVER_LLM_METADATA_KEY
from app.utils import probability_radar as radar
from app.utils import guess_skill_profile as skill_profile
from app.utils import radar_niches as niches
from app.utils.async_llm import run_llm_off_loop
from app.utils.discover_llm_view import get_cu_v2_profile
from app.utils.durable_state import DurableEnvelope, generation_for
from app.utils.event_taxonomy import NON_SPORT_CATEGORIES
from app.utils.fun_flag import _parse_real_arena_market_id
from app.utils.guess_daily import FIVE_CARD_DAY_KIND, today_pt

logger = logging.getLogger(__name__)

IDENTITY_PREFIX = "probability-radar:"
SCHEMA_VERSION = "probability-radar/v1"
MAX_AGE_S = 50 * 365 * 86_400

#: The newest rows an edition is worked out from.
MAX_ANSWERS = 2000
MAX_PICKS = 800
#: Editions kept: the newest to show, the one before it to say what moved.
KEPT_EDITIONS = 3
#: Markets a person has already played or judged, kept so they are not offered again.
#: Each edition adds to the last one's. Only the newest edition has them.
MAX_SEEN = 20_000
#: Read back this much further than the edition, for a game that was being saved then.
SEEN_OVERLAP = timedelta(minutes=10)
#: Times the counts by niche are tried for one edition, however often it is opened.
MAX_SPECIFIC_TRIES = 3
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
            .where(
                GuessUserGame.user_id == user_id,
                GuessUserGame.game_kind != FIVE_CARD_DAY_KIND,
            )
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


async def load_answers(
    db: AsyncSession,
    user_id: int,
    *,
    exclude_day: date | None = None,
    until: datetime | None = None,
) -> list[dict[str, Any]]:
    stmt = select(
        GuessUserAnswer.card_kind,
        GuessUserAnswer.topic,
        GuessUserAnswer.guess_value,
        GuessUserAnswer.answer_value,
        GuessUserAnswer.abs_error,
        GuessUserAnswer.is_correct,
        GuessUserAnswer.market_id,
        GuessUserAnswer.card_id,
        GuessUserAnswer.game_kind,
        GuessUserAnswer.day_pt,
    ).where(GuessUserAnswer.user_id == user_id)
    if until is not None:
        stmt = stmt.where(GuessUserAnswer.answered_at <= until)
    if exclude_day is not None:
        # Cut off at the first saved answer of that Daily edition so both the
        # edition itself AND any later Showdown/Rodeo/Daily played afterward are
        # excluded — keeping the saved edition's chart permanently stable (#16694).
        cutoff = (
            await db.execute(
                select(GuessUserAnswer.answered_at, GuessUserAnswer.id)
                .where(
                    GuessUserAnswer.user_id == user_id,
                    GuessUserAnswer.game_kind == "daily",
                    GuessUserAnswer.day_pt == exclude_day,
                )
                .order_by(GuessUserAnswer.answered_at.asc(), GuessUserAnswer.id.asc())
                .limit(1)
            )
        ).first()
        if cutoff is not None:
            cutoff_at, cutoff_id = cutoff
            stmt = stmt.where(
                or_(
                    GuessUserAnswer.answered_at < cutoff_at,
                    and_(
                        GuessUserAnswer.answered_at == cutoff_at,
                        GuessUserAnswer.id < cutoff_id,
                    ),
                )
            )
    rows = (
        await db.execute(
            stmt.order_by(GuessUserAnswer.answered_at.desc(), GuessUserAnswer.id.desc())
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
            "game_kind": game_kind,
            "day_pt": day_pt,
        }
        for (
            kind,
            topic,
            guess,
            answer,
            miss,
            right,
            market_id,
            card_id,
            game_kind,
            day_pt,
        ) in rows
    ]


async def load_picks(
    db: AsyncSession, user_id: int, *, until: datetime | None = None
) -> list[dict[str, Any]]:
    """This person's saved pairs: which cards, and which of them they called fun."""
    stmt = select(RankingGrade.served_card_json).where(
        RankingGrade.surface == TASTE_ARENA_SURFACE,
        RankingGrade.grader == _grader(user_id),
    )
    if until is not None:
        stmt = stmt.where(RankingGrade.graded_at <= until)
    rows = (
        await db.execute(
            stmt.order_by(RankingGrade.graded_at.desc(), RankingGrade.id.desc()).limit(
                MAX_PICKS
            )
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


async def load_played(
    db: AsyncSession, user_id: int, *, since: datetime | None = None
) -> list[int]:
    """Every market this person has guessed on or judged since then, newest first."""
    answered = select(
        GuessUserAnswer.card_id,
        GuessUserAnswer.game_kind,
        GuessUserAnswer.day_pt,
        GuessUserAnswer.market_id,
    ).where(GuessUserAnswer.user_id == user_id)
    judged = select(RankingGrade.item_key).where(
        RankingGrade.surface == TASTE_ARENA_SURFACE,
        RankingGrade.grader == _grader(user_id),
    )
    if since is not None:
        answered = answered.where(GuessUserAnswer.answered_at >= since)
        judged = judged.where(RankingGrade.graded_at >= since)
    answers = (
        await db.execute(
            answered.order_by(
                GuessUserAnswer.answered_at.desc(), GuessUserAnswer.id.desc()
            ).limit(MAX_SEEN)
        )
    ).all()
    pairs = (
        await db.execute(
            judged.order_by(RankingGrade.graded_at.desc(), RankingGrade.id.desc()).limit(
                MAX_SEEN
            )
        )
    ).scalars()
    behind = await markets_behind(db, [row._mapping for row in answers])
    played = dict.fromkeys(market for found in behind for market in found)
    for pair in pairs:  # "31:32", the two cards of the pair
        for card in str(pair or "").split(":"):
            if (market := _parse_real_arena_market_id(card)) is not None:
                played.setdefault(market)
    return list(played)


async def load_waiting(db: AsyncSession, user_id: int) -> set[int]:
    """Markets on cards this person may be about to guess: today's Daily, and the pairs
    they were dealt in the friends round, the Arena and its Practice. Theirs is an open
    number, and a radar card would give it away."""
    editions = (
        await db.execute(
            select(GuessDailyEdition.source_snapshot).where(
                GuessDailyEdition.day_pt >= today_pt()
            )
        )
    ).scalars()
    waiting = {
        market
        for snapshot in editions
        for found in daily_card_markets(snapshot).values()
        for market in found
    }
    state, _generation = await rounds.load_state(db, user_id)
    waiting.update(int(market) for market in state["seen"])
    # A pair left open can be answered for as long as its page stays open, so every card
    # ever dealt counts. The few newest pairs are kept whole as well.
    profile = await arena.load_profile(db, user_id)
    dealt = list(profile["offered_card_ids"])
    for pair in profile["served_duels"].values():
        for side in ("card_a", "card_b"):
            card = pair.get(side) if isinstance(pair, Mapping) else None
            dealt.append(card.get("id") if isinstance(card, Mapping) else None)
    return waiting.union(
        market
        for card in dealt
        if (market := _parse_real_arena_market_id(card)) is not None
    )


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


def _specific(edition: Mapping[str, Any]) -> Mapping[str, Any] | None:
    """The edition's counts by niche, or None when they were never worked out."""
    kept = edition.get("specific") or {}
    return kept if "strong" in kept else None


def _specific_owed(edition: Mapping[str, Any] | None) -> bool:
    """Whether an edition from before there were niches, or one whose niches could
    not be read, should be tried (again)."""
    if edition is None or _specific(edition) is not None:
        return False
    tries = int((edition.get("specific") or {}).get("tries") or 0)
    return tries < MAX_SPECIFIC_TRIES


def _reasons_from(edition: Mapping[str, Any]) -> Mapping[str, Any]:
    """The edition's numbers as the reasons for its markets may use them.

    An edition from before only first guesses counted has guesses in it that were made
    with the number known. Until that is put right it gives no reason about skill.
    """
    summary = edition["summary"]
    if edition.get("first_tries"):
        return summary
    accuracy = summary["accuracy"]
    topics = [{**row, "enough": False} for row in accuracy["topics"]]
    return {**summary, "accuracy": {**accuracy, "topics": topics}}


def _edition_view(edition: Mapping[str, Any]) -> dict[str, Any]:
    summary, number = edition["summary"], int(edition["number"])
    specific = _specific(edition)
    scout = edition["scout"]
    # Only a model's words are read back as they were saved. The plain ones are written
    # again from the saved numbers, so an old edition reads as well as a new one.
    text = scout["text"]
    if scout["source"] == PLAIN:
        text = radar.fallback_scout_report(summary, number=number)
    return {
        "number": number,
        "unlocked_at": edition["unlocked_at"],
        "takeaway": radar.takeaway(summary),
        # The most specific thing there is to say. None for somebody new: the
        # takeaway leads then.
        "lead": niches.lead(specific, summary),
        "specific_edges": niches.strengths(specific),
        "blind_spots": niches.blind_spots(specific),
        "scout": {"text": text, "written_by": scout["source"]},
        "accuracy": summary["accuracy"],
        "bias": summary["bias"],
        "taste": summary["taste"],
        # Read only by pages opened before the takeaway led the card.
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
    if not edition.get("first_tries"):  # its numbers may still have to be put right
        return False
    scout = edition["scout"]
    return scout["source"] == PLAIN and int(scout["attempts"]) < MAX_SCOUT_ATTEMPTS


async def _played(
    db: AsyncSession, user_id: int, edition: Mapping[str, Any]
) -> list[int]:
    """Every market this person has played or judged, up to now, newest first.

    The edition keeps the ones from before it. What came after is read here, and so is
    everything for an edition from before Daily cards were counted.
    """
    seen_at = edition.get("seen_at")
    since = datetime.fromisoformat(seen_at) - SEEN_OVERLAP if seen_at else None
    new = await load_played(db, user_id, since=since)
    return list(dict.fromkeys([*new, *(int(m) for m in edition.get("seen") or ())]))


async def _wheelhouse(
    db: AsyncSession, user_id: int, edition: Mapping[str, Any] | None
) -> list[dict[str, Any]]:
    """Three live markets for this person, from cards already in hand.

    Never waits for the cards: a pool that is not in hand yet is read in the
    background for the next visit, and this visit goes without. It also goes without
    when what they have played cannot be read, sooner than offer one of those back.
    """
    if edition is None:
        return []
    pool = rounds.pool_in_hand()
    if pool is None:
        _warm_pool()
        return []
    try:
        played = await _played(db, user_id, edition)
        return niches.choose_picks(
            niche_facts.live_cards(pool),
            _specific(edition),
            _reasons_from(edition),
            seen=(await load_waiting(db, user_id)).union(played),
        )
    except Exception:  # the card goes without its three markets, nothing else
        logger.exception("probability radar: no live markets for account %d", user_id)
        return []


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


async def _page(
    db: AsyncSession,
    user_id: int,
    counts: Mapping[str, int],
    *,
    can_grade: bool,
    daily_played: bool,
) -> dict[str, Any]:
    state, _generation = await load_state(db, user_id)
    # Reading the document put a short time limit on this transaction. End it, so the
    # reads below get the usual one.
    await db.rollback()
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
        # one still lacks its niches or a model's report and may still be given one.
        "refresh": bool(
            steps["earned"] or _specific_owed(latest) or _scout_owed(latest)
        ),
        "wheelhouse": await _wheelhouse(db, user_id, latest),
    }


async def read_radar(
    db: AsyncSession, *, user_id: int, can_grade: bool, today: date | None = None
) -> dict[str, Any]:
    """The radar as it stands. Changes nothing and asks no model."""
    counts, daily_played = await _counts(db, user_id, today)
    return await _page(
        db, user_id, counts, can_grade=can_grade, daily_played=daily_played
    )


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


async def _beside_the_summary(
    db: AsyncSession,
    user_id: int,
    edition: Mapping[str, Any],
    answers: list[dict[str, Any]],
    behind: list[tuple[int, ...]],
    picks: list[dict[str, Any]],
    *,
    tries: int,
) -> State:
    """What an edition keeps beside its five topics: the counts by niche, and every
    market played so far (``edition`` has the ones up to the last time).

    Never costs the edition. What could not be read is left as it was, for a later
    visit to try again. Read last, because a read that fails ends its transaction.
    """
    kept: State = {"specific": {"tries": tries}, "seen": edition.get("seen") or []}
    if edition.get("seen_at"):
        kept["seen_at"] = edition["seen_at"]
    try:
        now = datetime.now(UTC).isoformat()
        played = await _played(db, user_id, edition)
        kept |= {"seen": played[:MAX_SEEN], "seen_at": now}
        kept["specific"] = await niche_facts.work_out(db, answers, behind, picks)
    except Exception:
        logger.exception("probability radar: no niches for account %d", user_id)
    return kept


async def _new_edition(
    db: AsyncSession,
    user_id: int,
    counts: Mapping[str, int],
    last: Mapping[str, Any] | None,
) -> Callable[[State], Awaitable[None]]:
    """Work an edition out now, and return the edit that adds it if it is still earned.

    It counts the first guess on each market. When it cannot be read which markets the
    guesses were about, there is no edition yet, sooner than one that counts a retry.
    """
    answers = await load_answers(db, user_id)
    behind = await markets_behind(db, answers)
    picks = await load_picks(db, user_id)
    markets = {
        market
        for pick in picks
        for market in (pick["market_a"], pick["market_b"])
        if market is not None
    }
    topics = await load_market_topics(db, markets)
    summary = radar.build_summary(
        [answer for answer, _markets in niches.first_tries(answers, behind)],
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
    beside = await _beside_the_summary(
        db, user_id, last or {}, answers, behind, picks, tries=1
    )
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
        before = latest["summary"] if latest else None
        if before and not latest.get("first_tries"):
            # It counted guesses in another way, which would read as a move.
            before = {**before, "accuracy": {}}
        made["delta"] = radar.edition_delta(before, made)
        state["count"] = number
        state["editions"] = [
            # Only the newest one is asked what was played.
            *({k: v for k, v in e.items() if k != "seen"} for e in state["editions"]),
            {
                "number": number,
                "unlocked_at": datetime.now(UTC).isoformat(),
                "counts": radar.clean_counts(counts),
                "summary": made,
                "first_tries": True,
                **beside,
                "scout": {
                    "text": radar.fallback_scout_report(made, number=number),
                    "source": PLAIN,
                    "attempts": 0,
                },
            },
        ][-KEPT_EDITIONS:]

    return edit


async def _add_specific(
    db: AsyncSession, user_id: int, edition: Mapping[str, Any]
) -> None:
    """Give an edition its counts by niche, from the rows it was worked out from.

    For an edition saved before there were niches, and for one whose niches could not
    be read the first time. Its own numbers change only when it is from before and has
    guesses in it that were not the first on their market: then it is put right.
    """
    number = int(edition["number"])
    tries = int((edition.get("specific") or {}).get("tries") or 0) + 1
    earned_at = datetime.fromisoformat(edition["unlocked_at"])
    try:
        answers = await load_answers(db, user_id, until=earned_at)
        picks = await load_picks(db, user_id, until=earned_at)
        behind = await markets_behind(db, answers)
    except Exception as exc:
        raise RadarUnavailable("rows") from exc
    found = await _beside_the_summary(
        db, user_id, edition, answers, behind, picks, tries=tries
    )
    await db.rollback()
    firsts = [answer for answer, _markets in niches.first_tries(answers, behind)]
    first_numbers = radar.guess_numbers(firsts)
    retried = first_numbers != radar.guess_numbers(answers)

    async def add(state: State) -> None:
        latest = _latest(state)
        if (
            latest is None
            or int(latest["number"]) != number
            or not _specific_owed(latest)
        ):
            raise _Unchanged
        latest.update(found)
        if retried and not latest.get("first_tries"):
            # What those numbers had moved by, and any words about them, go with them.
            kept = latest["summary"]
            moves = [m for m in kept.get("delta") or () if m["kind"] != "accuracy"]
            latest["summary"] = {**kept, **first_numbers, "delta": moves}
            latest["scout"] = {
                **latest["scout"],
                "text": radar.fallback_scout_report(latest["summary"], number=number),
                "source": PLAIN,
            }
        latest["first_tries"] = True

    await _change(db, user_id, add)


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
    # A report that ended at the token limit can still read as two whole sentences.
    # The stop reason says it is not the whole report; the filter cannot.
    return finished_text(response)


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
            edit = await _new_edition(db, user_id, counts, latest)
        except Exception as exc:
            raise RadarUnavailable("rows") from exc
        await _change(db, user_id, edit)
        state, _generation = await load_state(db, user_id)
        await db.rollback()
    elif _specific_owed(latest):
        try:
            await _add_specific(db, user_id, latest)
            state, _generation = await load_state(db, user_id)
        except RadarUnavailable:
            # The edition stands as it was. Its niches can come later.
            logger.warning("probability radar: niches for account %d not saved", user_id)
        await db.rollback()
    if _scout_owed(_latest(state)):
        try:
            await _scout(db, user_id)
        except RadarUnavailable:
            # The edition is saved with its plain report. The model's can come later.
            logger.warning("probability radar: report for account %d not saved", user_id)
            await db.rollback()
    return await _page(
        db, user_id, counts, can_grade=can_grade, daily_played=daily_played
    )


async def read_skill_profile(
    db: AsyncSession, *, user_id: int, exclude_day: date | None = None
) -> dict[str, Any]:
    """Read this person's hierarchical game skill profile (#16674).

    Read-only: writes nothing and asks no model. Backfills missing row topics
    from stored market profiles only when an answer row has a blank topic.
    When ``exclude_day`` is given, omits that day's saved Daily answers so a
    completed edition's chart never rewrites itself from its own picks.
    """
    try:
        answers = await load_answers(db, user_id, exclude_day=exclude_day)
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
