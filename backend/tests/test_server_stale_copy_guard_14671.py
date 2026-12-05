"""#14671 Group 8 guard: no 'stale'/'staleness' wording in WIN_PROB_SOURCES copy."""

from __future__ import annotations

import re

from app.config.win_prob_sources import WIN_PROB_SOURCES

_STALE_RE = re.compile(r"\bstale\w*\b", re.IGNORECASE)
_READER_FIELDS = ("display_name", "description", "methodology", "attribution_name")


def test_win_prob_sources_have_no_stale_wording():
    for source_key, meta in WIN_PROB_SOURCES.items():
        for field in _READER_FIELDS:
            val = meta.get(field)
            if isinstance(val, str):
                assert not _STALE_RE.search(val), f"{source_key}.{field}: {val}"

    assert "never expires" in WIN_PROB_SOURCES["final_result"]["methodology"]
