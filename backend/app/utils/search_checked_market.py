"""One checked market can lead an ordinary search. No wording is written here."""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from hashlib import sha256
import logging
import re

from fastapi import Request
from sqlalchemy import String, literal_column, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.models import FuturesMarket

logger = logging.getLogger(__name__)
MAX_CHECKED_CHARS = 256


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
    if lookup is None or len(query) > MAX_CHECKED_CHARS:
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


async def unique_open_market(
    db: AsyncSession, query: str, hit: CheckedMarket
) -> CheckedMarket | None:
    """Veto a wording hit if another open title covers the literal request.

    Check before using even a warm promoted response. A new rival may be
    absent from both the wording file and the ordinary first page.
    """
    if len(query) > MAX_CHECKED_CHARS:
        return None
    from app.utils.search_wording.words import TALK

    # Only alphanumeric tokens enter bound patterns. Dropping conversation
    # words can only add rivals. Keep short qualifiers in the whole-word
    # recheck, but never drive a scan with a sub-trigram fragment.
    words = sorted({w for w in re.findall(r"[^\W_]+", query) if w.lower() not in TALK})
    indexable = [w for w in words if len(w) >= 3]
    if not indexable:
        return None
    # Keep status literal for the open-only trigram index (#10769).
    opened = FuturesMarket.status == literal_column("'open'", String)
    rival = (
        select(FuturesMarket.id)
        .where(
            opened,
            FuturesMarket.id != hit.market_id,
            # Let pg_trgm narrow the scan before checking whole words.
            *(FuturesMarket.name.ilike(f"%{word}%") for word in indexable),
            *(
                FuturesMarket.name.regexp_match(
                    rf"(^|[^[:alnum:]]){word}($|[^[:alnum:]])", flags="i"
                )
                for word in words
            ),
        )
        .correlate(None)
    )
    eligible = select(FuturesMarket.id).where(
        opened,
        FuturesMarket.id == hit.market_id,
        FuturesMarket.name == hit.title,
        ~rival.exists(),
    )
    try:
        savepoint = await db.begin_nested()
        try:
            await db.execute(text("SET LOCAL statement_timeout = 100"))
            return hit if await db.scalar(eligible) is not None else None
        finally:
            # Restore the ordinary route's timeout and recover from a
            # cancelled statement without rolling back the outer transaction.
            await savepoint.rollback()
    except Exception:
        logger.warning("Open market uniqueness check unavailable")
        return None
