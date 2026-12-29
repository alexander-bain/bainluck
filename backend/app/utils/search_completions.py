"""Lightweight, read-only catalog title completions for Search (840: D).

Matches active catalog titles (teams, open futures markets, active/upcoming
events) starting from two characters, with zero LLM/model calls and zero search
log or trending writes per keystroke.
"""

from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Optional, Sequence

from app.utils.team_search_dedupe import school_sport_rank

_SPACE_RE = re.compile(r"\s+")
_WORD_SEP_RE = re.compile(r"[^a-z0-9]+")

_ACTIVE_EVENT_STATUSES = ("scheduled", "live", "in_progress", "completed", "closed")


@dataclass(frozen=True)
class CompletionCandidate:
    """One catalog title candidate for prefix/word-start completion ranking."""

    text: str
    kind: str  # "team" | "futures" | "event"
    sport_key: Optional[str] = None
    team_slug: Optional[str] = None
    event_id: Optional[int] = None
    market_id: Optional[int] = None

    def to_payload(self) -> dict:
        out: dict = {"text": self.text, "type": self.kind}
        if self.sport_key is not None:
            out["sport_key"] = self.sport_key
        if self.team_slug is not None:
            out["team_slug"] = self.team_slug
        if self.event_id is not None:
            out["event_id"] = self.event_id
        if self.market_id is not None:
            out["market_id"] = self.market_id
        return out


def normalize_completion_text(value: str) -> str:
    """Lowercase and collapse runs of punctuation/whitespace for comparisons."""
    cleaned = _WORD_SEP_RE.sub(" ", (value or "").lower())
    return _SPACE_RE.sub(" ", cleaned).strip()


def completion_match_tier(query: str, title: str) -> Optional[int]:
    """Return 0 for full-title prefix, 1 for word-start prefix, or None."""
    q_norm = normalize_completion_text(query)
    t_norm = normalize_completion_text(title)
    if len(q_norm) < 2 or not t_norm:
        return None
    if t_norm.startswith(q_norm):
        return 0
    if f" {q_norm}" in t_norm:
        return 1
    return None


def rank_catalog_completions(
    query: str,
    candidates: Sequence[CompletionCandidate],
    *,
    limit: int = 8,
) -> list[dict]:
    """Filter, rank, and deduplicate catalog title completions for `query`.

    A title is offered once. When several team rows carry it (a school has one row per
    sport), the completion leads to the school's football row, else men's basketball,
    else women's basketball (#14073): it used to lead to whichever row the read returned
    first, which could be the lacrosse row. Rows that are not a college's tie as before,
    and the first one read still wins.
    """
    scored: dict[str, tuple[tuple[int, int, int, str, int], CompletionCandidate]] = {}
    kind_order = {"team": 0, "futures": 1, "event": 2}
    for cand in candidates:
        title = _SPACE_RE.sub(" ", (cand.text or "").strip())
        if not title:
            continue
        tier = completion_match_tier(query, title)
        if tier is None:
            continue
        dedup_key = normalize_completion_text(title)
        if not dedup_key:
            continue
        rank_key = (
            tier,
            kind_order.get(cand.kind, 3),
            len(title),
            title.lower(),
            school_sport_rank(cand.sport_key) if cand.kind == "team" else 0,
        )
        normalized_cand = CompletionCandidate(
            text=title,
            kind=cand.kind,
            sport_key=cand.sport_key,
            team_slug=cand.team_slug,
            event_id=cand.event_id,
            market_id=cand.market_id,
        )
        existing = scored.get(dedup_key)
        if existing is None or rank_key < existing[0]:
            scored[dedup_key] = (rank_key, normalized_cand)

    ordered = sorted(scored.values(), key=lambda pair: pair[0])
    return [pair[1].to_payload() for pair in ordered[: max(0, limit)]]


ACTIVE_COMPLETION_EVENT_STATUSES = _ACTIVE_EVENT_STATUSES
