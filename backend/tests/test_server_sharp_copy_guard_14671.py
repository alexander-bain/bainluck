"""#14671 Group 7 guard: no 'sharp' wording in prediction badge names."""

from __future__ import annotations

import re

from app.routes.predictions import BADGES, _compute_badges

_SHARP_RE = re.compile(r"\bsharp\w*\b", re.IGNORECASE)


def test_prediction_badges_replace_sharp_wording():
    for badge_id, name, _emoji, _threshold in BADGES:
        assert not _SHARP_RE.search(name), f"{badge_id}: {name}"
        if badge_id == "accuracy_75":
            assert name == "On Target"

    earned = _compute_badges(total=100, correct=80, best_streak=10)
    by_id = {b["id"]: b["name"] for b in earned}
    assert by_id["accuracy_75"] == "On Target"
    for badge in earned:
        assert not _SHARP_RE.search(badge["name"]), badge
