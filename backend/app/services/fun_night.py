"""860. Freeze the two inbox rankings before display and replay closed days.

Only the existing ranking slate columns are used. No scores or votes are copied
into a slate. No grading path trains a model or calls a model service.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timedelta
from hashlib import sha256
import json

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.models import (
    FuturesMarket,
    RankingGrade as Grade,
    RankingSlateSnapshot as Slate,
)
from app.services import fun_race
from app.utils import (
    daily_label_set,
    fresh_picks as picks,
    fun_label_batch as fun,
    fun_rank,
)
from app.utils.discover_llm_view import get_cu_v2_profile
from app.utils.fun_choices import practice_key
from app.utils.unified_labeling import SURFACE_LABEL_TRIAGE, get_mixed_batch_items

SURFACES = ("inbox_rank_a_860", "inbox_rank_b_860")
# Both versions rank for breadth. The baseline method cannot earn promotion.
# Its version is part of the existing seal and travels with each retained pair.
BASELINE = "baseline-breadth1"


def _start(day: date) -> datetime:
    return picks.closes((day - timedelta(days=1)).isoformat())


async def _history(db: AsyncSession, until: date) -> list:
    """First answer per account, never projecting the sealed portion."""
    scope = (
        Grade.surface == SURFACE_LABEL_TRIAGE,
        Grade.graded_at < _start(until),
        or_(
            Grade.slate_id.in_((fun.FUN_SINGLES, fun.FUN_ROUND_TWO, fun.FUN_BASELINE)),
            Grade.slate_id.startswith(fun.IDEAS_PREFIX),
            Grade.slate_id.startswith(fun.FRESH_PREFIX),
        ),
    )
    keys = (await db.execute(select(Grade.item_key).where(*scope).distinct())).scalars()
    allowed = [k for k in keys if practice_key(k)]
    if not allowed:
        return []
    stmt = (
        select(Grade)
        .where(*scope, Grade.item_key.in_(allowed))
        .order_by(Grade.graded_at, Grade.id)
    )
    return list((await db.execute(stmt)).scalars())


def order(rows, version: str, candidates: list[dict]) -> list[str]:
    """Learn from strictly earlier days. Version fixes both method and cutoff."""
    method, stamp = version.split("@")
    cutoff = _start(date.fromisoformat(stamp))
    if method not in ("title1", "breadth1", BASELINE):
        raise picks.Incomplete
    train = {}
    votes = defaultdict(dict)
    for row in rows:
        if fun_race._utc(row.graded_at) >= cutoff or not fun.saved_title_sha256(row):
            continue
        key = row.item_key
        title = row.served_card_json["card"]["title"]
        if key not in train:
            train[key] = fun_rank.Market(key, title, "", {})
        if title == train[key].title:
            votes[key].setdefault(row.grader.strip().casefold(), row.grade)
    if len(train) < fun_race.MINIMUM:
        raise picks.Incomplete
    grades = {
        k: "great" if 2 * sum(a == "great" for a in v.values()) > len(v) else "dull"
        for k, v in votes.items()
    }
    model = fun_rank.fit(train, grades, variant="text")
    targets = [
        fun_rank.Market(c["item_key"], c["title"], "", {})
        for c in candidates
        if practice_key(c["item_key"])
    ]
    ranked = model.order(targets)
    if method == "title1":
        return ranked
    # The challenger learns from newer votes and gives a first slot to each
    # grounded subject before repeats. Unknowns cannot buy variety credit.
    subjects = {c["item_key"]: c["entities"] for c in candidates}
    first, rest, seen = [], [], set()
    for key in ranked:
        ids = subjects[key]
        if ids and ids[0] not in seen:
            first.append(key)
            seen.add(ids[0])
        else:
            rest.append(key)
    return first + rest


def _key(entry):
    return fun.fun_item_key(entry[:2])


def _blind(day, entries, orders):
    spec = picks.build_spec(day, entries)
    spec["batch_id"] = fun_race.PREFIX + day
    leaders = {k for side in orders for k in side[: fun_race.TOP]}
    items = spec["real_items"]
    # Stable shuffle already applied by build_spec. Leave reserved positions
    # untouched and put the union first within the remaining positions.
    active = iter(
        sorted(
            (i for i in items if practice_key(i["item_key"])),
            key=lambda i: i["item_key"] not in leaders,
        )
    )
    spec["real_items"] = [
        next(active) if practice_key(i["item_key"]) else i for i in items
    ]
    served = get_mixed_batch_items(spec["batch_id"], spec_override=spec)
    if len(served) != len(entries):
        raise picks.Incomplete
    return spec, [item["item_key"] for item in served]


def _seal(day, versions, candidates, orders, frozen_at):
    raw = json.dumps(
        [day, versions, candidates, orders, frozen_at.isoformat()],
        sort_keys=True,
        separators=(",", ":"),
    )
    return sha256(raw.encode()).hexdigest()


async def freeze(db, day, now, entries, incumbent, *, baseline):
    """Append exactly one pair. The deterministic primary keys fence retries."""
    history = await _history(db, day)
    prior = {row.item_key for row in history}
    titles = {
        fun_rank.normalized(row.served_card_json["card"]["title"])
        for row in history
        if fun.saved_title_sha256(row)
    }
    if prior.intersection(map(_key, entries)) or len(
        titles.union(fun_rank.normalized(e[3]) for e in entries)
    ) != len(titles) + len(entries):
        raise picks.Incomplete
    stmt = select(
        FuturesMarket.id,
        FuturesMarket.market_metadata,
        FuturesMarket.llm_sport_category,
    ).where(FuturesMarket.id.in_([entry[2] for entry in entries]))
    profiles = {
        mid: (
            get_cu_v2_profile(data) or {},
            daily_label_set.normalize_label_category(topic),
        )
        for mid, data, topic in (await db.execute(stmt)).all()
    }
    candidates = []
    for entry in sorted(entries):
        _, _, mid, title = entry
        profile, category = profiles[mid]
        ref = profile.get("subject_ref")
        ids = (
            [ref]
            if profile.get("subject_resolved") is True and isinstance(ref, str)
            else []
        )
        candidates.append(
            dict(
                item_key=_key(entry),
                item_id=str(mid),
                title=title,
                entities=ids,
                category=category,
            )
        )
    method = BASELINE if baseline else "breadth1"
    versions = [incumbent or "title1@" + day.isoformat(), f"{method}@{day.isoformat()}"]
    orders = [order(history, v, candidates) for v in versions]
    _, served = _blind(day.isoformat(), entries, orders)
    pin = _seal(day.isoformat(), versions, candidates, orders, now)
    for surface, version, ranking in zip(SURFACES, versions, orders, strict=True):
        # Only practice IDs have a rank. The candidates hold the full blind set.
        db.add(
            Slate(
                id=surface + ":" + day.isoformat(),
                surface=surface,
                slate_id=pin,
                captured_at=now,
                ranker_version=version,
                served_order=ranking,
                candidates=candidates,
                summary=dict(
                    candidate_count=len(candidates), served_count=len(ranking)
                ),
            )
        )
    await db.commit()
    return len(served)


def restore(pair):
    if len(pair) != 2:
        raise picks.Incomplete
    a, b = pair
    start = fun_race._utc(a.captured_at)
    day = daily_label_set.today_daily_date_str(start)
    versions = [a.ranker_version, b.ranker_version]
    orders = [a.served_order, b.served_order]
    if (
        tuple(s.surface for s in pair) != SURFACES
        or a.captured_at != b.captured_at
        or a.candidates != b.candidates
        or a.slate_id != b.slate_id
        or a.slate_id != _seal(day, versions, a.candidates, orders, start)
        or any(s.id != s.surface + ":" + day for s in pair)
    ):
        raise picks.Incomplete
    data = {c["item_key"]: c for c in a.candidates}
    entries = [
        (*key.split(":", 2)[1:], int(c["item_id"]), c["title"])
        for key, c in data.items()
    ]
    if len(data) != len(a.candidates):
        raise picks.Incomplete
    picks.identities([list(e[:3]) for e in entries])
    spec, served = _blind(day, entries, orders)
    eligible = {
        k: fun_race.Pick(
            i,
            fun_rank.fingerprint(data[k]["title"]),
            next(iter(data[k]["entities"]), None),
        )
        for i, k in enumerate(served, 1)
        if practice_key(k)
    }
    trial = fun_race.Race(
        date.fromisoformat(day), start, eligible, tuple(orders[0]), tuple(orders[1])
    )
    return spec, trial, entries


async def _pair(db, day):
    stmt = (
        select(Slate)
        .where(Slate.id.in_([s + ":" + day for s in SURFACES]))
        .order_by(Slate.surface)
    )
    return list((await db.execute(stmt)).scalars())


async def blind_spec(db, day, allowed=None):
    if not list((picks.DIRECTORY / "screened").glob(f"{day}-*.json")):
        return None
    pair = await _pair(db, day)
    if not pair:
        return None
    # Never renumber a partial set. Only deal to accounts allowed the whole set.
    if allowed and any(c.get("category") not in allowed for c in pair[0].candidates):
        return None
    spec, _, frozen = restore(pair)
    entries = await picks.verified_entries(db, day, picks.DIRECTORY / "screened")
    if not entries or sorted(entries) != sorted(frozen):
        raise picks.Incomplete
    return spec


async def timeline(db: AsyncSession, now: datetime):
    """Reproduce the published comparisons and the incumbent for the next night."""
    reports, incumbent, _ = await _replay(db, now)
    return reports, incumbent


async def _replay(db: AsyncSession, now: datetime):
    today = date.fromisoformat(daily_label_set.today_daily_date_str(now))
    stmt = (
        select(Slate)
        .where(Slate.surface.in_(SURFACES), Slate.captured_at < _start(today))
        .order_by(Slate.captured_at, Slate.surface)
    )
    days = defaultdict(list)
    for row in (await db.execute(stmt)).scalars():
        days[
            daily_label_set.today_daily_date_str(fun_race._utc(row.captured_at))
        ].append(row)
    incumbent = None
    needs_baseline = True
    results = []
    for day, pair in days.items():
        _, trial, _ = restore(pair)
        # A rolling retention boundary can leave a real contest first. Read
        # its sealed method, then verify the chain for every subsequent day.
        method = pair[1].ranker_version
        baseline = method == f"{BASELINE}@{day}"
        if not baseline and method != f"breadth1@{day}":
            raise picks.Incomplete
        if incumbent and (
            pair[0].ranker_version != incumbent or baseline != needs_baseline
        ):
            raise picks.Incomplete
        report = await fun_race.score(db, trial, now=now, baseline=baseline)
        needs_baseline = baseline and report["decision"] != "baseline"
        incumbent = pair[int(report["decision"] == "promote")].ranker_version
        results.append(report)
    return results[-7:][::-1], incumbent, needs_baseline


async def nightly(db: AsyncSession, now: datetime):
    day = date.fromisoformat(daily_label_set.today_daily_date_str(now))
    results, incumbent, baseline = await _replay(db, now)
    latest = results[0] if results else None
    if existing := await _pair(db, day.isoformat()):
        restore(existing)
        return dict(status="already_frozen", latest=latest)
    entries = await picks.verified_entries(
        db, day.isoformat(), picks.DIRECTORY / "screened"
    )
    if not entries:
        return dict(status="no_screened_pool", latest=latest)
    if list(picks.DIRECTORY.glob(f"{day.isoformat()}-*.json")):
        raise picks.Incomplete
    count = await freeze(db, day, now, entries, incumbent, baseline=baseline)
    return dict(status="frozen", offered=count, latest=latest)
