"""One checked market can lead an ordinary search. No wording is written here."""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from hashlib import sha256
import logging

from fastapi import Request

from app.models.models import FuturesMarket

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class CheckedMarket:
    market_id: int
    title: str

    @property
    def cache_suffix(self) -> str:
        # A decision must never populate the existing fallback cache.
        digest = sha256(self.title.encode()).hexdigest()
        return f":cu1:{self.market_id}:{digest}"

    def lead(self, rows: list[FuturesMarket]) -> list[FuturesMarket]:
        """Stable move only. Never reintroduce a row removed by a visibility check."""
        for i, row in enumerate(rows):
            if row.id == self.market_id and row.name == self.title:
                if i:
                    return [row, *rows[:i], *rows[i + 1 :]]
                break
        return rows


# The application may supply a read-only, prebuilt in-memory index. It returns
# only checked decisions, never a ranked candidate list or pre-rendered prices.
Lookup = Callable[[str], Sequence[CheckedMarket]]


def checked_market(request: Request, query: str) -> CheckedMarket | None:
    app = getattr(request, "scope", {}).get("app")
    lookup: Lookup | None = getattr(
        getattr(app, "state", None), "checked_market_lookup", None
    )
    if lookup is None or len(query) > 4096:
        return None
    try:
        matches = lookup(query)
        if len(matches) == 1:
            hit = matches[0]
            if (
                isinstance(hit, CheckedMarket)
                and type(hit.market_id) is int
                and 0 < hit.market_id <= 2**31 - 1
                and isinstance(hit.title, str)
                and len(hit.title) <= 300
                and hit.title.strip()
                and "\x00" not in hit.title
            ):
                return hit
    except Exception:
        # Never log a reader's query, including exception text from the index.
        logger.warning("Checked market lookup unavailable")
    return None
