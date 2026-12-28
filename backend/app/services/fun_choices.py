"""Daily owner comparisons. GETs are read-only, writes are ordinary ranking grades."""

from __future__ import annotations

from dataclasses import dataclass, replace
import re
import json
from datetime import datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import HTTPException, Request
from sqlalchemy import func, select, tuple_, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.models import FuturesMarket, RankingGrade as Grade, User
from app.routes.admin_utils import effective_access_level, require_owner_account
from app.services.cu_label_inbox import commit_answer
from app.services.durable_snapshots import read_snapshot
from app.utils import daily_label_set, fun_choices as choices
from app.utils.fun_label_batch import (
    BASELINE_MANIFEST,
    FUN_BASELINE,
    FUN_ROUND_TWO,
    FUN_SECOND_LOOK,
    FUN_SINGLES,
    fun_item_key,
    matching_card_position,
)
from app.utils.ranking_grade_card import build_ranking_grade
from app.utils.unified_labeling import (
    SURFACE_LABEL_TRIAGE,
    DB_TO_TRIAGE_ANSWER,
    build_batch_payload,
    decode_label_grade,
    summarize_batch_rows,
)

_SOURCE_SETS = (FUN_SINGLES, FUN_ROUND_TWO, FUN_SECOND_LOOK)
_PACIFIC = ZoneInfo("America/Los_Angeles")
_ITEM_KEY = re.compile(r"choice-[a-f0-9]{64}")


async def _markets(
    db: AsyncSession, grader: str, cutoff: datetime
) -> list[choices.Market]:
    # Get identities only, then select answers for practice identities only.
    scope = (
        Grade.surface == SURFACE_LABEL_TRIAGE,
        Grade.slate_id.in_(_SOURCE_SETS),
        Grade.grader == grader,
        Grade.expert.is_(True),
        Grade.graded_at < cutoff,
    )
    keys = (await db.execute(select(Grade.item_key).where(*scope).distinct())).scalars()
    eligible = sorted(k for k in keys if choices.practice_key(k))
    if not eligible:
        return []
    ranked = (
        select(
            Grade.item_key,
            Grade.grade,
            Grade.served_card_json["card"]["title"].as_string().label("shown"),
            func.row_number()
            .over(
                partition_by=Grade.item_key,
                order_by=(Grade.graded_at.desc(), Grade.id.desc()),
            )
            .label("recent"),
        )
        .where(*scope, Grade.item_key.in_(eligible))
        .subquery()
    )
    votes = (
        await db.execute(
            select(ranked.c.item_key, ranked.c.grade, ranked.c.shown).where(
                ranked.c.recent == 1
            )
        )
    ).all()
    identities = {(key.split(":", 2)[1], key.split(":", 2)[2]) for key in eligible}
    rows = (
        await db.execute(
            select(
                FuturesMarket.source,
                FuturesMarket.external_id,
                FuturesMarket.name,
                FuturesMarket.llm_sport_category,
            ).where(
                tuple_(FuturesMarket.source, FuturesMarket.external_id).in_(
                    sorted(identities)
                )
            )
        )
    ).all()
    records = {f"fun:{src}:{mid}": (name, topic) for src, mid, name, topic in rows}
    result = []
    for key, grade, shown in votes:
        current, topic = records.get(key, (None, None))
        # Older votes predate the snapshot column. The item key binds the exact
        # displayed title even in this fallback, so a rename cannot silently swap it.
        title = (shown if isinstance(shown, str) and shown else current) or ""
        category = (topic or "").casefold().strip()
        if category in {"other", "unknown", "misc", "miscellaneous"}:
            category = ""
        result.append(
            choices.Market(
                key,
                title.strip(),
                category,
                decode_label_grade(SURFACE_LABEL_TRIAGE, grade),
            )
        )
    return result


async def _new_picks(
    db: AsyncSession, grader: str, cutoff: datetime, *, restoring: bool
) -> list[choices.Market]:
    """Only prior practice votes with their own exact New picks card."""
    source = {
        fun_item_key((venue, external)): (venue, external, mid)
        for venue, external, mid in json.loads(BASELINE_MANIFEST.read_text())
        if choices.practice_key(fun_item_key((venue, external)))
    }
    if not source:
        return []
    rows = (
        await db.execute(
            select(Grade.item_key, Grade.grade, Grade.position, Grade.served_card_json)
            .where(
                Grade.surface == SURFACE_LABEL_TRIAGE,
                Grade.slate_id == FUN_BASELINE,
                Grade.grader == grader,
                Grade.expert.is_(True),
                Grade.item_key.in_(sorted(source)),
                Grade.graded_at < cutoff,
            )
            .order_by(Grade.graded_at.desc(), Grade.id.desc())
        )
    ).all()
    # Keep the latest vote even if malformed. Never fall back to an older one.
    votes = {key: (code, pos, item) for key, code, pos, item in reversed(rows)}
    if not votes:
        return []
    # A new comparison must be playable through the full Pacific day.
    # A saved deal instead resumes the words pinned by its first answer.
    end = (cutoff.astimezone(_PACIFIC) + timedelta(days=1)).astimezone(timezone.utc)
    market = FuturesMarket
    stmt = select(
        market.source,
        market.external_id,
        market.id,
        market.name,
        market.llm_sport_category,
    ).where(market.id.in_([source[key][2] for key in votes]))
    if not restoring:
        stmt = stmt.where(
            market.status == "open",
            market.settled_at.is_(None),
            market.resolution_date >= end,
        )
    result = []
    for venue, external, mid, name, topic in (await db.execute(stmt)).all():
        key = fun_item_key((venue, external))
        if key not in votes or source[key] != (venue, external, mid):
            continue
        code, position, item = votes[key]
        if (
            code not in DB_TO_TRIAGE_ANSWER
            or not isinstance(item, dict)
            or "snapshot" in item
            or item.get("kind") != "keep_fix_drop"
            or item.get("item_key") != key
            or not matching_card_position(position, item.get("position"))
            or not isinstance(item.get("card"), dict)
        ):
            continue
        shown = item["card"].get("title")
        if not isinstance(shown, str) or (
            not restoring and shown != (name or "").strip()
        ):
            continue
        category = (topic or "").strip().casefold()
        if category in {"other", "unknown", "misc", "miscellaneous"}:
            category = ""
        candidate = choices.Market(key, shown, category, DB_TO_TRIAGE_ANSWER[code])
        if candidate.usable():
            result.append(candidate)
    return result


async def _uncertain(db: AsyncSession, uid: int, day: str) -> list[tuple[str, str]]:
    """Read the ranker's pairs, least certain first. No grade or title is imported."""
    identity = f"fun-choice-rank:{uid}"
    row = await read_snapshot(
        db, identity, expected_version="fun-choice-rank/v1", max_age_s=36 * 3600
    )
    if row.missing:
        return []
    if not row.ok or row.envelope is None or row.envelope.identity != identity:
        return []
    data = row.envelope.payload
    # Staging tomorrow's order must leave today's unfinished choices intact.
    if isinstance(data, dict) and data.get("day") != day:
        data = data.get("previous")
    if not isinstance(data, dict) or data.get("day") != day:
        return []
    pairs = data.get("pairs")
    if not isinstance(pairs, list):
        return []
    return [
        (pair[0], pair[1])
        for pair in pairs[:5000]
        if isinstance(pair, list)
        and len(pair) == 2
        and all(choices.practice_key(k) for k in pair)
    ]


def _evidence(raw: Any) -> dict | None:
    """Whitelist evidence from this deck only. Never pass through arbitrary snapshots."""
    if not isinstance(raw, dict):
        return None
    kind = raw.get("kind")
    left, right = raw.get("left_keys"), raw.get("right_keys")
    if not isinstance(left, list) or not isinstance(right, list):
        return None
    if not all(choices.practice_key(key) for key in left + right):
        return None
    if kind == "market":
        if len(left) != 1 or len(right) != 1 or left == right:
            return None
    elif kind == "presentation":
        single, group = sorted((left, right), key=len)
        if (
            len(single) != 1
            or not 2 <= len(group) <= 5
            or single[0] not in group
            or len(set(group)) != len(group)
        ):
            return None
    else:
        return None
    omit = raw.get("comparison_omit")
    if omit is not None and (
        kind != "presentation"
        or type(omit) is not int
        or not 3 <= len(group) <= 5
        or not 1 <= omit <= len(group)
    ):
        return None
    repeat = raw.get("repeat_of")
    if repeat is not None and (
        not isinstance(repeat, str) or not _ITEM_KEY.fullmatch(repeat)
    ):
        return None
    return {
        "kind": kind,
        "left_keys": left,
        "right_keys": right,
        "repeat_of": repeat,
        **({"comparison_omit": omit} if omit is not None else {}),
    }


async def _answers(db: AsyncSession, grader: str) -> list[dict]:
    rows = (
        await db.execute(
            select(
                Grade.item_key,
                Grade.grade,
                Grade.graded_at,
                Grade.served_card_json["comparison"].label("comparison"),
            )
            .where(
                Grade.surface == choices.SURFACE,
                Grade.slate_id == choices.BATCH,
                Grade.grader == grader,
                Grade.expert.is_(True),
            )
            .order_by(Grade.graded_at, Grade.id)
        )
    ).all()
    out = []
    for key, code, at, comparison in rows:
        evidence = _evidence(comparison)
        if evidence and code in choices.DECODE and _ITEM_KEY.fullmatch(key):
            stamp = at if at.tzinfo else at.replace(tzinfo=timezone.utc)
            out.append(
                {
                    **evidence,
                    "item_key": key,
                    "answer": choices.DECODE[code],
                    "time": stamp.isoformat(),
                }
            )
    return out


def consistency(rows: list[dict]) -> dict[str, int]:
    """Compare the market selected, after reversing the two single-side answers."""
    earlier = {}
    matched = count = 0
    for row in rows:
        if row["repeat_of"] is None:
            earlier[row["item_key"]] = row
        elif (
            (first := earlier.get(row["repeat_of"]))
            and first["kind"] == row["kind"]
            and first["left_keys"] == row["right_keys"]
            and first["right_keys"] == row["left_keys"]
        ):
            count += 1
            matched += first["answer"] == choices.SWAP[row["answer"]]
    return {"compared": count, "matched": matched}


@dataclass
class DailyDeck:
    day: str
    spec: dict
    choices: list[choices.Choice]
    answers: list[dict]
    pinned: bool = False

    def manifest(self) -> dict[str, Any]:
        # One snapshot on the first save, never on a GET. No votes or model scores.
        return {
            "day": self.day,
            "count": len(self.choices),
            # Old grades can lack the displayed title. Freeze it once per
            # dealt practice market so a catalog edit cannot end today's set.
            "titles": {
                m.key: m.title
                for pair in self.choices
                for side in (pair.left, pair.right)
                for m in side.markets
            },
            "rows": [
                {
                    **pair.evidence(),
                    "prompts": [pair.left.prompt, pair.right.prompt],
                    "key": pair.item(self.day, i)["item_key"],
                }
                for i, pair in enumerate(self.choices, 1)
            ],
        }

    @property
    def unavailable_reason(self) -> str | None:
        if (self.answers or self.pinned) and not self.choices:
            return "Could not restore today's comparisons. Your saved answers are safe."
        return None

    def require_available(self) -> None:
        if reason := self.unavailable_reason:
            raise HTTPException(409, reason)

    def completed(self) -> set[str]:
        return {row["item_key"] for row in self.answers}


async def _saved_deal(
    db: AsyncSession, grader: str, cutoff: datetime, answered: set[str]
) -> object:
    # Compare raw keys to decoded answers. A malformed first answer must not
    # make a started day appear brand new or allow a second first save.
    saved = (
        await db.execute(
            select(Grade.item_key, Grade.served_card_json["comparison_deal"]).where(
                Grade.surface == choices.SURFACE,
                Grade.slate_id == choices.BATCH,
                Grade.grader == grader,
                Grade.expert.is_(True),
                Grade.graded_at >= cutoff,
            )
        )
    ).all()
    if len(saved) != len(answered) or {key for key, _ in saved} != answered:
        return {}
    present = [plan for _, plan in saved if plan is not None]
    if not present:
        return None
    return present[0] if len(present) == 1 else {}


def _restore(
    day: str, candidates: list[choices.Market], manifest: object
) -> list[choices.Choice]:
    # Resolve only eligible practice IDs. The item digest covers exact titles,
    # prompts, side order, prior pair, position and day. Never silently substitute.
    if not isinstance(manifest, dict) or manifest.get("day") != day:
        return []
    rows = manifest.get("rows")
    if (
        not isinstance(rows, list)
        or not 1 <= len(rows) <= choices.COUNT
        or manifest.get("count") != len(rows)
    ):
        return []
    titles = manifest.get("titles")
    if not isinstance(titles, dict) or len(titles) > choices.COUNT * 5:
        return []
    # Revalidate practice membership and displayed text independently.
    # Live wording can change. Removing the source vote still invalidates it.
    eligible = {m.key: m for m in candidates if choices.practice_key(m.key)}
    markets = {}
    for key, title in titles.items():
        if key not in eligible or not isinstance(title, str):
            return []
        market = replace(eligible[key], title=title)
        if not market.usable():
            return []
        markets[key] = market
    restored: dict[str, choices.Choice] = {}
    for i, raw in enumerate(rows, 1):
        row = _evidence(raw)
        if row is None or "comparison_omit" in row:
            return []
        prompts = raw.get("prompts")
        if (
            not isinstance(prompts, list)
            or len(prompts) != 2
            or not all(isinstance(t, str) for t in prompts)
        ):
            return []
        left, right = row["left_keys"], row["right_keys"]
        if any(k not in markets for k in left + right):
            return []
        pair = choices.Choice(
            row["kind"],
            choices.Side(prompts[0], tuple(markets[k] for k in left)),
            choices.Side(prompts[1], tuple(markets[k] for k in right)),
            row["repeat_of"],
        )
        if pair.repeat_of and (
            pair.repeat_of not in restored
            or pair != restored[pair.repeat_of].swap(pair.repeat_of)
        ):
            return []
        key = pair.item(day, i)["item_key"]
        if key != raw.get("key") or key in restored:
            return []
        restored[key] = pair
    return list(restored.values())


async def load(db: AsyncSession, uid: int) -> DailyDeck:
    """Build the same queue for the whole Pacific day. No writes on page load."""
    grader = f"user:{uid}"
    day = daily_label_set.today_daily_date_str()
    cutoff = (
        datetime.fromisoformat(day).replace(tzinfo=_PACIFIC).astimezone(timezone.utc)
    )
    candidates = await _markets(db, grader, cutoff)
    rows = await _answers(db, grader)
    used = set()
    previous_sets = set()
    today = []
    for row in rows:
        if datetime.fromisoformat(row["time"]) >= cutoff:
            today.append(row)
        else:
            keys = sorted(set(row["left_keys"] + row["right_keys"]))
            if len(keys) == 2:
                used.add((row["kind"], keys[0], keys[1]))
            elif len(keys) >= 3:
                previous_sets.add(tuple(keys))
    answered = {row["item_key"] for row in today}
    plan = await _saved_deal(db, grader, cutoff, answered)
    # Pre-manifest saves were all dealt from the original sources. Do not
    # change their possible tails, even if the first few pairs would match.
    if not answered or plan is not None:
        original = {m.key for m in candidates}
        additional = await _new_picks(db, grader, cutoff, restoring=plan is not None)
        candidates.extend(m for m in additional if m.key not in original)

    def matches(deck: list[choices.Choice]) -> bool:
        return answered.issubset(
            pair.item(day, i)["item_key"] for i, pair in enumerate(deck, 1)
        )

    if plan is not None:
        deck = _restore(day, candidates, plan)
        if not matches(deck):
            deck = []
    else:
        order = await _uncertain(db, uid, day) if candidates else []
        if not answered:
            deck = choices.deck(day, candidates, used, order, previous_sets)
        else:
            # Older saves pin positions but can leave the rest of the day
            # ambiguous. A matching prefix alone cannot authorize a new tail.
            deck = []
            for ranked in ([order, []] if order else [[]]):
                for groups in (True, False):
                    other = choices.deck(
                        day,
                        candidates,
                        used,
                        ranked,
                        previous_sets,
                        include_groups=groups,
                        legacy=True,
                    )
                    if not matches(other):
                        continue
                    if deck and other != deck:
                        return DailyDeck(day, choices.spec([]), [], today)
                    deck = other
    items = [pair.item(day, idx) for idx, pair in enumerate(deck, start=1)]
    return DailyDeck(day, choices.spec(items), deck, today, pinned=plan is not None)


async def detail(
    db: AsyncSession,
    uid: int,
    *,
    summary: bool = False,
    include_completed: bool = False,
) -> dict:
    batch = await load(db, uid)
    batch.require_available()
    if summary:
        rows = [
            {
                "grader": f"user:{uid}",
                "expert": True,
                "item_key": row["item_key"],
                "grade": row["answer"],
                "graded_at": row["time"],
            }
            for row in batch.answers
        ]
        result = summarize_batch_rows(
            choices.BATCH,
            rows,
            grader=f"user:{uid}",
            include_all_labelers=False,
            spec_override=batch.spec,
        )
        result["consistency"] = consistency(batch.answers)
        return result
    return build_batch_payload(
        choices.BATCH,
        completed_keys=batch.completed(),
        spec_override=batch.spec,
        include_completed=include_completed,
    )


async def _change(
    db: AsyncSession, grader: str, body: Any, previous: dict, now: datetime
) -> None:
    """Put the new choice in the row that holds the old one, so the pair counts once.

    The row keeps the time of the first answer, the pair as it was shown and every
    choice it held before. Call this with the owner's row locked.
    """
    mine = (
        Grade.surface == choices.SURFACE,
        Grade.slate_id == choices.BATCH,
        Grade.grader == grader,
        Grade.expert.is_(True),
        Grade.item_key == body.item_key,
    )
    row, card = (
        await db.execute(select(Grade.id, Grade.served_card_json).where(*mine))
    ).one()
    before = {
        "answer": previous["answer"],
        "comparison_omit": previous.get("comparison_omit"),
        "until": now.isoformat(),
    }
    await db.execute(
        update(Grade)
        .where(Grade.id == row)
        .values(
            grade=choices.ENCODE[body.answer],
            served_card_json={
                **card,
                "comparison": {
                    **card["comparison"],
                    "comparison_omit": body.comparison_omit,
                },
                "earlier_answers": [*card.get("earlier_answers", []), before],
            },
        )
    )


async def submit(db: AsyncSession, request: Request, body: Any) -> dict:
    uid, _ = require_owner_account(request)
    if (
        body.answer not in choices.ENCODE
        or body.note
        or body.preview_receipt is not None
        or body.played_reason is not None
    ):
        raise HTTPException(422, "Choose one of the four answers.")
    # Serialize a double tap or network retry, including one from a second tab.
    owner = (
        await db.execute(
            select(User.id, User.email, User.access_level)
            .where(User.id == uid, User.deletion_retry_at.is_(None))
            .with_for_update()
        )
    ).one_or_none()
    # Recheck the same owner policy used to open the set, using fresh
    # columns under the lock rather than a potentially cached ORM object.
    if owner is None or effective_access_level(owner) != "owner":
        raise HTTPException(403, "Owner access required.")
    batch = await load(db, uid)
    batch.require_available()
    position = body.position
    if not 1 <= position <= len(batch.choices):
        raise HTTPException(422, "Invalid comparison position.")
    item = batch.spec["real_items"][position - 1]
    if body.item_key != item["item_key"]:
        raise HTTPException(409, "This pair changed. Refresh the inbox.")
    selected = batch.choices[position - 1]
    omit = body.comparison_omit
    size = max(len(selected.left.markets), len(selected.right.markets))
    if omit is not None and (size < 3 or omit > size):
        raise HTTPException(422, "Select a member of the displayed group.")
    if selected.repeat_of and selected.repeat_of not in batch.completed():
        raise HTTPException(409, "Complete the earlier cards first.")
    previous = next((r for r in batch.answers if r["item_key"] == body.item_key), None)
    same = previous is not None and (
        previous["answer"] == body.answer and previous.get("comparison_omit") == omit
    )
    if previous and not same and not body.revise:
        raise HTTPException(409, "This pair already has an answer.")
    if not same:
        now = daily_label_set.utc_now()
        if daily_label_set.today_daily_date_str(now) != batch.day:
            raise HTTPException(409, "Refresh for today's new comparisons.")
        current_labels = [c["label"] for c in choices.CHOICES]
        if getattr(body, "comparison_labels", None) != current_labels:
            raise HTTPException(409, "This pair changed. Refresh the inbox.")
        if previous:
            await _change(db, f"user:{uid}", body, previous, now)
        else:
            deal = {} if batch.pinned else {"comparison_deal": batch.manifest()}
            grade = build_ranking_grade(
                slate_id=choices.BATCH,
                surface=choices.SURFACE,
                grader=f"user:{uid}",
                expert=True,
                position=position,
                item_key=body.item_key,
                grade=choices.ENCODE[body.answer],
                graded_at=now,
                served_card={
                    **item,
                    "comparison": {**selected.evidence(), "comparison_omit": omit},
                    "choices": choices.CHOICES,
                    **deal,
                },
            )
            db.add(grade)
        await commit_answer(db)
    return {
        "status": "ok",
        "batch_id": choices.BATCH,
        "surface": choices.SURFACE,
        "item_key": body.item_key,
        "position": position,
        "answer": body.answer,
        **({"comparison_omit": omit} if omit is not None else {}),
        "grader": f"user:{uid}",
        "expert": True,
    }


async def export(db: AsyncSession, uid: int | None) -> dict:
    # A read-only request has no account. Never pool multiple owners into one history.
    if uid is None:
        owners = (
            (
                await db.execute(
                    select(User.id)
                    .where(
                        User.access_level == "owner", User.deletion_retry_at.is_(None)
                    )
                    .limit(2)
                )
            )
            .scalars()
            .all()
        )
        if len(owners) != 1:
            raise HTTPException(409, "Expected one active owner.")
        uid = owners[0]
    rows = await _answers(db, f"user:{uid}")
    return {"count": len(rows), "rows": rows, "consistency": consistency(rows)}
