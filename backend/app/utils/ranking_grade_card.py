"""Helpers for attaching the server-served card snapshot to RankingGrade rows (#14083, 833: B, Call 398)."""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

from app.models.models import RankingGrade


def snapshot_card_or_marker(
    card: Mapping[str, Any] | None,
    *,
    missing_reason: str = "card_unavailable",
    rebuilt_at_answer: bool = False,
) -> dict[str, Any]:
    """Return a JSON-safe copy of the served card, or a missing-snapshot marker (Call 398: never refuse)."""
    if isinstance(card, Mapping) and card:
        try:
            copied = json.loads(json.dumps(dict(card), allow_nan=False))
        except (TypeError, ValueError):
            return {"snapshot": "missing", "reason": "non_json_snapshot"}
        if isinstance(copied, dict):
            if rebuilt_at_answer:
                copied["snapshot"] = "rebuilt_at_answer"
            return copied
    return {"snapshot": "missing", "reason": missing_reason}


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
    missing_reason: str = "card_unavailable",
    rebuilt_at_answer: bool = False,
    note: str | None = None,
    graded_at: Any = None,
) -> RankingGrade:
    """Construct a RankingGrade row carrying the served card or a missing-snapshot marker."""
    card_copy = snapshot_card_or_marker(
        served_card,
        missing_reason=missing_reason,
        rebuilt_at_answer=rebuilt_at_answer,
    )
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
