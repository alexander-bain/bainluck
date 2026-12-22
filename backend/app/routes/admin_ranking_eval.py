"""#12095 Decide 37-B: read the ranking eval harness's slates; take one now.

* ``GET  /api/admin/ranking/slates?surface=discover&limit=14`` — newest first,
  one summary line per stored slate.
* ``GET  /api/admin/ranking/slates/{ref}`` — one slate in full (served order +
  candidates), the JSON ``tools/ranking/scorecard.py`` reads. ``ref`` is the
  row id, a slate id (the deck's ``edition``), or ``latest``.
* ``GET  /api/admin/ranking/grading-sheet?slate=latest&top=10`` — the slate's
  opening ten as a grading sheet with empty grades.
* ``POST /api/admin/ranking/slates/capture`` — take one slate now (the nightly
  job's own function). Refused while ``RANKING_SNAPSHOTS`` is off.
* ``GET  /api/admin/ranking/grade-deck`` — Phase 2: the latest slate's opening
  ten with each card's served payload, for the ``/grade`` page. With
  ``?slate=<YYYY-MM-DD (Pacific) | slate id | row id>`` (#11937): that saved
  slate's deck, its top 20 then 10 spread down the rest of its candidate list,
  the same cards each time, minus those the grader (``X-Grader-Name`` header,
  never the URL) already graded there. Either deck leaves out any card with no
  stored drawing and counts them in ``left_out_no_drawing``.
* ``POST /api/admin/ranking/grades`` — Phase 2: one grader's grade for one card
  of a slate's candidate list, at its list position (served cards keep their
  served position). Refused while ``RANKING_SNAPSHOTS`` is off.
* ``GET  /api/admin/ranking/grades`` — grades (latest per grader and card) and
  today's family tally; ``tools/ranking/grades.py export`` writes them to
  ``evals/ranking/grades/``.

Admin auth on every endpoint. The reads touch only ``ranking_slate_snapshots``
and ``ranking_grades``; the writes go only there.
"""

from __future__ import annotations

import asyncio
from collections import OrderedDict
from datetime import date, datetime, timedelta, timezone
import hashlib
import hmac
import json
import logging
import math
import os
from pathlib import Path
import re
import time
import urllib.parse
from typing import Any, Iterable, Mapping, Sequence
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select, text
from sqlalchemy.exc import DBAPIError, OperationalError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.models import Event, FuturesMarket, RankingGrade, RankingSlateSnapshot, User
from app.routes.admin_utils import _check_admin_secret
from app.services.database import get_db, get_db_rw
from app.services import cu_label_inbox as cu_inbox_service
from app.services import guess_ideas
from app.services import cu_label_search_local, discover_round, fun_choices as choice_service
from app.utils import fun_choices
from app.utils import cu_label_inbox as cu_inbox_types
from app.utils.all_grades_export import (
    DB_TO_GAME_NUGGET_GRADE as _DB_TO_GAME_NUGGET_GRADE,
    DB_TO_GROUPING_GRADE as _DB_TO_GROUPING_GRADE,
    DB_TO_PAIR_PICK as _DB_TO_PAIR_PICK,
    DB_TO_SCREEN_GRADE as _DB_TO_SCREEN_GRADE,
    DB_TO_SIZE_PAIR_PICK as _DB_TO_SIZE_PAIR_PICK,
)
from app.utils.game_nuggets import reader_league_name
from app.utils.ranking_grade_card import build_ranking_grade
from app.utils.sport_keys import SPORT_PREFIX_TO_LLM_CATEGORY
from app.utils.ranking_eval import (
    OPENING_CARDS,
    SURFACE_DISCOVER,
    grading_sheet,
    ranking_snapshots_enabled,
    slate_row_dict,
)
from app.utils.ranking_slate_capture import snapshot_ranking_slate
from app.utils.daily_label_set import (
    DAILY_TRIAGE_CLEAN_CHECKS,
    DAILY_TRIAGE_PLANTED_CHECKS,
    DAILY_TRIAGE_PREFIX,
    MAX_DAILY_SLATE_AGE_HOURS,
    STALE_SLATE_REFUSAL_MESSAGE,
    build_daily_triage_spec,
    compute_daily_completion_streak,
    daily_triage_batch_id,
    feed_candidate_to_triage_card,
    parse_daily_triage_date,
    read_users_label_allowed_categories,
    slate_age_ok,
    slate_day_str,
    today_daily_date_str,
)
from app.utils.unified_labeling import (
    BATCH_OUTSIDE_TEST_100,
    LABEL_SURFACES,
    SURFACE_LABEL_OUTSIDE_100,
    SURFACE_LABEL_TRIAGE,
    SURFACE_TO_DB_MAP,
    build_batch_payload,
    compute_check_score,
    decode_label_grade,
    encode_label_grade,
    evaluate_single_check_answer,
    get_batch_spec,
    build_owner_label_results,
    get_mixed_batch_items,
    list_batches_payload,
    score_labeler_checks,
    summarize_batch_rows,
)
from app.services import private_card_drafts as drafts
from app.services import fun_night, pair_retro_inbox
from app.utils import fresh_picks
from app.utils.fun_label_batch import (
    FRESH_PREFIX,
    FUN_BASELINE,
    FUN_BATCHES,
    FUN_SECOND_LOOK,
    fun_reserved,
    load_fun_specs,
    saved_title_sha256,
    second_look_receipt,
)
from app.utils.game_cards_label_batch import (
    BATCH_GAME_CARDS_TRIAGE,
    OWNER_GAME_CARDS_MAX_ITEMS,
    _is_missing_table_error,
    filter_valid_game_card_grade_rows,
    load_game_cards_triage_spec,
)
from app.utils.card_lines_writer import (
    BATCH_CARD_LINES_PAIR,
    load_card_lines_pair_spec,
)
from app.utils.rodeo_in_play_label_batch import (
    BATCH_RODEO_IN_PLAY,
    load_rodeo_in_play_spec,
)
from app.utils.label_inbox_order import inbox_list
from app.utils.label_flagged_list import (
    build_daily_flagged_list,
    count_helper_resolved_flags,
)

router = APIRouter(prefix="/admin/ranking", tags=["admin-ranking-eval"])


_DATE_REF = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_HEX_SLATE_REF = re.compile(r"^[a-f0-9]{8,64}$")
SHIPPED_SLATE_DATA_DIR = Path(__file__).resolve().parents[1] / "data"


def _load_shipped_slate_snapshot(ref: str, surface: str) -> Any:
    """Read-only fallback to a PR-frozen slate JSON in ``backend/app/data/ranking_slate_<id>.json``."""
    if not _HEX_SLATE_REF.match(ref or ""):
        return None
    path = SHIPPED_SLATE_DATA_DIR / f"ranking_slate_{ref}.json"
    if not path.is_file():
        return None
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(doc, dict) or doc.get("slate_id") != ref:
        return None
    if doc.get("surface", SURFACE_DISCOVER) != surface:
        return None
    from types import SimpleNamespace

    captured_raw = doc.get("captured_at")
    captured_dt = None
    if isinstance(captured_raw, str) and captured_raw:
        try:
            captured_dt = datetime.fromisoformat(captured_raw.replace("Z", "+00:00"))
        except ValueError:
            captured_dt = None
    return SimpleNamespace(
        id=str(doc.get("id") or ref),
        surface=doc.get("surface", SURFACE_DISCOVER),
        slate_id=ref,
        captured_at=captured_dt,
        ranker_version=str(doc.get("ranker_version") or "shipped"),
        served_order=list(doc.get("served_order") or []),
        candidates=list(doc.get("candidates") or []),
        summary=dict(doc.get("summary") or {}),
    )


def slate_date_bounds(ref: str) -> tuple[datetime, datetime] | None:
    """#11937: a ``YYYY-MM-DD`` ref names that Pacific day, as UTC bounds; else None.

    The nightly slate is captured at 7:15 AM Pacific, so "the Nov 9 slate" is
    the one captured on Nov 9 Pacific time.
    """
    if not _DATE_REF.match(ref or ""):
        return None
    try:
        day = datetime.strptime(ref, "%Y-%m-%d").replace(tzinfo=TALLY_TZ)
    except ValueError:
        return None
    return day.astimezone(timezone.utc), (day + timedelta(days=1)).astimezone(timezone.utc)


async def _slate_row(db: AsyncSession, ref: str, surface: str):
    if surface in fun_night.SURFACES:
        raise HTTPException(404, "No such slate")
    stmt = select(RankingSlateSnapshot).where(RankingSlateSnapshot.surface == surface)
    bounds = slate_date_bounds(ref)
    if bounds is not None:
        stmt = stmt.where(
            RankingSlateSnapshot.captured_at >= bounds[0],
            RankingSlateSnapshot.captured_at < bounds[1],
        )
    elif ref != "latest":
        stmt = stmt.where(
            or_(RankingSlateSnapshot.id == ref, RankingSlateSnapshot.slate_id == ref)
        )
    stmt = stmt.order_by(RankingSlateSnapshot.captured_at.desc()).limit(1)
    row = (await db.execute(stmt)).scalars().first()
    if row is None and ref != "latest" and bounds is None:
        row = _load_shipped_slate_snapshot(ref, surface)
    if row is None:
        raise HTTPException(status_code=404, detail=f"no {surface} slate for {ref!r}")
    return row


@router.get("/slates")
async def list_ranking_slates(
    request: Request,
    surface: str = Query(SURFACE_DISCOVER, max_length=32),
    limit: int = Query(14, ge=1, le=100),
    secret: str = Query(None),
    db: AsyncSession = Depends(get_db),
) -> dict:
    if surface in fun_night.SURFACES:
        raise HTTPException(404, "No such slate")
    if surface == "label_search":
        _check_admin_secret(secret, request=request, min_level="owner")
    else:
        _check_admin_secret(secret, request=request, allow_readonly=True)
    rows = (
        await db.execute(
            select(
                RankingSlateSnapshot.id,
                RankingSlateSnapshot.slate_id,
                RankingSlateSnapshot.captured_at,
                RankingSlateSnapshot.ranker_version,
                RankingSlateSnapshot.summary,
            )
            .where(RankingSlateSnapshot.surface == surface)
            .order_by(RankingSlateSnapshot.captured_at.desc())
            .limit(limit)
        )
    ).all()
    return {
        "switch_on": ranking_snapshots_enabled(),
        "surface": surface,
        "slates": [
            {
                "id": r.id,
                "slate_id": r.slate_id,
                "captured_at": r.captured_at.isoformat() if r.captured_at else None,
                "ranker_version": r.ranker_version,
                "served_count": (r.summary or {}).get("served_count"),
                "candidate_count": (r.summary or {}).get("candidate_count"),
            }
            for r in rows
        ],
    }


@router.get("/slates/{ref}")
async def get_ranking_slate(
    ref: str,
    request: Request,
    surface: str = Query(SURFACE_DISCOVER, max_length=32),
    secret: str = Query(None),
    db: AsyncSession = Depends(get_db),
) -> dict:
    if surface == "label_search":
        _check_admin_secret(secret, request=request, min_level="owner")
    else:
        _check_admin_secret(secret, request=request, allow_readonly=True)
    return slate_row_dict(await _slate_row(db, ref, surface))


@router.get("/grading-sheet")
async def get_grading_sheet(
    request: Request,
    slate: str = Query("latest", max_length=64),
    surface: str = Query(SURFACE_DISCOVER, max_length=32),
    top: int = Query(10, ge=1, le=50),
    secret: str = Query(None),
    db: AsyncSession = Depends(get_db),
) -> dict:
    if surface == "label_search":
        _check_admin_secret(secret, request=request, min_level="owner")
    else:
        _check_admin_secret(secret, request=request, allow_readonly=True)
    return grading_sheet(slate_row_dict(await _slate_row(db, slate, surface)), top=top)


@router.post("/slates/capture")
async def capture_ranking_slate(
    request: Request,
    secret: str = Query(None),
    db: AsyncSession = Depends(get_db_rw),
) -> dict:
    _check_admin_secret(secret, request=request)
    if not ranking_snapshots_enabled():
        raise HTTPException(status_code=409, detail="RANKING_SNAPSHOTS is off")
    return await snapshot_ranking_slate(db)


GRADES = ("shareable", "interesting", "neither")
#: The family tally counts a grader's cards graded since local midnight here.
TALLY_TZ = ZoneInfo("America/Los_Angeles")


def has_drawing(card: Any) -> bool:
    """#11937: whether the slate stored a card ``/grade`` can draw. Slates
    captured before every card was kept hold the opening ten only; the rest
    fell back to a title and a bare percent, and a grade on that isn't a grade
    (Fable, Nov 10)."""
    return isinstance(card, Mapping) and bool(card.get("type"))


def drawn_only(items: list[dict]) -> tuple[list[dict], int]:
    """The deck's cards that can be drawn, and how many were left out."""
    kept = [i for i in items if has_drawing(i.get("card"))]
    return kept, len(items) - len(kept)


def opening_cards(slate: dict) -> list[dict]:
    """The slate's opening ten as the grading page shows them."""
    by_key = {c.get("item_key"): c for c in slate.get("candidates") or ()}
    out = []
    for position, key in enumerate((slate.get("served_order") or [])[:OPENING_CARDS], start=1):
        cand = by_key.get(key) or {}
        out.append(
            {
                "position": position,
                "item_key": key,
                "title": cand.get("title"),
                "probability": cand.get("probability"),
                "card": cand.get("card"),
            }
        )
    return out


def candidate_order(slate: Mapping[str, Any]) -> list[dict]:
    """#11937: a slate's whole candidate list in one fixed order, with positions.

    Served cards first, in served order, so a served card's position is its
    served position (the opening ten graded before this change keep theirs);
    then every candidate that was not served, best score first, ties by key.
    """
    by_key = {c.get("item_key"): c for c in slate.get("candidates") or () if c.get("item_key")}
    keys = [k for k in (slate.get("served_order") or []) if k]
    served = set(keys)
    rest = sorted(
        (c for k, c in by_key.items() if k not in served),
        key=lambda c: (-(c.get("score") if isinstance(c.get("score"), (int, float)) else float("-inf")),
                       str(c.get("item_key"))),
    )
    keys += [c["item_key"] for c in rest]
    out = []
    for position, key in enumerate(keys, start=1):
        cand = by_key.get(key) or {}
        out.append({
            "position": position,
            "item_key": key,
            "title": cand.get("title"),
            "probability": cand.get("probability"),
            "card": cand.get("card"),
        })
    return out


#: About the cards Alex can grade in one sitting on a phone (Fable, #11937).
SPREAD_DECK_SIZE = 30
#: The top of the slate is dealt whole: the scorer reads a top ten with more
#: than 3 ungraded cards as UNKNOWN, so the served order itself must be graded
#: before any change can be compared with it (Fable's review of #12564; the
#: Nov 8 sheet, positions 1-30 then a spread, is the shape that scored replays).
SPREAD_DECK_HEAD = 20


def spread_deck(
    order: list[dict], *, size: int = SPREAD_DECK_SIZE, head: int = SPREAD_DECK_HEAD, skip=()
) -> list[dict]:
    """#11937: the first ``head`` cards of ``order`` whole, then ``size - head``
    spread evenly over the rest down to the last card; the same cards every
    time for the same list. ``skip`` (item keys already graded) is removed
    afterwards, so the rest of the deck never moves."""
    n = len(order)
    head = min(head, size)
    if n <= size:
        picks = list(range(n))
    else:
        tail = size - head
        rest = n - head
        spread = (
            {head + round(i * (rest - 1) / (tail - 1)) for i in range(tail)} if tail > 1
            else ({n - 1} if tail == 1 else set())
        )
        picks = sorted(set(range(head)) | spread)
    skip = set(skip)
    return [order[i] for i in picks if order[i]["item_key"] not in skip]


#: Carries the grader's name (URL-encoded) on ``GET /grade-deck``.
GRADER_HEADER = "x-grader-name"

#: #11937 (159-A): named extra card sets per slate. After ranking candidates are
#: frozen, the cards in their first tens that no adult graded are listed here
#: under a name, and ``/grade?slate=<id>&set=<name>`` deals them mixed into the
#: slate's deck, unlabeled, so the grader cannot tell which order they came from.
#: ``{slate_id: {set_name: [item_key, ...]}}``. A set ships with a PR so the list
#: is reviewed and on record before anyone grades it.
EXTRA_SETS_PATH = Path(__file__).resolve().parents[1] / "data" / "ranking_extra_sets.json"


def load_extra_sets(path: Path = EXTRA_SETS_PATH) -> dict[str, dict[str, list[str]]]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    return data if isinstance(data, dict) else {}


def mixed(items: list[dict], slate_id: str) -> list[dict]:
    """The deck in one fixed order that says nothing about where a card came
    from: by a hash of the slate and the card, the same every time."""
    return sorted(
        items,
        key=lambda c: hashlib.sha256(f"{slate_id}|{c['item_key']}".encode()).hexdigest(),
    )


def deck_with_set(order: list[dict], slate_id: str, keys: list[str], *, size: int) -> list[dict]:
    """The slate's spread deck plus a named set's cards, mixed. A set card the
    spread already deals appears once. Raises KeyError naming any key the
    slate's candidate list doesn't hold, so a typo can't silently shrink a set."""
    by_key = {c["item_key"]: c for c in order}
    missing = [k for k in keys if k not in by_key]
    if missing:
        raise KeyError(missing)
    deck = spread_deck(order, size=size)
    have = {c["item_key"] for c in deck}
    deck += [by_key[k] for k in dict.fromkeys(keys) if k not in have]
    return mixed(deck, slate_id)


#: Plain-English refusal when today's 7:15 AM PT Discover slate has not landed yet (#11937).
MORNING_NOT_READY_DETAIL = "This morning's cards are not ready yet. They arrive at 7:15 AM."


def _captured_today_pt(captured_at: Any, *, now: datetime | None = None) -> bool:
    """Whether ``captured_at`` falls on today's calendar date in Pacific time."""
    if not captured_at:
        return False
    if isinstance(captured_at, str):
        try:
            dt = datetime.fromisoformat(captured_at.replace("Z", "+00:00"))
        except ValueError:
            return False
    elif isinstance(captured_at, datetime):
        dt = captured_at
    else:
        return False
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    ref_now = (now or datetime.now(timezone.utc)).astimezone(TALLY_TZ)
    return dt.astimezone(TALLY_TZ).date() == ref_now.date()


@router.get("/grade-deck")
async def get_grade_deck(
    request: Request,
    surface: str = Query(SURFACE_DISCOVER, max_length=32),
    slate: str | None = Query(None, max_length=64),
    size: int = Query(SPREAD_DECK_SIZE, ge=5, le=60),
    # `?set=` in the URL; not named `set` here, which would shadow the builtin.
    card_set: str | None = Query(None, alias="set", max_length=64),
    today_only: bool = Query(False),
    secret: str = Query(None),
    db: AsyncSession = Depends(get_db),
) -> dict:
    if surface == "label_search":
        _check_admin_secret(secret, request=request, min_level="owner")
    else:
        _check_admin_secret(secret, request=request)
    # Called directly (tests, other handlers), unset params arrive as Query objects.
    slate = slate if isinstance(slate, str) and slate.strip() else None
    size = size if isinstance(size, int) else SPREAD_DECK_SIZE
    set_name = card_set if isinstance(card_set, str) and card_set.strip() else None
    require_today = today_only is True or slate == "today"
    lookup_ref = "latest" if slate in (None, "today") else slate
    if set_name and not slate:
        raise HTTPException(status_code=422, detail="a named set needs ?slate=")
    # The grader's name comes in a header, never the URL: query strings land in
    # request logs, and the family's kids type their names on this page.
    grader = urllib.parse.unquote(request.headers.get(GRADER_HEADER) or "")[:40]
    row = slate_row_dict(await _slate_row(db, lookup_ref, surface))
    if require_today and not _captured_today_pt(row.get("captured_at")):
        raise HTTPException(status_code=409, detail=MORNING_NOT_READY_DETAIL)
    out = {
        "switch_on": ranking_snapshots_enabled(),
        "slate_id": row["slate_id"],
        "surface": row["surface"],
        "captured_at": row["captured_at"],
        "ranker_version": row["ranker_version"],
    }
    if not slate:
        items, left_out = drawn_only(opening_cards(row))
        return {**out, "mode": "opening", "items": items, "left_out_no_drawing": left_out}
    order = candidate_order(row)
    name = " ".join((grader or "").split())
    graded: set[str] = set()
    if name:
        rows = (await db.execute(
            select(RankingGrade).where(
                RankingGrade.slate_id == row["slate_id"],
                RankingGrade.surface == row["surface"],
                RankingGrade.grader == name,
            )
        )).scalars().all()
        graded = {r.item_key for r in rows}
    if set_name:
        keys = load_extra_sets().get(row["slate_id"], {}).get(set_name)
        if keys is None and set_name in _frozen_pair_rankers():
            keys = _resolve_pair_keys(row, set_name)
        if keys is None:
            raise HTTPException(status_code=404, detail=f"no set {set_name!r} for this slate")
        try:
            full = deck_with_set(order, row["slate_id"], list(keys), size=size)
        except KeyError as exc:
            raise HTTPException(status_code=422, detail=f"set lists cards not on this slate: {exc.args[0]}")
        items, left_out = drawn_only([c for c in full if c["item_key"] not in graded])
        # No per-card flag: the grader must not be able to tell set cards apart.
        return {
            **out,
            "mode": "spread",
            "candidates": len(order),
            "already_graded": len(graded & {c["item_key"] for c in full}),
            "left_out_no_drawing": left_out,
            "items": items,
        }
    items, left_out = drawn_only(spread_deck(order, size=size, skip=graded))
    return {
        **out,
        "mode": "spread",
        "candidates": len(order),
        "already_graded": len(graded & {c["item_key"] for c in spread_deck(order, size=size)}),
        "left_out_no_drawing": left_out,
        "items": items,
    }


class GradeIn(BaseModel):
    slate_id: str = Field(..., min_length=1, max_length=64)
    surface: str = Field(SURFACE_DISCOVER, max_length=32)
    grader: str = Field(..., min_length=1, max_length=40)
    kid: bool = False
    # #11937: any card of the slate's candidate list (captures keep up to 500).
    position: int = Field(..., ge=1, le=500)
    item_key: str = Field(..., min_length=1, max_length=120)
    grade: str
    note: str | None = Field(None, max_length=300)


@router.post("/grades")
async def post_grade(
    body: GradeIn,
    request: Request,
    secret: str = Query(None),
    db: AsyncSession = Depends(get_db_rw),
) -> dict:
    _check_admin_secret(secret, request=request)
    if body.surface == "label_search":
        raise HTTPException(status_code=403, detail="Use /search-eval/grade for label_search")
    if not ranking_snapshots_enabled():
        raise HTTPException(status_code=409, detail="RANKING_SNAPSHOTS is off")
    if body.grade not in GRADES:
        raise HTTPException(status_code=422, detail=f"grade must be one of {GRADES}")
    grader = " ".join(body.grader.split())
    if not grader:
        raise HTTPException(status_code=422, detail="grader needs a name")
    slate = slate_row_dict(await _slate_row(db, body.slate_id, body.surface))
    if slate["slate_id"] != body.slate_id:
        raise HTTPException(status_code=404, detail="no such slate")
    order = candidate_order(slate)
    if body.position > len(order) or order[body.position - 1]["item_key"] != body.item_key:
        raise HTTPException(status_code=422, detail="that card is not at that position in the slate")
    served_card = order[body.position - 1].get("card")
    if not has_drawing(served_card):
        raise HTTPException(status_code=422, detail="that card has no stored drawing, so it can't be graded")
    grade_row = build_ranking_grade(
        slate_id=body.slate_id,
        surface=body.surface,
        grader=grader,
        expert=not body.kid,
        position=body.position,
        item_key=body.item_key,
        grade=body.grade,
        note=(body.note or "").strip() or None,
        served_card=served_card,
    )
    db.add(grade_row)
    await db.commit()
    return {"status": "ok"}


def _decode_grade_row(
    r,
    *,
    item_kinds_by_key: Mapping[str, str] | None = None,
    include_served_card: bool = False,
) -> dict[str, Any]:
    raw_grade = str(r.grade or "")
    item_key = str(r.item_key or "")
    item_kind = (item_kinds_by_key or {}).get(item_key)
    grade_out = (
        _DB_TO_GROUPING_GRADE.get(raw_grade, raw_grade)
        if r.surface == SURFACE_GROUPING
        else _DB_TO_PAIR_PICK.get(raw_grade, raw_grade)
        if r.surface == "pair"
        else _DB_TO_GAME_NUGGET_GRADE.get(raw_grade, raw_grade)
        if r.surface == SURFACE_GAME_NUGGETS
        else decode_label_grade(r.surface, raw_grade, item_kind=item_kind)
        if r.surface in LABEL_SURFACES
        else raw_grade
    )
    row_out = {
        "slate_id": r.slate_id,
        "surface": r.surface,
        "grader": r.grader,
        "expert": r.expert,
        "position": r.position,
        "item_key": r.item_key,
        "grade": grade_out,
        "note": r.note or "",
        "graded_at": r.graded_at.isoformat() if r.graded_at else None,
    }
    if include_served_card and getattr(r, "served_card_json", None) is not None:
        row_out["served_card"] = r.served_card_json
    return row_out


def latest_grades(
    rows,
    *,
    item_kinds_by_key: Mapping[str, str] | None = None,
    include_served_card: bool = False,
) -> list[dict]:
    """One grade per (slate, grader, card): the most recent wins."""
    latest: dict[tuple, dict] = {}
    for r in sorted(rows, key=lambda r: (r.graded_at, r.id or 0)):
        latest[(r.slate_id, r.grader, r.item_key)] = _decode_grade_row(
            r,
            item_kinds_by_key=item_kinds_by_key,
            include_served_card=include_served_card,
        )
    return list(latest.values())


def first_grades(
    rows,
    *,
    item_kinds_by_key: Mapping[str, str] | None = None,
) -> list[dict]:
    """One grade per (slate, grader, card): the first submitted answer wins (#14562)."""
    first: dict[tuple, dict] = {}
    for r in sorted(rows, key=lambda r: (r.graded_at, r.id or 0)):
        key = (r.slate_id, r.grader, r.item_key)
        if key not in first:
            first[key] = _decode_grade_row(r, item_kinds_by_key=item_kinds_by_key)
    return list(first.values())


def grades_for_label_scoring(
    rows,
    check_keys: Iterable[str] = (),
    *,
    item_kinds_by_key: Mapping[str, str] | None = None,
) -> list[dict]:
    """Use first answer for hidden check cards and latest answer for real cards (#14562)."""
    chk_set = {str(k) for k in check_keys}
    selected: dict[tuple, dict] = {}
    for r in sorted(rows, key=lambda r: (r.graded_at, r.id or 0)):
        key = (r.slate_id, r.grader, r.item_key)
        item_key = str(r.item_key or "")
        is_chk = item_key in chk_set or item_key.startswith(("triage:", "chk-"))
        if is_chk and key in selected:
            continue
        selected[key] = _decode_grade_row(r, item_kinds_by_key=item_kinds_by_key)
    return list(selected.values())


def family_tally(grades: list[dict], now: datetime) -> list[dict]:
    """Per grader, the cards they graded since local midnight (Pacific)."""
    midnight = now.astimezone(TALLY_TZ).replace(hour=0, minute=0, second=0, microsecond=0)
    counts: dict[str, dict] = {}
    for g in grades:
        at = datetime.fromisoformat(g["graded_at"]) if g["graded_at"] else None
        if at is None or at < midnight:
            continue
        entry = counts.setdefault(g["grader"], {"grader": g["grader"], "kid": not g["expert"], "today": 0})
        entry["today"] += 1
    return sorted(counts.values(), key=lambda e: (-e["today"], e["grader"]))


@router.get("/grades")
async def get_grades(
    request: Request,
    slate_id: str | None = Query(None, max_length=64),
    days: int = Query(14, ge=1, le=90),
    include_served_card: bool = Query(False),
    secret: str = Query(None),
    db: AsyncSession = Depends(get_db),
) -> dict:
    _check_admin_secret(secret, request=request, allow_readonly=True)
    now = datetime.now(timezone.utc)
    # #11937 (171-A): side-by-side picks are not card grades; "30 grades" must
    # keep meaning 30 cards, so they never come back here (they have /pair-picks).
    stmt = select(RankingGrade).where(
        RankingGrade.graded_at >= now - timedelta(days=days),
        RankingGrade.surface != SURFACE_PAIR,
        # #11937: 100 frozen size-pair picks live on /size-pairs-picks, never /grades.
        RankingGrade.surface != SURFACE_SIZE_PAIRS,
        RankingGrade.surface != SURFACE_SIZE_PAIRS_UNDONE,
        # 227-A point 6: a whole-screen look is not a card grade either (/screen-grades).
        RankingGrade.surface != SURFACE_SCREENS,
        RankingGrade.surface != SURFACE_SCREENS_UNDONE,
        # #11996 (506: A): unified phone labeling rows stay on /label/* and never mix into /grade card tallies.
        RankingGrade.surface.notin_((*LABEL_SURFACES, cu_inbox_types.SURFACE, cu_inbox_types.PASS, cu_inbox_types.PLAYED_UP, cu_inbox_types.PLAYED_DOWN)),
        RankingGrade.surface != "label_search",
        RankingGrade.surface != fun_choices.SURFACE,
        RankingGrade.surface != drafts.SURFACE,
    )
    if slate_id:
        stmt = stmt.where(RankingGrade.slate_id == slate_id)
    else:
        stmt = stmt.where(
            RankingGrade.surface != SURFACE_GROUPING,
            RankingGrade.surface != SURFACE_GAME_NUGGETS,
        )
    grades = latest_grades(
        (await db.execute(stmt)).scalars().all(),
        include_served_card=include_served_card,
    )
    return {"grades": grades, "tally": family_tally(grades, now)}


@router.get("/all-grades")
async def get_all_grades(
    request: Request,
    response: Response,
    date: str | None = Query(None, max_length=16),
    date_from: str | None = Query(None, max_length=40),
    date_to: str | None = Query(None, max_length=40),
    days: int | None = Query(None, ge=1, le=3650),
    surface: str | None = Query(None, max_length=64),
    include_shown: bool = Query(True),
    limit: int = Query(500, ge=1, le=2000),
    offset: int = Query(0, ge=0),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Read-only export of every grader's grades on every surface with ID-only graders (861: A)."""
    from app.utils.all_grades_export import query_all_grades

    _check_admin_secret(None, request=request, allow_readonly=True)
    response.headers["Cache-Control"] = "private, no-store"
    return await query_all_grades(
        db,
        day=date,
        date_from=date_from,
        date_to=date_to,
        days=days,
        surface=surface,
        include_shown=include_shown,
        limit=limit,
        offset=offset,
    )


# ---------------------------------------------------------------------------
# #12373 (Epic #12288, Plan #12221 row 6): private grading page for proposed
# grouping cards shown beside their best single member.
# ---------------------------------------------------------------------------

SURFACE_GROUPING = "grouping"
DEFAULT_GROUPING_SLATE_ID = "grouping-candidates-2026-11"
EXAM_TEST_GROUPING_SLATE_ID = "sibling-family-exam-test-2026-11"
VISUAL_FORMS_LOOK_SHEET_SLATE_ID = "visual-forms-look-sheet-2026-11"
NFL_PLAYOFFS_LOOK_SHEET_SLATE_ID = "nfl-playoffs-look-sheet-2026-11"
GROUPING_GRADES = ("amazing", "fine", "no")
# Lossless 1-to-1 bijection scoped to RankingGrade.surface == "grouping" so
# writes satisfy Postgres ck_ranking_grades_grade ("grade IN ('shareable',
# 'interesting', 'neither')") from ranking_slates_12095.py without adding a
# MIGRATION-CLASS schema migration (Epic #12288 guardrail: schema migrations
# wait for Alex's word).
_GROUPING_TO_DB_GRADE: dict[str, str] = {
    "amazing": "shareable",
    "fine": "interesting",
    "no": "neither",
}
_KID_PSEUDONYM_RE = re.compile(r"^kid[1-4]$", re.IGNORECASE)

_GROUPING_CANDIDATES_PATHS: tuple[Path, ...] = (
    Path(__file__).resolve().parents[2] / "data" / "discover" / "grouping-candidates-2026-11.json",
    Path(__file__).resolve().parents[3] / "docs" / "discover" / "grouping-candidates-2026-11.json",
)


def normalize_grouping_grader(raw_grader: str, *, kid: bool = False) -> str:
    """Normalize a grader identifier; enforce pseudonyms (`kid1`..`kid4`) for kids (#12373)."""
    cleaned = " ".join(str(raw_grader or "").split())[:40]
    if not cleaned:
        return "kid1" if kid else ""
    if not kid:
        return cleaned
    if _KID_PSEUDONYM_RE.match(cleaned):
        return cleaned.lower()
    return ""


def select_best_single_member(family: Mapping[str, Any]) -> dict[str, Any]:
    """Select the strongest single member market from a proposed family (#12373, #10355).

    Prefers a priced binary member in ``[0.05, 0.95]`` closest to 50% (highest
    tension as a standalone single card), falling back to any priced member,
    then the first member in the family.
    """
    members = list(family.get("members") or [])
    quotes = family.get("quotes") if isinstance(family.get("quotes"), Mapping) else {}
    quote_by_id: dict[int, str] = {}
    if isinstance(quotes, Mapping):
        for id_key, q_key in (("market_a_id", "market_a_quote"), ("market_b_id", "market_b_quote")):
            mid = quotes.get(id_key)
            q = quotes.get(q_key)
            if isinstance(mid, int) and isinstance(q, str) and q.strip():
                quote_by_id[mid] = q.strip()

    if not members:
        return {
            "id": 0,
            "name": str(family.get("name") or ""),
            "subject": "",
            "source": str(family.get("source") or ""),
            "category": str(family.get("category") or "other"),
            "yes_probability": None,
            "rendered_percent": None,
            "resolution_date": None,
            "rule_quote": "",
        }

    def _member_rank(m: Mapping[str, Any]) -> tuple[int, float, float, int]:
        p, _lbl = _extract_member_preview_price(m)
        mid = int(m.get("id") or 0)
        if p is not None:
            if 0.05 <= p <= 0.95:
                return (0, abs(p - 0.50), -p, mid)
            if 0.0 < p < 1.0:
                return (1, abs(p - 0.50), -p, mid)
        return (2, 1.0, 0.0, mid)

    best = min(members, key=_member_rank)
    prob, _best_lbl = _extract_member_preview_price(best)
    pct = int(math.floor(prob * 100.0 + 0.5)) if prob is not None else None
    mid = int(best.get("id") or 0)
    return {
        "id": mid,
        "name": str(best.get("name") or ""),
        "subject": str(best.get("subject") or ""),
        "source": str(family.get("source") or ""),
        "category": str(family.get("category") or "other"),
        "yes_probability": prob,
        "rendered_percent": pct,
        "resolution_date": best.get("resolution_date"),
        "rule_quote": quote_by_id.get(mid) or str(quotes.get("market_a_quote") or best.get("name") or ""),
    }


def _extract_member_preview_price(m: Mapping[str, Any]) -> tuple[float | None, str | None]:
    """Return ``(probability, outcome_label)`` from ``yes_probability`` or multi-outcome ``outcomes`` (#12500)."""
    raw_p = m.get("yes_probability")
    raw_lbl = str(m.get("outcome_label") or "").strip() or None
    if isinstance(raw_p, (int, float)) and not isinstance(raw_p, bool) and math.isfinite(float(raw_p)):
        return float(raw_p), raw_lbl
    outs = m.get("outcomes") or m.get("top_outcomes") or ()
    best_p: float | None = None
    best_lbl: str | None = None
    for o in outs:
        if not isinstance(o, Mapping):
            continue
        oname = str(o.get("name") or o.get("label") or "").strip()
        if oname.lower() == "no":
            continue
        p = o.get("probability") if "probability" in o else o.get("current_probability")
        if isinstance(p, (int, float)) and not isinstance(p, bool) and math.isfinite(float(p)):
            fp = float(p)
            if best_p is None or fp > best_p:
                best_p = fp
                best_lbl = oname if oname.lower() != "yes" else None
    return best_p, best_lbl


def _clean_family_preview_title(family: Mapping[str, Any], raw_title: str) -> str:
    """Ensure a family preview title uses grammatical family-level wording (#12500)."""
    from app.utils.sibling_family_proposer import (
        _build_default_heading,
        _infer_subject_unit,
        verify_heading_from_market_words,
    )

    members = list(family.get("members") or [])
    t_key = str(family.get("template_key") or "")
    cat = str(family.get("category") or "other")
    subjects = [str(m.get("subject") or "") for m in members if m.get("subject")]
    defn = family.get("proposed_definition") if isinstance(family.get("proposed_definition"), Mapping) else {}
    rule = defn.get("rule") if isinstance(defn.get("rule"), Mapping) else {}
    unit = str(rule.get("subject_unit") or _infer_subject_unit(cat, t_key, subjects))

    if raw_title and verify_heading_from_market_words(raw_title, members, subject_unit=unit):
        return raw_title
    sample_titles = [str(m.get("name") or "") for m in members if m.get("name")]
    if t_key and sample_titles:
        rebuilt = _build_default_heading(t_key, sample_titles, subject_unit=unit)
        return rebuilt.replace(" {deadline}", "").replace("{deadline}", "").strip()
    return raw_title


def _build_proposed_card_preview(family: Mapping[str, Any]) -> dict[str, Any]:
    """Build the 390px proposed card preview shown on `/grade/groupings`."""
    from app.utils.sibling_family import _clean_subject_display

    words = family.get("card_words_390px")
    defn = family.get("proposed_definition") if isinstance(family.get("proposed_definition"), Mapping) else {}
    relations = list(defn.get("relations") or ["same_measure", "same_window", "sibling"])
    level = str(defn.get("level") or "member")

    if isinstance(words, Mapping) and words.get("rows"):
        raw_title = str(words.get("title") or family.get("name") or "")
        cleaned_rows = []
        for idx_r, r in enumerate(words.get("rows") or [], start=1):
            if not isinstance(r, Mapping):
                continue
            r_copy = dict(r)
            r_copy["label"] = _clean_subject_display(str(r.get("label") or ""), strip_state_suffix=False)
            if not isinstance(r_copy.get("market_id"), int) or int(r_copy.get("market_id") or 0) <= 0:
                r_copy["market_id"] = idx_r
            val_str = str(r_copy.get("value") or "").strip()
            if r_copy.get("probability") is None and val_str.endswith("%"):
                try:
                    pct_int = int(val_str[:-1].lstrip("<>").strip())
                    r_copy["probability"] = round(pct_int / 100.0, 4)
                    r_copy["rendered_percent"] = pct_int
                except ValueError:
                    pass
            cleaned_rows.append(r_copy)
        return {
            "kicker": str(words.get("kicker") or defn.get("kicker") or "SIBLING FAMILY"),
            "tag": str(words.get("tag") or defn.get("tag") or "DISCOVER"),
            "title": _clean_family_preview_title(family, raw_title),
            "rows": cleaned_rows,
            "count_line": str(words.get("count_line") or ""),
            "footer": str(words.get("footer") or defn.get("footer") or "Each row is its own market. They don't add up to 100%."),
            "relations": relations,
            "level": level,
        }

    # For a refused candidate family, construct the would-be rows from its priced members so
    # the grader sees priced rows alongside its refusal reason and best single (#12500).
    members = list(family.get("members") or [])
    priced_pairs = [
        (m, p, o_lbl)
        for m in members
        for p, o_lbl in (_extract_member_preview_price(m),)
        if p is not None
    ]
    ordered = sorted(
        priced_pairs,
        key=lambda item: (-float(item[1]), str(item[0].get("subject") or ""), int(item[0].get("id") or 0)),
    )
    source_rows = ordered if ordered else [(m, None, None) for m in members[:5]]

    rows = []
    seen_labels: set[str] = set()
    for idx_m, (m, p, o_lbl) in enumerate(source_rows, start=1):
        raw_subj = _clean_subject_display(str(m.get("subject") or "").strip(), strip_state_suffix=False)
        raw_name = str(m.get("name") or "").strip()
        # If extracted subject is a bare number (e.g. "5" or "#1") that duplicates across members, disambiguate with market name.
        is_bare_number = raw_subj.lstrip("#").isdigit()
        label = raw_name if (not raw_subj or is_bare_number or raw_subj.lower() in seen_labels) else raw_subj
        if o_lbl and o_lbl.lower() not in label.lower():
            label = f"{label} ({o_lbl})"
        seen_labels.add(label.lower())
        is_valid_prob = isinstance(p, (int, float)) and not isinstance(p, bool) and math.isfinite(float(p))
        pct_val = int(math.floor(float(p) * 100.0 + 0.5)) if is_valid_prob else None
        val = f"{pct_val}%" if pct_val is not None else "Unpriced (refused)"
        mid = int(m.get("id") or 0) or idx_m
        rows.append(
            {
                "label": label,
                "value": val,
                "market_id": mid,
                "probability": round(float(p), 4) if is_valid_prob else None,
                "rendered_percent": pct_val,
            }
        )
        if len(rows) >= 5:
            break
    cat = str(family.get("category") or "other").upper()
    total_members = int(family.get("member_count") or len(members))
    unpriced_count = max(0, len(members) - len(priced_pairs))
    count_line = f"Showing {len(rows)} of {total_members} members"
    if unpriced_count > 0:
        count_line += f" · {unpriced_count} without a live Yes price withheld"
    raw_title = str(defn.get("name") or family.get("name") or "")
    return {
        "kicker": str(defn.get("kicker") or cat),
        "tag": str(defn.get("tag") or cat),
        "title": _clean_family_preview_title(family, raw_title),
        "rows": rows,
        "count_line": count_line,
        "footer": str(defn.get("footer") or "Each row is its own market. They don't add up to 100%."),
        "relations": relations,
        "level": level,
    }


def _card_entry_to_deck_item(
    card: Mapping[str, Any],
    *,
    pos: int,
    kind_slug: str,
    relations: list[str],
    level: str,
    default_as_of: str | None = None,
) -> dict[str, Any]:
    c_slug = str(card.get("slug") or f"{kind_slug}-{pos}")
    raw_rows = list(card.get("rows") or [])
    preview_rows = [
        {
            "label": str(r.get("label") or ""),
            "value": f"{int(r.get('rendered_percent', math.floor(float(r['probability']) * 100.0 + 0.5)))}%",
            "market_id": int(r.get("market_id") or 0),
            "probability": round(float(r["probability"]), 4),
            "rendered_percent": int(r.get("rendered_percent", math.floor(float(r["probability"]) * 100.0 + 0.5))),
            **(
                {"observed_at": str(r["observed_at"])}
                if r.get("observed_at")
                else {}
            ),
        }
        for r in raw_rows
    ]
    single = card.get("stronger_single_alternative") or {}
    s_prob = float(single["probability"])
    s_pct = int(math.floor(s_prob * 100.0 + 0.5))
    as_of_val = card.get("as_of") or default_as_of
    as_of_label = str(card.get("as_of_label") or "")
    sport_cat = str((card.get("selector") or {}).get("sport") or "sports")
    first_source = str((raw_rows[0] if raw_rows else {}).get("source") or "polymarket")
    unit = str(card.get("subject_unit") or "teams")
    total_members = int(card.get("member_count") or len(preview_rows))
    default_count_line = f"Showing {len(preview_rows)} of {total_members} {unit}"
    count_line_val = str(card.get("count_line") or default_count_line)
    subtitle_val = card.get("subtitle")
    selection_type_val = str(card.get("selection_type") or "top_5")
    graded_title_val = str(card.get("graded_title") or "").strip() or None
    tag_val = "BUBBLE · 50%" if selection_type_val == "bubble_50" else sport_cat.split("_")[-1].upper()
    return {
        "position": pos,
        "item_key": c_slug,
        "title": str(card.get("title") or c_slug),
        **(
            {"graded_title": graded_title_val}
            if graded_title_val is not None
            else {}
        ),
        "source": first_source,
        "category": sport_cat,
        "template_key": str((card.get("selector") or {}).get("title_ilike") or ""),
        "member_count": total_members,
        "kind_verdict": "refuse",
        "refusal_reasons": ["not_licensed"],
        "proposed_kind": kind_slug,
        "selection_type": selection_type_val,
        "as_of": as_of_val,
        "as_of_label": as_of_label,
        "proposed_card": {
            "kicker": str(card.get("kicker") or kind_slug.upper()),
            "tag": tag_val,
            "title": str(card.get("title") or c_slug),
            **(
                {"graded_title": graded_title_val}
                if graded_title_val is not None
                else {}
            ),
            "subtitle": str(subtitle_val) if subtitle_val else None,
            "rows": preview_rows,
            "count_line": count_line_val,
            "footer": str(card.get("footer") or ""),
            "relations": relations,
            "level": level,
            "as_of_label": as_of_label,
            "proposed_kind": kind_slug,
            "selection_type": selection_type_val,
        },
        "best_single": {
            "id": int(single.get("market_id") or 0),
            "name": str(single.get("title") or ""),
            "subject": str((raw_rows[0] if raw_rows else {}).get("label") or ""),
            "source": first_source,
            "category": sport_cat,
            "yes_probability": s_prob,
            "rendered_percent": s_pct,
            "resolution_date": None,
            "rule_quote": f"{single.get('title') or ''} ({as_of_label})" if as_of_label else str(single.get("title") or ""),
        },
    }


def _build_new_kind_deck_items(
    *,
    start_position: int = 1,
    proposals_path: Path | None = None,
) -> list[dict[str, Any]]:
    """Build `/grade/groupings` deck items from committed new-kind proposals (#9937)."""
    from app.utils.grouping_kind_proposer import load_committed_kind_proposals

    loaded = load_committed_kind_proposals(path=proposals_path)
    if loaded.get("refused_count", 0) > 0 or loaded.get("accepted_count", 0) == 0:
        raise HTTPException(
            status_code=500,
            detail={
                "reason": "committed_kind_proposals_refused",
                "refused": loaded.get("refused", []),
            },
        )

    deck_items: list[dict[str, Any]] = []
    pos = start_position
    for prop in loaded.get("proposals") or []:
        kind_slug = str(prop.get("kind") or "")
        relations = list(prop.get("relations") or [])
        level = str(prop.get("level") or "member")
        for card in prop.get("example_cards") or []:
            deck_items.append(
                _card_entry_to_deck_item(
                    card,
                    pos=pos,
                    kind_slug=kind_slug,
                    relations=relations,
                    level=level,
                    default_as_of=loaded.get("generated_at"),
                )
            )
            pos += 1
    return deck_items


def _build_new_kinds_exam_deck_items(
    *,
    start_position: int = 1,
    exam_path: Path | None = None,
) -> list[dict[str, Any]]:
    """Build `/grade/groupings` deck items for the 20-card held-out new-kinds exam (#9937)."""
    from app.utils.grouping_kind_proposer import load_new_kinds_exam_cards

    loaded = load_new_kinds_exam_cards(path=exam_path)
    if loaded.get("refused_count", 0) > 0 or loaded.get("accepted_count", 0) == 0:
        raise HTTPException(
            status_code=500,
            detail={
                "reason": "new_kinds_exam_refused",
                "refused": loaded.get("refused", []),
            },
        )

    relations_by_kind = {
        "season_stat_leaders": ["same_measure", "same_window", "sibling"],
        "qualification_stage_board": ["same_event", "same_measure", "path"],
    }
    deck_items: list[dict[str, Any]] = []
    pos = start_position
    for card in loaded.get("cards") or []:
        kind_slug = str(card.get("kind") or "season_stat_leaders")
        deck_items.append(
            _card_entry_to_deck_item(
                card,
                pos=pos,
                kind_slug=kind_slug,
                relations=relations_by_kind.get(kind_slug, ["same_measure", "sibling"]),
                level="member",
                default_as_of=loaded.get("generated_at"),
            )
        )
        pos += 1
    return deck_items


def _build_sibling_exam_test_deck_items(
    *,
    start_position: int = 1,
    dataset_path: Path | None = None,
) -> list[dict[str, Any]]:
    """Build `/grade/groupings` deck items for the 20 fixed set-aside `test` cards (#12374 / #12500)."""
    from app.utils.roundup_containers import RoundupMembers
    from app.utils.sibling_family import select_sibling_family
    from app.utils.sibling_family_exam import (
        DEFAULT_EXAM_DATASET_PATH,
        EXAM_EVAL_NOW_UTC,
    )

    path = dataset_path or DEFAULT_EXAM_DATASET_PATH
    if not path.exists():
        raise HTTPException(status_code=404, detail="sibling-family exam dataset not found")
    raw = json.loads(path.read_text(encoding="utf-8"))
    as_of_val = str(raw.get("as_of") or "2026-11-08")
    as_of_label = f"as of {as_of_val[:10]}" if as_of_val else ""

    items: list[dict[str, Any]] = []
    pos = start_position
    for card in raw.get("cards") or []:
        if card.get("split") != "test":
            continue
        rule = card.get("rule") or {}
        candidates = list(card.get("candidate_markets") or [])
        res = select_sibling_family(
            candidates,
            template=str(rule.get("template") or ""),
            title_template=str(rule.get("title_template") or card.get("proposed_title") or ""),
            kicker_prefix=str(rule.get("kicker_prefix") or "SIBLING FAMILY"),
            kicker_include_date=bool(rule.get("kicker_include_date", True)),
            subject_unit=str(rule.get("subject_unit") or "members"),
            outcome_name=str(rule.get("outcome_name") or "Yes"),
            lead_rule=str(rule.get("lead_rule") or "nearest_open_deadline"),
            min_numbered_members=int(rule.get("min_numbered_members", 3)),
            card_rows=int(rule.get("card_rows", 5)),
            footer=str(
                card.get("footer")
                or "Each row is its own market. They don't add up to 100%."
            ),
            now=EXAM_EVAL_NOW_UTC,
        )
        if not isinstance(res, RoundupMembers):
            continue
        preview_rows = [
            {
                "label": str(r.get("label") or ""),
                "value": f"{int(r.get('rendered_percent', round(float(r['probability']) * 100)))}%",
                "market_id": int(r.get("market_id") or 0),
                "probability": round(float(r["probability"]), 4),
                "rendered_percent": int(r.get("rendered_percent", round(float(r["probability"]) * 100))),
            }
            for r in res.rows
        ]
        row_label_by_id = {
            int(r.get("market_id") or 0): str(r.get("label") or "") for r in res.rows
        }
        single_members = []
        for m in candidates:
            mid = int(m.get("id") or 0)
            p_val, _ = _extract_member_preview_price(m)
            single_members.append(
                {
                    "id": mid,
                    "name": str(m.get("name") or ""),
                    "subject": row_label_by_id.get(mid) or str(m.get("name") or ""),
                    "source": str(m.get("source") or card.get("source") or "polymarket"),
                    "category": str(m.get("category") or card.get("category") or "other"),
                    "yes_probability": p_val,
                    "resolution_date": m.get("resolution_date"),
                    "rule_quote": str(m.get("rule_quote") or m.get("description") or ""),
                }
            )
        family_for_single = {
            "name": str(res.title or card.get("proposed_title") or ""),
            "source": str(card.get("source") or "polymarket"),
            "category": str(card.get("category") or "other"),
            "members": single_members,
            "quotes": {},
        }
        cat_upper = str(card.get("category") or "other").upper()
        slug = str(card.get("family_slug") or card.get("card_id"))
        items.append(
            {
                "position": pos,
                "item_key": slug,
                "title": str(res.title or card.get("proposed_title") or slug),
                "source": str(card.get("source") or "polymarket"),
                "category": str(card.get("category") or "other"),
                "template_key": f"{card.get('source')}:{rule.get('template')}",
                "member_count": len(res.members),
                "kind_verdict": "serve",
                "refusal_reasons": [],
                "trust_pass": True,
                "proposed_kind": "sibling_family",
                "as_of": as_of_val,
                "as_of_label": as_of_label,
                "proposed_card": {
                    "kicker": str(res.kicker or rule.get("kicker_prefix") or cat_upper),
                    "tag": cat_upper,
                    "title": str(res.title or card.get("proposed_title") or slug),
                    "rows": preview_rows,
                    "count_line": str(
                        res.count_line
                        or f"Showing {len(preview_rows)} of {len(res.members)} members"
                    ),
                    "footer": str(
                        res.footer
                        or card.get("footer")
                        or "Each row is its own market. They don't add up to 100%."
                    ),
                    "relations": ["sibling_of"],
                    "level": "member",
                    "as_of_label": as_of_label,
                },
                "best_single": select_best_single_member(family_for_single),
            }
        )
        pos += 1
    return items


def load_grouping_grade_deck(
    *,
    candidates_path: Path | None = None,
    slate_id: str = DEFAULT_GROUPING_SLATE_ID,
) -> dict[str, Any]:
    """Load the proposed grouping deck (sibling-family + new-kind proposals) for `/grade/groupings`."""
    from app.utils.grouping_kind_proposer import (
        DEFAULT_KIND_PROPOSER_MODEL,
        NEW_KINDS_EXAM_SLATE_ID,
    )

    if slate_id == "new-kind-proposals-2026-11":
        nk_items = _build_new_kind_deck_items(start_position=1)
        return {
            "slate_id": slate_id,
            "surface": SURFACE_GROUPING,
            "generated_at": nk_items[0].get("as_of") if nk_items else None,
            "model": DEFAULT_KIND_PROPOSER_MODEL,
            "question": "Is the grouping card worth more than its best single member?",
            "items": nk_items,
        }
    if slate_id == NEW_KINDS_EXAM_SLATE_ID:
        exam_items = _build_new_kinds_exam_deck_items(start_position=1)
        return {
            "slate_id": slate_id,
            "surface": SURFACE_GROUPING,
            "generated_at": exam_items[0].get("as_of") if exam_items else None,
            "model": DEFAULT_KIND_PROPOSER_MODEL,
            "question": "Is the grouping card worth more than its best single member?",
            "items": exam_items,
        }
    if slate_id == EXAM_TEST_GROUPING_SLATE_ID:
        from app.utils.sibling_family_exam import DEFAULT_PROPOSER_MODEL

        test_items = _build_sibling_exam_test_deck_items(start_position=1)
        return {
            "slate_id": slate_id,
            "surface": SURFACE_GROUPING,
            "generated_at": test_items[0].get("as_of") if test_items else None,
            "model": DEFAULT_PROPOSER_MODEL,
            "question": "Is the grouping card worth more than its best single member?",
            "items": test_items,
        }
    if slate_id == VISUAL_FORMS_LOOK_SHEET_SLATE_ID:
        from app.services.paired_metric_register import (
            SERVER_BLEND_AUTHORITY,
            load_paired_metric_register,
        )

        look_sheet_path = (
            Path(__file__).resolve().parents[2]
            / "data"
            / "groupings"
            / "visual-forms-look-sheet.json"
        )
        if not look_sheet_path.exists():
            raise HTTPException(
                status_code=404, detail="visual forms look sheet file not found"
            )
        raw_sheet = json.loads(look_sheet_path.read_text(encoding="utf-8"))
        paired_register = load_paired_metric_register()
        paired_sets = paired_register.get("sets", {})
        active_items = []
        for item in raw_sheet.get("items", []):
            if item.get("retired"):
                continue
            item_copy = dict(item)
            set_id = item_copy.get("set_id")
            item_copy["paired_metric_set"] = (
                paired_sets.get(str(set_id)) if set_id else None
            )
            active_items.append(item_copy)
        return {
            **raw_sheet,
            "blend_authority": SERVER_BLEND_AUTHORITY,
            "paired_metric_sets": paired_sets,
            "items": active_items,
        }
    if slate_id == NFL_PLAYOFFS_LOOK_SHEET_SLATE_ID:
        nfl_sheet_path = (
            Path(__file__).resolve().parents[2]
            / "data"
            / "groupings"
            / "nfl-playoffs-look-sheet.json"
        )
        if not nfl_sheet_path.exists():
            raise HTTPException(
                status_code=404, detail="nfl playoffs look sheet file not found"
            )
        raw_nfl_sheet = json.loads(nfl_sheet_path.read_text(encoding="utf-8"))
        active_nfl_items = [
            item
            for item in raw_nfl_sheet.get("items", [])
            if not item.get("retired")
        ]
        return {
            **raw_nfl_sheet,
            "items": active_nfl_items,
        }

    target_path = candidates_path
    if target_path is None:
        for p in _GROUPING_CANDIDATES_PATHS:
            if p.exists():
                target_path = p
                break
    if target_path is None or not target_path.exists():
        raise HTTPException(status_code=404, detail="grouping candidates file not found")

    raw = json.loads(target_path.read_text(encoding="utf-8"))
    generated_at = str(raw.get("generated_at") or "")
    families = list(raw.get("families") or [])
    items: list[dict[str, Any]] = []
    for idx, fam in enumerate(families, start=1):
        if not isinstance(fam, Mapping):
            continue
        slug = str(fam.get("slug") or f"proposed-family-{idx}")
        as_of_val = str(fam.get("as_of") or generated_at or "")
        as_of_label = f"as of {as_of_val[:10]}" if as_of_val else ""
        preview = _build_proposed_card_preview(fam)
        preview["as_of_label"] = as_of_label
        items.append(
            {
                "position": idx,
                "item_key": slug,
                "title": str(preview.get("title") or fam.get("name") or slug),
                "source": str(fam.get("source") or ""),
                "category": str(fam.get("category") or "other"),
                "template_key": str(fam.get("template_key") or ""),
                "member_count": int(fam.get("member_count") or len(fam.get("members") or [])),
                "kind_verdict": str(fam.get("kind_verdict") or "refuse"),
                "refusal_reasons": list(fam.get("refusal_reasons") or []),
                "trust_pass": bool(fam.get("trust_pass")),
                "proposed_kind": "sibling_family",
                "as_of": as_of_val or None,
                "as_of_label": as_of_label or None,
                "proposed_card": preview,
                "best_single": select_best_single_member(fam),
            }
        )

    if candidates_path is None:
        items.extend(_build_new_kind_deck_items(start_position=len(items) + 1))

    return {
        "slate_id": slate_id,
        "surface": SURFACE_GROUPING,
        "generated_at": raw.get("generated_at"),
        "model": raw.get("model"),
        "question": "Is the grouping card worth more than its best single member?",
        "items": items,
    }


class GroupingGradeIn(BaseModel):
    slate_id: str = Field(DEFAULT_GROUPING_SLATE_ID, min_length=1, max_length=64)
    grader: str = Field(..., min_length=1, max_length=40)
    kid: bool = False
    position: int = Field(..., ge=1, le=100)
    item_key: str = Field(..., min_length=1, max_length=120)
    grade: str
    note: str | None = Field(None, max_length=300)


def summarize_grouping_grades(grades: list[dict[str, Any]]) -> dict[str, Any]:
    """Compute summary counts for #12373 exit check (total grades, distinct graders, per-grade and per-grader counts)."""
    by_grade: dict[str, int] = {g: 0 for g in GROUPING_GRADES}
    by_grader: dict[str, dict[str, Any]] = {}
    cards_graded: set[str] = set()

    for g in grades:
        grade_val = str(g.get("grade") or "")
        if grade_val in by_grade:
            by_grade[grade_val] += 1
        grader_id = str(g.get("grader") or "")
        item_key = str(g.get("item_key") or "")
        if item_key:
            cards_graded.add(item_key)
        entry = by_grader.setdefault(
            grader_id,
            {
                "grader": grader_id,
                "kid": not bool(g.get("expert", True)),
                "count": 0,
                "amazing": 0,
                "fine": 0,
                "no": 0,
            },
        )
        entry["count"] += 1
        if grade_val in ("amazing", "fine", "no"):
            entry[grade_val] += 1

    graders_list = sorted(by_grader.values(), key=lambda e: (-int(e["count"]), str(e["grader"])))
    return {
        "total_grades": len(grades),
        "distinct_graders": len(graders_list),
        "distinct_cards_graded": len(cards_graded),
        "by_grade": by_grade,
        "by_grader": graders_list,
    }


@router.get("/grouping-deck")
async def get_grouping_deck(
    request: Request,
    slate_id: str = Query(DEFAULT_GROUPING_SLATE_ID, max_length=64),
    secret: str = Query(None),
) -> dict:
    _check_admin_secret(secret, request=request, allow_readonly=True)
    return load_grouping_grade_deck(slate_id=slate_id)


@router.post("/grouping-grades")
async def post_grouping_grade(
    body: GroupingGradeIn,
    request: Request,
    secret: str = Query(None),
    db: AsyncSession = Depends(get_db_rw),
) -> dict:
    _check_admin_secret(secret, request=request)
    if body.grade not in GROUPING_GRADES:
        raise HTTPException(status_code=422, detail=f"grade must be one of {GROUPING_GRADES}")
    stored_grader = normalize_grouping_grader(body.grader, kid=body.kid)
    if not stored_grader:
        raise HTTPException(status_code=422, detail="grader needs a name or kid pseudonym")

    deck = load_grouping_grade_deck(slate_id=body.slate_id)
    items = deck["items"]
    if body.position > len(items) or items[body.position - 1]["item_key"] != body.item_key:
        raise HTTPException(status_code=422, detail="that proposed card is not at that position in the deck")

    grade_row = build_ranking_grade(
        slate_id=body.slate_id,
        surface=SURFACE_GROUPING,
        grader=stored_grader,
        expert=not body.kid,
        position=body.position,
        item_key=body.item_key,
        grade=_GROUPING_TO_DB_GRADE[body.grade],
        note=(body.note or "").strip() or None,
        served_card=items[body.position - 1],
    )
    db.add(grade_row)
    await db.commit()
    return {"status": "ok", "grader": stored_grader}


@router.get("/grouping-grades")
async def get_grouping_grades(
    request: Request,
    slate_id: str = Query(DEFAULT_GROUPING_SLATE_ID, max_length=64),
    days: int = Query(30, ge=1, le=90),
    secret: str = Query(None),
    db: AsyncSession = Depends(get_db),
) -> dict:
    _check_admin_secret(secret, request=request)
    now = datetime.now(timezone.utc)
    stmt = select(RankingGrade).where(
        RankingGrade.surface == SURFACE_GROUPING,
        RankingGrade.slate_id == slate_id,
        RankingGrade.graded_at >= now - timedelta(days=days),
    )
    grades = latest_grades((await db.execute(stmt)).scalars().all())
    return {
        "slate_id": slate_id,
        "surface": SURFACE_GROUPING,
        "grades": grades,
        "tally": family_tally(grades, now),
        "summary": summarize_grouping_grades(grades),
    }


@router.get("/grouping-kind-proposals")
async def get_grouping_kind_proposals(
    request: Request,
    secret: str = Query(None),
) -> dict:
    """Return Alex-only proposed new grouping kinds with five example cards each (#9937)."""
    from app.utils.grouping_kind_proposer import load_committed_kind_proposals

    _check_admin_secret(secret, request=request, allow_readonly=True)
    try:
        data = load_committed_kind_proposals()
    except FileNotFoundError as exc:
        raise HTTPException(
            status_code=404, detail="new-kind proposals file not found"
        ) from exc
    except (ValueError, json.JSONDecodeError) as exc:
        raise HTTPException(
            status_code=500, detail="invalid new-kind proposals payload"
        ) from exc

    if data.get("refused_count", 0) > 0 or data.get("accepted_count", 0) == 0:
        raise HTTPException(
            status_code=500,
            detail={
                "reason": "committed_kind_proposals_refused",
                "refused": data.get("refused", []),
            },
        )
    return data




# ── #11937 (171-A): the blind side-by-side ──────────────────────────────────
#
# For one slate, the served first ten and a candidate's first ten, side by side,
# sides assigned at random and never labelled; the grader answers left, right or
# no difference. A candidate's first ten is computed offline by the harness and
# shipped by PR in ``data/ranking_pairs.json`` under an opaque pair name
# (``{slate_id: {pair_name: [item_key x 10]}}``), so the server runs no candidate
# code and nothing in the URL names the candidate. Which side is which comes from
# a server-only hash, so neither the page, the URL nor the response can tell.

SURFACE_PAIR = "pair"
PAIRS_PATH = Path(__file__).resolve().parents[1] / "data" / "ranking_pairs.json"
PAIR_CHOICES = ("left", "right", "none")
PAIR_SIZE = 10
_PAIR_SIZES: dict[str, int] = {"p13645": 40}
DEFAULT_MORNING_PAIR = "p3"
MORNING_PAIR_PAUSED_ENV = "RANKING_MORNING_PAIR_PAUSED"
MORNING_PAIR_PAUSED_DETAIL = (
    "Nothing to grade right now. Grading is paused until the next candidate is declared."
)


def is_morning_pair_paused() -> bool:
    """True by default until explicitly opened via RANKING_MORNING_PAIR_PAUSED=0 (#11937 / 277: A)."""
    raw = os.getenv(MORNING_PAIR_PAUSED_ENV, "true")
    return raw.strip().lower() not in ("0", "false", "no", "off")
# Stored through ranking_grades' grade check (shareable/interesting/neither), as
# the grouping grades are: what a pick MEANS, never which side it was on.
_PAIR_TO_DB_GRADE: dict[str, str] = {"candidate": "shareable", "none": "interesting", "served": "neither"}


def _frozen_pair_rankers() -> dict[str, Any]:
    """Server-side frozen candidates for opaque morning pair names (#11937).

    Used only by the admin grading pair routes so morning grading works from
    one bookmarkable link without a daily PR or attended read. Discover itself
    never calls these while the ranking switch is off.
    """
    from app.utils.discover_rank import rank_c1_story, rank_c2_score
    from app.utils.discover_rank_13645 import rank_13645_downranks
    from app.utils.discover_rank_c3 import rank_c3_mix

    return {
        "p1": rank_c2_score,
        "p2": rank_c1_story,
        "p3": rank_c3_mix,
        "p13645": rank_13645_downranks,
    }


def load_pairs(path: Path = PAIRS_PATH) -> dict[str, dict[str, list[str]]]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    return data if isinstance(data, dict) else {}


def _pair_size_for(pair: str, explicit_keys: list[str] | None = None) -> int:
    if explicit_keys is not None:
        return max(PAIR_SIZE, len(explicit_keys))
    return _PAIR_SIZES.get(pair, PAIR_SIZE)


def _resolve_pair_keys(row: Mapping[str, Any], pair: str) -> list[str] | None:
    """Explicit keys from ``ranking_pairs.json`` first, else the frozen server-side pair."""
    explicit = load_pairs().get(row["slate_id"], {}).get(pair)
    if explicit is not None:
        return list(explicit)
    ranker = _frozen_pair_rankers().get(pair)
    if ranker is None:
        return None
    target_size = _pair_size_for(pair)
    ordered = ranker(row.get("candidates") or ())
    keys = [c.get("item_key") for c in ordered[:target_size] if c.get("item_key")]
    return keys if len(keys) >= target_size else None


def _side_key() -> bytes:
    # Server-only: the grader never holds the admin token on the page.
    return hashlib.sha256(f"{os.environ.get('ADMIN_TOKEN', '')}|pair-sides|11937".encode()).digest()


def candidate_on_left(slate_id: str, pair: str) -> bool:
    """The random side for this slate and pair: fixed, so a reload shows the
    same sides, and unpredictable without the server's key."""
    digest = hmac.new(_side_key(), f"{slate_id}|{pair}".encode(), hashlib.sha256).digest()
    return digest[0] % 2 == 0


def _pair_sides(row: Mapping[str, Any], keys: list[str]) -> tuple[list[dict], list[dict]]:
    pair_size = max(PAIR_SIZE, len(keys))
    by_key = {c.get("item_key"): c for c in row.get("candidates") or ()}
    served = [by_key.get(k) for k in (row.get("served_order") or [])[:pair_size]]
    candidate = [by_key.get(k) for k in keys[:pair_size]]
    if (
        len(served) < pair_size
        or len(candidate) < pair_size
        or any(c is None for c in served + candidate)
    ):
        raise HTTPException(status_code=422, detail="the pair names cards this slate doesn't hold")
    if not all(has_drawing(c.get("card")) for c in served + candidate):
        raise HTTPException(status_code=409, detail="a card in one of the two comparison lists has no stored drawing")
    # Only the drawing goes out: no positions, keys or scores that could tell a side.
    return [{"card": c["card"]} for c in served], [{"card": c["card"]} for c in candidate]


@router.get("/pair")
async def get_pair(
    request: Request,
    slate: str = Query("latest", max_length=64),
    pair: str = Query(DEFAULT_MORNING_PAIR, max_length=64),
    surface: str = Query(SURFACE_DISCOVER, max_length=32),
    secret: str = Query(None),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """#11937 (171-A): two first tens for one slate, unlabelled, sides random."""
    if surface == "label_search":
        _check_admin_secret(secret, request=request, min_level="owner")
    else:
        _check_admin_secret(secret, request=request)
    # #13100 (Ruling 277: A): Candidate 2 ended after one morning; the default
    # morning link says nothing is open to grade until Candidate 3 is declared.
    if (
        slate in ("latest", "today")
        and pair == DEFAULT_MORNING_PAIR
        and is_morning_pair_paused()
    ):
        raise HTTPException(status_code=409, detail=MORNING_PAIR_PAUSED_DETAIL)
    lookup_ref = "latest" if slate in ("latest", "today") else slate
    row = slate_row_dict(await _slate_row(db, lookup_ref, surface))
    # Default morning link ("latest"/"today") must never serve yesterday's slate
    # before today's 7:15 AM PT capture lands (Fable review on #13022).
    if slate in ("latest", "today") and not _captured_today_pt(row.get("captured_at")):
        raise HTTPException(status_code=409, detail=MORNING_NOT_READY_DETAIL)
    keys = _resolve_pair_keys(row, pair)
    if keys is None:
        raise HTTPException(status_code=404, detail=f"no pair {pair!r} for this slate")
    served, candidate = _pair_sides(row, list(keys))
    left, right = (candidate, served) if candidate_on_left(row["slate_id"], pair) else (served, candidate)
    return {
        "slate_id": row["slate_id"],
        "pair": pair,
        "captured_at": row.get("captured_at"),
        "left": left,
        "right": right,
    }


class PairPickIn(BaseModel):
    slate_id: str = Field(..., min_length=1, max_length=64)
    pair: str = Field(..., min_length=1, max_length=64)
    grader: str = Field(..., min_length=1, max_length=40)
    choice: str
    # Amendment 2 of the pass rule: whether he had already opened Discover that
    # morning, stored with the pick in a fixed form the read-back parses.
    opened_discover_today: bool


#: The fixed note a pick carries, e.g. ``opened_discover_today=no``.
OPENED_NOTE = "opened_discover_today={}"


@router.post("/pair-picks")
async def post_pair_pick(
    body: PairPickIn,
    request: Request,
    secret: str = Query(None),
    db: AsyncSession = Depends(get_db_rw),
) -> dict:
    """Saves the pick as what it means (candidate, served or none), per slate,
    pair and grader. The response says only "ok", never which side won."""
    _check_admin_secret(secret, request=request)
    if not ranking_snapshots_enabled():
        raise HTTPException(status_code=409, detail="RANKING_SNAPSHOTS is off")
    if body.choice not in PAIR_CHOICES:
        raise HTTPException(status_code=422, detail=f"choice must be one of {PAIR_CHOICES}")
    grader = " ".join(body.grader.split())
    if not grader:
        raise HTTPException(status_code=422, detail="grader needs a name")
    explicit_pair = load_pairs().get(body.slate_id, {}).get(body.pair)
    pair_card: dict[str, Any]
    missing_reason = "card_unavailable"
    if explicit_pair is None:
        if body.pair not in _frozen_pair_rankers():
            raise HTTPException(status_code=404, detail="no such pair for this slate")
        # Verify the slate exists before accepting a server-computed morning pair pick.
        row = slate_row_dict(await _slate_row(db, body.slate_id, SURFACE_DISCOVER))
        resolved_keys = _resolve_pair_keys(row, body.pair)
        if resolved_keys is None:
            raise HTTPException(status_code=404, detail="no such pair for this slate")
        try:
            served_cards, candidate_cards = _pair_sides(row, list(resolved_keys))
            pair_card: dict[str, Any] | None = {
                "pair": body.pair,
                "keys": list(resolved_keys),
                "served": served_cards,
                "candidate": candidate_cards,
            }
        except HTTPException:
            pair_card = None
            missing_reason = "pair_sides_unavailable"
    else:
        pair_card = {"pair": body.pair, "keys": list(explicit_pair)}
        try:
            row = slate_row_dict(await _slate_row(db, body.slate_id, SURFACE_DISCOVER))
            served_cards, candidate_cards = _pair_sides(row, list(explicit_pair))
            pair_card["served"] = served_cards
            pair_card["candidate"] = candidate_cards
        except HTTPException:
            # Explicit-pair unit tests may omit a stored slate snapshot; record missing-snapshot marker.
            pair_card = None
            missing_reason = "pair_slate_unavailable"
    # The first saved pick stands: a pick made again after grading that morning's
    # deck is no longer blind.
    earlier = (await db.execute(
        select(RankingGrade).where(
            RankingGrade.surface == SURFACE_PAIR,
            RankingGrade.slate_id == body.slate_id,
            RankingGrade.item_key == f"pair:{body.pair}",
            RankingGrade.grader == grader,
        )
    )).scalars().all()
    if earlier:
        raise HTTPException(status_code=409, detail="already picked")
    if body.choice == "none":
        meaning = "none"
    else:
        left_is_candidate = candidate_on_left(body.slate_id, body.pair)
        meaning = "candidate" if (body.choice == "left") == left_is_candidate else "served"
    grade_row = build_ranking_grade(
        slate_id=body.slate_id,
        surface=SURFACE_PAIR,
        grader=grader,
        expert=True,
        position=1,
        item_key=f"pair:{body.pair}",
        grade=_PAIR_TO_DB_GRADE[meaning],
        note=OPENED_NOTE.format("yes" if body.opened_discover_today else "no"),
        served_card=pair_card,
        missing_reason=missing_reason,
    )
    db.add(grade_row)
    await db.commit()
    return {"status": "ok"}


@router.get("/pair-picks")
async def get_pair_picks(
    request: Request,
    slate_id: str = Query(..., max_length=64),
    days: int = Query(30, ge=1, le=90),
    secret: str = Query(None),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """The side-by-side picks for a slate, latest per grader and pair, as what
    they mean (candidate, served, none). For scoring; the page never calls it."""
    _check_admin_secret(secret, request=request)
    now = datetime.now(timezone.utc)
    rows = (await db.execute(
        select(RankingGrade).where(
            RankingGrade.surface == SURFACE_PAIR,
            RankingGrade.slate_id == slate_id,
            RankingGrade.graded_at >= now - timedelta(days=days),
        )
    )).scalars().all()
    first: dict[tuple, Any] = {}
    for r in sorted(rows, key=lambda r: (r.graded_at, r.id or 0)):
        first.setdefault((r.grader, r.item_key), r)  # the first pick stands
    picks = []
    for r in first.values():
        note = r.note or ""
        opened = note.split("=", 1)[1] if note.startswith("opened_discover_today=") else None
        picks.append({
            "slate_id": r.slate_id,
            "pair": str(r.item_key).removeprefix("pair:"),
            "grader": r.grader,
            "pick": _DB_TO_PAIR_PICK.get(str(r.grade), str(r.grade)),
            "opened_discover_today": {"yes": True, "no": False}.get(opened),
            "graded_at": r.graded_at.isoformat() if r.graded_at else None,
        })
    return {"slate_id": slate_id, "surface": SURFACE_PAIR, "picks": picks}


# ── #11937: 100 frozen blind size-pairs ("which of these two is bigger?") ──

SURFACE_SIZE_PAIRS = "size_pairs"
SURFACE_SIZE_PAIRS_UNDONE = "size_pairs_undone"
SIZE_PAIRS_PATH = Path(__file__).resolve().parents[1] / "data" / "size_pairs_v1.json"
DEFAULT_SIZE_PAIRS_SLATE_ID = "size-pairs-v1"
SIZE_PAIR_CHOICES = ("left", "right", "same")
SIZE_PAIR_PASS_THRESHOLD = 90
SIZE_PAIR_SAME_TOLERANCE = 10.0
# Lossless 1-to-1 bijection into RankingGrade.grade's CHECK constraint
# ('shareable', 'interesting', 'neither') so zero migrations are needed.
_SIZE_PAIR_TO_DB_GRADE: dict[str, str] = {
    "a": "shareable",
    "same": "interesting",
    "b": "neither",
}
_CATCHALL_SPORT_LABELS: dict[str, str] = {
    "basketball": "Basketball",
    "americanfootball": "Football",
    "icehockey": "Hockey",
    "baseball": "Baseball",
    "soccer": "Soccer",
    "tennis": "Tennis",
    "golf": "Golf",
    "mma": "MMA",
    "boxing": "Boxing",
    "esports": "Esports",
    "handball": "Handball",
    "cricket": "Cricket",
    "rugby": "Rugby",
}


def _size_ts_key(dt: datetime | None) -> float:
    if dt is None:
        return 0.0
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.timestamp()


def load_size_pairs(path: Path | None = None) -> dict[str, Any]:
    """Load the frozen size-pairs slate (100 blind pairs across games, teams, markets)."""
    try:
        data = json.loads((path or SIZE_PAIRS_PATH).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    return data if isinstance(data, dict) else {}


def size_pair_a_on_left(slate_id: str, pair_id: str) -> bool:
    """Deterministic server-only left/right coin flip per slate + pair id."""
    digest = hmac.new(_side_key(), f"size|{slate_id}|{pair_id}".encode(), hashlib.sha256).digest()
    return digest[0] % 2 == 0


def _blind_size_subtitle(item: Mapping[str, Any]) -> str:
    """Catch-all keys (e.g. basketball_other) print only the sport name so mis-tags never bias the pick."""
    meta = item.get("meta") if isinstance(item.get("meta"), Mapping) else {}
    signals = item.get("signals") if isinstance(item.get("signals"), Mapping) else {}
    sport_key = str(signals.get("sport_key") or meta.get("sport_key") or "").strip().lower()
    if sport_key.endswith("_other"):
        prefix = sport_key.removesuffix("_other")
        return _CATCHALL_SPORT_LABELS.get(prefix, prefix.replace("_", " ").title())
    return str(item.get("subtitle") or "")


def _blind_size_item(item: Mapping[str, Any]) -> dict[str, str]:
    """Return only human-readable title/subtitle; never size scores, signals, or keys."""
    return {
        "title": str(item.get("title") or ""),
        "subtitle": _blind_size_subtitle(item),
    }


def _active_grader_from_request(request: Request) -> str | None:
    raw = request.headers.get("X-Grader-Name")
    if not raw:
        return None
    cleaned = " ".join(urllib.parse.unquote(raw).split())
    return cleaned or None


@router.get("/size-pairs")
async def get_size_pairs(
    request: Request,
    slate: str = Query(DEFAULT_SIZE_PAIRS_SLATE_ID, max_length=64),
    secret: str = Query(None),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Return the frozen blind pairs without scores/signals, plus already-graded ids for X-Grader-Name."""
    _check_admin_secret(secret, request=request)
    data = load_size_pairs()
    pairs = data.get("pairs") if isinstance(data.get("pairs"), list) else []
    if not data or data.get("slate_id") != slate or not pairs:
        raise HTTPException(status_code=404, detail=f"no size-pairs slate {slate!r}")

    graded_ids: list[str] = []
    last_graded_id: str | None = None
    grader = _active_grader_from_request(request)
    if grader:
        rows = (
            await db.execute(
                select(RankingGrade).where(
                    RankingGrade.surface == SURFACE_SIZE_PAIRS,
                    RankingGrade.slate_id == slate,
                    func.lower(RankingGrade.grader) == grader.lower(),
                )
            )
        ).scalars().all()
        seen_ids: set[str] = set()
        for r in sorted(rows, key=lambda r: (_size_ts_key(r.graded_at), r.id or 0)):
            pid = str(r.item_key).removeprefix("size-pair:")
            if pid not in seen_ids:
                seen_ids.add(pid)
                graded_ids.append(pid)
            last_graded_id = pid

    blind_pairs: list[dict[str, Any]] = []
    for p in pairs:
        pid = str(p.get("id") or "")
        a_item = p.get("a") or {}
        b_item = p.get("b") or {}
        left_item, right_item = (
            (a_item, b_item) if size_pair_a_on_left(slate, pid) else (b_item, a_item)
        )
        blind_pairs.append(
            {
                "id": pid,
                "index": int(p.get("index") or len(blind_pairs) + 1),
                "kind": str(p.get("kind") or "game"),
                "left": _blind_size_item(left_item),
                "right": _blind_size_item(right_item),
            }
        )

    return {
        "slate_id": slate,
        "surface": SURFACE_SIZE_PAIRS,
        "pass_threshold": int(data.get("pass_threshold") or SIZE_PAIR_PASS_THRESHOLD),
        "total_pairs": len(blind_pairs),
        "graded_ids": graded_ids,
        "last_graded_id": last_graded_id,
        "pairs": blind_pairs,
    }


class SizePairPickIn(BaseModel):
    slate_id: str = Field(..., min_length=1, max_length=64)
    pair_id: str = Field(..., min_length=1, max_length=64)
    grader: str = Field(..., min_length=1, max_length=40)
    choice: str


class SizePairUndoIn(BaseModel):
    slate_id: str = Field(..., min_length=1, max_length=64)
    pair_id: str = Field(..., min_length=1, max_length=64)
    grader: str = Field(..., min_length=1, max_length=40)


@router.post("/size-pairs-picks")
async def post_size_pair_pick(
    body: SizePairPickIn,
    request: Request,
    secret: str = Query(None),
    db: AsyncSession = Depends(get_db_rw),
) -> dict[str, Any]:
    """Save a grader's blind size comparison choice into RankingGrade without migrations."""
    _check_admin_secret(secret, request=request)
    if body.choice not in SIZE_PAIR_CHOICES:
        raise HTTPException(status_code=422, detail=f"choice must be one of {SIZE_PAIR_CHOICES}")
    grader = " ".join(body.grader.split())
    if not grader:
        raise HTTPException(status_code=422, detail="grader needs a name")

    data = load_size_pairs()
    pairs = data.get("pairs") if isinstance(data.get("pairs"), list) else []
    if not data or data.get("slate_id") != body.slate_id:
        raise HTTPException(status_code=404, detail=f"no size-pairs slate {body.slate_id!r}")
    pair = next((p for p in pairs if str(p.get("id")) == body.pair_id), None)
    if pair is None:
        raise HTTPException(status_code=404, detail="no such pair for this slate")

    item_key = f"size-pair:{body.pair_id}"
    earlier = (
        await db.execute(
            select(RankingGrade).where(
                RankingGrade.surface == SURFACE_SIZE_PAIRS,
                RankingGrade.slate_id == body.slate_id,
                RankingGrade.item_key == item_key,
                func.lower(RankingGrade.grader) == grader.lower(),
            )
        )
    ).scalars().all()
    if earlier:
        raise HTTPException(status_code=409, detail="already picked")

    if body.choice == "same":
        meaning = "same"
    else:
        left_is_a = size_pair_a_on_left(body.slate_id, body.pair_id)
        meaning = "a" if (body.choice == "left") == left_is_a else "b"

    grade_row = build_ranking_grade(
        slate_id=body.slate_id,
        surface=SURFACE_SIZE_PAIRS,
        grader=grader,
        expert=True,
        position=int(pair.get("index") or 1),
        item_key=item_key,
        grade=_SIZE_PAIR_TO_DB_GRADE[meaning],
        note=None,
        served_card=pair,
    )
    db.add(grade_row)
    await db.commit()
    return {"status": "ok", "pair_id": body.pair_id}


@router.post("/size-pairs-picks/undo")
async def undo_last_size_pair_pick(
    body: SizePairUndoIn,
    request: Request,
    secret: str = Query(None),
    db: AsyncSession = Depends(get_db_rw),
) -> dict[str, Any]:
    """Soft-retract only the grader's single most recent active size-pair pick."""
    _check_admin_secret(secret, request=request)
    grader = " ".join(body.grader.split())
    if not grader:
        raise HTTPException(status_code=422, detail="grader needs a name")
    data = load_size_pairs()
    pairs = data.get("pairs") if isinstance(data.get("pairs"), list) else []
    if not data or data.get("slate_id") != body.slate_id:
        raise HTTPException(status_code=404, detail=f"no size-pairs slate {body.slate_id!r}")
    if not any(str(p.get("id")) == body.pair_id for p in pairs):
        raise HTTPException(status_code=404, detail="no such pair for this slate")

    rows = (
        await db.execute(
            select(RankingGrade).where(
                RankingGrade.surface == SURFACE_SIZE_PAIRS,
                RankingGrade.slate_id == body.slate_id,
                func.lower(RankingGrade.grader) == grader.lower(),
            )
        )
    ).scalars().all()
    if not rows:
        raise HTTPException(status_code=404, detail="no pick to undo")
    latest = max(rows, key=lambda r: (_size_ts_key(r.graded_at), r.id or 0))
    if latest.item_key != f"size-pair:{body.pair_id}":
        raise HTTPException(
            status_code=409,
            detail="only the last pick can be undone; earlier picks stand",
        )
    latest.surface = SURFACE_SIZE_PAIRS_UNDONE
    await db.commit()
    return {"status": "undone", "pair_id": body.pair_id}


def _score_size_pair_pick(meaning: str, a_score: float, b_score: float) -> tuple[str, bool, float]:
    """Score one blind pick: 'same' agrees within SIZE_PAIR_SAME_TOLERANCE points."""
    gap = round(abs(a_score - b_score), 1)
    expected = "a" if a_score > b_score else ("b" if b_score > a_score else "same")
    if meaning == "same":
        return expected, abs(a_score - b_score) <= SIZE_PAIR_SAME_TOLERANCE, gap
    return expected, meaning == expected, gap


def _pick_label(code: str, a_title: str, b_title: str) -> str:
    if code == "a":
        return a_title
    if code == "b":
        return b_title
    return "About the same"


@router.get("/size-pairs-picks")
async def get_size_pair_picks(
    request: Request,
    slate_id: str = Query(DEFAULT_SIZE_PAIRS_SLATE_ID, max_length=64),
    grader: str | None = Query(None, max_length=40),
    days: int = Query(30, ge=1, le=90),
    secret: str = Query(None),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Score saved blind size picks against frozen v1 how_big_is_this() scores."""
    _check_admin_secret(secret, request=request)
    data = load_size_pairs()
    pairs = data.get("pairs") if isinstance(data.get("pairs"), list) else []
    if not data or data.get("slate_id") != slate_id or not pairs:
        raise HTTPException(status_code=404, detail=f"no size-pairs slate {slate_id!r}")
    pass_threshold = int(data.get("pass_threshold") or SIZE_PAIR_PASS_THRESHOLD)
    pairs_by_id = {str(p["id"]): p for p in pairs}

    now = datetime.now(timezone.utc)
    stmt = select(RankingGrade).where(
        RankingGrade.surface == SURFACE_SIZE_PAIRS,
        RankingGrade.slate_id == slate_id,
        RankingGrade.graded_at >= now - timedelta(days=days),
    )
    clean_grader = " ".join(grader.split()) if grader else ""
    if clean_grader:
        stmt = stmt.where(func.lower(RankingGrade.grader) == clean_grader.lower())
    rows = (await db.execute(stmt)).scalars().all()

    first: dict[tuple[str, str], RankingGrade] = {}
    for r in sorted(rows, key=lambda r: (_size_ts_key(r.graded_at), r.id or 0)):
        first.setdefault((str(r.grader).lower(), str(r.item_key)), r)

    picks_out: list[dict[str, Any]] = []
    by_grader: dict[str, dict[str, Any]] = {}
    by_kind: dict[str, dict[str, int]] = {}
    agree_count = 0
    same_count = 0

    for r in first.values():
        pid = str(r.item_key).removeprefix("size-pair:")
        pair = pairs_by_id.get(pid)
        if not pair:
            continue
        meaning = _DB_TO_SIZE_PAIR_PICK.get(str(r.grade), str(r.grade))
        a_item = pair.get("a") or {}
        b_item = pair.get("b") or {}
        a_title = str(a_item.get("title") or "")
        b_title = str(b_item.get("title") or "")
        a_score = float(a_item.get("size_score") or 0.0)
        b_score = float(b_item.get("size_score") or 0.0)
        expected, agrees, score_gap = _score_size_pair_pick(meaning, a_score, b_score)
        if agrees:
            agree_count += 1
        if meaning == "same":
            same_count += 1

        kind = str(pair.get("kind") or "game")
        k_bucket = by_kind.setdefault(kind, {"graded": 0, "agree": 0})
        k_bucket["graded"] += 1
        if agrees:
            k_bucket["agree"] += 1

        g_name = str(r.grader)
        g_bucket = by_grader.setdefault(
            g_name,
            {"graded_count": 0, "agree_count": 0, "disagree_count": 0, "same_count": 0, "passes": False},
        )
        g_bucket["graded_count"] += 1
        if agrees:
            g_bucket["agree_count"] += 1
        else:
            g_bucket["disagree_count"] += 1
        if meaning == "same":
            g_bucket["same_count"] += 1
        g_bucket["passes"] = g_bucket["agree_count"] >= pass_threshold

        picks_out.append(
            {
                "pair_id": pid,
                "index": int(pair.get("index") or r.position),
                "kind": kind,
                "grader": g_name,
                "pick": meaning,
                "expected": expected,
                "picked_title": _pick_label(meaning, a_title, b_title),
                "expected_title": _pick_label(expected, a_title, b_title),
                "agrees": agrees,
                "a_title": a_title,
                "b_title": b_title,
                "a_score": a_score,
                "b_score": b_score,
                "score_gap": score_gap,
                "graded_at": r.graded_at.isoformat() if r.graded_at else None,
            }
        )

    graded_count = len(picks_out)
    sorted_picks = sorted(picks_out, key=lambda p: (p["index"], p["grader"]))
    disagreements = [p for p in sorted_picks if not p["agrees"]]
    return {
        "slate_id": slate_id,
        "surface": SURFACE_SIZE_PAIRS,
        "total_pairs": len(pairs),
        "pass_threshold": pass_threshold,
        "same_tolerance": SIZE_PAIR_SAME_TOLERANCE,
        "picks": sorted_picks,
        "disagreements": disagreements,
        "summary": {
            "graded_count": graded_count,
            "agree_count": agree_count,
            "disagree_count": graded_count - agree_count,
            "same_count": same_count,
            "agreement_pct": round(agree_count * 100.0 / graded_count, 1) if graded_count else 0.0,
            "passes": agree_count >= pass_threshold,
            "by_kind": by_kind,
            "by_grader": by_grader,
        },
    }


# ── 227-A point 6: Alex's eye on ten sampled phone screens a week ────────────
#
# A week's ten screens are 390 px phone pictures of public pages, sampled and
# captured offline (``tools/ranking/capture_screens.mjs``) and shipped by PR in
# ``data/screen_samples.json``: ``{week: {"screens": [{"id", "image", "counts"}]}}``.
# The page shows only the pictures, numbered 1 to 10: no page names and no
# counts, so the counts can't steer the eye. Each grade is stored as what it
# means through ranking_grades' existing check, as the grouping grades are, so
# no migration. ``GET /screen-grades`` joins each grade to its screen's counts:
# "does a count agree with his grades" is then a table.

SURFACE_SCREENS = "screens"
SURFACE_SCREENS_UNDONE = "screens_undone"
SCREENS_PATH = Path(__file__).resolve().parents[1] / "data" / "screen_samples.json"
SCREEN_GRADES = ("fun", "fine", "wall")
_SCREEN_TO_DB_GRADE: dict[str, str] = {"fun": "shareable", "fine": "interesting", "wall": "neither"}
_WEEK_RE = re.compile(r"^[0-9]{4}-w[0-9]{2}$")


def load_screen_samples(path: Path | None = None) -> dict[str, list[dict]]:
    """``{week: [screen, ...]}``; a week whose list is malformed is left out."""
    try:
        data = json.loads((path or SCREENS_PATH).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    if not isinstance(data, dict):
        return {}
    weeks: dict[str, list[dict]] = {}
    for week, entry in data.items():
        screens = entry.get("screens") if isinstance(entry, dict) else None
        if (
            isinstance(week, str) and _WEEK_RE.match(week) and isinstance(screens, list)
            and screens and all(isinstance(s, dict) and s.get("id") and s.get("image") for s in screens)
        ):
            weeks[week] = screens
    return weeks


def _screen_slate(week: str) -> str:
    return f"screens-{week}"


@router.get("/screens")
async def get_screens(
    request: Request,
    week: str = Query(None, max_length=8),
    secret: str = Query(None),
) -> dict:
    """The week's ten screens as numbered pictures only (the newest week if none is named)."""
    _check_admin_secret(secret, request=request)
    weeks = load_screen_samples()
    if not weeks:
        raise HTTPException(status_code=404, detail="no screens have been sampled yet")
    chosen = week if week is not None else max(weeks)
    screens = weeks.get(chosen)
    if screens is None:
        raise HTTPException(status_code=404, detail=f"no screens for week {chosen!r}")
    return {
        "week": chosen,
        "screens": [{"n": i, "image": s["image"]} for i, s in enumerate(screens, start=1)],
    }


class ScreenGradeIn(BaseModel):
    week: str = Field(..., min_length=8, max_length=8)
    n: int = Field(..., ge=1)
    grader: str = Field(..., min_length=1, max_length=40)
    grade: str


class ScreenGradeUndoIn(BaseModel):
    week: str = Field(..., min_length=8, max_length=8)
    n: int = Field(..., ge=1)
    grader: str = Field(..., min_length=1, max_length=40)


@router.post("/screen-grades")
async def post_screen_grade(
    body: ScreenGradeIn,
    request: Request,
    secret: str = Query(None),
    db: AsyncSession = Depends(get_db_rw),
) -> dict:
    """One grader's look at one screen: fun, fine or wall (of numbers). The
    first grade stands, so a second look can't overwrite the first."""
    _check_admin_secret(secret, request=request)
    if not ranking_snapshots_enabled():
        raise HTTPException(status_code=409, detail="RANKING_SNAPSHOTS is off")
    if body.grade not in SCREEN_GRADES:
        raise HTTPException(status_code=422, detail=f"grade must be one of {SCREEN_GRADES}")
    grader = " ".join(body.grader.split())
    if not grader:
        raise HTTPException(status_code=422, detail="grader needs a name")
    screens = load_screen_samples().get(body.week)
    if screens is None or body.n > len(screens):
        raise HTTPException(status_code=404, detail="no such screen this week")
    screen_id = str(screens[body.n - 1]["id"])
    earlier = (await db.execute(
        select(RankingGrade).where(
            RankingGrade.surface == SURFACE_SCREENS,
            RankingGrade.slate_id == _screen_slate(body.week),
            RankingGrade.item_key == f"screen:{screen_id}",
            RankingGrade.grader == grader,
        )
    )).scalars().all()
    if earlier:
        raise HTTPException(status_code=409, detail="already graded")
    grade_row = build_ranking_grade(
        slate_id=_screen_slate(body.week),
        surface=SURFACE_SCREENS,
        grader=grader,
        expert=True,
        position=body.n,
        item_key=f"screen:{screen_id}",
        grade=_SCREEN_TO_DB_GRADE[body.grade],
        served_card=screens[body.n - 1],
    )
    db.add(grade_row)
    await db.commit()
    return {"status": "ok"}


@router.post("/screen-grades/undo")
async def undo_last_screen_grade(
    body: ScreenGradeUndoIn,
    request: Request,
    secret: str = Query(None),
    db: AsyncSession = Depends(get_db_rw),
) -> dict:
    """Undo only the grader's single most recent screen grade in this week's deck.

    Fable follow-up on #12984 (Wed Nov 18): lets a phone grader fix an accidental
    tap before moving on, while keeping "first grade stands" for anything older.
    """
    _check_admin_secret(secret, request=request)
    if not ranking_snapshots_enabled():
        raise HTTPException(status_code=409, detail="RANKING_SNAPSHOTS is off")
    grader = " ".join(body.grader.split())
    if not grader:
        raise HTTPException(status_code=422, detail="grader needs a name")
    screens = load_screen_samples().get(body.week)
    if screens is None or body.n > len(screens):
        raise HTTPException(status_code=404, detail="no such screen this week")
    screen_id = str(screens[body.n - 1]["id"])
    rows = (await db.execute(
        select(RankingGrade).where(
            RankingGrade.surface == SURFACE_SCREENS,
            RankingGrade.slate_id == _screen_slate(body.week),
            RankingGrade.grader == grader,
        )
    )).scalars().all()
    if not rows:
        raise HTTPException(status_code=404, detail="no grade to undo")
    latest = max(rows, key=lambda r: (r.graded_at or datetime.min, r.id or 0))
    if latest.item_key != f"screen:{screen_id}":
        raise HTTPException(
            status_code=409,
            detail="only the last grade can be undone; earlier grades stand",
        )
    # Non-destructive soft retraction: move the single newest row off the
    # active screen surface so the audit trail stays intact and no row is deleted.
    latest.surface = SURFACE_SCREENS_UNDONE
    await db.commit()
    return {"status": "undone", "n": body.n}


@router.get("/screen-grades")
async def get_screen_grades(
    request: Request,
    week: str = Query(..., max_length=8),
    secret: str = Query(None),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Each screen with its counts and every grader's first grade of it. For the
    report that checks a count against his grades; the page never calls it."""
    _check_admin_secret(secret, request=request)
    screens = load_screen_samples().get(week)
    if screens is None:
        raise HTTPException(status_code=404, detail=f"no screens for week {week!r}")
    rows = (await db.execute(
        select(RankingGrade).where(
            RankingGrade.surface == SURFACE_SCREENS,
            RankingGrade.slate_id == _screen_slate(week),
        )
    )).scalars().all()
    first: dict[tuple, Any] = {}
    for r in sorted(rows, key=lambda r: (r.graded_at, r.id or 0)):
        first.setdefault((r.grader, r.item_key), r)
    out = []
    for i, s in enumerate(screens, start=1):
        key = f"screen:{s['id']}"
        out.append({
            "n": i,
            "id": s["id"],
            "page": s.get("page"),
            "counts": s.get("counts") or {},
            "grades": {g: _DB_TO_SCREEN_GRADE.get(r.grade, r.grade) for (g, k), r in first.items() if k == key},
        })
    return {"week": week, "surface": SURFACE_SCREENS, "screens": out}


# ---------------------------------------------------------------------------
# #13511 (Step 1) — Game page below-the-charts nuggets grading endpoints
# ---------------------------------------------------------------------------

SURFACE_GAME_NUGGETS = "game_nuggets"
_GAME_NUGGET_GRADES = ("yes", "no")
# Lossless 1-to-1 bijection scoped to RankingGrade.surface == "game_nuggets" so
# writes satisfy Postgres ck_ranking_grades_grade ("grade IN ('shareable',
# 'interesting', 'neither')") from ranking_slates_12095.py without a schema migration.
_GAME_NUGGET_TO_DB_GRADE: dict[str, str] = {
    "yes": "shareable",
    "no": "neither",
}


class GameNuggetGradeIn(BaseModel):
    slate_id: str = Field(..., max_length=64)
    event_id: int
    nugget_id: str = Field(..., min_length=1, max_length=96)
    position: int = Field(..., ge=1, le=12)
    grade: str = Field(..., max_length=16)
    grader: str = Field(..., min_length=1, max_length=40)
    note: str | None = Field(default=None, max_length=300)


def _game_nugget_slate_id(raw: str | None, now: datetime) -> str:
    if raw and re.match(r"^[A-Za-z0-9-]{1,64}$", raw):
        return raw
    return f"game-nuggets-{now.strftime('%Y-%m-%d')}"


def _game_nugget_item_key(event_id: int, nugget_id: str) -> str:
    return f"event:{event_id}:{nugget_id}"[:120]


_GAME_NUGGETS_MIN_ITEMS = 6
_GAME_NUGGETS_MIN_KINDS = 3
_GAME_NUGGETS_MAX_PER_LEAGUE = 4
_GAME_NUGGETS_PRE_CAP_PER_LEAGUE = 6
_GAME_NUGGETS_EVAL_POOL_CAP = 48
_GAME_NUGGETS_DECK_CACHE_TTL_S = 300
_GAME_NUGGETS_OPEN_STATUS = "open"
_GAME_NUGGETS_DECK_BUDGET_SECONDS = 8.0
_GAME_NUGGETS_DECK_SQL_TIMEOUT_MS = 6000
_GAME_NUGGETS_MIN_LINKED_MARKETS = 4
_GAME_NUGGETS_MIN_LINKED_MAJOR = 3
_GAME_NUGGETS_QUALIFY_PER_LEAGUE = 10
_GAME_NUGGETS_QUALIFY_POOL_CAP = 80
_GAME_NUGGETS_DECK_CACHE_KEY_VERSION = "v3"
_GAME_NUGGETS_MOMENT_TYPES = frozenset({
    "half_total",
    "quarter_total",
    "inning_total",
    "half_spread",
    "quarter_spread",
    "inning_spread",
    "period_winner",
    "half_winner",
    "quarter_winner",
    "inning_winner",
    "segment_winner",
    "first_scorer",
    "overtime",
})
_GAME_NUGGETS_MOMENT_TOKENS = (
    "1st quarter",
    "1st half",
    "first quarter",
    "first half",
    "first td",
    "first touchdown",
    "first basket",
    "first goal",
    "overtime",
    "go to ot",
)

_MAJOR_TIER_0_LEAGUES = frozenset({
    "basketball_nba",
    "americanfootball_nfl",
    "americanfootball_ncaaf",
    "basketball_ncaab",
    "icehockey_nhl",
    "baseball_mlb",
    "soccer_epl",
    "soccer_uefa_champs_league",
})
_MAJOR_TIER_1_LEAGUES = frozenset({
    "basketball_wnba",
    "basketball_wncaab",
    "soccer_spain_la_liga",
    "soccer_germany_bundesliga",
    "soccer_italy_serie_a",
    "soccer_france_ligue_one",
    "soccer_usa_mls",
    "soccer_uefa_europa_league",
    "tennis_atp",
    "tennis_wta",
    "golf_pga",
})


def _league_coverage_tier(sport_key: str) -> int:
    if sport_key in _MAJOR_TIER_0_LEAGUES:
        return 0
    if sport_key in _MAJOR_TIER_1_LEAGUES:
        return 1
    return 2


def _pre_rank_eval_candidates(
    events: list[Event],
    *,
    linked_counts: Mapping[int, int] | None = None,
    max_per_league: int = _GAME_NUGGETS_PRE_CAP_PER_LEAGUE,
    total_cap: int = _GAME_NUGGETS_EVAL_POOL_CAP,
) -> list[Event]:
    """Order candidate events so best-covered major/prop-rich games evaluate first."""
    counts = linked_counts or {}

    def _key(ev: Event) -> tuple[int, int, int, int, float, int]:
        sk = ev.sport.key if getattr(ev, "sport", None) is not None else "unknown"
        eid = int(ev.id)
        linked = int(counts.get(eid, 0))
        has_linked_tier = 0 if linked >= 3 else (1 if linked >= 1 else 2)
        major_tier = _league_coverage_tier(sk)
        wps = getattr(ev, "win_probability_sources", None)
        src_cnt = len(wps) if isinstance(wps, Mapping) else 0
        ct = getattr(ev, "commence_time", None)
        ct_ts = ct.timestamp() if ct is not None else float("inf")
        return (has_linked_tier, major_tier, -linked, -src_cnt, ct_ts, eid)

    ranked = sorted(events, key=_key)
    selected: list[Event] = []
    league_counts: dict[str, int] = {}
    for ev in ranked:
        sk = ev.sport.key if getattr(ev, "sport", None) is not None else "unknown"
        if league_counts.get(sk, 0) >= max_per_league:
            continue
        league_counts[sk] = league_counts.get(sk, 0) + 1
        selected.append(ev)
        if len(selected) >= total_cap:
            break
    return selected


def _select_best_covered_qualified(
    qualified: list[dict[str, Any]],
    *,
    limit: int,
    max_per_league: int = _GAME_NUGGETS_MAX_PER_LEAGUE,
) -> list[dict[str, Any]]:
    """Sort qualified games best-covered first and enforce <= max_per_league in the deck."""
    ordered = sorted(
        qualified,
        key=lambda row: (
            -int(row.get("kind_count") or 0),
            -int(row.get("nugget_count") or 0),
            -int(row.get("_total_items") or 0),
            -int(row.get("_linked_count") or 0),
            int(row.get("_major_tier") if row.get("_major_tier") is not None else 2),
            float(row.get("_commence_ts") if row.get("_commence_ts") is not None else float("inf")),
            int(row["event_id"]),
        ),
    )
    picked: list[dict[str, Any]] = []
    per_league: dict[str, int] = {}
    for row in ordered:
        sk = str(row.get("sport") or "unknown")
        if per_league.get(sk, 0) >= max_per_league:
            continue
        per_league[sk] = per_league.get(sk, 0) + 1
        picked.append(row)
        if len(picked) >= limit:
            break
    return picked


def _select_eval_events(events: list[Event], *, limit: int) -> list[Event]:
    """Select candidate events capped per league, prioritizing best-covered leagues."""
    return _pre_rank_eval_candidates(
        events,
        max_per_league=_GAME_NUGGETS_MAX_PER_LEAGUE,
        total_cap=limit,
    )


def _summarize_game_nugget_grades(rows: list[RankingGrade]) -> dict[str, Any]:
    latest_by_pair: dict[tuple[str, str], RankingGrade] = {}

    def _sort_key(x: RankingGrade) -> tuple[datetime, int]:
        dt = x.graded_at
        if dt is None:
            dt = datetime.min.replace(tzinfo=timezone.utc)
        elif dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return (dt, x.id or 0)

    for r in sorted(rows, key=_sort_key):
        latest_by_pair[(str(r.grader or "").lower(), str(r.item_key or ""))] = r

    yes_count = 0
    no_count = 0
    by_grader: dict[str, dict[str, int]] = {}
    grades_out: list[dict[str, Any]] = []
    for (_, item_key), r in latest_by_pair.items():
        raw_gval = str(r.grade or "").lower()
        gval = _DB_TO_GAME_NUGGET_GRADE.get(raw_gval, raw_gval)
        if gval == "yes":
            yes_count += 1
        elif gval == "no":
            no_count += 1
        gname = str(r.grader or "")
        entry = by_grader.setdefault(gname, {"yes": 0, "no": 0, "total": 0})
        if gval in ("yes", "no"):
            entry[gval] += 1
            entry["total"] += 1
        grades_out.append(
            {
                "grader": gname,
                "item_key": item_key,
                "position": r.position,
                "grade": gval,
                "note": r.note,
                "graded_at": r.graded_at.isoformat() if r.graded_at else None,
            }
        )

    total = yes_count + no_count
    rate = round(yes_count / total, 4) if total > 0 else None
    return {
        "graded_count": total,
        "yes_count": yes_count,
        "no_count": no_count,
        "repeat_rate": rate,
        "target_rate": 0.75,
        "meets_target": (rate is not None and rate >= 0.75),
        "by_grader": by_grader,
        "grades": grades_out,
    }


_GAME_NUGGETS_WINNER_NOISE_RE = re.compile(
    r"\b(?:moneyline|match winner|match result|3-way|three-way|full time result)\b",
    re.IGNORECASE,
)


def _classify_market_to_nugget_kind(name: str, external_id: str | None = None) -> str | None:
    """Map a game market title/ticker to one of the six nugget kinds (or None if skipped)."""
    from app.routes.events import _classify_game_market

    mtype = _classify_game_market(name or "", external_id=external_id)
    if mtype in ("game_total", "spread"):
        return "game_flow"
    if mtype == "player_prop":
        return "players"
    if mtype in ("team_total", "scoring_race"):
        return "teams"
    low = (name or "").lower()
    if mtype in _GAME_NUGGETS_MOMENT_TYPES or any(tok in low for tok in _GAME_NUGGETS_MOMENT_TOKENS):
        return "moments"
    if mtype == "moneyline" or _GAME_NUGGETS_WINNER_NOISE_RE.search(name or ""):
        return None
    return "oddities"


def _estimate_event_nugget_coverage(
    ev: Event,
    market_rows: Sequence[tuple[str, str | None]],
    *,
    open_stakes_categories: set[str],
) -> tuple[int, int, int]:
    """Estimate (first_eight_items, kind_count, total_items) from grouped linked market metadata."""
    kind_counts: dict[str, int] = {}
    seen_pairs: set[tuple[str, str]] = set()
    for mname, ext_id in market_rows:
        norm_name = " ".join((mname or "").lower().split())
        kind = _classify_market_to_nugget_kind(mname or "", ext_id)
        if kind is None:
            continue
        dedup_key = (kind, norm_name)
        if dedup_key in seen_pairs:
            continue
        seen_pairs.add(dedup_key)
        kind_counts[kind] = kind_counts.get(kind, 0) + 1

    wps = getattr(ev, "win_probability_sources", None)
    if isinstance(wps, Mapping) and wps and kind_counts.get("game_flow", 0) == 0:
        kind_counts["game_flow"] = 1

    sk = ev.sport.key if getattr(ev, "sport", None) is not None else "unknown"
    prefix = sk.split("_")[0] if sk and sk != "unknown" else ""
    llm_cat = SPORT_PREFIX_TO_LLM_CATEGORY.get(prefix, prefix) if prefix else ""
    if _league_coverage_tier(sk) == 0 and llm_cat and llm_cat in open_stakes_categories:
        kind_counts["stakes"] = kind_counts.get("stakes", 0) + 1

    estimated_kind_count = sum(1 for c in kind_counts.values() if c > 0)
    estimated_nugget_count = min(8, sum(min(2, c) for c in kind_counts.values()))
    total_items = sum(kind_counts.values())
    return estimated_nugget_count, estimated_kind_count, total_items


@router.get("/game-nuggets/deck")
async def get_game_nuggets_deck(
    request: Request,
    limit: int = Query(20, ge=1, le=30),
    slate: str | None = Query(None, max_length=64),
    fresh: bool = Query(False),
    secret: str = Query(None),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Return qualified best-covered game-nuggets slate metadata + grade summary (#13511, #13642).

    Qualifies games via grouped linked-market SQL queries (never calling
    ``build_event_nuggets`` in a loop), ordered best-covered first and capped
    at 4 per league, under a strict 8-second ceiling that returns a short deck
    rather than hanging past the router timeout.
    """
    _check_admin_secret(secret, request=request)
    now = datetime.now(timezone.utc)
    slate_id = _game_nugget_slate_id(slate, now)

    use_redis = isinstance(db, AsyncSession)
    cache_key = f"game_nuggets:deck:{_GAME_NUGGETS_DECK_CACHE_KEY_VERSION}:{slate_id}:{limit}"
    built_at: str | None = None
    deck_games_raw: list[dict[str, Any]] | None = None
    deck_truncated = False

    if use_redis and not fresh:
        try:
            from app.tasks.redis_state import get_redis_client

            cached_raw = get_redis_client(fast_fail=True).get(cache_key)
            if cached_raw:
                cached_text = cached_raw.decode("utf-8") if isinstance(cached_raw, bytes) else str(cached_raw)
                cached_obj = json.loads(cached_text)
                if isinstance(cached_obj, dict) and isinstance(cached_obj.get("games"), list):
                    built_at = cached_obj.get("built_at")
                    deck_games_raw = cached_obj["games"]
        except Exception:
            deck_games_raw = None

    if deck_games_raw is None:
        partial_qualified: list[dict[str, Any]] = []
        started = time.monotonic()

        async def _qualify_deck_candidates() -> None:
            nonlocal deck_truncated
            try:
                bind = db.get_bind() if isinstance(db, AsyncSession) else getattr(db, "bind", None)
                if getattr(getattr(bind, "dialect", None), "name", None) == "postgresql":
                    await db.execute(text(f"SET LOCAL statement_timeout = {int(_GAME_NUGGETS_DECK_SQL_TIMEOUT_MS)}"))
            except Exception:
                pass

            candidate_events = list(
                (
                    await db.execute(
                        select(Event)
                        .options(selectinload(Event.sport))
                        .where(
                            Event.status.in_(["live", "in_progress", "scheduled"]),
                            Event.commence_time >= now - timedelta(hours=6),
                            Event.commence_time <= now + timedelta(days=5),
                        )
                        .order_by(Event.commence_time.asc(), Event.id.asc())
                        .limit(max(limit * 40, 800))
                    )
                ).scalars().all()
            )
            if not candidate_events:
                return

            active_market_filter = or_(
                FuturesMarket.status.in_(("open", "closed", "resolved")),
                FuturesMarket.status.is_(None),
            )
            linked_counts: dict[int, int] = {}
            cand_ids = [int(ev.id) for ev in candidate_events if getattr(ev, "id", None) is not None]
            if cand_ids:
                fm_rows = (
                    await db.execute(
                        select(FuturesMarket.event_id, func.count(FuturesMarket.id))
                        .where(
                            FuturesMarket.event_id.in_(cand_ids),
                            active_market_filter,
                        )
                        .group_by(FuturesMarket.event_id)
                    )
                ).all()
                for row in fm_rows:
                    if (isinstance(row, (tuple, list)) or hasattr(row, "_fields")) and len(row) == 2 and row[0] is not None:
                        linked_counts[int(row[0])] = int(row[1] or 0)

            eligible_candidates = [
                ev
                for ev in candidate_events
                if int(linked_counts.get(int(ev.id), 0))
                >= (
                    _GAME_NUGGETS_MIN_LINKED_MAJOR
                    if _league_coverage_tier(
                        ev.sport.key if getattr(ev, "sport", None) is not None else "unknown"
                    )
                    == 0
                    else _GAME_NUGGETS_MIN_LINKED_MARKETS
                )
            ]
            eval_pool = _pre_rank_eval_candidates(
                eligible_candidates,
                linked_counts=linked_counts,
                max_per_league=_GAME_NUGGETS_QUALIFY_PER_LEAGUE,
                total_cap=max(limit * 3 + 20, _GAME_NUGGETS_QUALIFY_POOL_CAP),
            )
            if not eval_pool:
                return

            pool_ids = [int(ev.id) for ev in eval_pool]
            markets_by_event: dict[int, list[tuple[str, str | None]]] = {}
            mkt_rows = (
                await db.execute(
                    select(FuturesMarket.event_id, FuturesMarket.name, FuturesMarket.external_id).where(
                        FuturesMarket.event_id.in_(pool_ids),
                        active_market_filter,
                    )
                )
            ).all()
            for row in mkt_rows:
                if (isinstance(row, (tuple, list)) or hasattr(row, "_fields")) and len(row) >= 3 and row[0] is not None:
                    markets_by_event.setdefault(int(row[0]), []).append(
                        (str(row[1] or ""), str(row[2]) if row[2] is not None else None)
                    )

            tier0_categories = tuple(
                sorted(
                    {
                        SPORT_PREFIX_TO_LLM_CATEGORY.get(sk.split("_")[0], sk.split("_")[0])
                        for sk in _MAJOR_TIER_0_LEAGUES
                    }
                )
            )
            stakes_cats_raw = (
                await db.execute(
                    select(FuturesMarket.llm_sport_category)
                    .where(
                        FuturesMarket.status == _GAME_NUGGETS_OPEN_STATUS,
                        FuturesMarket.event_id.is_(None),
                        FuturesMarket.llm_sport_category.in_(tier0_categories),
                        FuturesMarket.market_tier.in_([1, 2, 3]),
                    )
                    .distinct()
                )
            ).scalars().all()
            open_stakes_categories = {str(c).strip().lower() for c in stakes_cats_raw if isinstance(c, str) and c.strip()}

            for ev in eval_pool:
                if (time.monotonic() - started) >= _GAME_NUGGETS_DECK_BUDGET_SECONDS:
                    deck_truncated = True
                    break
                eid = int(ev.id)
                sk = ev.sport.key if getattr(ev, "sport", None) is not None else None
                linked = int(linked_counts.get(eid, 0))
                major_tier = _league_coverage_tier(sk or "unknown")
                nugget_count, kind_count, total_items = _estimate_event_nugget_coverage(
                    ev,
                    markets_by_event.get(eid, ()),
                    open_stakes_categories=open_stakes_categories,
                )
                if nugget_count < _GAME_NUGGETS_MIN_ITEMS or kind_count < _GAME_NUGGETS_MIN_KINDS:
                    continue
                ct = getattr(ev, "commence_time", None)
                partial_qualified.append(
                    {
                        "event_id": eid,
                        "home_team": ev.home_team_name,
                        "away_team": ev.away_team_name,
                        "sport": sk,
                        "sport_name": reader_league_name(getattr(ev, "sport", None)),
                        "status": ev.status,
                        "commence_time": ct.isoformat() if ct else None,
                        "nugget_count": nugget_count,
                        "kind_count": kind_count,
                        "_total_items": total_items,
                        "_linked_count": linked,
                        "_major_tier": major_tier,
                        "_commence_ts": ct.timestamp() if ct is not None else float("inf"),
                    }
                )

        try:
            await asyncio.wait_for(
                _qualify_deck_candidates(),
                timeout=_GAME_NUGGETS_DECK_BUDGET_SECONDS,
            )
        except (asyncio.TimeoutError, OperationalError, DBAPIError):
            deck_truncated = True
        except Exception as exc:
            if "statement timeout" in str(exc).lower() or "querycanceled" in str(exc).lower():
                deck_truncated = True
            else:
                raise

        picked = _select_best_covered_qualified(partial_qualified, limit=limit)
        built_at = now.isoformat()
        deck_games_raw = [
            {
                "event_id": row["event_id"],
                "home_team": row["home_team"],
                "away_team": row["away_team"],
                "sport": row["sport"],
                "sport_name": row["sport_name"],
                "status": row["status"],
                "commence_time": row["commence_time"],
                "nugget_count": row["nugget_count"],
                "kind_count": row["kind_count"],
            }
            for row in picked
        ]
        if use_redis and not deck_truncated:
            try:
                from app.tasks.redis_state import get_redis_client

                get_redis_client(fast_fail=True).set(
                    cache_key,
                    json.dumps({"built_at": built_at, "games": deck_games_raw}),
                    ex=_GAME_NUGGETS_DECK_CACHE_TTL_S,
                )
            except Exception:
                pass

    grade_rows = (
        await db.execute(
            select(RankingGrade).where(
                RankingGrade.surface == SURFACE_GAME_NUGGETS,
                RankingGrade.slate_id == slate_id,
            )
        )
    ).scalars().all()
    summary = _summarize_game_nugget_grades(list(grade_rows))
    grader_header = request.headers.get("X-Grader-Name")
    active_grader = (
        " ".join(urllib.parse.unquote(grader_header).split())
        if grader_header
        else None
    )
    graded_keys_by_event: dict[int, set[str]] = {}
    for g in summary["grades"]:
        if active_grader and g["grader"].lower() != active_grader.lower():
            continue
        ikey = str(g.get("item_key") or "")
        if ikey.startswith("event:"):
            parts = ikey.split(":", 2)
            if len(parts) >= 2 and parts[1].isdigit():
                graded_keys_by_event.setdefault(int(parts[1]), set()).add(ikey)

    games: list[dict[str, Any]] = []
    for row in deck_games_raw:
        eid = int(row["event_id"])
        games.append(
            {
                **row,
                "graded_count": len(graded_keys_by_event.get(eid, ())),
            }
        )

    return {
        "slate_id": slate_id,
        "surface": SURFACE_GAME_NUGGETS,
        "built_at": built_at or now.isoformat(),
        "requested_limit": limit,
        "deck_truncated": deck_truncated,
        "games_count": len(games),
        "games": games,
        "summary": {k: v for k, v in summary.items() if k != "grades"},
    }


@router.get("/game-nuggets/games/{event_id}")
async def get_game_nuggets_for_event(
    event_id: int,
    request: Request,
    limit: int = Query(8, ge=1, le=12),
    slate: str | None = Query(None, max_length=64),
    secret: str = Query(None),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Build ranked nuggets + saved-grade overlay for ONE game per request (#13511)."""
    from app.routes.events import build_event_nuggets

    _check_admin_secret(secret, request=request)
    now = datetime.now(timezone.utc)
    slate_id = _game_nugget_slate_id(slate, now)
    payload = await build_event_nuggets(int(event_id), db, limit=limit, now=now)

    grade_rows = (
        await db.execute(
            select(RankingGrade).where(
                RankingGrade.surface == SURFACE_GAME_NUGGETS,
                RankingGrade.slate_id == slate_id,
            )
        )
    ).scalars().all()
    summary = _summarize_game_nugget_grades(list(grade_rows))
    grader_header = request.headers.get("X-Grader-Name")
    active_grader = (
        " ".join(urllib.parse.unquote(grader_header).split())
        if grader_header
        else None
    )
    grades_by_key: dict[str, dict[str, Any]] = {}
    for g in summary["grades"]:
        if active_grader and g["grader"].lower() != active_grader.lower():
            continue
        grades_by_key[g["item_key"]] = g

    eid = int(payload["event_id"])
    for n in payload.get("nuggets") or ():
        ikey = _game_nugget_item_key(eid, n["id"])
        n["item_key"] = ikey
        saved = grades_by_key.get(ikey)
        if saved is not None:
            n["saved_grade"] = saved["grade"]
            n["saved_note"] = saved.get("note")

    return {
        "slate_id": slate_id,
        "surface": SURFACE_GAME_NUGGETS,
        "event_id": eid,
        "game": payload,
        "summary": {k: v for k, v in summary.items() if k != "grades"},
    }


@router.post("/game-nuggets/grades")
async def post_game_nugget_grade(
    body: GameNuggetGradeIn,
    request: Request,
    secret: str = Query(None),
    db: AsyncSession = Depends(get_db_rw),
) -> dict:
    """Save Alex's yes/no fan-repeat grade for one game nugget (#13511)."""
    _check_admin_secret(secret, request=request)
    grade_val = body.grade.strip().lower()
    if grade_val not in _GAME_NUGGET_GRADES:
        raise HTTPException(status_code=422, detail=f"grade must be one of {_GAME_NUGGET_GRADES}")
    grader = " ".join(body.grader.split())
    if not grader:
        raise HTTPException(status_code=422, detail="grader needs a name")
    now = datetime.now(timezone.utc)
    slate_id = _game_nugget_slate_id(body.slate_id, now)
    item_key = _game_nugget_item_key(body.event_id, body.nugget_id)

    from app.routes.events import build_event_nuggets

    served_nugget: Mapping[str, Any] | None = None
    missing_reason = "nugget_not_in_rebuilt_list"
    try:
        payload = await build_event_nuggets(int(body.event_id), db, now=now)
    except HTTPException as err:
        payload = None
        missing_reason = f"game_nuggets_rebuild_http_{err.status_code}"
    except Exception:
        payload = None
        missing_reason = "game_nuggets_rebuild_failed"
    if isinstance(payload, Mapping):
        for candidate in payload.get("nuggets") or ():
            if str(candidate.get("id")) == str(body.nugget_id):
                served_nugget = candidate
                break

    grade_row = build_ranking_grade(
        slate_id=slate_id,
        surface=SURFACE_GAME_NUGGETS,
        grader=grader,
        expert=True,
        position=body.position,
        item_key=item_key,
        grade=_GAME_NUGGET_TO_DB_GRADE[grade_val],
        note=(body.note or "").strip() or None,
        served_card=served_nugget,
        missing_reason=missing_reason,
        rebuilt_at_answer=(served_nugget is not None),
    )
    db.add(grade_row)
    await db.commit()
    return {"status": "ok", "item_key": item_key, "grade": grade_val, "grader": grader}


@router.get("/game-nuggets/grades")
async def get_game_nugget_grades(
    request: Request,
    slate_id: str | None = Query(None, max_length=64),
    secret: str = Query(None),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Return latest per-nugget grades and 3-in-4 repeat-rate summary (#13511)."""
    _check_admin_secret(secret, request=request)
    now = datetime.now(timezone.utc)
    resolved_slate = _game_nugget_slate_id(slate_id, now)
    rows = (
        await db.execute(
            select(RankingGrade).where(
                RankingGrade.surface == SURFACE_GAME_NUGGETS,
                RankingGrade.slate_id == resolved_slate,
            )
        )
    ).scalars().all()
    summary = _summarize_game_nugget_grades(list(rows))
    return {
        "slate_id": resolved_slate,
        "surface": SURFACE_GAME_NUGGETS,
        **summary,
    }


@router.get("/scout-deck")
async def get_scout_morning_deck(
    request: Request,
    date: str | None = Query(None, max_length=10),
    secret: str = Query(None),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Return the blind equal-mix morning scout deck (sealed key kept in Redis only, #13102)."""
    from app.utils.scout_morning_deck import DATE_PARAM_RE, build_scout_morning_deck

    _check_admin_secret(secret, request=request, allow_readonly=True)
    if date is not None and not DATE_PARAM_RE.match(date.strip()):
        raise HTTPException(status_code=422, detail="date must match YYYY-MM-DD")
    clean_date = date.strip() if date is not None else None
    return await build_scout_morning_deck(db, deck_date=clean_date)


@router.get("/scout-deck/sealed-key")
async def get_scout_morning_deck_sealed_key(
    request: Request,
    response: Response,
    date: str | None = Query(None, max_length=10),
) -> dict[str, Any]:
    """Read-only sealed key for scoring Scout Morning Deck origins without writing (855: A)."""
    from app.utils.scout_morning_deck import (
        DATE_PARAM_RE,
        ScoutDeckKeyUnavailableError,
        read_scout_morning_deck_sealed_key,
    )

    _check_admin_secret(None, request=request, allow_readonly=True)
    response.headers["Cache-Control"] = "private, no-store"
    if date is not None and not DATE_PARAM_RE.match(date.strip()):
        raise HTTPException(status_code=422, detail="date must match YYYY-MM-DD")
    clean_date = date.strip() if date is not None else None
    try:
        return read_scout_morning_deck_sealed_key(deck_date=clean_date)
    except ScoutDeckKeyUnavailableError as bad_key_read:
        raise HTTPException(status_code=503, detail=str(bad_key_read)) from bad_key_read


@router.get("/size-report")
async def get_ranking_size_report(
    request: Request,
    limit: int = Query(20, ge=1, le=100),
    secret: str = Query(None),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Return top/bottom game and team ``how_big_is_this`` size scores (#11937)."""
    from app.utils.size_score import build_size_report

    _check_admin_secret(secret, request=request, allow_readonly=True)
    return await build_size_report(db, limit=limit)


def _clean_label_grader(raw: str | None) -> str:
    return " ".join(str(raw or "").split())[:40]


def _resolve_label_grader(request: Request, grader: str | None = None) -> str:
    """Resolve the grader key: account sessions key by ``user:<id>``, never email (#11996)."""
    from app.routes.admin_utils import account_access_level, account_user_id

    if account_access_level(request) is not None:
        acct_uid = account_user_id(request)
        if acct_uid is not None:
            return _clean_label_grader(f"user:{acct_uid}")
        return ""

    raw = (
        grader
        if isinstance(grader, str)
        else urllib.parse.unquote(request.headers.get("X-Grader-Name") or "")
    )
    return _clean_label_grader(raw)


async def _caller_allowed_categories(
    db: AsyncSession, request: Request
) -> list[str] | None:
    from app.routes.admin_utils import account_access_level, account_user_id

    if account_access_level(request) is None:
        return None
    uid = account_user_id(request)
    if uid is None:
        return None
    cats_map = await read_users_label_allowed_categories(db, [uid])
    return cats_map.get(uid)


def _is_missing_slate_table_error(exc: Exception) -> bool:
    msg = str(exc).lower()
    return "no such table" in msg or "undefinedtable" in msg or (
        "does not exist" in msg and "ranking_slate_snapshots" in msg
    )


_LABEL_SLATE_CACHE_MAX = 32
_LABEL_SLATE_CACHE_MAX_BYTES = 8 * 1024 * 1024  # 8 MiB serialized slim-slate ceiling
_LABEL_OWNER_KEPT_CACHE_MAX = 8
_LABEL_GAME_CARDS_CACHE_MAX = 4
_LABEL_GAME_CARDS_CACHE_TTL_S = 30.0
_LABEL_OFFERED_DAYS_CACHE_MAX = 4

# Process-memory bounded L1 caches for /api/admin/ranking/label/* (#14074).
# Every entry is keyed/validated by cheap immutable DB metadata stamps so new
# slates, cards, or owner Keep grades invalidate immediately, and disabled under
# PYTEST_CURRENT_TEST unless a test explicitly enables `_LABEL_L1_CACHE_OVERRIDE`.
# Slates are projected to the exact fields read by daily/flagged label builders
# before caching and bounded by both entry count (32) and total bytes (8 MiB).
_DISCOVER_SLATE_BY_ID_L1: OrderedDict[str, tuple[str, int, dict[str, Any]]] = OrderedDict()
_OWNER_KEPT_CARDS_L1: OrderedDict[tuple[Any, ...], list[dict[str, Any]]] = OrderedDict()
_GAME_CARDS_SPEC_L1: OrderedDict[tuple[Any, ...], tuple[float, dict[str, Any]]] = OrderedDict()
_OFFERED_DAYS_L1: OrderedDict[tuple[Any, ...], set[str]] = OrderedDict()
_LABEL_L1_CACHE_OVERRIDE: bool | None = None


def _label_l1_cache_enabled() -> bool:
    if _LABEL_L1_CACHE_OVERRIDE is not None:
        return bool(_LABEL_L1_CACHE_OVERRIDE)
    return not bool(os.getenv("PYTEST_CURRENT_TEST"))


def _reset_label_l1_caches_for_tests() -> None:
    _DISCOVER_SLATE_BY_ID_L1.clear()
    _OWNER_KEPT_CARDS_L1.clear()
    _GAME_CARDS_SPEC_L1.clear()
    _OFFERED_DAYS_L1.clear()


def _slim_slate_candidate_for_label(cand: Any) -> Any:
    """Keep only the fields read by daily triage and flagged-card builders."""
    if not isinstance(cand, dict):
        return cand
    out: dict[str, Any] = {}
    for key in ("item_key", "type", "headline", "title", "category", "date_line", "source", "probability"):
        if key in cand and cand[key] is not None:
            out[key] = cand[key]
    src_card = cand.get("card")
    if not isinstance(src_card, dict):
        return out
    c_out: dict[str, Any] = {}
    for key in (
        "type",
        "headline",
        "title",
        "category",
        "date_line",
        "source",
        "layout",
        "footer_note",
        "preview_rows",
    ):
        if key in src_card and src_card[key] is not None:
            c_out[key] = src_card[key]
    kind = str(src_card.get("type") or cand.get("type") or "").strip().lower()
    data = src_card.get("data")
    if isinstance(data, dict):
        d_out: dict[str, Any] = {}
        for key in ("id", "key"):
            if key in data and data[key] is not None:
                d_out[key] = data[key]
        if kind == "futures":
            for key in ("name", "llm_sport_category", "sport_name", "sport", "sources", "resolution_date"):
                if key in data and data[key] is not None:
                    d_out[key] = data[key]
            raw_outcomes = data.get("top_outcomes") if data.get("top_outcomes") else data.get("outcomes")
            if isinstance(raw_outcomes, list):
                out_key = "top_outcomes" if data.get("top_outcomes") else "outcomes"
                d_out[out_key] = [
                    {
                        ok: o[ok]
                        for ok in ("name", "label", "probability", "rendered_percent")
                        if ok in o
                    }
                    for o in raw_outcomes[:4]
                    if isinstance(o, dict)
                ]
        elif kind == "event":
            for key in (
                "home_team",
                "away_team",
                "sport_label",
                "sport_name",
                "sport",
                "hero_probability",
                "commence_time",
            ):
                if key in data and data[key] is not None:
                    d_out[key] = data[key]
        elif kind == "bundle":
            for key in ("title", "category"):
                if key in data and data[key] is not None:
                    d_out[key] = data[key]
            members = data.get("items") or ()
            slim_members: list[dict[str, Any]] = []
            found_cat = bool(cand.get("category") or data.get("category"))
            for idx, member in enumerate(members):
                if not isinstance(member, dict):
                    continue
                md = member.get("data") or {}
                if not isinstance(md, dict):
                    continue
                if idx < 3 or (not found_cat and md.get("llm_sport_category")):
                    s_md: dict[str, Any] = {
                        key: md[key]
                        for key in ("name", "llm_sport_category")
                        if key in md and md[key] is not None
                    }
                    if idx < 3:
                        mo = md.get("top_outcomes") or ()
                        if isinstance(mo, list) and mo and isinstance(mo[0], dict):
                            s_md["top_outcomes"] = [
                                {
                                    ok: mo[0][ok]
                                    for ok in ("probability", "rendered_percent")
                                    if ok in mo[0]
                                }
                            ]
                    slim_members.append({"data": s_md})
                    if md.get("llm_sport_category"):
                        found_cat = True
                    if idx >= 2 and found_cat:
                        break
            d_out["items"] = slim_members
        elif kind == "tournament":
            for key in ("name", "start_date", "commence_time"):
                if key in data and data[key] is not None:
                    d_out[key] = data[key]
            golfers = data.get("golfers")
            if isinstance(golfers, list):
                d_out["golfers"] = [
                    {
                        gk: g[gk]
                        for gk in ("name", "probability", "win_probability")
                        if gk in g
                    }
                    for g in golfers[:3]
                    if isinstance(g, dict)
                ]
        c_out["data"] = d_out
    out["card"] = c_out
    return out


def _slim_slate_for_label_l1(slate: dict[str, Any]) -> dict[str, Any]:
    """Strip unreferenced blob fields from a Discover slate snapshot before L1 caching."""
    return {
        "id": slate.get("id"),
        "surface": slate.get("surface"),
        "slate_id": slate.get("slate_id"),
        "captured_at": slate.get("captured_at"),
        "ranker_version": slate.get("ranker_version"),
        "served_order": list(slate.get("served_order") or ()),
        "candidates": [_slim_slate_candidate_for_label(c) for c in (slate.get("candidates") or ())],
    }


def _l1_get_slate_by_id(row_id: str, cap_stamp: str) -> dict[str, Any] | None:
    if not _label_l1_cache_enabled():
        return None
    cached = _DISCOVER_SLATE_BY_ID_L1.get(row_id)
    if cached is None or cached[0] != cap_stamp:
        return None
    _DISCOVER_SLATE_BY_ID_L1.move_to_end(row_id)
    return cached[2]


def _l1_put_slate_by_id(row_id: str, cap_stamp: str, slate: dict[str, Any]) -> dict[str, Any]:
    slim_slate = _slim_slate_for_label_l1(slate)
    if not _label_l1_cache_enabled():
        return slim_slate
    entry_bytes = len(json.dumps(slim_slate, separators=(",", ":"), default=str).encode("utf-8"))
    if entry_bytes > _LABEL_SLATE_CACHE_MAX_BYTES:
        _DISCOVER_SLATE_BY_ID_L1.pop(row_id, None)
        return slim_slate
    _DISCOVER_SLATE_BY_ID_L1[row_id] = (cap_stamp, entry_bytes, slim_slate)
    _DISCOVER_SLATE_BY_ID_L1.move_to_end(row_id)
    total_bytes = sum(entry[1] for entry in _DISCOVER_SLATE_BY_ID_L1.values())
    while _DISCOVER_SLATE_BY_ID_L1 and (
        len(_DISCOVER_SLATE_BY_ID_L1) > _LABEL_SLATE_CACHE_MAX
        or total_bytes > _LABEL_SLATE_CACHE_MAX_BYTES
    ):
        _, (_, evicted_bytes, _) = _DISCOVER_SLATE_BY_ID_L1.popitem(last=False)
        total_bytes -= evicted_bytes
    return slim_slate


def _cap_stamp_str(captured_at: Any) -> str:
    if captured_at is None:
        return ""
    if isinstance(captured_at, datetime):
        return captured_at.isoformat()
    return str(captured_at)


def _record_slate_in_request_cache(
    slate_cache: dict[str, dict[str, Any] | None] | None,
    slate: dict[str, Any],
    *,
    is_latest: bool = False,
) -> None:
    if slate_cache is None:
        return
    if is_latest:
        slate_cache.setdefault("__latest__", slate)
    day_key = slate_day_str(slate, today_daily_date_str())
    if day_key:
        slate_cache.setdefault(day_key, slate)


async def _load_discover_slate_for_day(
    db: AsyncSession,
    day_str: str | None = None,
    *,
    allow_fallback_within_48h: bool = False,
    enforce_freshness: bool = True,
    now: datetime | None = None,
    slate_cache: dict[str, dict[str, Any] | None] | None = None,
) -> tuple[dict[str, Any] | None, bool]:
    """Load the requested day's Discover slate or fallback (<=48h only).

    Returns ``(slate_dict_or_None, refused_as_stale)``. Raises HTTP 503 on database errors
    so outages never disguise themselves as an empty/missing slate.
    """
    def _finish(slate_obj: dict[str, Any] | None) -> tuple[dict[str, Any] | None, bool]:
        if slate_obj is None:
            return None, False
        if enforce_freshness and not slate_age_ok(
            slate_obj, now=now, max_age_hours=MAX_DAILY_SLATE_AGE_HOURS
        ):
            return None, True
        return slate_obj, False

    if slate_cache is not None:
        if day_str and day_str in slate_cache:
            day_cached = slate_cache[day_str]
            if day_cached is not None:
                return _finish(day_cached)
            if not allow_fallback_within_48h:
                return None, False
            if "__latest__" in slate_cache:
                return _finish(slate_cache["__latest__"])
        elif not day_str and "__latest__" in slate_cache:
            return _finish(slate_cache["__latest__"])

    try:
        base_stmt = select(RankingSlateSnapshot).where(
            RankingSlateSnapshot.surface == SURFACE_DISCOVER
        )
        use_l1 = _label_l1_cache_enabled()

        async def _load_one(where_stmt) -> dict[str, Any] | None:
            if use_l1:
                meta = (
                    await db.execute(
                        select(
                            RankingSlateSnapshot.id,
                            RankingSlateSnapshot.captured_at,
                        )
                        .where(RankingSlateSnapshot.surface == SURFACE_DISCOVER)
                        .where(where_stmt)
                        .order_by(RankingSlateSnapshot.captured_at.desc())
                        .limit(1)
                    )
                ).first()
                if meta is None:
                    return None
                rid, rcap = str(meta[0]), _cap_stamp_str(meta[1])
                cached = _l1_get_slate_by_id(rid, rcap)
                if cached is not None:
                    return cached
                full_row = (
                    await db.execute(
                        select(RankingSlateSnapshot).where(RankingSlateSnapshot.id == meta[0])
                    )
                ).scalars().first()
                if full_row is None:
                    return None
                slate_dict = _l1_put_slate_by_id(rid, rcap, slate_row_dict(full_row))
                return slate_dict

            full_row = (
                await db.execute(
                    base_stmt.where(where_stmt)
                    .order_by(RankingSlateSnapshot.captured_at.desc())
                    .limit(1)
                )
            ).scalars().first()
            if full_row is None:
                return None
            return slate_row_dict(full_row)

        if day_str:
            bounds = slate_date_bounds(day_str)
            if bounds is not None:
                slate = await _load_one(
                    (RankingSlateSnapshot.captured_at >= bounds[0])
                    & (RankingSlateSnapshot.captured_at < bounds[1])
                )
                if slate_cache is not None:
                    slate_cache[day_str] = slate
                if slate is not None:
                    return _finish(slate)
                if not allow_fallback_within_48h:
                    return None, False

        if slate_cache is not None and "__latest__" in slate_cache:
            return _finish(slate_cache["__latest__"])

        slate = await _load_one(text("1=1"))
        if slate_cache is not None:
            slate_cache["__latest__"] = slate
            if slate is not None:
                _record_slate_in_request_cache(slate_cache, slate, is_latest=True)
        return _finish(slate)
    except (OperationalError, DBAPIError) as err:
        if _is_missing_slate_table_error(err):
            return None, False
        raise HTTPException(
            status_code=503,
            detail="Database error reading Discover slate",
        ) from err


async def _prior_triage_answered_keys(
    db: AsyncSession,
    clean_grader: str,
    *,
    current_batch_id: str,
) -> set[str]:
    if not clean_grader:
        return set()
    rows = (
        await db.execute(
            select(RankingGrade.item_key).where(
                RankingGrade.surface == SURFACE_LABEL_TRIAGE,
                RankingGrade.grader == clean_grader,
                RankingGrade.slate_id != current_batch_id,
            )
        )
    ).scalars().all()
    return {str(k) for k in rows if k}


async def _load_owner_kept_triage_cards(
    db: AsyncSession,
    *,
    slate_cache: dict[str, dict[str, Any] | None] | None = None,
) -> list[dict[str, Any]]:
    """Load real cards recently marked Keep or Great by the owner for known-clean checks."""
    keep_grades = (
        SURFACE_TO_DB_MAP[SURFACE_LABEL_TRIAGE]["keep"],
        SURFACE_TO_DB_MAP[SURFACE_LABEL_TRIAGE]["great"],
    )
    kept_keys_rows = (
        await db.execute(
            select(RankingGrade.item_key)
            .where(
                RankingGrade.surface == SURFACE_LABEL_TRIAGE,
                or_(
                    RankingGrade.slate_id == "label-triage-v1",
                    RankingGrade.slate_id.like(f"{DAILY_TRIAGE_PREFIX}%"),
                ),
                RankingGrade.expert.is_(True),
                RankingGrade.grade.in_(keep_grades),
            )
            .order_by(RankingGrade.graded_at.desc())
            .limit(120)
        )
    ).scalars().all()
    wanted_keys: list[str] = []
    seen_keys: set[str] = set()
    for raw_k in kept_keys_rows:
        k = str(raw_k or "").strip()
        if k and k not in seen_keys:
            seen_keys.add(k)
            wanted_keys.append(k)
    if not wanted_keys:
        return []

    use_l1 = _label_l1_cache_enabled()
    try:
        if use_l1:
            meta_rows = (
                await db.execute(
                    select(
                        RankingSlateSnapshot.id,
                        RankingSlateSnapshot.captured_at,
                    )
                    .where(RankingSlateSnapshot.surface == SURFACE_DISCOVER)
                    .order_by(RankingSlateSnapshot.captured_at.desc())
                    .limit(7)
                )
            ).all()
            meta_stamps = [(str(rid), _cap_stamp_str(cap)) for rid, cap in meta_rows]
            slates_by_id: dict[str, dict[str, Any]] = {}
            missing_ids: list[str] = []
            for rid, cap_stamp in meta_stamps:
                cached_slate = _l1_get_slate_by_id(rid, cap_stamp)
                if cached_slate is not None:
                    slates_by_id[rid] = cached_slate
                else:
                    missing_ids.append(rid)
            if missing_ids:
                fetched_rows = (
                    await db.execute(
                        select(RankingSlateSnapshot).where(
                            RankingSlateSnapshot.id.in_(missing_ids)
                        )
                    )
                ).scalars().all()
                for row in fetched_rows:
                    rid = str(row.id)
                    cap_stamp = _cap_stamp_str(row.captured_at)
                    sdict = _l1_put_slate_by_id(rid, cap_stamp, slate_row_dict(row))
                    slates_by_id[rid] = sdict

            slates_ordered: list[dict[str, Any]] = []
            for idx, (rid, _cap_stamp) in enumerate(meta_stamps):
                sdict = slates_by_id.get(rid)
                if sdict is not None:
                    slates_ordered.append(sdict)
                    _record_slate_in_request_cache(
                        slate_cache, sdict, is_latest=(idx == 0)
                    )

            owner_cache_key = (tuple(wanted_keys), tuple(meta_stamps))
            cached_kept = _OWNER_KEPT_CARDS_L1.get(owner_cache_key)
            if cached_kept is not None:
                _OWNER_KEPT_CARDS_L1.move_to_end(owner_cache_key)
                return list(cached_kept)
        else:
            slate_rows = (
                await db.execute(
                    select(RankingSlateSnapshot)
                    .where(RankingSlateSnapshot.surface == SURFACE_DISCOVER)
                    .order_by(RankingSlateSnapshot.captured_at.desc())
                    .limit(7)
                )
            ).scalars().all()
            slates_ordered = []
            for idx, row in enumerate(slate_rows):
                sdict = slate_row_dict(row)
                slates_ordered.append(sdict)
                _record_slate_in_request_cache(
                    slate_cache, sdict, is_latest=(idx == 0)
                )
    except (OperationalError, DBAPIError) as err:
        if _is_missing_slate_table_error(err):
            return []
        raise HTTPException(
            status_code=503,
            detail="Database error reading Discover slate",
        ) from err

    cand_by_key: dict[str, dict[str, Any]] = {}
    for slate in slates_ordered:
        for cand in slate.get("candidates") or ():
            if not isinstance(cand, dict):
                continue
            ckey = str(cand.get("item_key") or "").strip()
            if ckey in seen_keys and ckey not in cand_by_key:
                card_item = feed_candidate_to_triage_card(cand)
                if card_item is not None:
                    cand_by_key[ckey] = card_item
    result = [cand_by_key[k] for k in wanted_keys if k in cand_by_key]
    if use_l1:
        _OWNER_KEPT_CARDS_L1[owner_cache_key] = result
        _OWNER_KEPT_CARDS_L1.move_to_end(owner_cache_key)
        while len(_OWNER_KEPT_CARDS_L1) > _LABEL_OWNER_KEPT_CACHE_MAX:
            _OWNER_KEPT_CARDS_L1.popitem(last=False)
    return list(result)


async def _load_offered_days(db: AsyncSession, today_day: str) -> set[str] | None:
    try:
        if _label_l1_cache_enabled():
            head = (
                await db.execute(
                    select(
                        RankingSlateSnapshot.id,
                        RankingSlateSnapshot.captured_at,
                    )
                    .where(RankingSlateSnapshot.surface == SURFACE_DISCOVER)
                    .order_by(RankingSlateSnapshot.captured_at.desc())
                    .limit(1)
                )
            ).first()
            head_key = (
                today_day,
                str(head[0]) if head is not None else "",
                _cap_stamp_str(head[1]) if head is not None else "",
            )
            cached_days = _OFFERED_DAYS_L1.get(head_key)
            if cached_days is not None:
                _OFFERED_DAYS_L1.move_to_end(head_key)
                return set(cached_days)

        slate_ts_rows = (
            await db.execute(
                select(RankingSlateSnapshot.captured_at)
                .where(RankingSlateSnapshot.surface == SURFACE_DISCOVER)
                .order_by(RankingSlateSnapshot.captured_at.desc())
                .limit(180)
            )
        ).scalars().all()
        days = {
            slate_day_str({"captured_at": ts}, today_day)
            for ts in slate_ts_rows
            if ts is not None
        }
        if _label_l1_cache_enabled():
            _OFFERED_DAYS_L1[head_key] = set(days)
            _OFFERED_DAYS_L1.move_to_end(head_key)
            while len(_OFFERED_DAYS_L1) > _LABEL_OFFERED_DAYS_CACHE_MAX:
                _OFFERED_DAYS_L1.popitem(last=False)
        return days
    except (OperationalError, DBAPIError):
        return None


async def _compute_helper_daily_streak(
    db: AsyncSession,
    clean_grader: str,
    *,
    allowed_categories: list[str] | None = None,
    owner_kept_cards: list[dict[str, Any]] | None = None,
    triage_rows: Sequence[tuple[str, str]] | None = None,
    slate_cache: dict[str, dict[str, Any] | None] | None = None,
) -> int:
    """Count consecutive Pacific calendar days where `clean_grader` finished their set."""
    if not clean_grader:
        return 0
    rows = (
        list(triage_rows)
        if triage_rows is not None
        else (
            await db.execute(
                select(RankingGrade.slate_id, RankingGrade.item_key).where(
                    RankingGrade.surface == SURFACE_LABEL_TRIAGE,
                    RankingGrade.grader == clean_grader,
                )
            )
        ).all()
    )
    answered_by_day: dict[str, set[str]] = {}
    for slate_id, item_key in rows:
        day_str = parse_daily_triage_date(str(slate_id or ""))
        if day_str is not None and item_key:
            answered_by_day.setdefault(day_str, set()).add(str(item_key))
    if not answered_by_day:
        return 0

    kept_cards = (
        owner_kept_cards
        if owner_kept_cards is not None
        else await _load_owner_kept_triage_cards(db, slate_cache=slate_cache)
    )
    today_day = today_daily_date_str()
    offered_days = await _load_offered_days(db, today_day)

    if offered_days is not None:
        walk_days = sorted(
            (d for d in (set(answered_by_day) | offered_days) if d <= today_day),
            reverse=True,
        )
    else:
        walk_days = sorted((d for d in answered_by_day if d <= today_day), reverse=True)

    completed_days: list[str] = []
    sorted_asc_days = sorted(answered_by_day.keys())
    suffix_union: dict[str, set[str]] = {}
    acc: set[str] = set()
    for d in sorted_asc_days:
        suffix_union[d] = set(acc)
        acc |= answered_by_day[d]

    local_slate_cache = slate_cache if slate_cache is not None else {}
    today_dt = date.fromisoformat(today_day)

    # Walk newest-first and break as soon as the consecutive streak ends so
    # historical slates behind a broken day never trigger extra Postgres reads.
    for day_str in walk_days:
        if offered_days is None:
            day_dt = date.fromisoformat(day_str)
            min_expected_dt = (
                date.fromisoformat(completed_days[-1]) - timedelta(days=1)
                if completed_days
                else today_dt - timedelta(days=1)
            )
            if day_dt < min_expected_dt:
                break

        if day_str not in answered_by_day:
            if day_str == today_day:
                continue
            break

        slate, _ = await _load_discover_slate_for_day(
            db,
            day_str,
            allow_fallback_within_48h=False,
            enforce_freshness=False,
            slate_cache=local_slate_cache,
        )
        if slate is None:
            if day_str != today_day and (offered_days is None or day_str in offered_days):
                break
            continue
        batch_id = daily_triage_batch_id(day_str)
        prior_done = suffix_union.get(day_str, set())
        day_spec = build_daily_triage_spec(
            slate,
            day_str=day_str,
            today_str=today_day,
            grader=clean_grader,
            allowed_categories=allowed_categories,
            prior_answered_keys=prior_done,
            owner_kept_cards=kept_cards,
        )
        day_items = get_mixed_batch_items(
            batch_id,
            spec_override=day_spec,
            allowed_categories=allowed_categories,
        )
        expected_keys = {item["item_key"] for item in day_items}
        if expected_keys and expected_keys.issubset(answered_by_day[day_str]):
            completed_days.append(day_str)
        elif day_str != today_day and (offered_days is None or day_str in offered_days):
            break

    return compute_daily_completion_streak(
        completed_days, today_str=today_day, offered_days=offered_days
    )


async def _load_cached_game_cards_triage_spec(
    db: AsyncSession,
    *,
    limit: int | None = None,
) -> dict[str, Any]:
    """Load Game cards batch spec with a stamp-validated short L1 cache (#14074)."""
    if not _label_l1_cache_enabled():
        if limit is None:
            return await load_game_cards_triage_spec(db)
        return await load_game_cards_triage_spec(db, limit=limit)

    from app.models.models import GuessDailyEdition, GuessRodeoCard
    from app.utils.owner_card_ratings import OWNER_CARD_RATINGS_PATH

    ed_stamp = None
    try:
        ed_stamp = (
            await db.execute(
                select(
                    func.count(GuessDailyEdition.day_pt),
                    func.max(GuessDailyEdition.day_pt),
                    func.max(GuessDailyEdition.frozen_at),
                )
            )
        ).first()
    except (OperationalError, DBAPIError) as err:
        if not _is_missing_table_error(err):
            raise

    rodeo_stamp = None
    try:
        rodeo_stamp = (
            await db.execute(
                select(
                    func.count(GuessRodeoCard.id),
                    func.max(GuessRodeoCard.id),
                    func.max(GuessRodeoCard.updated_at),
                )
            )
        ).first()
    except (OperationalError, DBAPIError) as err:
        if not _is_missing_table_error(err):
            raise
    try:
        ratings_mtime = OWNER_CARD_RATINGS_PATH.stat().st_mtime_ns
    except OSError:
        ratings_mtime = 0

    cache_key = (
        today_daily_date_str(),
        limit,
        (int(ed_stamp[0] or 0), str(ed_stamp[1] or ""), _cap_stamp_str(ed_stamp[2]))
        if ed_stamp is not None
        else (0, "", ""),
        (
            int(rodeo_stamp[0] or 0),
            int(rodeo_stamp[1] or 0),
            _cap_stamp_str(rodeo_stamp[2]),
        )
        if rodeo_stamp is not None
        else (0, 0, ""),
        int(ratings_mtime),
    )
    now_mono = time.monotonic()
    cached = _GAME_CARDS_SPEC_L1.get(cache_key)
    if cached is not None and (now_mono - cached[0]) < _LABEL_GAME_CARDS_CACHE_TTL_S:
        _GAME_CARDS_SPEC_L1.move_to_end(cache_key)
        return dict(cached[1])

    spec = (
        await load_game_cards_triage_spec(db)
        if limit is None
        else await load_game_cards_triage_spec(db, limit=limit)
    )
    _GAME_CARDS_SPEC_L1[cache_key] = (now_mono, spec)
    _GAME_CARDS_SPEC_L1.move_to_end(cache_key)
    while len(_GAME_CARDS_SPEC_L1) > _LABEL_GAME_CARDS_CACHE_MAX:
        _GAME_CARDS_SPEC_L1.popitem(last=False)
    return dict(spec)


OWNER_LABEL_BATCHES = (
    "search-first-200-v1", BATCH_RODEO_IN_PLAY, BATCH_CARD_LINES_PAIR, *FUN_BATCHES, fun_choices.BATCH,
)


async def _resolve_label_batch_spec(
    db: AsyncSession,
    batch_id: str,
    *,
    clean_grader: str,
    allowed_categories: list[str] | None,
    owner_kept_cards: list[dict[str, Any]] | None = None,
    slate_cache: dict[str, dict[str, Any] | None] | None = None,
    include_rodeo_grade_retired: bool = False,
    owner: bool = False,
    request: Request | None = None,
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """Return ``(spec, daily_spec_override_or_None)`` for static or daily batches."""
    if batch_id.startswith(FRESH_PREFIX):
        if not owner:
            raise HTTPException(403, "Owner access required.")
        if batch_id != FRESH_PREFIX + today_daily_date_str():
            raise HTTPException(404, "no such labeling batch")
        try:
            spec = await fresh_picks.load(db)
        except fresh_picks.Incomplete:
            raise HTTPException(409, "This set is unavailable. Your saved choices are safe.") from None
        if not spec or spec["batch_id"] != batch_id:
            raise HTTPException(404, "no such labeling batch")
        return spec, spec
    if batch_id.startswith(pair_retro_inbox.RETRO_PREFIX):
        spec = await pair_retro_inbox.resolve(db, request, batch_id, allowed_categories)
        return spec, spec
    if batch_id.startswith(guess_ideas.IDEAS_PREFIX):
        spec = await guess_ideas.resolve(db, request, batch_id, allowed_categories)
        return spec, spec
    if batch_id in FUN_BATCHES:
        owner_grader = clean_grader if owner and batch_id == FUN_SECOND_LOOK else None
        spec = (await load_fun_specs(db, owner_grader=owner_grader))[batch_id]
        return spec, spec
    if batch_id == BATCH_GAME_CARDS_TRIAGE:
        game_spec = await _load_cached_game_cards_triage_spec(
            db, limit=OWNER_GAME_CARDS_MAX_ITEMS if owner else None
        )
        return game_spec, game_spec
    if batch_id == BATCH_RODEO_IN_PLAY:
        rodeo_spec = await load_rodeo_in_play_spec(
            db,
            include_grade_retired=include_rodeo_grade_retired,
        )
        return rodeo_spec, rodeo_spec
    if batch_id == BATCH_CARD_LINES_PAIR:
        card_lines_spec = load_card_lines_pair_spec()
        if card_lines_spec is None:
            raise HTTPException(status_code=404, detail="no such labeling batch")
        return card_lines_spec, card_lines_spec

    static_spec = get_batch_spec(batch_id)
    if static_spec is not None:
        return static_spec, None

    day_str = parse_daily_triage_date(batch_id)
    if day_str is None:
        raise HTTPException(status_code=404, detail="no such labeling batch")

    slate, refused_stale = await _load_discover_slate_for_day(
        db,
        day_str,
        allow_fallback_within_48h=False,
        enforce_freshness=True,
        slate_cache=slate_cache,
    )
    if refused_stale:
        raise HTTPException(status_code=404, detail=STALE_SLATE_REFUSAL_MESSAGE)
    if slate is None:
        raise HTTPException(status_code=404, detail="no Discover slate captured for that day")

    prior_done = await _prior_triage_answered_keys(
        db, clean_grader, current_batch_id=batch_id
    )
    kept_cards = (
        owner_kept_cards
        if owner_kept_cards is not None
        else await _load_owner_kept_triage_cards(db, slate_cache=slate_cache)
    )
    daily_spec = build_daily_triage_spec(
        slate,
        day_str=day_str,
        today_str=today_daily_date_str(),
        grader=clean_grader,
        allowed_categories=allowed_categories,
        prior_answered_keys=prior_done,
        owner_kept_cards=kept_cards,
    )
    return daily_spec, daily_spec


class LabelSettlement(BaseModel):
    settlement_id: str = Field(pattern=r"^[0-9a-f]{64}$")

    model_config = {"extra": "forbid"}


@router.get("/label/progress")
async def get_label_progress(
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
    personal_only: bool = False,
) -> dict[str, Any]:
    _check_admin_secret(request=request, min_level="labeler")
    response.headers["Cache-Control"] = "private, no-store"
    return await cu_inbox_service.report(db, request, personal_only=personal_only)


def _label_owner(request: Request) -> int:
    from app.routes.admin_utils import require_owner_account
    from app.services.cu_label_search_local import catalog

    _check_admin_secret(request=request, min_level="owner")
    owner, _ = require_owner_account(request)
    if catalog(request) is not None:
        raise HTTPException(403, "Unavailable during practice.")
    return owner


class IdeasAssignment(BaseModel):
    model_config = {"extra": "forbid", "strict": True}
    revision: str = Field(pattern=r"^[0-9a-f]{64}$")
    active: bool


@router.post("/label/drafts/import")
async def import_private_drafts(
    request: Request, response: Response, db: AsyncSession = Depends(get_db_rw),
) -> dict:
    """Machine-admin write only. The signed-in owner reads through the inbox."""
    _check_admin_secret(request=request, allow_account=False)
    response.headers.update(drafts.PRIVATE)
    return await drafts.import_batch(db, request)


@router.post("/label/drafts/{batch_id}/archive")
async def archive_private_drafts(
    batch_id: str,
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db_rw),
) -> dict:
    """Owner-only archive for a superseded unanswered 0/50 draft batch."""
    response.headers.update(drafts.PRIVATE)
    return await drafts.archive_batch(db, _label_owner(request), batch_id)


@router.post("/label/guess-ideas")
async def assign_guess_ideas(
    request: Request,
    response: Response,
    body: IdeasAssignment,
    db: AsyncSession = Depends(get_db_rw),
) -> dict[str, str]:
    response.headers["Cache-Control"] = "private, no-store"
    return await cu_inbox_service.assign_ideas(db, _label_owner(request), body.revision, body.active)


@router.post("/label/terms")
async def save_label_terms(
    request: Request, response: Response, db: AsyncSession = Depends(get_db_rw)
) -> dict[str, str]:
    response.headers["Cache-Control"] = "private, no-store"
    return await cu_inbox_service.save_terms(db, request, _label_owner(request))


@router.post("/label/plan")
async def set_label_plan(
    request: Request, response: Response, db: AsyncSession = Depends(get_db_rw)
) -> dict[str, str]:
    _label_owner(request)
    response.headers["Cache-Control"] = "private, no-store"
    return await cu_inbox_service.save_plan(db, request)


class LabelCatch(BaseModel):
    receipt: str = Field(pattern=r"^[0-9a-f]{64}$")

    model_config = {"extra": "forbid"}


@router.post("/label/catch")
async def accept_label_catch(
    request: Request, response: Response, body: LabelCatch, db: AsyncSession = Depends(get_db_rw)
) -> dict[str, str]:
    response.headers["Cache-Control"] = "private, no-store"
    return await cu_inbox_service.confirm_catch(db, _label_owner(request), body.receipt)


@router.post("/label/paid")
async def record_label_payment(
    request: Request, response: Response, body: LabelSettlement, db: AsyncSession = Depends(get_db_rw)
) -> dict[str, str]:
    response.headers["Cache-Control"] = "private, no-store"
    return await cu_inbox_service.record_paid(db, _label_owner(request), body.settlement_id)


class UnifiedLabelAnswerIn(BaseModel):
    assignment_sha256: str | None = Field(None, pattern=r"^[0-9a-f]{64}$")
    comparison_omit: int | None = Field(None, ge=1, le=5, strict=True)
    played_reason: str | None = Field(None, max_length=32)
    preview_receipt: str | None = Field(None, pattern=r"^[a-f0-9]{64}$")
    elapsed_ms: int | None = Field(None, ge=1, le=60000, strict=True)
    batch_id: str = Field(..., min_length=1, max_length=64)
    grader: str | None = Field(None, max_length=40)
    expert: bool = False
    position: int = Field(..., ge=1, le=500)
    item_key: str = Field(..., min_length=1, max_length=120)
    displayed_title_sha256: str | None = Field(None, pattern=r"^[0-9a-f]{64}$")
    answer: str = Field(..., min_length=1, max_length=32)
    note: str | None = Field(None, max_length=300)


@router.post("/label/search-preview")
async def preview_label_search(
    request: Request, response: Response, db: AsyncSession = Depends(get_db)
) -> dict[str, Any]:
    _check_admin_secret(request=request, min_level="labeler")
    response.headers["Cache-Control"] = "private, no-store"
    return await cu_inbox_service.search_preview(
        db, request, await _caller_allowed_categories(db, request)
    )


def _grade_sort_key(row: Any) -> tuple[float, int]:
    """Chronological sort key handling both aware and SQLite naive datetimes."""
    dt = getattr(row, "graded_at", None)
    if dt is None:
        ts = 0.0
    elif dt.tzinfo is None:
        ts = dt.replace(tzinfo=timezone.utc).timestamp()
    else:
        ts = dt.timestamp()
    return (ts, int(getattr(row, "id", 0) or 0))


def _ordered_unique_item_keys(rows: Sequence[Any]) -> list[str]:
    """Return item keys ordered chronologically by latest recorded grade."""
    seen: dict[str, None] = {}
    for row in sorted(rows, key=_grade_sort_key):
        key = str(getattr(row, "item_key", "") or "")
        if not key:
            continue
        seen.pop(key, None)
        seen[key] = None
    return list(seen.keys())


def _add_finished_check_scores(
    batches: list[dict[str, Any]],
    rows: Sequence[Any],
    *,
    dynamic_specs: dict[str, dict[str, Any]],
    allowed_categories: list[str] | None,
) -> None:
    """Use only this account's already loaded grades. Leave unfinished sets opaque."""
    finished = {
        (b["surface"], b["batch_id"]): b
        for b in batches
        if b["total_items"] and b["completed_count"] == b["total_items"]
    }
    if not finished:
        return
    grouped: dict[tuple[str, str], list[Any]] = {}
    for row in rows:
        key = row.surface, row.slate_id
        if key in finished:
            grouped.setdefault(key, []).append(row)

    for (surface, batch_id), grades in grouped.items():
        mixed = get_mixed_batch_items(
            batch_id,
            spec_override=dynamic_specs.get(batch_id),
            allowed_categories=allowed_categories,
        )
        checks = {
            item["item_key"]: item
            for item in mixed
            if item.get("check_kind") in ("planted", "known_clean")
        }
        if not checks:
            continue
        kinds = {key: item.get("kind", "") for key, item in checks.items()}
        # Never substitute a retry for an unrecognizable first answer.
        scored = [r for r in grades if r.item_key in checks]
        if any(
            encode_label_grade(
                surface,
                decode_label_grade(surface, r.grade, item_kind=kinds[r.item_key]),
                item_kind=kinds[r.item_key],
            ) != r.grade
            for r in scored
        ):
            continue
        answers = {
            entry["item_key"]: entry["grade"]
            for entry in first_grades(scored, item_kinds_by_key=kinds)
        }
        if answers.keys() == checks.keys():
            finished[(surface, batch_id)]["check_score"] = compute_check_score(
                score_labeler_checks(answers, checks)
            )


def _client_digest_capabilities(
    *,
    ideas_wording_digest: bool,
    retro_assignment_digest: bool,
) -> tuple[bool, bool]:
    """Return explicit opt-in capabilities for digest-requiring label sets (Call 502)."""
    return bool(ideas_wording_digest), bool(retro_assignment_digest)


@router.get("/label/batches")
async def list_unified_label_batches(
    request: Request,
    cu_inbox: bool = Query(False),
    grader: str | None = Query(None, max_length=40),
    secret: str = Query(None),
    db: AsyncSession = Depends(get_db),
    response: Response = None,
    waiting_links: str = Query("", max_length=256),
    finished_links: str = Query("", max_length=256),
    fun_compare: bool = Query(False),
    ideas_wording_digest: bool = Query(False),
    retro_assignment_digest: bool = Query(False),
) -> dict[str, Any]:
    """List the daily Discover card set (when captured) plus static 506: A sets (#11996, #14562)."""
    _check_admin_secret(secret, request=request, min_level="labeler")
    if response is not None:
        response.headers["Cache-Control"] = "private, no-store"
    from app.routes.admin_utils import account_access_level

    clean_grader = _resolve_label_grader(request, grader)
    allowed_categories = await _caller_allowed_categories(db, request)

    # Rehearsals need only the assigned inbox. Never open unrelated decks.
    if cu_inbox is True and cu_label_search_local.catalog(request) is not None:
        option = await cu_inbox_service.option(db, request, allowed_categories)
        return {"grader": clean_grader, **inbox_list([option] if option else [], "labeler")}

    completed: dict[tuple[str, str], set[str]] = {}
    completed_orders: dict[tuple[str, str], list[str]] = {}
    all_triage_pairs: list[tuple[str, str]] = []
    all_triage_grade_rows: list[Any] = []
    rows: Sequence[Any] = ()

    if clean_grader:
        rows = (
            await db.execute(
                select(
                    RankingGrade.id,
                    RankingGrade.surface,
                    RankingGrade.slate_id,
                    RankingGrade.grader,
                    RankingGrade.expert,
                    RankingGrade.position,
                    RankingGrade.item_key,
                    RankingGrade.grade,
                    RankingGrade.note,
                    RankingGrade.graded_at,
                ).where(
                    RankingGrade.surface.in_(LABEL_SURFACES),
                    RankingGrade.grader == clean_grader,
                )
            )
        ).all()
        rows_by_key: dict[tuple[str, str], list[Any]] = {}
        for r in rows:
            surface_str = str(r.surface)
            slate_str = str(r.slate_id)
            item_str = str(r.item_key)
            completed.setdefault((surface_str, slate_str), set()).add(item_str)
            rows_by_key.setdefault((surface_str, slate_str), []).append(r)
            if surface_str == SURFACE_LABEL_TRIAGE:
                all_triage_pairs.append((slate_str, item_str))
                all_triage_grade_rows.append(r)
        completed_orders = {
            k: _ordered_unique_item_keys(k_rows) for k, k_rows in rows_by_key.items()
        }

    if (SURFACE_LABEL_TRIAGE, BATCH_GAME_CARDS_TRIAGE) in completed:
        game_card_grade_rows = [
            r for r in all_triage_grade_rows if str(r.slate_id) == BATCH_GAME_CARDS_TRIAGE
        ]
        valid_game_rows = await filter_valid_game_card_grade_rows(db, game_card_grade_rows)
        game_key = (SURFACE_LABEL_TRIAGE, BATCH_GAME_CARDS_TRIAGE)
        completed[game_key] = {str(r.item_key) for r in valid_game_rows}
        completed_orders[game_key] = _ordered_unique_item_keys(valid_game_rows)

    slate_cache: dict[str, dict[str, Any] | None] = {}
    owner_kept_cards = await _load_owner_kept_triage_cards(db, slate_cache=slate_cache)
    daily_spec: dict[str, Any] | None = None
    today_day = today_daily_date_str()
    slate, refused_stale = await _load_discover_slate_for_day(
        db,
        today_day,
        allow_fallback_within_48h=True,
        enforce_freshness=True,
        slate_cache=slate_cache,
    )
    if slate is not None:
        actual_day = slate_day_str(slate, today_day)
        actual_batch_id = daily_triage_batch_id(actual_day)
        prior_triage_done = {
            item_str
            for slate_str, item_str in all_triage_pairs
            if slate_str != actual_batch_id
        }
        daily_spec = build_daily_triage_spec(
            slate,
            day_str=actual_day,
            today_str=today_day,
            grader=clean_grader,
            allowed_categories=allowed_categories,
            prior_answered_keys=prior_triage_done,
            owner_kept_cards=owner_kept_cards,
        )

    daily_streak = (
        await _compute_helper_daily_streak(
            db,
            clean_grader,
            allowed_categories=allowed_categories,
            owner_kept_cards=owner_kept_cards,
            triage_rows=all_triage_pairs,
            slate_cache=slate_cache,
        )
        if clean_grader
        else 0
    )
    resolved_summary = (
        await _helper_flagged_resolution_summary(
            db,
            clean_grader,
            triage_rows=all_triage_grade_rows,
            personal=account_access_level(request) is not None,
            allowed_categories=allowed_categories,
            slate_cache=slate_cache,
        )
        if clean_grader
        else {"resolved_count": 0, "banner_message": None}
    )

    extra_specs: list[dict[str, Any]] = []
    daily_status = [STALE_SLATE_REFUSAL_MESSAGE] if refused_stale else []
    can_ideas_digest, _ = _client_digest_capabilities(
        ideas_wording_digest=ideas_wording_digest,
        retro_assignment_digest=retro_assignment_digest,
    )
    if cu_inbox is True and can_ideas_digest and await guess_ideas.assigned(db, request):
        try:
            trial = await fun_night.blind_spec(db, today_day, allowed_categories)
        except fresh_picks.Incomplete:
            daily_status.append("New picks is unavailable. Your saved answers are safe.")
        else:
            if trial:
                extra_specs.append(trial)
        extra_specs.extend(await guess_ideas.specs(db, allowed_categories))
    access = account_access_level(request)
    if access == "owner":
        if cu_inbox is True:
            uid = _label_owner(request)
            extra_specs.extend(await drafts.listing(db, uid, completed))
        if cu_inbox is True and fun_compare is True:
            uid = _label_owner(request)
            try:
                picks = await fresh_picks.load(db)
            except fresh_picks.Incomplete:
                daily_status.append("New picks is unavailable. Your saved answers are safe.")
                logging.getLogger(__name__).warning("Withheld an incomplete New picks set")
            else:
                if picks:
                    extra_specs.append(picks)
            comparisons = await choice_service.load(db, uid)
            if comparisons.unavailable_reason:
                comparisons.spec["unavailable_reason"] = comparisons.unavailable_reason
                extra_specs.append(comparisons.spec)
            elif comparisons.spec["real_items"]:
                completed[fun_choices.SURFACE, fun_choices.BATCH] = comparisons.completed()
                extra_specs.append(comparisons.spec)
        fun = await load_fun_specs(db, owner_grader=clean_grader)
        second = fun[FUN_SECOND_LOOK]
        if second["real_items"]:
            receipt = second_look_receipt(
                second,
                latest_grades([r for r in all_triage_grade_rows if r.slate_id == FUN_SECOND_LOOK]),
            )
            if receipt:
                second["used_for"] = receipt
        extra_specs.extend(spec for spec in fun.values() if spec["real_items"])
        rodeo_in_play_spec = await load_rodeo_in_play_spec(db)
        if rodeo_in_play_spec.get("real_items"):
            extra_specs.append(rodeo_in_play_spec)
        card_lines_spec = load_card_lines_pair_spec()
        if card_lines_spec and card_lines_spec.get("real_items"):
            extra_specs.append(card_lines_spec)
    _, can_retro_digest = _client_digest_capabilities(
        ideas_wording_digest=ideas_wording_digest,
        retro_assignment_digest=retro_assignment_digest,
    )
    if cu_inbox is True and can_retro_digest and await guess_ideas.assigned(db, request):
        extra_specs.extend(await pair_retro_inbox.specs(db, allowed_categories))
    game_cards_spec = await _load_cached_game_cards_triage_spec(
        db, limit=OWNER_GAME_CARDS_MAX_ITEMS if access == "owner" else None
    )
    if game_cards_spec.get("real_items"):
        extra_specs.append(game_cards_spec)

    batches = list_batches_payload(
        completed,
        daily_spec=daily_spec,
        extra_specs=extra_specs or None,
        allowed_categories=allowed_categories,
        completed_order_by_surface_slate=completed_orders,
    )
    batches = guess_ideas.window(batches, owner=access == "owner")
    dynamic_specs = {spec["batch_id"]: spec for spec in extra_specs}
    if daily_spec is not None:
        dynamic_specs[daily_spec["batch_id"]] = daily_spec
    for option in batches:
        key = option["batch_id"]
        source = dynamic_specs.get(key) or get_batch_spec(key)
        if source and source.get("used_for"):
            option["used_for"] = source["used_for"]
        if key == fun_choices.BATCH and source and source.get("unavailable_reason"):
            option["unavailable_reason"] = source["unavailable_reason"]
        if key.startswith(pair_retro_inbox.RETRO_PREFIX) and source:
            assigned_items = int(source.get("assigned_triples", 0)) * 3
            option["total_items"] = max(option["total_items"], assigned_items)
            option["withdrawn_triples"] = int(source.get("withdrawn_triples", 0))
    discover_finished = None
    if cu_inbox is True:
        if access == "owner":
            from app.routes.admin_utils import require_owner_account

            _, reviewer = require_owner_account(request)
            bounds = slate_date_bounds(today_day)
            if reviewer and bounds:
                discover_finished = await discover_round.answered_between(db, reviewer, *bounds)
        if clean_grader and account_access_level(request) is not None:
            _add_finished_check_scores(
                batches,
                rows,
                dynamic_specs=dynamic_specs,
                allowed_categories=allowed_categories,
            )
        option = await cu_inbox_service.option(db, request, allowed_categories)
        if option:
            batches.append(option)

    return {
        "grader": clean_grader or None,
        "allowed_categories": allowed_categories,
        "daily_streak": daily_streak,
        "flagged_resolved_count": resolved_summary["resolved_count"],
        "flagged_resolved_message": resolved_summary["banner_message"],
        "flagged_changes": resolved_summary.get("flagged_changes", []),
        "daily_status_message": " ".join(daily_status) or None,
        **(
            inbox_list(
                batches,
                access,
                discover_finished=discover_finished,
                waiting_links=waiting_links,
                finished_links=finished_links,
            )
            if cu_inbox is True
            else {"batches": batches}
        ),
    }


@router.get("/label/batch/{batch_id}")
async def get_unified_label_batch(
    batch_id: str,
    request: Request,
    grader: str | None = Query(None, max_length=40),
    include_completed: bool = Query(False),
    secret: str = Query(None),
    db: AsyncSession = Depends(get_db),
    response: Response = None,
) -> dict[str, Any]:
    """Return instructions, 5 worked examples, and check-mixed cards for one 506: A or daily batch."""
    if batch_id.startswith(FRESH_PREFIX):
        _label_owner(request)
    elif batch_id in OWNER_LABEL_BATCHES:
        _check_admin_secret(secret, request=request, min_level="owner")
    else:
        _check_admin_secret(secret, request=request, min_level="labeler")
    if response is not None:
        response.headers["Cache-Control"] = "private, no-store"
    from app.routes.admin_utils import account_access_level

    clean_grader = _resolve_label_grader(request, grader)
    allowed_categories = await _caller_allowed_categories(db, request)
    if batch_id == fun_choices.BATCH:
        return await choice_service.detail(
            db, _label_owner(request), include_completed=include_completed is True
        )
    if batch_id.startswith(drafts.PREFIX):
        return await drafts.detail(
            db, _label_owner(request), batch_id, include_completed=include_completed is True
        )
    if batch_id.startswith(cu_inbox_types.PREFIX):
        return await cu_inbox_service.detail(db, request, batch_id, allowed_categories)
    slate_cache: dict[str, dict[str, Any] | None] = {}
    owner_kept_cards = await _load_owner_kept_triage_cards(db, slate_cache=slate_cache)
    spec, spec_override = await _resolve_label_batch_spec(
        db,
        batch_id,
        owner=account_access_level(request) == "owner",
        request=request,
        clean_grader=clean_grader,
        allowed_categories=allowed_categories,
        owner_kept_cards=owner_kept_cards,
        slate_cache=slate_cache,
    )

    mixed = get_mixed_batch_items(
        batch_id,
        spec_override=spec_override,
        allowed_categories=allowed_categories,
    )
    item_kinds = (
        {str(it["item_key"]): str(it.get("kind") or "") for it in mixed}
        if spec["surface"] == SURFACE_LABEL_OUTSIDE_100
        else None
    )

    completed_keys: set[str] = set()
    completed_order: list[str] = []
    answered_map: dict[str, str] = {}
    answered_title_sha256: dict[str, str] = {}
    if clean_grader:
        rows = (
            await db.execute(
                select(RankingGrade).where(
                    RankingGrade.surface == spec["surface"],
                    RankingGrade.slate_id == batch_id,
                    RankingGrade.grader == clean_grader,
                )
            )
        ).scalars().all()
        if batch_id == BATCH_GAME_CARDS_TRIAGE and rows:
            rows = await filter_valid_game_card_grade_rows(db, rows)
        first_decoded = first_grades(rows, item_kinds_by_key=item_kinds)
        completed_keys = {str(r.item_key) for r in rows}
        completed_order = _ordered_unique_item_keys(rows)
        answered_map = {str(entry["item_key"]): str(entry["grade"]) for entry in first_decoded}
        if batch_id.startswith(guess_ideas.IDEAS_PREFIX):
            seen_first_keys: set[str] = set()
            for r in sorted(
                rows,
                key=lambda row: (
                    str(getattr(row, "graded_at", "") or ""),
                    int(getattr(row, "id", 0) or 0),
                ),
            ):
                ikey = str(r.item_key)
                if ikey in seen_first_keys:
                    continue
                seen_first_keys.add(ikey)
                dig = saved_title_sha256(r)
                if dig:
                    answered_title_sha256[ikey] = dig

    payload = build_batch_payload(
        batch_id,
        completed_keys=completed_keys,
        include_completed=include_completed is True,
        spec_override=spec_override,
        allowed_categories=allowed_categories,
        completed_order=completed_order,
    )
    if batch_id.startswith(pair_retro_inbox.RETRO_PREFIX):
        payload = pair_retro_inbox.gate_payload_pairs(payload, spec, completed_keys)
        assigned_items = int(spec.get("assigned_triples", 0)) * 3
        payload["total_items"] = max(payload["total_items"], assigned_items)
        payload["withdrawn_triples"] = int(spec.get("withdrawn_triples", 0))
        if spec.get("assigned_membership_sha256"):
            payload["assignment_sha256"] = spec["assigned_membership_sha256"]
        if clean_grader:
            payload["grader"] = clean_grader
    if spec.get("used_for"):
        payload["used_for"] = spec["used_for"]
    # Only summarize checks that this helper ALREADY answered (never reveal un-answered checks).
    answered_check_specs = {
        item["item_key"]: item
        for item in mixed
        if item.get("check_kind") in ("planted", "known_clean")
        and item["item_key"] in completed_keys
    }
    payload["check_score"] = compute_check_score(
        score_labeler_checks(answered_map, answered_check_specs)
    )
    payload["daily_streak"] = (
        await _compute_helper_daily_streak(
            db,
            clean_grader,
            allowed_categories=allowed_categories,
            owner_kept_cards=owner_kept_cards,
            slate_cache=slate_cache,
        )
        if clean_grader
        else 0
    )
    resolved_summary = (
        await _helper_flagged_resolution_summary(
            db, clean_grader, slate_cache=slate_cache,
            personal=account_access_level(request) is not None,
            allowed_categories=allowed_categories,
        )
        if clean_grader
        else {"resolved_count": 0, "banner_message": None}
    )
    payload["flagged_resolved_count"] = resolved_summary["resolved_count"]
    payload["flagged_resolved_message"] = resolved_summary["banner_message"]
    payload["flagged_changes"] = resolved_summary.get("flagged_changes", [])
    if batch_id.startswith(guess_ideas.IDEAS_PREFIX):
        if clean_grader:
            payload["grader"] = clean_grader
        payload["counted_answers"] = answered_map
        payload["counted_title_sha256"] = answered_title_sha256
    return payload


@router.post("/label/answers")
async def post_unified_label_answer(
    body: UnifiedLabelAnswerIn,
    request: Request,
    secret: str = Query(None),
    db: AsyncSession = Depends(get_db_rw),
) -> dict[str, Any]:
    """Save one unified 506: A or daily #14562 labeling answer to ``ranking_grades``."""
    from app.routes.admin_utils import account_access_level

    if body.batch_id.startswith(drafts.PREFIX):
        return await drafts.submit(db, _label_owner(request), body)
    if body.batch_id.startswith(FRESH_PREFIX):
        _label_owner(request)
    elif body.batch_id in OWNER_LABEL_BATCHES:
        _check_admin_secret(secret, request=request, min_level="owner")
    else:
        _check_admin_secret(secret, request=request, min_level="labeler")
    grader = _resolve_label_grader(request, body.grader)
    if not grader:
        raise HTTPException(status_code=422, detail="grader needs a name")

    allowed_categories = await _caller_allowed_categories(db, request)
    if body.batch_id == fun_choices.BATCH:
        _label_owner(request)
        return await choice_service.submit(db, request, body)
    if body.comparison_omit is not None:
        raise HTTPException(422, "Only a group comparison accepts a marked member.")
    if body.batch_id.startswith(cu_inbox_types.PREFIX):
        return await cu_inbox_service.submit(db, request, body, allowed_categories)
    if body.played_reason is not None:
        raise HTTPException(422, "This assignment has no card rating.")
    if body.preview_receipt is not None:
        raise HTTPException(422, "This assignment has no search preview.")
    slate_cache: dict[str, dict[str, Any] | None] = {}
    owner_kept_cards = await _load_owner_kept_triage_cards(db, slate_cache=slate_cache)
    spec, spec_override = await _resolve_label_batch_spec(
        db,
        body.batch_id,
        owner=account_access_level(request) == "owner",
        request=request,
        clean_grader=grader,
        allowed_categories=allowed_categories,
        owner_kept_cards=owner_kept_cards,
        slate_cache=slate_cache,
    )

    answer = body.answer.strip().lower()
    surface = spec["surface"]

    mixed = get_mixed_batch_items(
        body.batch_id,
        spec_override=spec_override,
        allowed_categories=allowed_categories,
    )
    by_key = {item["item_key"]: item for item in mixed}
    item = by_key.get(body.item_key)
    if item is None and body.batch_id == BATCH_RODEO_IN_PLAY:
        fallback_spec = await load_rodeo_in_play_spec(db, include_grade_retired=True)
        fallback_mixed = get_mixed_batch_items(
            body.batch_id,
            spec_override=fallback_spec,
            allowed_categories=allowed_categories,
        )
        item = {it["item_key"]: it for it in fallback_mixed}.get(body.item_key)
    if body.batch_id.startswith(pair_retro_inbox.RETRO_PREFIX):
        expected_assignment = spec.get("assigned_membership_sha256")
        if (
            not expected_assignment
            or not body.assignment_sha256
            or body.assignment_sha256 != expected_assignment
        ):
            raise HTTPException(
                status_code=409,
                detail="This set changed. Reload the inbox before answering.",
            )
    if item is None or (
        body.batch_id != BATCH_RODEO_IN_PLAY and item["position"] != body.position
    ):
        raise HTTPException(status_code=422, detail="that item is not at that position in this batch")

    item_kind = str(item.get("kind") or "")
    if (
        body.batch_id.startswith(pair_retro_inbox.RETRO_PREFIX)
        and item_kind == "compare_pair"
    ):
        prior_rows = (
            await db.execute(
                select(RankingGrade.item_key).where(
                    RankingGrade.surface == surface,
                    RankingGrade.slate_id == body.batch_id,
                    RankingGrade.grader == grader,
                )
            )
        ).scalars().all()
        if not pair_retro_inbox.singles_complete(spec, {str(k) for k in prior_rows}):
            raise HTTPException(
                status_code=422,
                detail="Complete all single cards before rating pairs.",
            )
    encoded_grade = encode_label_grade(surface, answer, item_kind=item_kind)
    if encoded_grade is None:
        raise HTTPException(status_code=422, detail="answer is not valid for this card")

    if body.batch_id.startswith(guess_ideas.IDEAS_PREFIX):
        current_title = str((item.get("card") or {}).get("title") or "")
        expected_sha = guess_ideas.title_sha256(current_title) if current_title.strip() else ""
        if not body.displayed_title_sha256 or body.displayed_title_sha256 != expected_sha:
            raise HTTPException(
                status_code=409,
                detail="This card changed. Reload this set before answering.",
            )

    acct_level = account_access_level(request)
    is_expert = (
        acct_level in ("admin", "owner")
        if acct_level is not None
        else bool(body.expert)
    )

    if body.batch_id.startswith(guess_ideas.IDEAS_PREFIX):
        try:
            dialect_name = db.get_bind().dialect.name
        except Exception:
            dialect_name = ""
        if dialect_name == "postgresql":
            raw_lock = hashlib.sha256(
                f"ideas:{surface}:{body.batch_id}:{grader}:{body.item_key}".encode()
            ).digest()
            lock_id = int.from_bytes(raw_lock[:8], "big", signed=True)
            await db.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": lock_id})

        async def _ideas_existing_response(
            rows_for_item: list[RankingGrade],
        ) -> dict[str, Any]:
            winner_row = sorted(
                rows_for_item,
                key=lambda r: (
                    str(getattr(r, "graded_at", "") or ""),
                    int(getattr(r, "id", 0) or 0),
                ),
            )[0]
            saved_sha = saved_title_sha256(winner_row)
            if not saved_sha or body.displayed_title_sha256 != saved_sha:
                raise HTTPException(
                    status_code=409,
                    detail="This card changed since your earlier answer was saved. Reload this set before answering.",
                )
            first_saved_row = first_grades(rows_for_item)[0]
            counted_answer = str(first_saved_row["grade"])
            if counted_answer != answer:
                raise HTTPException(
                    status_code=409,
                    detail=f"Already saved as {counted_answer}.",
                )
            saved_note = str(first_saved_row.get("note") or "").strip()
            submitted_note = (body.note or "").strip()
            note_not_saved = bool(submitted_note and submitted_note != saved_note)
            existing_all = (
                await db.execute(
                    select(RankingGrade).where(
                        RankingGrade.surface == surface,
                        RankingGrade.slate_id == body.batch_id,
                        RankingGrade.grader == grader,
                    )
                )
            ).scalars().all()
            first_existing = first_grades(existing_all)
            first_map_ex = {str(e["item_key"]): str(e["grade"]) for e in first_existing}
            answered_chk = {
                chk["item_key"]: chk
                for chk in mixed
                if chk.get("check_kind") in ("planted", "known_clean")
                and chk["item_key"] in first_map_ex
            }
            payload: dict[str, Any] = {
                "status": "ok",
                "already_saved": True,
                "batch_id": body.batch_id,
                "surface": surface,
                "item_key": body.item_key,
                "position": body.position,
                "answer": counted_answer,
                "grader": grader,
                "expert": is_expert,
                "check_feedback": evaluate_single_check_answer(item, counted_answer),
                "check_score": compute_check_score(
                    score_labeler_checks(first_map_ex, answered_chk)
                ),
                "daily_streak": await _compute_helper_daily_streak(
                    db,
                    grader,
                    allowed_categories=allowed_categories,
                    owner_kept_cards=owner_kept_cards,
                    slate_cache=slate_cache,
                ),
            }
            if note_not_saved:
                payload["note_not_saved"] = True
            return payload

        existing_item_rows = (
            await db.execute(
                select(RankingGrade).where(
                    RankingGrade.surface == surface,
                    RankingGrade.slate_id == body.batch_id,
                    RankingGrade.grader == grader,
                    RankingGrade.item_key == body.item_key,
                ).order_by(RankingGrade.graded_at.asc(), RankingGrade.id.asc())
            )
        ).scalars().all()
        if existing_item_rows:
            return await _ideas_existing_response(list(existing_item_rows))

        grade = build_ranking_grade(
            slate_id=body.batch_id,
            surface=surface,
            grader=grader,
            expert=is_expert,
            position=body.position,
            item_key=body.item_key,
            grade=encoded_grade,
            note=(body.note or "").strip() or None,
            served_card=item,
        )
        credit = await cu_inbox_service.ordinary_credit(db, request, body, item, grade)
        db.add(grade)
        try:
            if hasattr(db, "flush"):
                await db.flush()
            post_rows = (
                await db.execute(
                    select(RankingGrade).where(
                        RankingGrade.surface == surface,
                        RankingGrade.slate_id == body.batch_id,
                        RankingGrade.grader == grader,
                        RankingGrade.item_key == body.item_key,
                    ).order_by(RankingGrade.graded_at.asc(), RankingGrade.id.asc())
                )
            ).scalars().all()
            if post_rows and post_rows[0].id != grade.id:
                if hasattr(db, "rollback"):
                    await db.rollback()
                winner_rows = (
                    await db.execute(
                        select(RankingGrade).where(
                            RankingGrade.surface == surface,
                            RankingGrade.slate_id == body.batch_id,
                            RankingGrade.grader == grader,
                            RankingGrade.item_key == body.item_key,
                        ).order_by(RankingGrade.graded_at.asc(), RankingGrade.id.asc())
                    )
                ).scalars().all()
                if winner_rows:
                    return await _ideas_existing_response(list(winner_rows))
                raise HTTPException(
                    status_code=409,
                    detail="Another save finished first. Reload this set before answering.",
                )
            await db.commit()
        except OperationalError:
            if hasattr(db, "rollback"):
                await db.rollback()
            winner_rows = (
                await db.execute(
                    select(RankingGrade).where(
                        RankingGrade.surface == surface,
                        RankingGrade.slate_id == body.batch_id,
                        RankingGrade.grader == grader,
                        RankingGrade.item_key == body.item_key,
                    ).order_by(RankingGrade.graded_at.asc(), RankingGrade.id.asc())
                )
            ).scalars().all()
            if winner_rows:
                return await _ideas_existing_response(list(winner_rows))
            raise HTTPException(
                status_code=503,
                detail="Could not save. Refresh and try again.",
            ) from None

        grader_rows = (
            await db.execute(
                select(RankingGrade).where(
                    RankingGrade.surface == surface,
                    RankingGrade.slate_id == body.batch_id,
                    RankingGrade.grader == grader,
                )
            )
        ).scalars().all()
        first_rows = first_grades(grader_rows)
        first_map = {str(entry["item_key"]): str(entry["grade"]) for entry in first_rows}
        first_answer = first_map.get(body.item_key, answer)
        answered_keys = set(first_map)
        answered_check_specs = {
            chk["item_key"]: chk
            for chk in mixed
            if chk.get("check_kind") in ("planted", "known_clean")
            and chk["item_key"] in answered_keys
        }
        return {
            "status": "ok",
            "batch_id": body.batch_id,
            "surface": surface,
            "item_key": body.item_key,
            "position": body.position,
            "answer": first_answer,
            "grader": grader,
            "expert": is_expert,
            "check_feedback": evaluate_single_check_answer(item, first_answer),
            **credit,
            "check_score": compute_check_score(
                score_labeler_checks(first_map, answered_check_specs)
            ),
            "daily_streak": await _compute_helper_daily_streak(
                db,
                grader,
                allowed_categories=allowed_categories,
                owner_kept_cards=owner_kept_cards,
                slate_cache=slate_cache,
            ),
        }

    grade = build_ranking_grade(
        slate_id=body.batch_id,
        surface=surface,
        grader=grader,
        expert=is_expert,
        position=body.position,
        item_key=body.item_key,
        grade=encoded_grade,
        note=(body.note or "").strip() or None,
        served_card=(
            {**item, "retro_assignment_sha256": spec["assigned_membership_sha256"]}
            if body.batch_id.startswith(pair_retro_inbox.RETRO_PREFIX)
            and spec.get("assigned_membership_sha256")
            else item
        ),
    )
    credit = await cu_inbox_service.ordinary_credit(db, request, body, item, grade)
    if body.batch_id.startswith(pair_retro_inbox.RETRO_PREFIX):
        try:
            dialect_name = db.get_bind().dialect.name
        except Exception:
            dialect_name = ""
        if dialect_name == "postgresql":
            raw_lock = hashlib.sha256(
                f"retro:{surface}:{body.batch_id}".encode()
            ).digest()
            lock_id = int.from_bytes(raw_lock[:8], "big", signed=True)
            await db.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": lock_id})

        expected_sha = spec.get("assigned_membership_sha256")

        def _retro_digest_conflict(rows: list[RankingGrade], skip_id: Any = None) -> bool:
            for r in rows:
                if skip_id is not None and r.id == skip_id:
                    continue
                prior_sha = (
                    r.served_card_json.get("retro_assignment_sha256")
                    if isinstance(r.served_card_json, Mapping)
                    else None
                )
                if (
                    not isinstance(prior_sha, str)
                    or not prior_sha
                    or (expected_sha and prior_sha != expected_sha)
                ):
                    return True
            return False

        async def _retro_existing_response(
            rows_for_item: list[RankingGrade],
        ) -> dict[str, Any]:
            first_saved_row = first_grades(rows_for_item)[0]
            counted_answer = str(first_saved_row["grade"])
            if counted_answer != answer:
                raise HTTPException(
                    status_code=409,
                    detail=f"Already saved as {counted_answer}.",
                )
            saved_note = str(first_saved_row.get("note") or "").strip()
            submitted_note = (body.note or "").strip()
            note_not_saved = bool(submitted_note and submitted_note != saved_note)
            existing_all = (
                await db.execute(
                    select(RankingGrade).where(
                        RankingGrade.surface == surface,
                        RankingGrade.slate_id == body.batch_id,
                        RankingGrade.grader == grader,
                    )
                )
            ).scalars().all()
            first_existing = first_grades(existing_all)
            first_map_ex = {str(e["item_key"]): str(e["grade"]) for e in first_existing}
            answered_chk = {
                chk["item_key"]: chk
                for chk in mixed
                if chk.get("check_kind") in ("planted", "known_clean")
                and chk["item_key"] in first_map_ex
            }
            payload: dict[str, Any] = {
                "status": "ok",
                "already_saved": True,
                "batch_id": body.batch_id,
                "surface": surface,
                "item_key": body.item_key,
                "position": body.position,
                "answer": counted_answer,
                "grader": grader,
                "expert": is_expert,
                "check_feedback": evaluate_single_check_answer(item, counted_answer),
                "check_score": compute_check_score(
                    score_labeler_checks(first_map_ex, answered_chk)
                ),
                "daily_streak": await _compute_helper_daily_streak(
                    db,
                    grader,
                    allowed_categories=allowed_categories,
                    owner_kept_cards=owner_kept_cards,
                    slate_cache=slate_cache,
                ),
            }
            if note_not_saved:
                payload["note_not_saved"] = True
            return payload

        existing_retro_rows = (
            await db.execute(
                select(RankingGrade)
                .where(
                    RankingGrade.surface == surface,
                    RankingGrade.slate_id == body.batch_id,
                )
                .order_by(RankingGrade.graded_at.asc(), RankingGrade.id.asc())
            )
        ).scalars().all()
        if _retro_digest_conflict(list(existing_retro_rows)):
            raise HTTPException(
                status_code=409,
                detail="This set changed. Reload the inbox before answering.",
            )
        existing_same_key = [
            r
            for r in existing_retro_rows
            if r.grader == grader and r.item_key == body.item_key
        ]
        if existing_same_key:
            return await _retro_existing_response(existing_same_key)

        db.add(grade)
        try:
            if hasattr(db, "flush"):
                await db.flush()
            post_retro_rows = (
                await db.execute(
                    select(RankingGrade)
                    .where(
                        RankingGrade.surface == surface,
                        RankingGrade.slate_id == body.batch_id,
                    )
                    .order_by(RankingGrade.graded_at.asc(), RankingGrade.id.asc())
                )
            ).scalars().all()
            if _retro_digest_conflict(list(post_retro_rows), skip_id=grade.id):
                if hasattr(db, "rollback"):
                    await db.rollback()
                raise HTTPException(
                    status_code=409,
                    detail="This set changed. Reload the inbox before answering.",
                )
            post_same_key = [
                r
                for r in post_retro_rows
                if r.grader == grader and r.item_key == body.item_key
            ]
            if post_same_key and post_same_key[0].id != grade.id:
                if hasattr(db, "rollback"):
                    await db.rollback()
                winner_rows = (
                    await db.execute(
                        select(RankingGrade)
                        .where(
                            RankingGrade.surface == surface,
                            RankingGrade.slate_id == body.batch_id,
                            RankingGrade.grader == grader,
                            RankingGrade.item_key == body.item_key,
                        )
                        .order_by(RankingGrade.graded_at.asc(), RankingGrade.id.asc())
                    )
                ).scalars().all()
                if winner_rows:
                    return await _retro_existing_response(list(winner_rows))
                raise HTTPException(
                    status_code=409,
                    detail="Already saved.",
                )
            await db.commit()
        except OperationalError:
            if hasattr(db, "rollback"):
                await db.rollback()
            after_err_rows = (
                await db.execute(
                    select(RankingGrade)
                    .where(
                        RankingGrade.surface == surface,
                        RankingGrade.slate_id == body.batch_id,
                    )
                    .order_by(RankingGrade.graded_at.asc(), RankingGrade.id.asc())
                )
            ).scalars().all()
            if _retro_digest_conflict(list(after_err_rows)):
                raise HTTPException(
                    status_code=409,
                    detail="This set changed. Reload the inbox before answering.",
                ) from None
            after_same_key = [
                r
                for r in after_err_rows
                if r.grader == grader and r.item_key == body.item_key
            ]
            if after_same_key:
                return await _retro_existing_response(after_same_key)
            raise HTTPException(
                status_code=503,
                detail="Could not save. Refresh and try again.",
            ) from None
    else:
        db.add(grade)
        await cu_inbox_service.commit_answer(db)

    item_kinds = (
        {str(it["item_key"]): str(it.get("kind") or "") for it in mixed}
        if surface == SURFACE_LABEL_OUTSIDE_100
        else None
    )
    grader_rows = (
        await db.execute(
            select(RankingGrade).where(
                RankingGrade.surface == surface,
                RankingGrade.slate_id == body.batch_id,
                RankingGrade.grader == grader,
            )
        )
    ).scalars().all()
    first_rows = first_grades(grader_rows, item_kinds_by_key=item_kinds)
    first_map = {str(entry["item_key"]): str(entry["grade"]) for entry in first_rows}
    first_answer = first_map.get(body.item_key, answer)
    check_feedback = evaluate_single_check_answer(item, first_answer)
    answered_keys = set(first_map)
    answered_check_specs = {
        chk["item_key"]: chk
        for chk in mixed
        if chk.get("check_kind") in ("planted", "known_clean")
        and chk["item_key"] in answered_keys
    }
    running_score = compute_check_score(
        score_labeler_checks(first_map, answered_check_specs)
    )
    daily_streak = await _compute_helper_daily_streak(
        db,
        grader,
        allowed_categories=allowed_categories,
        owner_kept_cards=owner_kept_cards,
        slate_cache=slate_cache,
    )
    return {
        "status": "ok",
        "batch_id": body.batch_id,
        "surface": surface,
        "item_key": body.item_key,
        "position": body.position,
        "answer": answer,
        "grader": grader,
        "expert": is_expert,
        "check_feedback": check_feedback,
        **credit,
        "check_score": running_score,
        "daily_streak": daily_streak,
    }


@router.get("/label/summary")
async def get_unified_label_summary(
    request: Request,
    batch_id: str = Query(..., min_length=1, max_length=64),
    grader: str | None = Query(None, max_length=40),
    secret: str = Query(None),
    db: AsyncSession = Depends(get_db),
    response: Response = None,
) -> dict[str, Any]:
    """Return batch completion, peer match rate, check metrics, and expert-vs-helper split."""
    from app.routes.admin_utils import account_access_level

    if batch_id.startswith(FRESH_PREFIX):
        _label_owner(request)
    elif batch_id in OWNER_LABEL_BATCHES:
        _check_admin_secret(secret, request=request, min_level="owner")
    else:
        _check_admin_secret(secret, request=request, min_level="labeler")
    if response is not None:
        response.headers["Cache-Control"] = "private, no-store"
    clean_grader = _resolve_label_grader(request, grader)
    allowed_categories = await _caller_allowed_categories(db, request)
    if batch_id == fun_choices.BATCH:
        return await choice_service.detail(db, _label_owner(request), summary=True)
    if batch_id.startswith(drafts.PREFIX):
        return await drafts.detail(db, _label_owner(request), batch_id, summary=True)
    if batch_id.startswith(cu_inbox_types.PREFIX):
        return await cu_inbox_service.detail(db, request, batch_id, allowed_categories, summary=True)
    slate_cache: dict[str, dict[str, Any] | None] = {}
    owner_kept_cards = await _load_owner_kept_triage_cards(db, slate_cache=slate_cache)
    spec, spec_override = await _resolve_label_batch_spec(
        db,
        batch_id,
        owner=account_access_level(request) == "owner",
        request=request,
        clean_grader=clean_grader,
        allowed_categories=allowed_categories,
        owner_kept_cards=owner_kept_cards,
        slate_cache=slate_cache,
        include_rodeo_grade_retired=(batch_id == BATCH_RODEO_IN_PLAY),
    )

    acct_level = account_access_level(request)
    include_all_labelers = acct_level is None or acct_level in ("admin", "owner")
    query = select(RankingGrade).where(
        RankingGrade.surface == spec["surface"],
        RankingGrade.slate_id == batch_id,
    )
    if batch_id.startswith((guess_ideas.IDEAS_PREFIX, pair_retro_inbox.RETRO_PREFIX)):
        include_all_labelers = False
        query = query.where(RankingGrade.grader == clean_grader)
    rows = (await db.execute(query)).scalars().all()
    if batch_id == BATCH_GAME_CARDS_TRIAGE and rows:
        rows = await filter_valid_game_card_grade_rows(db, rows)
    check_keys = {
        str(chk.get("item_key") or "")
        for chk in (
            *(spec.get("planted_items") or ()),
            *(spec.get("known_clean_items") or ()),
        )
        if chk.get("item_key")
    }
    item_kinds = (
        {
            str(it["item_key"]): str(it.get("kind") or "")
            for it in get_mixed_batch_items(
                batch_id,
                spec_override=spec_override,
                allowed_categories=allowed_categories,
            )
        }
        if spec["surface"] == SURFACE_LABEL_OUTSIDE_100
        else None
    )
    if batch_id.startswith(guess_ideas.IDEAS_PREFIX):
        decoded = first_grades(rows, item_kinds_by_key=item_kinds)
    else:
        decoded = grades_for_label_scoring(rows, check_keys, item_kinds_by_key=item_kinds)
    out = summarize_batch_rows(
        batch_id,
        decoded,
        grader=clean_grader or None,
        include_all_labelers=include_all_labelers,
        spec_override=spec_override,
        allowed_categories=allowed_categories,
    )
    if batch_id.startswith(pair_retro_inbox.RETRO_PREFIX):
        decoded = first_grades(rows, item_kinds_by_key=item_kinds)
        out = summarize_batch_rows(
            batch_id,
            decoded,
            grader=clean_grader or None,
            include_all_labelers=include_all_labelers,
            spec_override=spec_override,
            allowed_categories=allowed_categories,
        )
        out["retro_summary"] = pair_retro_inbox.summarize_retro_grades(
            batch_id,
            spec,
            decoded,
            grader=clean_grader or None,
        )
        assigned_items = int(spec.get("assigned_triples", 0)) * 3
        out["total_items"] = max(out["total_items"], assigned_items)
    if spec.get("used_for"):
        out["used_for"] = spec["used_for"]
    out["daily_streak"] = (
        await _compute_helper_daily_streak(
            db,
            clean_grader,
            allowed_categories=allowed_categories,
            owner_kept_cards=owner_kept_cards,
            slate_cache=slate_cache,
        )
        if clean_grader
        else 0
    )
    if acct_level is not None and clean_grader and spec["surface"] == SURFACE_LABEL_TRIAGE:
        flags = await _helper_flagged_resolution_summary(
            db, clean_grader, slate_cache=slate_cache, personal=True,
            allowed_categories=allowed_categories,
        )
        out["flagged_changes"] = flags.get("flagged_changes", [])
    if batch_id.startswith(guess_ideas.IDEAS_PREFIX):
        out["ideas_summary"] = guess_ideas.summarize_grades(
            batch_id,
            spec,
            decoded,
            grader=clean_grader or None,
        )
    return out


async def _build_daily_owner_result_specs(
    db: AsyncSession,
    rows: list[Any],
) -> tuple[dict[str, list[Any]], dict[str, dict[str, Any]]]:
    """Assemble ``rows_by_batch`` entries and specs for any daily #14562 batches."""
    daily_rows_by_id: dict[str, list[Any]] = {}
    for row in rows:
        bid = str(row.slate_id or "")
        if parse_daily_triage_date(bid) is not None:
            daily_rows_by_id.setdefault(bid, []).append(row)

    today_day = today_daily_date_str()
    today_id = daily_triage_batch_id(today_day)
    slate_cache: dict[str, dict[str, Any] | None] = {}
    owner_kept_cards = await _load_owner_kept_triage_cards(db, slate_cache=slate_cache)
    today_slate, _ = await _load_discover_slate_for_day(
        db,
        today_day,
        allow_fallback_within_48h=False,
        enforce_freshness=True,
        slate_cache=slate_cache,
    )
    if today_slate is not None and today_id not in daily_rows_by_id:
        daily_rows_by_id[today_id] = []
    grader_uids: list[int] = sorted(
        {
            int(str(r.grader).removeprefix("user:"))
            for batch_rows in daily_rows_by_id.values()
            for r in batch_rows
            if str(r.grader or "").startswith("user:")
            and str(r.grader).removeprefix("user:").isdigit()
        }
    )
    cats_by_uid = await read_users_label_allowed_categories(db, grader_uids) if grader_uids else {}

    daily_specs: dict[str, dict[str, Any]] = {}
    daily_decoded: dict[str, list[Any]] = {}
    all_checks_by_key = {
        chk["item_key"]: chk
        for chk in (*DAILY_TRIAGE_PLANTED_CHECKS, *DAILY_TRIAGE_CLEAN_CHECKS)
    }

    for bid, batch_rows in daily_rows_by_id.items():
        day_str = parse_daily_triage_date(bid)
        if day_str is None:
            continue
        if bid == today_id:
            slate = today_slate
        else:
            slate, _ = await _load_discover_slate_for_day(
                db,
                day_str,
                allow_fallback_within_48h=False,
                enforce_freshness=False,
                slate_cache=slate_cache,
            )
        if slate is None and not batch_rows:
            continue
        spec = build_daily_triage_spec(
            slate,
            day_str=day_str,
            today_str=today_day,
            owner_kept_cards=owner_kept_cards,
        )
        # Ensure any extra category-limited real cards or per-helper checks answered on this day appear cleanly.
        decoded = grades_for_label_scoring(batch_rows, all_checks_by_key.keys())
        daily_decoded[bid] = decoded
        answered_keys = {str(entry.get("item_key") or "") for entry in decoded}
        known_real = {item["item_key"] for item in spec["real_items"]}
        if slate is not None and answered_keys - known_real:
            full_spec = build_daily_triage_spec(
                slate, day_str=day_str, real_limit=500, owner_kept_cards=owner_kept_cards
            )
            for item in full_spec["real_items"]:
                if item["item_key"] in answered_keys and item["item_key"] not in known_real:
                    spec["real_items"].append(item)
                    known_real.add(item["item_key"])
        # Drop un-answered synthetic grader=None checks once helpers/graders have recorded rows on this day.
        if answered_keys:
            spec["planted_items"] = [
                chk for chk in spec["planted_items"] if chk["item_key"] in answered_keys
            ]
            spec["known_clean_items"] = [
                chk for chk in spec["known_clean_items"] if chk["item_key"] in answered_keys
            ]
        known_planted = {item["item_key"] for item in spec["planted_items"]}
        known_clean = {item["item_key"] for item in spec["known_clean_items"]}

        distinct_graders = sorted({str(entry.get("grader") or "") for entry in decoded if entry.get("grader")})
        for g in distinct_graders:
            g_cats = None
            if g.startswith("user:") and g.removeprefix("user:").isdigit():
                g_cats = cats_by_uid.get(int(g.removeprefix("user:")))
            g_spec = build_daily_triage_spec(
                slate,
                day_str=day_str,
                today_str=today_day,
                grader=g,
                allowed_categories=g_cats,
                owner_kept_cards=owner_kept_cards,
            )
            for chk in g_spec.get("planted_items") or ():
                if chk["item_key"] in answered_keys and chk["item_key"] not in known_planted:
                    spec["planted_items"].append(dict(chk))
                    known_planted.add(chk["item_key"])
            for chk in g_spec.get("known_clean_items") or ():
                if chk["item_key"] in answered_keys and chk["item_key"] not in known_clean:
                    spec["known_clean_items"].append(dict(chk))
                    known_clean.add(chk["item_key"])

        for chk_key in answered_keys:
            chk = all_checks_by_key.get(chk_key)
            if chk is None:
                continue
            if chk.get("expected_answer") == "keep":
                if chk_key not in known_clean:
                    spec["known_clean_items"].append(dict(chk))
                    known_clean.add(chk_key)
            elif chk_key not in known_planted:
                spec["planted_items"].append(dict(chk))
                known_planted.add(chk_key)
        daily_specs[bid] = spec

    return daily_decoded, daily_specs


async def _load_user_display_labels(
    db: AsyncSession,
    rows_by_batch: dict[str, list[Any]],
) -> dict[str, str]:
    """Resolve safe non-PII display names for ``user:<id>`` graders in batch rows."""
    from app.models.models import User

    user_ids: set[int] = set()
    for decoded_rows in rows_by_batch.values():
        for entry in decoded_rows:
            g = str(entry.get("grader") or "")
            if g.startswith("user:"):
                raw_uid = g.removeprefix("user:")
                if raw_uid.isdigit():
                    user_ids.add(int(raw_uid))

    user_labels: dict[str, str] = {}
    if user_ids:
        user_rows = (
            await db.execute(
                select(User.id, User.display_name, User.email).where(User.id.in_(user_ids))
            )
        ).all()
        for uid, display_name, email in user_rows:
            clean_label = str(display_name or "").strip() or str(email or "").strip() or f"user:{uid}"
            user_labels[f"user:{uid}"] = clean_label
    return user_labels


HELPER_FLAGGED_LOOKBACK_DAYS = 7
OWNER_FLAGGED_LOOKBACK_DAYS = 14


def _daily_triage_batch_ids_window(anchor_day: str, days: int) -> list[str]:
    anchor = date.fromisoformat(anchor_day)
    return [
        daily_triage_batch_id((anchor - timedelta(days=offset)).isoformat())
        for offset in range(max(0, days) + 1)
    ]


def _daily_cutoff_day_str(anchor_day: str, days: int) -> str:
    return (date.fromisoformat(anchor_day) - timedelta(days=max(0, days))).isoformat()


async def _helper_flagged_resolution_summary(
    db: AsyncSession,
    clean_grader: str,
    *,
    triage_rows: Sequence[Any] | None = None,
    personal: bool = False,
    allowed_categories: list[str] | None = None,
    slate_cache: dict[str, dict[str, Any] | None] | None = None,
) -> dict[str, Any]:
    """Count real cards flagged Drop/Fix by ``clean_grader`` whose wording/shape changed in the last 7 days."""
    empty = {
        "resolved_count": 0,
        "fixed_count": 0,
        "removed_count": 0,
        "banner_message": None,
        "flagged_changes": [],
    }
    if not clean_grader:
        return empty
    today_day = today_daily_date_str()
    recent_batch_ids = _daily_triage_batch_ids_window(
        today_day, HELPER_FLAGGED_LOOKBACK_DAYS
    )
    cutoff_day = _daily_cutoff_day_str(today_day, HELPER_FLAGGED_LOOKBACK_DAYS)
    if triage_rows is not None:
        recent_batch_set = set(recent_batch_ids)
        filtered_triage_rows = [
            r for r in triage_rows if str(getattr(r, "slate_id", "") or "") in recent_batch_set
        ]
    else:
        filtered_triage_rows = (
            await db.execute(
                select(RankingGrade).where(
                    RankingGrade.surface == SURFACE_LABEL_TRIAGE,
                    RankingGrade.grader == clean_grader,
                    RankingGrade.slate_id.in_(recent_batch_ids),
                )
            )
        ).scalars().all()
    if not filtered_triage_rows:
        return empty

    decoded = latest_grades(filtered_triage_rows)
    static_check_keys = {
        chk["item_key"]
        for chk in (*DAILY_TRIAGE_PLANTED_CHECKS, *DAILY_TRIAGE_CLEAN_CHECKS)
    }
    by_day: dict[str, list[dict[str, Any]]] = {}
    flagged_days: set[str] = set()
    for entry in decoded:
        day_str = parse_daily_triage_date(str(entry.get("slate_id") or ""))
        if day_str is not None and day_str >= cutoff_day:
            by_day.setdefault(day_str, []).append(entry)
            item_key = str(entry.get("item_key") or "").strip()
            grade_str = str(entry.get("grade") or "").strip().lower()
            if (
                item_key
                and item_key not in static_check_keys
                and not item_key.startswith(("triage:", "chk-"))
                and grade_str in ("drop", "fix", "neither", "interesting", "dull")
            ):
                flagged_days.add(day_str)
    if not flagged_days:
        return empty

    local_slate_cache = slate_cache if slate_cache is not None else {}
    latest_slate, _ = await _load_discover_slate_for_day(
        db,
        today_day,
        allow_fallback_within_48h=True,
        enforce_freshness=False,
        slate_cache=local_slate_cache,
    )
    if latest_slate is None:
        return empty
    latest_day = slate_day_str(latest_slate, today_day)

    slates_by_day: dict[str, dict[str, Any] | None] = {}
    for day_str in sorted(flagged_days):
        if latest_day and day_str > latest_day:
            continue
        if day_str == latest_day:
            slates_by_day[day_str] = latest_slate
            continue
        slate, _ = await _load_discover_slate_for_day(
            db,
            day_str,
            allow_fallback_within_48h=False,
            enforce_freshness=False,
            slate_cache=local_slate_cache,
        )
        slates_by_day[day_str] = slate

    return count_helper_resolved_flags(
        by_day,
        slates_by_day,
        latest_slate,
        latest_day=latest_day,
        check_keys=static_check_keys,
        grader=clean_grader if personal else None,
        allowed_categories=allowed_categories,
    )


async def _build_daily_flagged_lists(
    db: AsyncSession,
    daily_decoded: dict[str, list[Any]],
    daily_specs: dict[str, dict[str, Any]],
    *,
    user_labels: dict[str, str],
    max_days: int = OWNER_FLAGGED_LOOKBACK_DAYS,
    target_day: str | None = None,
) -> list[dict[str, Any]]:
    """Build owner Drop & Fix lists across recent daily batches, newest day first."""
    if not daily_decoded:
        return []

    today_day = today_daily_date_str()
    cutoff_day = _daily_cutoff_day_str(today_day, max_days)
    latest_slate, _ = await _load_discover_slate_for_day(
        db, today_day, allow_fallback_within_48h=True, enforce_freshness=False
    )
    latest_day = slate_day_str(latest_slate, today_day) if latest_slate is not None else today_day

    dated_batches: list[tuple[str, str]] = []
    for bid in daily_decoded:
        day_str = parse_daily_triage_date(bid)
        if day_str is None:
            continue
        if target_day is not None:
            if day_str == target_day:
                dated_batches.append((day_str, bid))
        elif day_str >= cutoff_day:
            dated_batches.append((day_str, bid))
    dated_batches.sort(key=lambda item: item[0], reverse=True)

    flagged_lists: list[dict[str, Any]] = []
    for day_str, bid in dated_batches:
        flagged_slate, _ = await _load_discover_slate_for_day(
            db, day_str, allow_fallback_within_48h=False, enforce_freshness=False
        )
        spec = daily_specs.get(bid) or {}
        check_keys = {
            chk["item_key"]
            for chk in (
                *(spec.get("planted_items") or ()),
                *(spec.get("known_clean_items") or ()),
                *DAILY_TRIAGE_PLANTED_CHECKS,
                *DAILY_TRIAGE_CLEAN_CHECKS,
            )
            if chk.get("item_key")
        }
        entry = build_daily_flagged_list(
            day_str,
            daily_decoded.get(bid) or (),
            flagged_slate,
            latest_slate,
            latest_day=latest_day,
            check_keys=check_keys,
            user_labels=user_labels,
        )
        if entry["flagged_count"] > 0:
            flagged_lists.append(entry)
    return flagged_lists


def _anonymize_daily_decoded_for_readonly(
    daily_decoded: dict[str, list[Any]],
) -> tuple[dict[str, list[Any]], dict[str, str]]:
    """Replace per-helper grader identifiers with deterministic ``Helper 1``..``Helper N`` aliases (Ruling 620)."""
    seen: list[str] = []
    seen_set: set[str] = set()
    for rows in daily_decoded.values():
        for entry in rows:
            grader = str(entry.get("grader") or "").strip() or "unknown"
            if grader not in seen_set:
                seen_set.add(grader)
                seen.append(grader)

    def _sort_key(grader: str) -> tuple[int, int, str]:
        if grader.startswith("user:") and grader.removeprefix("user:").isdigit():
            return (0, int(grader.removeprefix("user:")), grader)
        return (1, 0, grader)

    alias_map: dict[str, str] = {
        grader: f"Helper {idx}"
        for idx, grader in enumerate(sorted(seen, key=_sort_key), start=1)
    }
    anonymized_decoded: dict[str, list[Any]] = {}
    for batch_id, rows in daily_decoded.items():
        anonymized_rows: list[Any] = []
        for entry in rows:
            grader = str(entry.get("grader") or "").strip() or "unknown"
            copy_entry = dict(entry)
            copy_entry["grader"] = alias_map[grader]
            anonymized_rows.append(copy_entry)
        anonymized_decoded[batch_id] = anonymized_rows
    user_labels = {alias: alias for alias in alias_map.values()}
    return anonymized_decoded, user_labels


@router.get("/label/flagged")
async def get_unified_label_flagged_list(
    request: Request,
    day: str | None = Query(None, max_length=16),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Owner/read-only daily Drop & Fix worklist and copyable GitHub issue markdown (#14562, Ruling 620)."""
    from app.routes.admin_utils import account_access_level, require_owner_account

    is_owner = account_access_level(request) == "owner"
    if is_owner:
        require_owner_account(request)
    else:
        _check_admin_secret(None, request=request, allow_readonly=True)
    clean_day = str(day or "").strip() or None
    today_day = today_daily_date_str()
    allowed_batch_ids = (
        [daily_triage_batch_id(clean_day)]
        if clean_day is not None
        else _daily_triage_batch_ids_window(today_day, OWNER_FLAGGED_LOOKBACK_DAYS)
    )
    rows = (
        await db.execute(
            select(RankingGrade).where(
                RankingGrade.surface == SURFACE_LABEL_TRIAGE,
                RankingGrade.slate_id.in_(allowed_batch_ids),
            )
        )
    ).scalars().all()
    daily_decoded, daily_specs = await _build_daily_owner_result_specs(db, rows)
    if is_owner:
        user_labels = await _load_user_display_labels(db, daily_decoded)
    else:
        daily_decoded, user_labels = _anonymize_daily_decoded_for_readonly(daily_decoded)
    flagged_lists = await _build_daily_flagged_lists(
        db,
        daily_decoded,
        daily_specs,
        user_labels=user_labels,
        target_day=clean_day,
    )
    selected = None
    if clean_day is not None:
        selected = next((fl for fl in flagged_lists if fl["day"] == clean_day), None)
        if selected is None:
            selected = {
                "day": clean_day,
                "flagged_count": 0,
                "items": [],
                "issue_title": f"Helper-flagged cards — {clean_day} (0 cards)",
                "issue_markdown": f"### Helper-flagged Discover cards — {clean_day}\n\nNo real cards flagged Drop or Fix.",
            }
    elif flagged_lists:
        selected = flagged_lists[0]

    return {
        "day": selected["day"] if selected else clean_day,
        "flagged_lists": flagged_lists,
        "selected": selected,
    }


@router.get("/label/results")
async def get_unified_label_results(
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Owner-only readout of all helpers' set metrics and per-card answers (#14559, #14562)."""
    from app.routes.admin_utils import require_owner_account
    from app.utils.unified_labeling import UNIFIED_LABEL_BATCHES

    require_owner_account(request)
    rows = (
        await db.execute(
            select(RankingGrade).where(RankingGrade.surface.in_(LABEL_SURFACES))
        )
    ).scalars().all()

    grouped: dict[str, list[Any]] = {bid: [] for bid in UNIFIED_LABEL_BATCHES}
    for row in rows:
        bid = str(row.slate_id or "")
        if bid in grouped:
            grouped[bid].append(row)

    rows_by_batch: dict[str, list[Any]] = {}
    for bid, batch_rows in grouped.items():
        bspec = get_batch_spec(bid) or {}
        b_checks = {
            str(chk.get("item_key") or "")
            for chk in (
                *(bspec.get("planted_items") or ()),
                *(bspec.get("known_clean_items") or ()),
            )
            if chk.get("item_key")
        }
        item_kinds = (
            {
                str(it["item_key"]): str(it.get("kind") or "")
                for it in get_mixed_batch_items(bid)
            }
            if bspec.get("surface") == SURFACE_LABEL_OUTSIDE_100
            else None
        )
        rows_by_batch[bid] = grades_for_label_scoring(
            batch_rows, b_checks, item_kinds_by_key=item_kinds
        )
    daily_decoded, daily_specs = await _build_daily_owner_result_specs(db, rows)
    rows_by_batch.update(daily_decoded)

    extra_owner_specs: dict[str, Any] = dict(daily_specs or {})
    rodeo_in_play_spec = await load_rodeo_in_play_spec(db, include_grade_retired=True)
    rodeo_in_play_rows = [r for r in rows if str(r.slate_id or "") == BATCH_RODEO_IN_PLAY]
    if rodeo_in_play_spec.get("real_items") or rodeo_in_play_rows:
        rows_by_batch[BATCH_RODEO_IN_PLAY] = grades_for_label_scoring(
            rodeo_in_play_rows, set(), item_kinds_by_key=None
        )
        extra_owner_specs[BATCH_RODEO_IN_PLAY] = rodeo_in_play_spec
    card_lines_spec = load_card_lines_pair_spec()
    card_lines_rows = [r for r in rows if str(r.slate_id or "") == BATCH_CARD_LINES_PAIR]
    if (card_lines_spec and card_lines_spec.get("real_items")) or card_lines_rows:
        rows_by_batch[BATCH_CARD_LINES_PAIR] = grades_for_label_scoring(
            card_lines_rows, set(), item_kinds_by_key=None
        )
        if card_lines_spec is not None:
            extra_owner_specs[BATCH_CARD_LINES_PAIR] = card_lines_spec
    game_cards_spec = await _load_cached_game_cards_triage_spec(
        db, limit=OWNER_GAME_CARDS_MAX_ITEMS
    )
    game_card_rows = [r for r in rows if str(r.slate_id or "") == BATCH_GAME_CARDS_TRIAGE]
    if game_card_rows:
        game_card_rows = await filter_valid_game_card_grade_rows(db, game_card_rows)
    if game_cards_spec.get("real_items") or game_card_rows:
        rows_by_batch[BATCH_GAME_CARDS_TRIAGE] = grades_for_label_scoring(
            game_card_rows, set(), item_kinds_by_key=None
        )
        extra_owner_specs[BATCH_GAME_CARDS_TRIAGE] = game_cards_spec

    outside_spec = get_batch_spec(BATCH_OUTSIDE_TEST_100) or {}
    expected_slate_by_key = {
        str(it["item_key"]): str(it["slate_id"])
        for it in (outside_spec.get("real_items") or ())
        if it.get("kind") == "discover_single"
        and it.get("item_key")
        and it.get("slate_id")
    }
    outside_single_keys = list(expected_slate_by_key.keys())
    owner_answers_by_batch: dict[str, dict[str, str]] = {}
    if outside_single_keys:
        owner_users = (
            await db.execute(
                select(User).where(func.lower(User.access_level) == "owner")
            )
        ).scalars().all()
        owner_grader_names: set[str] = set()
        for owner_user in owner_users:
            if getattr(owner_user, "id", None) is not None:
                owner_grader_names.add(f"user:{int(owner_user.id)}")
            disp = " ".join(str(getattr(owner_user, "display_name", "") or "").split()).lower()
            if disp:
                owner_grader_names.add(disp)
                owner_grader_names.add(disp.split()[0])
        if not owner_grader_names:
            owner_grader_names.add("owner")

        owner_rows = (
            await db.execute(
                select(RankingGrade).where(
                    RankingGrade.surface == SURFACE_DISCOVER,
                    RankingGrade.expert.is_(True),
                    func.lower(RankingGrade.grader).in_(owner_grader_names),
                    RankingGrade.slate_id.in_(set(expected_slate_by_key.values())),
                    RankingGrade.item_key.in_(outside_single_keys),
                )
            )
        ).scalars().all()
        if owner_rows:
            owner_decoded = latest_grades(owner_rows)
            owner_map: dict[str, str] = {}
            for entry in sorted(
                owner_decoded,
                key=lambda e: str(e.get("graded_at") or ""),
            ):
                item_key = str(entry["item_key"])
                if str(entry.get("slate_id") or "") == expected_slate_by_key.get(item_key):
                    owner_map[item_key] = str(entry["grade"])
            if owner_map:
                owner_answers_by_batch[BATCH_OUTSIDE_TEST_100] = owner_map

    user_labels = await _load_user_display_labels(db, rows_by_batch)
    flagged_lists = await _build_daily_flagged_lists(
        db,
        daily_decoded,
        daily_specs,
        user_labels=user_labels,
    )

    out = build_owner_label_results(
        rows_by_batch,
        user_labels=user_labels,
        extra_specs=extra_owner_specs or None,
        owner_answers_by_batch=owner_answers_by_batch or None,
    )
    out["flagged_lists"] = flagged_lists
    return out


class SearchEvalGradeRequest(BaseModel):
    item_key: str = Field(..., min_length=1, max_length=32)
    answer: str = Field(..., pattern="^(pick|nothing_fits|unclear|something_should_have_come_up)$")
    chosen_card_id: str | None = Field(None, max_length=120)
    note: str | None = Field(None, max_length=160)


def _serialize_search_eval_note(
    payload_dict: dict[str, Any],
    clean_note: str,
    *,
    max_len: int = 300,
) -> str:
    """Serialize SearchEval note JSON within `max_len` by shortening `note`, never JSON."""
    note_text = clean_note[:160]
    while True:
        candidate = dict(payload_dict)
        if note_text:
            candidate["note"] = note_text
        serialized = json.dumps(candidate, sort_keys=True, ensure_ascii=False)
        if len(serialized) <= max_len or not note_text:
            return serialized
        note_text = note_text[:-1]


def _decode_search_eval_grade_row(
    row: RankingGrade,
    candidate_by_key: Mapping[str, Mapping[str, Any]],
) -> dict[str, Any]:
    """Decode a SearchEval RankingGrade row and flag pre-Call-388 empty-search grades."""
    from app.utils.search_eval_batch import decode_search_eval_grade_row

    return decode_search_eval_grade_row(row, candidate_by_key)


@router.get("/search-eval")
async def get_owner_search_eval_batch(
    request: Request,
    include_completed: bool = Query(False),
    secret: str = Query(None),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Owner-only 200-search grading deck (#15675, Call 363)."""
    from app.utils.search_eval_batch import SEARCH_EVAL_SLATE_ID, SEARCH_EVAL_SURFACE

    _check_admin_secret(secret, request=request, min_level="owner")
    snap = (
        await db.execute(
            select(RankingSlateSnapshot)
            .where(
                RankingSlateSnapshot.surface == SEARCH_EVAL_SURFACE,
                RankingSlateSnapshot.slate_id == SEARCH_EVAL_SLATE_ID,
            )
            .order_by(RankingSlateSnapshot.captured_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if snap is None:
        return {"slate_id": SEARCH_EVAL_SLATE_ID, "total": 0, "graded": 0, "items": []}

    graded_rows = (
        await db.execute(
            select(RankingGrade).where(
                RankingGrade.surface == SEARCH_EVAL_SURFACE,
                RankingGrade.slate_id == SEARCH_EVAL_SLATE_ID,
            )
        )
    ).scalars().all()
    candidate_by_key = {str(c.get("item_key")): c for c in (snap.candidates or [])}
    latest_by_key: dict[str, dict[str, Any]] = {}
    graded_history_keys: list[str] = []
    for r in sorted(graded_rows, key=lambda x: (x.graded_at or datetime.min, x.id or 0)):
        decoded = _decode_search_eval_grade_row(r, candidate_by_key)
        ikey = str(r.item_key)
        latest_by_key[ikey] = decoded
        if not decoded.get("pre_call388_empty"):
            if ikey in graded_history_keys:
                graded_history_keys.remove(ikey)
            graded_history_keys.append(ikey)
    completed_keys = {
        k for k, g in latest_by_key.items() if not g.get("pre_call388_empty")
    }
    candidates = list(snap.candidates or [])
    from app.utils.search_eval_batch import _search_item_card_keys, space_search_eval_items

    previous_history: list[set[str]] = []
    if not include_completed and graded_history_keys:
        for ikey in reversed(graded_history_keys[-12:]):
            if ikey in candidate_by_key:
                previous_history.append(_search_item_card_keys(candidate_by_key[ikey]))

    items = space_search_eval_items(
        [
            {
                k: v
                for k, v in c.items()
                if k not in ("served_first_card_id", "served_incomplete")
            }
            for c in candidates
            if include_completed or str(c.get("item_key")) not in completed_keys
        ],
        min_distance=13,
        keep_first_fixed=True,
        previous_history=previous_history,
    )
    return {
        "slate_id": SEARCH_EVAL_SLATE_ID,
        "pass_day_pt": (snap.summary or {}).get("pass_day_pt"),
        "total": len(candidates),
        "graded": len(completed_keys),
        "items": items,
    }


@router.post("/search-eval/grade")
async def submit_owner_search_eval_grade(
    body: SearchEvalGradeRequest,
    request: Request,
    secret: str = Query(None),
    db: AsyncSession = Depends(get_db_rw),
) -> dict[str, Any]:
    """Owner-only grade submission for the 200-search eval (#15675, Call 363)."""
    from app.utils.search_eval_batch import SEARCH_EVAL_SLATE_ID, SEARCH_EVAL_SURFACE

    _check_admin_secret(secret, request=request, min_level="owner")
    snap = (
        await db.execute(
            select(RankingSlateSnapshot)
            .where(
                RankingSlateSnapshot.surface == SEARCH_EVAL_SURFACE,
                RankingSlateSnapshot.slate_id == SEARCH_EVAL_SLATE_ID,
            )
            .order_by(RankingSlateSnapshot.captured_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if snap is None:
        raise HTTPException(status_code=404, detail="Search eval snapshot not loaded")

    candidate_by_key = {str(c.get("item_key")): c for c in (snap.candidates or [])}
    item_entry = candidate_by_key.get(body.item_key)
    if item_entry is None:
        raise HTTPException(status_code=404, detail="Unknown search eval item_key")
    if body.answer == "pick":
        if not item_entry.get("cards"):
            raise HTTPException(status_code=400, detail="pick not valid when search has no cards")
        if not body.chosen_card_id:
            raise HTTPException(status_code=400, detail="chosen_card_id required when answer is pick")
        valid_card_ids = {str(card.get("card_id")) for card in (item_entry.get("cards") or [])}
        if body.chosen_card_id not in valid_card_ids:
            raise HTTPException(status_code=400, detail="chosen_card_id not in item cards")
        chosen_id: str | None = body.chosen_card_id
    elif body.answer == "something_should_have_come_up":
        if item_entry.get("cards"):
            raise HTTPException(
                status_code=400,
                detail="something_should_have_come_up only valid when search has no cards",
            )
        chosen_id = None
    else:
        chosen_id = None

    grader = _resolve_label_grader(request, None) or "owner"
    grade_map = {
        "pick": "shareable",
        "nothing_fits": "neither",
        "unclear": "interesting",
        "something_should_have_come_up": "dull",
    }
    payload_dict: dict[str, Any] = {
        "answer": body.answer,
        "chosen_card_id": chosen_id,
    }
    if not item_entry.get("cards"):
        payload_dict["empty_search_v2"] = True
    clean_note = " ".join(str(body.note or "").split())[:160]
    note_payload = _serialize_search_eval_note(payload_dict, clean_note)
    row = build_ranking_grade(
        slate_id=SEARCH_EVAL_SLATE_ID,
        surface=SEARCH_EVAL_SURFACE,
        grader=grader[:40],
        expert=True,
        position=int(body.item_key) if body.item_key.isdigit() else 0,
        item_key=body.item_key,
        grade=grade_map[body.answer],
        note=note_payload,
        served_card=item_entry,
    )
    db.add(row)
    await db.commit()
    return {"ok": True, "item_key": body.item_key, "answer": body.answer, "chosen_card_id": chosen_id}


@router.get("/search-eval/scores")
async def get_owner_search_eval_scores(
    request: Request,
    include_held_back: bool = Query(False),
    secret: str = Query(None),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Return only per-group totals and count-weighted headline (#15675, Call 363 Rule 10)."""
    from app.utils.search_eval_batch import (
        SEARCH_EVAL_SLATE_ID,
        SEARCH_EVAL_SURFACE,
        score_search_eval_grades,
    )

    _check_admin_secret(secret, request=request, min_level="owner")
    snap = (
        await db.execute(
            select(RankingSlateSnapshot)
            .where(
                RankingSlateSnapshot.surface == SEARCH_EVAL_SURFACE,
                RankingSlateSnapshot.slate_id == SEARCH_EVAL_SLATE_ID,
            )
            .order_by(RankingSlateSnapshot.captured_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    graded_rows = (
        await db.execute(
            select(RankingGrade).where(
                RankingGrade.surface == SEARCH_EVAL_SURFACE,
                RankingGrade.slate_id == SEARCH_EVAL_SLATE_ID,
            )
        )
    ).scalars().all()
    if snap is None:
        if graded_rows:
            raise HTTPException(
                status_code=409,
                detail="Search eval grades exist but snapshot is missing",
            )
        return {"slate_id": SEARCH_EVAL_SLATE_ID, "per_group": {}, "weighted_headline": {}}
    candidate_by_key = {str(c.get("item_key")): c for c in (snap.candidates or [])}
    latest_by_key: dict[str, dict[str, Any]] = {}
    for r in sorted(graded_rows, key=lambda x: (x.graded_at or datetime.min, x.id or 0)):
        latest_by_key[str(r.item_key)] = _decode_search_eval_grade_row(r, candidate_by_key)
    decoded_grades: list[dict[str, Any]] = list(latest_by_key.values())

    return {
        "slate_id": SEARCH_EVAL_SLATE_ID,
        "include_held_back": include_held_back,
        **score_search_eval_grades(
            snap.candidates or [],
            decoded_grades,
            include_held_back=include_held_back,
        ),
    }


def _parse_game_card_answer_meta(slate_id: str, item_key: str) -> dict[str, Any] | None:
    """Extract `(game, day, card_or_roast, served_or_draft)` for game-card answers (Call 379 #5)."""
    key = str(item_key or "")
    bid = str(slate_id or "")
    game: str | None = None
    day: str | None = None
    served_or_draft = "served"
    if key.startswith("daily-draft:"):
        game = "daily"
        served_or_draft = "draft"
        parts = key.split(":", 2)
        if len(parts) >= 2 and re.match(r"^\d{4}-\d{2}-\d{2}$", parts[1]):
            day = parts[1]
    elif key.startswith("daily:"):
        game = "daily"
        parts = key.split(":", 2)
        if len(parts) >= 2 and re.match(r"^\d{4}-\d{2}-\d{2}$", parts[1]):
            day = parts[1]
    elif key.startswith("rodeo:"):
        game = "rodeo"
        if not key.startswith("rodeo:srv-"):
            served_or_draft = "draft"
    elif key.startswith("showdown:"):
        game = "showdown"
    elif bid.startswith("label-triage-daily-"):
        game = "daily"
        cand = bid.removeprefix("label-triage-daily-")
        if re.match(r"^\d{4}-\d{2}-\d{2}$", cand):
            day = cand
    else:
        return None
    card_or_roast = "roast" if (":roast" in key or "roast" in bid) else "card"
    return {
        "game": game,
        "day": day,
        "card_or_roast": card_or_roast,
        "served_or_draft": served_or_draft,
    }


@router.get("/label/comparisons-export")
async def export_fun_comparisons(
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Read-only comparison evidence. No titles, account identifiers or single grades."""
    from app.routes import admin_utils

    response.headers["Cache-Control"] = "private, no-store"
    if admin_utils.account_access_level(request) is not None:
        uid = _label_owner(request)
    else:
        # Only the designated read-only credential may replace an owner session.
        if not admin_utils._tokens_match(
            admin_utils.bearer_credentials(request), admin_utils._valid_readonly_token()
        ):
            raise HTTPException(403, "Owner access required.")
        _check_admin_secret(request=request, allow_account=False, allow_readonly=True)
        uid = None
    return await choice_service.export(db, uid)


@router.get("/label/answers-export")
async def export_unified_label_answers_with_keys(
    request: Request,
    grader: str | None = Query(None, max_length=120),
    batch_id: str | None = Query(None, max_length=120),
    db: AsyncSession = Depends(get_db),
    response: Response = None,
) -> dict[str, Any]:
    """Owner-only, read-only export of unified labeling answers with stable item keys (Call 379 #5)."""
    from app.routes.admin_utils import account_access_level, require_owner_account

    if account_access_level(request) is not None:
        require_owner_account(request)
    else:
        _check_admin_secret(None, request=request, allow_readonly=True)

    if response is not None:
        response.headers.update(drafts.PRIVATE)
    if isinstance(batch_id, str) and batch_id.startswith(drafts.PREFIX):
        return await drafts.export(db, request, batch_id)
    stmt = select(RankingGrade).where(RankingGrade.surface.in_(LABEL_SURFACES))
    clean_grader = str(grader or "").strip() or None
    clean_batch = str(batch_id or "").strip() or None
    if clean_grader is not None:
        stmt = stmt.where(func.lower(RankingGrade.grader) == clean_grader.lower())
    if clean_batch is not None:
        stmt = stmt.where(RankingGrade.slate_id == clean_batch)
    stmt = stmt.order_by(RankingGrade.graded_at.asc(), RankingGrade.id.asc())
    rows = (await db.execute(stmt)).scalars().all()

    outside_item_kinds = {
        str(it["item_key"]): str(it.get("kind") or "")
        for it in get_mixed_batch_items(BATCH_OUTSIDE_TEST_100)
        if it.get("item_key")
    }

    exported: list[dict[str, Any]] = []
    for r in rows:
        sid = str(r.slate_id or "")
        ikey = str(r.item_key or "")
        bspec = get_batch_spec(sid) or {}
        if fun_reserved(sid, ikey):
            continue
        item_kind = (
            outside_item_kinds.get(ikey)
            if (r.surface == SURFACE_LABEL_OUTSIDE_100 or bspec.get("surface") == SURFACE_LABEL_OUTSIDE_100)
            else None
        )
        entry: dict[str, Any] = {
            "set": sid,
            "item_key": ikey,
            "answer": decode_label_grade(r.surface, r.grade, item_kind=item_kind),
            "note": str(r.note) if getattr(r, "note", None) else None,
            "time": r.graded_at.isoformat() if r.graded_at else None,
            "grader": str(r.grader or ""),
        }
        # Only explicit, practice-filtered single-market reads need a wording check.
        if clean_batch == sid and (
            sid == FUN_BASELINE
            or sid.startswith((FRESH_PREFIX, guess_ideas.IDEAS_PREFIX))
        ):
            entry["saved_title_sha256"] = saved_title_sha256(r)
        if item_kind:
            entry["kind"] = item_kind
        game_meta = _parse_game_card_answer_meta(sid, ikey)
        if game_meta is not None:
            entry.update(game_meta)
        exported.append(entry)

    return {
        "grader": clean_grader,
        "batch_id": clean_batch,
        "count": len(exported),
        "rows": exported,
    }


