"""Cached, bounded TMDB film poster lookup for film cards (#15079, #15083).

PILLAR: FORMATTING · SHIP: a film card shows the films' real posters.

Zero network calls at request time: resolves exact normalized ``(title, year)``
matches against the repo's vetted local registers
(``verified_discover_art.json`` and ``paired_metric_register.json``). Ambiguous
(two distinct candidates) or uncertain/mismatched titles return ``None`` rather
than risking a near-miss poster.
"""

from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import dataclass
from datetime import date, datetime
from functools import lru_cache
from pathlib import Path
from typing import Any, Mapping, Sequence
from urllib.parse import urlparse

_DATA_DIR = Path(__file__).resolve().parents[2] / "data"
_VERIFIED_ART_PATH = _DATA_DIR / "discover" / "verified_discover_art.json"
_PAIRED_REGISTER_PATH = _DATA_DIR / "groupings" / "paired_metric_register.json"

_YEAR_RE = re.compile(r"(?<!\d)((?:19|20)\d{2})(?!\d)")
_TRAILING_YEAR_RE = re.compile(r"\s*\(((?:19|20)\d{2})\)\s*$")
_ENTITY_KEY_YEAR_RE = re.compile(r"-((?:19|20)\d{2})$")
_VERIFIED_SUBJECT_YEAR_RE = re.compile(
    r"\(((?:19|20)\d{2})(?:\s+film)?\)", re.IGNORECASE
)

_FILM_MARKET_RE = re.compile(
    r"\b(movie|movies|film|films|box\s+office|highest[\s-]+grossing|"
    r"best\s+picture|best\s+animated\s+feature|best\s+international\s+feature|"
    r"rotten\s+tomatoes|opening\s+weekend)\b",
    re.IGNORECASE,
)
_PERSON_AWARD_RE = re.compile(
    r"\b(best\s+(?:actor|actress|director|supporting\s+actor|supporting\s+actress)|"
    r"lead\s+(?:actor|actress))\b",
    re.IGNORECASE,
)


_MIN_WORDS_WITHOUT_PREFIX = 4


@dataclass(frozen=True)
class FilmPosterCandidate:
    url: str
    year: int | None
    detail: str


def _fold_film_title(text: str | None) -> str:
    if not text:
        return ""
    decomposed = unicodedata.normalize("NFKD", str(text))
    ascii_only = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    lowered = ascii_only.lower().replace("&", " and ")
    cleaned = re.sub(r"[^a-z0-9\s]", " ", lowered)
    return re.sub(r"\s+", " ", cleaned).strip()


def _extract_year(value: Any) -> int | None:
    if isinstance(value, (datetime, date)):
        return int(value.year)
    if value is None:
        return None
    m = _YEAR_RE.search(str(value))
    if not m:
        return None
    return int(m.group(1))


def _strip_trailing_year(title: str) -> tuple[str, int | None]:
    stripped = str(title or "").strip()
    m = _TRAILING_YEAR_RE.search(stripped)
    if not m:
        return stripped, None
    return stripped[: m.start()].strip(), int(m.group(1))


#: The picture sizes TMDB makes for upright posters only. `w780` is also its size for
#: wide stills, so that address cannot promise an upright picture: the film card drew one
#: 780 by 439 still as a cropped strip beside real posters (#15166).
_UPRIGHT_POSTER_SIZES = frozenset({"w92", "w154", "w185", "w342", "w500"})


def _is_tmdb_poster_url(url: Any) -> bool:
    if not isinstance(url, str):
        return False
    parsed = urlparse(url.strip())
    if parsed.scheme != "https" or (parsed.hostname or "").lower() != "image.tmdb.org":
        return False
    folder = parsed.path.split("/")  # /t/p/<size>/<file>
    return len(folder) == 5 and folder[3].lower() in _UPRIGHT_POSTER_SIZES


def _add_candidate(
    buckets: dict[str, dict[str, FilmPosterCandidate]],
    alias: str,
    candidate: FilmPosterCandidate,
) -> None:
    key = _fold_film_title(alias)
    if not key:
        return
    by_url = buckets.setdefault(key, {})
    existing = by_url.get(candidate.url)
    if existing is None or (existing.year is None and candidate.year is not None):
        by_url[candidate.url] = candidate


@lru_cache(maxsize=1)
def _load_film_poster_index() -> dict[str, tuple[FilmPosterCandidate, ...]]:
    buckets: dict[str, dict[str, FilmPosterCandidate]] = {}

    if _VERIFIED_ART_PATH.exists():
        try:
            va = json.loads(_VERIFIED_ART_PATH.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            va = {}
        for entry in va.get("entries") or ():
            if not isinstance(entry, Mapping):
                continue
            if str(entry.get("kind") or "").strip().lower() != "film":
                continue
            url = str(entry.get("url") or "").strip()
            if not _is_tmdb_poster_url(url):
                continue
            verified_subject = str(entry.get("verified_subject") or "").strip()
            entity_key = str(entry.get("entity_key") or "").strip()
            year: int | None = None
            ek_match = _ENTITY_KEY_YEAR_RE.search(entity_key)
            if ek_match:
                year = int(ek_match.group(1))
            else:
                vs_match = _VERIFIED_SUBJECT_YEAR_RE.search(verified_subject)
                if vs_match:
                    year = int(vs_match.group(1))
            cand = FilmPosterCandidate(
                url=url,
                year=year,
                detail=str(year) if year is not None else "",
            )
            for alias in entry.get("aliases") or ():
                if isinstance(alias, str) and alias.strip():
                    _add_candidate(buckets, alias, cand)

    if _PAIRED_REGISTER_PATH.exists():
        try:
            pm = json.loads(_PAIRED_REGISTER_PATH.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pm = {}
        for pset in (pm.get("sets") or {}).values():
            if not isinstance(pset, Mapping):
                continue
            for entry in pset.get("entries") or ():
                if not isinstance(entry, Mapping):
                    continue
                art = entry.get("art")
                if not isinstance(art, Mapping):
                    continue
                if str(art.get("kind") or "").strip().lower() != "tmdb_poster":
                    continue
                if art.get("adult") is True:
                    continue
                genres = {
                    int(g)
                    for g in (art.get("genre_ids") or ())
                    if isinstance(g, int) or (isinstance(g, str) and g.isdigit())
                }
                if 27 in genres or {99, 80}.issubset(genres):
                    continue
                url = str(art.get("url") or "").strip()
                if not _is_tmdb_poster_url(url):
                    continue
                subject = str(entry.get("subject") or "").strip()
                if not subject:
                    continue
                subject_key = str(entry.get("subject_key") or "").strip()
                sk_match = _ENTITY_KEY_YEAR_RE.search(subject_key)
                year = int(sk_match.group(1)) if sk_match else None
                cand = FilmPosterCandidate(
                    url=url,
                    year=year,
                    detail=str(year) if year is not None else "",
                )
                _add_candidate(buckets, subject, cand)

    return {key: tuple(by_url.values()) for key, by_url in buckets.items()}


def lookup_award_poster_art(title: str, *, film_year: int) -> dict[str, str] | None:
    """Only a full registered title and a uniquely dated, upright poster.

    Award subjects have no explicit film year. Never shorten titles here.
    A translated alias can inherit the date of the exact same poster file.
    """
    index = _load_film_poster_index()
    # The general film lookup can discard punctuation and non-Latin words.
    # A ceremony alone is too weak to disambiguate a shortened name.
    matches = index.get(" ".join(title.lower().split()), ())
    if len(matches) != 1:
        return None
    url = matches[0].url
    years = {
        candidate.year
        for entries in index.values()
        for candidate in entries
        if candidate.url == url and candidate.year is not None
    }
    if years != {film_year}:
        return None
    return {"kind": "tmdb_poster", "url": url, "detail": str(film_year)}


def lookup_film_poster_art(
    title: str | None,
    *,
    year: int | None = None,
    index: Mapping[str, Sequence[FilmPosterCandidate]] | None = None,
) -> dict[str, Any] | None:
    """Return a vetted ``tmdb_poster`` ``art`` dict for ``title`` or ``None``.

    Rejects unmatched, year-mismatched, or ambiguous (2+ candidate) titles.
    """
    if not title or not isinstance(title, str):
        return None
    clean_title, inline_year = _strip_trailing_year(title)
    effective_year = year if year is not None else inline_year
    folded_key = _fold_film_title(clean_title)
    if not folded_key:
        return None

    active_index = index if index is not None else _load_film_poster_index()
    candidates = tuple(active_index.get(folded_key, ()))
    if not candidates:
        # #15166: a market's row may put the franchise first ("Star Saga: The Long Road
        # Home") where the list has the film's own title. Only a title of four words or
        # more is looked up without its prefix, so a short common one ("The Debut") never
        # borrows another film's poster.
        _prefix, colon, own_title = clean_title.partition(":")
        own_key = _fold_film_title(own_title) if colon else ""
        if len(own_key.split()) >= _MIN_WORDS_WITHOUT_PREFIX:
            candidates = tuple(active_index.get(own_key, ()))
    if not candidates:
        return None

    if effective_year is not None:
        filtered = [c for c in candidates if c.year is None or c.year == effective_year]
        if not filtered:
            return None
        exact_year = [c for c in filtered if c.year == effective_year]
        remaining = exact_year if exact_year else filtered
    else:
        remaining = list(candidates)

    # Deduplicate by URL in case a caller passes an unmerged custom index.
    unique_by_url: dict[str, FilmPosterCandidate] = {}
    for cand in remaining:
        if cand.url not in unique_by_url:
            unique_by_url[cand.url] = cand
    if len(unique_by_url) != 1:
        return None

    match = next(iter(unique_by_url.values()))
    resolved_year = match.year if match.year is not None else effective_year
    return {
        "url": match.url,
        "kind": "tmdb_poster",
        "detail": str(resolved_year) if resolved_year is not None else "",
    }


def is_film_distribution_market(
    market_name: str | None,
    category: str | None = None,
) -> bool:
    """Return True when a distribution market's outcomes represent films."""
    _ = category
    if not market_name or not isinstance(market_name, str):
        return False
    if _PERSON_AWARD_RE.search(market_name):
        return False
    return bool(_FILM_MARKET_RE.search(market_name))
