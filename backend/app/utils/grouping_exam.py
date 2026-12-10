"""Freeze a grouping and its single-member comparison from three selector runs."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Sequence

if TYPE_CHECKING:
    from app.utils.container_nfl_leaders import WeekGameProps
    from app.utils.container_nfl_leaders_cache import WeekLeaders

EXAM_CARD_LIMIT = 20
REPLAY_COUNT = 3


@dataclass(frozen=True)
class ExamCard:
    key: str
    members: tuple[str, ...]
    card: dict[str, Any]
    single: dict[str, Any]


def members_reproduce(runs: Sequence[tuple[str | int, ...] | None]) -> bool:
    """A missing run is different from a run that selected no members."""
    return (
        len(runs) == REPLAY_COUNT
        and runs[0] is not None
        and all(members == runs[0] for members in runs[1:])
    )


def freeze_exam_cards(runs: Sequence[Sequence[ExamCard]]) -> list[dict[str, Any]]:
    """Keep the first run's pairs and record whether they replay in the same order."""
    if len(runs) != REPLAY_COUNT:
        raise ValueError(f"A grouping exam needs {REPLAY_COUNT} selector runs")
    members_by_run = [{card.key: card.members for card in run} for run in runs]
    return [
        {
            "id": card.key,
            "members": list(card.members),
            "proposed_card": deepcopy(card.card),
            "best_single": deepcopy(card.single),
            "reproduces": members_reproduce(
                [members.get(card.key) for members in members_by_run]
            ),
        }
        for card in runs[0][:EXAM_CARD_LIMIT]
    ]


def _week_exam_cards(week_slug: str, leaders: WeekLeaders) -> list[ExamCard]:
    cards = []
    for section in leaders.sections:
        rows = section["visual_block"]["items"]
        first = rows[0]
        cards.append(
            ExamCard(
                key=f"{week_slug}/{section['class']}",
                members=tuple(f"{r['event_id']}/{r['player_key']}" for r in rows),
                card=section,
                single={
                    "title": section["title"],
                    "name": first["name"],
                    "team": first["team"],
                    "event_id": first["event_id"],
                    "probability": first["probability"],
                    "rendered_percent": first["rendered_percent"],
                },
            )
        )
    return cards


def freeze_week_leader_cases(
    week_slug: str,
    game_ids: set[int],
    games: dict[int, WeekGameProps],
    *,
    now: float,
) -> tuple[WeekLeaders, list[dict[str, Any]]]:
    """Shared replay for saved game replies and the nightly exam."""
    from app.utils.container_nfl_leaders import build_week_leaders

    runs = [build_week_leaders(game_ids, games, now=now) for _ in range(REPLAY_COUNT)]
    return runs[0], freeze_exam_cards(
        [_week_exam_cards(week_slug, run) for run in runs]
    )
