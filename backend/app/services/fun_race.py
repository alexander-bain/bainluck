"""Blind comparison of two frozen rankings. Only aggregate counts leave this module."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from math import comb
import re

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.models import RankingGrade
from app.utils.fresh_picks import closes
from app.utils.fun_rank import MARGIN, MIN_SUBJECTS, MIN_EVALUATION as MINIMUM
from app.utils.fun_choices import practice_key
from app.utils.fun_label_batch import IDEAS_PREFIX, saved_title_sha256
from app.utils.unified_labeling import DB_TO_TRIAGE_ANSWER, SURFACE_LABEL_TRIAGE

TOP = 20
PREFIX = IDEAS_PREFIX + "daily-"


@dataclass(frozen=True)
class Pick:
    position: int
    title_hash: str
    subject: str | None


@dataclass(frozen=True)
class Race:
    day: date
    frozen_at: datetime
    eligible: dict[str, Pick]
    champion: tuple[str, ...]
    challenger: tuple[str, ...]

    @property
    def batch(self) -> str:
        return PREFIX + self.day.isoformat()

    def __post_init__(self):
        positions = {pick.position for pick in self.eligible.values()}
        if not (
            self.frozen_at.utcoffset() is not None
            and self.frozen_at < closes(self.day.isoformat())
            and MINIMUM <= len(self.eligible) == len(positions) <= 500
            and all(type(p) is int and 1 <= p <= 500 for p in positions)
            and all(practice_key(key) for key in self.eligible)
            and all(
                re.fullmatch("[0-9a-f]{64}", pick.title_hash)
                for pick in self.eligible.values()
            )
            and all(
                len(side) == len(self.eligible) and set(side) == self.eligible.keys()
                for side in (self.champion, self.challenger)
            )
        ):
            raise ValueError("Incomplete or unsafe comparison")


def evidence(a: set[str], b: set[str], great: set[str]) -> bool:
    # Same predeclared one-sided test as tools/exceptional/nightly.py.
    # Shared picks have identical outcomes. Only the differing slots are evidence.
    n = len(a - b)
    hits = len((b - a) & great)
    total = hits + len((a - b) & great)
    tail = sum(comb(n, k) * comb(n, total - k) for k in range(hits, min(n, total) + 1))
    return 20 * tail <= comb(2 * n, total)


def _utc(value: datetime) -> datetime:
    # SQLite drops the timezone from UTC timestamp columns.
    return (
        value.astimezone(timezone.utc)
        if value.tzinfo
        else value.replace(tzinfo=timezone.utc)
    )


async def score(db: AsyncSession, race: Race, *, now: datetime, baseline: bool) -> dict:
    """Score the first valid-time submission per account and market, across roles.

    Never substitute another card for an unanswered leader. A tie on a market
    earns no credit for that metric. A corrupt first submission blocks promotion.
    """
    start = closes((race.day - timedelta(days=1)).isoformat())
    end = closes(race.day.isoformat())
    if now.utcoffset() is None or now < end:
        raise ValueError("Only closed days can be scored")
    g = RankingGrade
    # Filter BEFORE projecting grades or served cards. Never load reserved answers.
    stmt = (
        select(g)
        .where(
            g.surface == SURFACE_LABEL_TRIAGE,
            g.slate_id == race.batch,
            g.item_key.in_(sorted(race.eligible)),
            g.graded_at >= start,
            g.graded_at < end,
        )
        .order_by(g.graded_at, g.id)
    )
    seen = set()
    votes = defaultdict(list)
    invalid = False
    for row in (await db.execute(stmt)).scalars():
        account = row.grader.strip().casefold()
        identity = (account, row.item_key)
        if identity in seen:
            continue
        seen.add(identity)
        pick = race.eligible[row.item_key]
        answer = DB_TO_TRIAGE_ANSWER.get(row.grade)
        if (
            not account
            or not answer
            or _utc(row.graded_at) <= race.frozen_at
            or row.position != pick.position
            or saved_title_sha256(row) != pick.title_hash
        ):
            invalid = True
            continue
        votes[row.item_key].append(answer)

    def majority(choices):
        return {
            k
            for k, answers in votes.items()
            if 2 * sum(v in choices for v in answers) > len(answers)
        }

    great = majority({"great"})
    keep = majority({"great", "keep"})
    a, b = set(race.champion[:TOP]), set(race.challenger[:TOP])

    def totals(top):
        # Absent grading is unknown, never a negative. Withhold incomplete twenties.
        if not top <= votes.keys():
            return None
        subjects = {race.eligible[k].subject for k in top}
        return dict(
            great_20=len(top & great),
            great_or_keep_20=len(top & keep),
            subjects_20=len(
                {
                    s
                    for s in subjects
                    if s and re.fullmatch(r"(?:team|entity):[1-9][0-9]*", s)
                }
            ),
        )

    before, after = totals(a), totals(b)
    if invalid:
        decision = "invalid"
        before = after = None
    elif not before or not after or len(votes) < len(race.eligible):
        decision = "incomplete"
    elif baseline:
        decision = "baseline"
    elif (
        after["great_20"] >= before["great_20"] + MARGIN
        and after["great_or_keep_20"] >= before["great_or_keep_20"]
        and after["subjects_20"] >= max(MIN_SUBJECTS, before["subjects_20"])
        and evidence(a, b, great)
    ):
        decision = "promote"
    else:
        decision = "hold"
    return dict(
        area="fun",
        day=race.day.isoformat(),
        decision=decision,
        graded=len(votes),
        eligible=len(race.eligible),
        champion=before,
        challenger=after,
    )
