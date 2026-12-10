"""Run held-kind selectors against one snapshot per case, off the reader path."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import math
import re
from collections import Counter
from contextlib import aclosing, asynccontextmanager
from copy import deepcopy
from datetime import datetime, timezone
from functools import partial
from typing import Any, AsyncIterator, Awaitable, Callable

from fastapi.encoders import jsonable_encoder
from sqlalchemy import text

from app.tasks.container_proposer import (
    CONTAINER_PREVIEWS_DECK_KEY_PREFIX,
    CONTAINER_PREVIEWS_TTL_SECONDS,
)
from app.utils import grouping_licence_registry
from app.utils.grouping_exam import (
    EXAM_CARD_LIMIT,
    REPLAY_COUNT,
    ExamCard,
    freeze_exam_cards,
    freeze_week_leader_cases,
)

logger = logging.getLogger(__name__)

TASK_NAME = "prepare_grouping_exams"
EXAM_PREVIEW_LATEST = "grouping-exams"
JOB_BUDGET_S = 84.0
KIND_BUDGET_S = 12.0
CACHE_BUDGET_S = 6.0
MAX_PREVIEW_BYTES = 512 * 1024
MAX_WEEKS = 3
ROUNDUP_KINDS = frozenset(
    {"subject_sequence", "field_leaders", "field_band", "yardstick_pair", "series_hub"}
)

CaseResult = tuple[list[dict[str, Any]], tuple[str, ...]]


def _read_once(load: Callable[..., Awaitable[Any]]) -> Callable[..., Awaitable[Any]]:
    """Pin the producer's input, including its withheld-price set, for all replays."""
    missing = object()
    pinned: Any = missing

    async def read(*args, **kwargs):
        nonlocal pinned
        if pinned is missing:
            pinned = await load(*args, **kwargs)
        return deepcopy(pinned)

    return read


@asynccontextmanager
async def _read_session():
    from app.tasks.base import get_task_session

    async with get_task_session(statement_timeout_ms=2500, lock_timeout_ms=150) as db:
        await db.execute(
            text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        )
        yield db


class _SequenceRefused(Exception):
    """The sequence's DB loader could not supply a snapshot."""

    def __init__(self, refusal):
        self.refusal = refusal


async def _roundup_runs(kind, definition, session, as_of):
    from app.utils import (
        field_band,
        field_leaders,
        series_hub,
        subject_sequence,
        yardstick_pair,
    )

    if kind == "subject_sequence":

        async def load_sequence(db, start, end, rule):
            cards = await subject_sequence._load_team_events_from_db(
                db, start, end, rule
            )
            if not isinstance(cards, list):
                raise _SequenceRefused(cards)
            return cards

        select = partial(
            subject_sequence.produce_subject_sequence,
            definition,
            session,
            now=as_of,
            load_cards=_read_once(load_sequence),
        )
    elif kind == "field_leaders":
        select = partial(
            field_leaders.produce_field_leaders,
            session,
            definition,
            now=as_of,
            load_markets=_read_once(field_leaders._load_field_leaders_from_db),
        )
    elif kind == "field_band":
        rule = definition["rule"]
        sources = tuple(
            field_band.parse_market_ref(rule[key])[0]
            for key in ("field", "second_section")
            if rule.get(key)
        )
        load = partial(field_band._load_markets_from_db, sources=sources)
        select = partial(
            field_band.produce_field_band,
            session,
            definition=definition,
            load_markets=_read_once(load),
        )
    elif kind == "yardstick_pair":
        select = partial(
            yardstick_pair.produce_yardstick_pair,
            session,
            definition=definition,
            now=as_of,
            load_markets=_read_once(yardstick_pair._load_markets_from_db),
        )
    else:
        # The historical series definition uses event and market anchors. The
        # exam reads those saved inputs even while the serving switch is held.
        fixture = await series_hub._load_series_hub_from_db(session, definition["rule"])
        if not isinstance(fixture, dict):
            return [fixture] * REPLAY_COUNT
        return [
            series_hub.select_series_hub(
                deepcopy(fixture),
                rule=definition["rule"],
                definition=definition,
                now=as_of,
            )
            for _ in range(REPLAY_COUNT)
        ]

    try:
        return [await select() for _ in range(REPLAY_COUNT)]
    except _SequenceRefused as exc:
        return [exc.refusal] * REPLAY_COUNT


def _refusal_rules(selection) -> tuple[str, ...]:
    reasons = getattr(selection, "reasons", ())
    rules = set()
    for reason in reasons:
        if not isinstance(reason, (tuple, list)) or not reason:
            continue
        scope = str(reason[0])
        detail = str(reason[-1]).partition(":")[0]
        # Keep reason counters stable when the selector includes a row count.
        name = re.sub(r"[0-9]+", "n", detail)
        if re.fullmatch(r"[a-zA-Z_][a-zA-Z_0-9-]{0,95}", name):
            rules.add(f"{scope}.{name}" if scope != name else name)
        else:
            rules.add(f"{scope}.refused")
    return tuple(sorted(rules)) or ("selector_refused",)


def _valid_probability(value: Any) -> bool:
    return type(value) in (int, float) and math.isfinite(value) and 0 <= value <= 1


def _roundup_card(definition, selection) -> tuple[ExamCard | None, tuple[str, ...]]:
    from app.routes.admin_ranking_eval import select_best_single_member
    from app.utils.grouping_licences import detect_served_card_violation
    from app.utils.roundup_containers import RoundupMembers

    if not isinstance(selection, RoundupMembers):
        return None, _refusal_rules(selection)
    if selection.suppress_feed_item:
        return None, ("selector_suppressed_card",)
    if len(selection.rows) < 2:
        return None, ("fewer_than_two_rows",)
    if any(
        row.get("probability") is not None
        and not _valid_probability(row["probability"])
        for row in selection.rows
    ):
        return None, ("invalid_probability",)

    members = tuple(f"{m['type']}/{m['id']}" for m in selection.members)
    # Field bands can have multiple selected outcomes of the same market.
    rendered_members = tuple(
        f"{row.get('market_id') or row.get('event_id')}/{row.get('outcome_id') or row.get('label')}"
        for row in selection.rows
    )
    if len(set(members)) != len(members) or len(set(rendered_members)) != len(
        rendered_members
    ):
        return None, ("duplicate_members",)

    kind = definition["rule"]["producer"]
    slug = definition["slug"]
    card = {
        "slug": slug,
        "title": selection.title or definition.get("name") or slug,
        "kicker": selection.kicker or definition.get("kicker"),
        "footer": selection.footer or definition.get("footer"),
        "rows": list(selection.rows),
        "kind": kind,
    }
    if detect_served_card_violation(card) is not None:
        return None, ("served_card_truth",)

    singles = []
    for row in selection.rows:
        record_id = row.get("market_id") or row.get("event_id")
        probability = row.get("probability")
        if type(record_id) is int and record_id > 0 and _valid_probability(probability):
            singles.append(
                {
                    "id": record_id,
                    "name": row.get("label"),
                    "yes_probability": probability,
                }
            )
    if not singles:
        return None, ("missing_priced_single_member",)
    single = select_best_single_member(
        {"members": singles, "category": definition.get("category")}
    )
    single_row = next(
        row
        for row in selection.rows
        if (row.get("market_id") or row.get("event_id")) == single["id"]
        and row.get("label") == single["name"]
        and row.get("probability") == single["yes_probability"]
    )
    for key in (
        "market_id",
        "event_id",
        "outcome_id",
        "source_mark",
        "observed_at",
        "rendered_percent",
    ):
        if key in single_row:
            single[key] = single_row[key]
    return ExamCard(slug, (*members, *rendered_members), card, single), ()


async def _roundup_cases(kind, definitions, as_of) -> AsyncIterator[CaseResult]:
    for definition in definitions[:EXAM_CARD_LIMIT]:
        try:
            async with _read_session() as db:
                runs = await _roundup_runs(kind, definition, db, as_of)
            evaluated = [_roundup_card(definition, pick) for pick in runs]
            cards = freeze_exam_cards(
                [[card] if card is not None else [] for card, _ in evaluated]
            )
            rules = {rule for _, errors in evaluated for rule in errors}
            yield cards, tuple(sorted(rules))
        except Exception:
            logger.warning("Grouping exam %s selector case failed", kind, exc_info=True)
            yield [], ("selector_case_failed",)


async def _week_cases(as_of, redis_client) -> AsyncIterator[CaseResult]:
    from app.services.container_discovery import discover_collections
    from app.tasks.container_week_leaders import (
        WEEK_LEADER_BUILD_BUDGET_S,
        load_week_game_props,
    )
    from app.utils.container_corrections import READ_PUBLISHED, read_published
    from app.utils.container_nfl_leaders_cache import week_game_ids

    async with _read_session() as db:
        browse = await discover_collections(db, league="nfl")
    weeks = [
        week
        for week in browse.collections
        if week.get("status") in ("scheduled", "live")
    ]
    if not weeks:
        yield [], ("no_playable_weeks",)
        return

    for week in weeks[:MAX_WEEKS]:
        try:
            async with _read_session() as db:
                published = await read_published(db, week["slug"])
                if published.state == READ_PUBLISHED:
                    game_ids = week_game_ids(published.members, published.container_id)
                    games = await load_week_game_props(
                        game_ids,
                        redis_client,
                        budget_s=WEEK_LEADER_BUILD_BUDGET_S,
                        session=db,
                        cache_as_of=as_of,
                    )
            if published.state != READ_PUBLISHED:
                yield [], ("week_not_published",)
                continue
            leaders, cards = freeze_week_leader_cases(
                published.slug, game_ids, games, now=as_of.timestamp()
            )
            for card in cards:
                card["revision"] = published.revision
                card["coverage"] = leaders.summary
            omissions = tuple(item["reason"] for item in leaders.summary["omitted"])
            yield cards, omissions
        except Exception:
            logger.warning(
                "Grouping exam week_prop_leaders selector case failed", exc_info=True
            )
            yield [], ("selector_case_failed",)


async def _live_cases(kind, as_of, redis_client) -> AsyncIterator[CaseResult]:
    from app.utils.roundup_containers import load_roundup_definitions_from_dir

    if kind == "week_prop_leaders":
        cases = _week_cases(as_of, redis_client)
    elif kind in ROUNDUP_KINDS:
        definitions = load_roundup_definitions_from_dir(producer_kind=kind)
        if not definitions:
            yield [], ("no_definitions",)
            return
        cases = _roundup_cases(kind, definitions, as_of)
    else:
        yield [], ("unsupported_selector",)
        return
    async for result in cases:
        yield result


async def _store_preview(redis_client, pairs, summaries, as_of) -> str:
    pages = jsonable_encoder(
        [{**pair, "slug": pair["id"], "state": "preview"} for pair in pairs]
    )
    encoded = json.dumps(pages, separators=(",", ":"), sort_keys=True, allow_nan=False)
    stamp = as_of.isoformat()
    digest = hashlib.sha256(f"{stamp}\n{encoded}".encode()).hexdigest()[:16]
    deck_id = f"grouping-exams-{digest}"
    payload = json.dumps(
        {
            "kit_page_version": 1,
            "status": "ready" if pages else "not_built_yet",
            "deck_id": deck_id,
            "updated_at": stamp,
            "pages": pages,
            "ranked_audit": [
                {"kind": kind, **summary} for kind, summary in summaries.items()
            ],
        },
        separators=(",", ":"),
        allow_nan=False,
    )
    if len(payload.encode()) > MAX_PREVIEW_BYTES:
        raise ValueError("Grouping exam preview exceeds its size budget")
    if redis_client is None:
        raise RuntimeError("Grouping exam preview cache was unavailable")

    async with asyncio.timeout(CACHE_BUDGET_S):
        for name in (deck_id, EXAM_PREVIEW_LATEST):
            saved = await asyncio.to_thread(
                redis_client.set,
                CONTAINER_PREVIEWS_DECK_KEY_PREFIX + name,
                payload,
                ex=CONTAINER_PREVIEWS_TTL_SECONDS,
            )
            if not saved:
                raise RuntimeError("Grouping exam preview cache refused the deck")
    return deck_id


async def run_grouping_exam_preparation(
    *,
    redis_client,
    as_of: datetime | None = None,
    registry: dict[str, Any] | None = None,
    read_cases=_live_cases,
    job_budget_s: float = JOB_BUDGET_S,
    kind_budget_s: float = KIND_BUDGET_S,
) -> dict[str, Any]:
    """Build a nightly private slate and give every held kind a truthful verdict."""
    stamp = as_of or datetime.now(timezone.utc)
    if registry is None:
        registry = grouping_licence_registry.load_grouping_licences()
    held = sorted(
        kind for kind, entry in registry["kinds"].items() if entry["status"] == "HELD"
    )
    # If a full pass ever outgrows its budget, the first kind changes tomorrow.
    offset = stamp.date().toordinal() % len(held) if held else 0
    deadline = asyncio.get_running_loop().time() + job_budget_s
    all_cards = []
    summaries = {}
    errors = []
    deferred = []
    for kind in (*held[offset:], *held[:offset]):
        cards = []
        errors_before = len(errors)
        faults: Counter[str] = Counter()
        remaining = deadline - asyncio.get_running_loop().time()
        if remaining <= 0:
            deferred.append(kind)
            faults["job_budget_exhausted"] += 1
        else:
            budget = asyncio.timeout(min(remaining, kind_budget_s))
            try:
                async with budget:
                    async with aclosing(read_cases(kind, stamp, redis_client)) as cases:
                        async for selected, reasons in cases:
                            faults.update(reasons)
                            limit = EXAM_CARD_LIMIT - len(cards)
                            cards.extend(selected[:limit])
                            if len(cards) == EXAM_CARD_LIMIT:
                                break
            except Exception as error:
                if isinstance(error, TimeoutError) and budget.expired():
                    deferred.append(kind)
                    faults["kind_budget_exhausted"] += 1
                else:
                    logger.warning(
                        "Grouping exam selector failed for %s", kind, exc_info=True
                    )
                    faults["selector_failed"] += 1

        reproduced = sum(card["reproduces"] for card in cards)
        if reproduced < len(cards):
            faults["unstable_members"] += len(cards) - reproduced
            errors.append(f"{kind}: unstable_members")
        selector_failed = bool(
            faults.keys() & {"selector_failed", "selector_case_failed"}
        )
        if cards and selector_failed:
            errors.append(f"{kind}: selector_failed")
        if not cards:
            if not faults:
                faults["no_cards"] = 1
            reason = ", ".join(sorted(faults))
            logger.warning("Grouping exam %s produced no cards: %s", kind, reason)
            if selector_failed or "unstable_members" in faults:
                errors.append(f"{kind}: {reason}")

        if len(errors) > errors_before:
            kind_terminal = "failed"
        elif not cards or kind in deferred:
            kind_terminal = "partial"
        else:
            kind_terminal = "complete"
        summaries[kind] = {
            "terminal": kind_terminal,
            "cards_made": len(cards),
            "rule_failures": dict(sorted(faults.items())),
            "reproduced": reproduced,
            "reproduce_rate": reproduced / len(cards) if cards else None,
            "deferred": kind in deferred,
        }
        all_cards.extend({**card, "kind": kind} for card in cards)

    deck_id = None
    if held:
        try:
            deck_id = await _store_preview(redis_client, all_cards, summaries, stamp)
        except Exception:
            logger.warning("Grouping exam preview write failed", exc_info=True)
            errors.append("preview_write_failed")
    if errors:
        terminal = "failed"
    elif any(summary["terminal"] == "partial" for summary in summaries.values()):
        terminal = "partial"
    else:
        terminal = "complete" if held else "no_work"
    logger.info(
        "Grouping exam preparation terminal=%s deck=%s kinds=%s",
        terminal,
        deck_id,
        summaries,
    )
    return {
        "terminal": terminal,
        "deck_id": deck_id,
        "cards_made": len(all_cards),
        "kinds": summaries,
        "deferred": deferred,
        "errors": errors,
    }
