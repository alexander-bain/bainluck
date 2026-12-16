"""Helpers for attaching the server-served card snapshot to RankingGrade rows (#14083, 833: B)."""

from __future__ import annotations

import copy
from collections.abc import Mapping
from typing import Any

from app.models.models import RankingGrade


def require_served_card(card: Mapping[str, Any] | None) -> dict[str, Any]:
    """Return a deep copy of the server-served card, or raise ValueError if missing."""
    if not isinstance(card, Mapping) or not card:
        raise ValueError("Cannot save a grade without the served card")
    return copy.deepcopy(dict(card))


def build_ranking_grade(
    *,
    slate_id: str,
    surface: str,
    grader: str,
    expert: bool,
    position: int,
    item_key: str,
    grade: str,
    served_card: Mapping[str, Any] | None,
    note: str | None = None,
    graded_at: Any = None,
) -> RankingGrade:
    """Construct a RankingGrade row that always carries the server-served card."""
    card_copy = require_served_card(served_card)
    kwargs: dict[str, Any] = {
        "slate_id": slate_id,
        "surface": surface,
        "grader": grader,
        "expert": expert,
        "position": position,
        "item_key": item_key,
        "grade": grade,
        "note": note,
        "served_card_json": card_copy,
    }
    if graded_at is not None:
        kwargs["graded_at"] = graded_at
    return RankingGrade(**kwargs)
