"""Guard tests for #12538 / Rulings 488 and 489: A on backend prop labels.

The backend keeps `graded_result` values `"hit"` and `"miss"` as machine data,
but user-facing `graded_label` strings never print the gambling words `"hit"`
or `"miss"` — they use `"Happened"` and `"Did not happen"`.
"""

from __future__ import annotations

import re

from app.routes.events import _build_props_script

_BANNED_WORD_RE = re.compile(r"\b(?:hit|miss|hits|misses|missed)\b", re.IGNORECASE)


def test_graded_label_uses_happened_and_did_not_happen_without_hit_or_miss():
    props = [
        {
            "market_name": "CIN vs NO: Chris Olave Receiving Yards",
            "outcome_name": "Chris Olave: 40+",
            "over_probability": 0.99,
            "pregame_mark": 0.62,
            "hit": True,
            "actual": 47,
        },
        {
            "market_name": "CIN vs NO: Chris Olave Receiving Yards",
            "outcome_name": "Chris Olave: 50+",
            "over_probability": 0.01,
            "pregame_mark": 0.48,
            "hit": False,
            "actual": 47,
        },
    ]

    script = _build_props_script(props)
    assert len(script) == 2

    won, lost = script[0], script[1]
    assert won["graded_result"] == "hit"
    assert won["graded_label"] == "47 — Happened"
    assert lost["graded_result"] == "miss"
    assert lost["graded_label"] == "47 — Did not happen"

    for row in script:
        assert not _BANNED_WORD_RE.search(row["graded_label"] or ""), row
