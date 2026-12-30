"""What people picked, split by who they are: Alex, friends and family, everyone (#16556, 3A).

The three views read the same saved picks and differ only in whose they count, so
they can be compared and add up. Only pairs of public markets are counted. The
owner's private sets have other cards in them, and their titles stay out of here.

A pick made before picks said whose they were counts as Alex's only when the account
that made it is the owner's. Every admin was marked an expert then, so that mark alone
proves nothing. A pick nobody can place is still counted, in Everyone.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Collection, Iterable, Mapping
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.models import RankingGrade, User
from app.routes.admin_utils import effective_access_level
from app.services.taste_arena_service import TASTE_ARENA_SURFACE
from app.utils.fun_flag import _parse_real_arena_market_id

VIEWS = (("owner", "Alex"), ("friends", "Friends and family"), ("everyone", "Everyone"))

#: The newest picks that are read. ``cut`` in the answer says when there were more.
MAX_ROWS = 20_000
TOP = 8
#: A card seen by one person says little about the card.
MIN_SHOWN = 2
#: The largest number an account can have. When an account is erased its picks get a
#: larger one (``routes/auth.py``), which PostgreSQL refuses even to look for.
LAST_ACCOUNT = 2**31 - 1

_FIELDS = (
    "user_id",
    "audience",
    "verdict",
    "arm",
    "deck_mode",
    "card_a_id",
    "card_b_id",
    "card_a_title",
    "card_b_title",
    "surprise_a",
    "surprise_b",
)

Pick = dict[str, Any]


async def load_picks(db: AsyncSession) -> list[Pick]:
    saved = RankingGrade.served_card_json
    rows = (
        await db.execute(
            select(
                RankingGrade.expert,
                RankingGrade.graded_at,
                *(saved[f].astext for f in _FIELDS),
            )
            .where(RankingGrade.surface == TASTE_ARENA_SURFACE)
            .order_by(RankingGrade.graded_at.desc())
            .limit(MAX_ROWS + 1)
        )
    ).all()
    return [
        {
            "expert": expert,
            "graded_at": graded_at,
            **dict(zip(_FIELDS, fields, strict=True)),
        }
        for expert, graded_at, *fields in rows
    ]


async def load_owners(db: AsyncSession, picks: Iterable[Pick]) -> set[str]:
    """Which of the accounts behind the older picks are the owner's."""
    numbers = {
        int(pick["user_id"])
        for pick in picks
        if not pick["audience"] and str(pick["user_id"] or "").isdecimal()
    }
    asked = {number for number in numbers if number <= LAST_ACCOUNT}
    if not asked:
        return set()
    users = (await db.execute(select(User).where(User.id.in_(asked)))).scalars().all()
    return {str(user.id) for user in users if effective_access_level(user) == "owner"}


def whose(pick: Pick, owners: Collection[str]) -> str | None:
    """``owner``, ``friends`` or ``helpers``, or None when that is not known."""
    if pick["audience"]:
        return str(pick["audience"])
    return "owner" if pick["expert"] and pick["user_id"] in owners else None


def _fun_points(verdict: str | None) -> tuple[int, int]:
    """Whether each card was called fun: the pick itself, or Both."""
    return {
        "a_better": (1, 0),
        "b_better": (0, 1),
        "both_great": (1, 1),
    }.get(str(verdict), (0, 0))


def _view(picks: Iterable[Pick], since: datetime) -> dict[str, Any]:
    picks = list(picks)
    verdicts = Counter(str(pick["verdict"]) for pick in picks)
    arms: dict[str, Counter[str]] = defaultdict(Counter)
    shown: Counter[int] = Counter()
    fun: Counter[int] = Counter()
    titles: dict[int, str] = {}
    right = guessed = 0
    for pick in picks:
        if pick["arm"]:
            arms[pick["arm"]]["pairs"] += 1
            arms[pick["arm"]]["neither"] += pick["verdict"] == "both_dull"
            # Only rounds score a guess as right or wrong. The older pages take a number.
            for side in ("a", "b"):
                guessed += 1
                right += pick[f"surprise_{side}"] == "0"
        for side, point in zip(("a", "b"), _fun_points(pick["verdict"]), strict=True):
            card = int(pick[f"card_{side}_id"])
            shown[card] += 1
            fun[card] += point
            titles.setdefault(card, str(pick[f"card_{side}_title"] or ""))

    def share(card: int) -> float:
        # One make-believe yes and no each, so 2 of 2 does not beat 9 of 10.
        return (fun[card] + 1) / (shown[card] + 2)

    ranked = sorted(
        (card for card in shown if shown[card] >= MIN_SHOWN),
        key=lambda card: (share(card), shown[card], card),
        reverse=True,
    )

    def lines(cards: Iterable[int]) -> list[dict[str, Any]]:
        return [
            {
                "market_id": card,
                "title": titles[card],
                "fun": fun[card],
                "shown": shown[card],
            }
            for card in cards
        ]

    best = [card for card in ranked if share(card) > 0.5][:TOP]
    worst = [card for card in reversed(ranked) if share(card) < 0.5][:TOP]
    return {
        "people": len({pick["user_id"] for pick in picks if pick["user_id"]}),
        "pairs": len(picks),
        "pairs_last_7_days": sum(pick["graded_at"] >= since for pick in picks),
        "one_was_more_fun": verdicts["a_better"] + verdicts["b_better"],
        "both": verdicts["both_great"],
        "neither": verdicts["both_dull"],
        "guesses": guessed,
        "right": right,
        "arms": [{"arm": arm, **dict(count)} for arm, count in sorted(arms.items())],
        "most_fun": lines(best),
        "least_fun": lines(worst),
    }


def results(
    picks: Iterable[Mapping[str, Any]],
    *,
    owners: Collection[str] = (),
    now: datetime | None = None,
) -> dict[str, Any]:
    rows = [dict(pick) for pick in picks]
    cut = len(rows) > MAX_ROWS
    rows = rows[:MAX_ROWS]
    public = [
        pick
        for pick in rows
        if _parse_real_arena_market_id(pick["card_a_id"]) is not None
        and _parse_real_arena_market_id(pick["card_b_id"]) is not None
    ]
    since = (now or datetime.now(UTC)) - timedelta(days=7)
    return {
        "views": [
            {
                "id": view,
                "label": label,
                **_view(
                    (
                        pick
                        for pick in public
                        if view == "everyone" or whose(pick, owners) == view
                    ),
                    since,
                ),
            }
            for view, label in VIEWS
        ],
        "private_pairs_left_out": len(rows) - len(public),
        "cut": cut,
    }


async def load_results(db: AsyncSession) -> dict[str, Any]:
    picks = await load_picks(db)
    return results(picks, owners=await load_owners(db, picks))
