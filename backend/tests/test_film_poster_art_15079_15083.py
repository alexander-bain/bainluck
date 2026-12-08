"""Guards for server film poster lookup and card attachment (#15079, #15083)."""

from __future__ import annotations

import pytest

from app.utils.discover_card_archetypes import classify_discover_card_archetype
from app.utils.field_leaders import (
    _CoherentFieldMember,
    _NormalizedBucket,
    _build_box_office_card_payload,
)
from app.utils.film_poster_art import FilmPosterCandidate, lookup_film_poster_art


def _sample_box_office_member(
    *,
    market_id: int = 1455501,
    subject: str = "Spider-Man: Brand New Day",
    name: str | None = None,
    resolution_date: str | None = "2026-07-31T23:59:00Z",
) -> _CoherentFieldMember:
    buckets = (
        _NormalizedBucket(
            outcome_id=1,
            label="$120M-$140M",
            probability=0.55,
            raw_probability=0.55,
            rendered_percent=55,
            observed_at="2026-07-30T12:00:00Z",
        ),
        _NormalizedBucket(
            outcome_id=2,
            label="Under $120M",
            probability=0.45,
            raw_probability=0.45,
            rendered_percent=45,
            observed_at="2026-07-30T12:00:00Z",
        ),
    )
    return _CoherentFieldMember(
        market_id=market_id,
        source="kalshi",
        category="entertainment",
        name=name or f'"{subject}" Opening Weekend Domestic Box Office?',
        subject=subject,
        release_key=subject.lower(),
        release_at=None,
        resolution_date=resolution_date,
        leader=buckets[0],
        buckets=buckets,
        prices_scaled=False,
        raw_market={"id": market_id, "source": "kalshi"},
    )


def test_box_office_card_emits_tmdb_poster_art_on_sure_match():
    member = _sample_box_office_member(
        subject="Spider-Man: Brand New Day",
        resolution_date="2026-07-31T23:59:00Z",
    )
    payload = _build_box_office_card_payload(member)

    assert payload["film_title"] == "Spider-Man: Brand New Day"
    assert payload["art"] == {
        "url": "https://image.tmdb.org/t/p/w342/bjiS5ipwxb9JFy3XRRN4OAilSeX.jpg",
        "kind": "tmdb_poster",
        "detail": "2026",
    }


def test_box_office_card_omits_art_and_still_builds_when_unmatched():
    member = _sample_box_office_member(
        market_id=1455502,
        subject="Hoppers",
        resolution_date="2026-03-06T23:59:00Z",
    )
    payload = _build_box_office_card_payload(member)

    assert payload["film_title"] == "Hoppers"
    assert "art" not in payload
    assert payload["most_likely_percent"] == 55


def test_year_mismatch_refuses_near_miss_poster():
    # Register carries Obsession (2026); 1976 release must not attach the 2026 poster.
    assert lookup_film_poster_art("Obsession", year=1976) is None
    assert lookup_film_poster_art("Obsession (1976)") is None

    matched = lookup_film_poster_art("Obsession", year=2026)
    assert matched == {
        "url": "https://image.tmdb.org/t/p/w342/bRwnj8WEKBCvmfeUNOukJPwB43K.jpg",
        "kind": "tmdb_poster",
        "detail": "2026",
    }


def test_ambiguous_two_candidate_title_returns_none():
    custom_index = {
        "dune": (
            FilmPosterCandidate(
                url="https://image.tmdb.org/t/p/w342/first.jpg",
                year=1984,
                detail="1984",
            ),
            FilmPosterCandidate(
                url="https://image.tmdb.org/t/p/w342/second.jpg",
                year=2021,
                detail="2021",
            ),
        )
    }
    assert lookup_film_poster_art("Dune", index=custom_index) is None
    assert lookup_film_poster_art("Dune", year=2021, index=custom_index) == {
        "url": "https://image.tmdb.org/t/p/w342/second.jpg",
        "kind": "tmdb_poster",
        "detail": "2021",
    }


def test_film_distribution_card_attaches_sure_posters_and_skips_unmatched():
    result = classify_discover_card_archetype(
        name="Highest grossing movie in 2026?",
        category="entertainment",
        outcomes=[
            {"name": "Spider-Man: Brand New Day", "probability": 0.77},
            {"name": "Avengers: Doomsday", "probability": 0.24},
            {"name": "Obsession", "probability": 0.005},
            {"name": "Hoppers", "probability": 0.005},
        ],
        outcome_count=20,
    )

    assert result["suggested_format"] == "outcome_distribution"
    rows = {row["label"]: row for row in result["distribution_outcomes"]}
    assert rows["Spider-Man: Brand New Day"]["art"] == {
        "url": "https://image.tmdb.org/t/p/w342/bjiS5ipwxb9JFy3XRRN4OAilSeX.jpg",
        "kind": "tmdb_poster",
        "detail": "2026",
    }
    assert rows["Avengers: Doomsday"]["art"] == {
        "url": "https://image.tmdb.org/t/p/w780/rObL4of4eFA8yWaN9pRFo9aOVNi.jpg",
        "kind": "tmdb_poster",
        "detail": "2026",
    }
    assert rows["Obsession"]["art"] == {
        "url": "https://image.tmdb.org/t/p/w342/bRwnj8WEKBCvmfeUNOukJPwB43K.jpg",
        "kind": "tmdb_poster",
        "detail": "2026",
    }
    assert "art" not in rows["Hoppers"]


def test_non_film_distribution_cards_never_attach_film_posters():
    best_actor = classify_discover_card_archetype(
        name="Best Actor at the 2027 Oscars?",
        category="entertainment",
        outcomes=[
            {"name": "Obsession", "probability": 0.40},
            {"name": "Artificial", "probability": 0.30},
            {"name": "Timothee Chalamet", "probability": 0.20},
            {"name": "Colman Domingo", "probability": 0.10},
        ],
        outcome_count=4,
    )
    assert all("art" not in row for row in best_actor["distribution_outcomes"])

    word_of_year = classify_discover_card_archetype(
        name="Oxford Word of the Year 2026?",
        category="culture",
        outcomes=[
            {"name": "Obsession", "probability": 0.40},
            {"name": "Artificial", "probability": 0.30},
            {"name": "Slop", "probability": 0.20},
            {"name": "Brainrot", "probability": 0.10},
        ],
        outcome_count=4,
    )
    assert all("art" not in row for row in word_of_year["distribution_outcomes"])


def test_film_poster_lookup_uses_no_network_calls(monkeypatch: pytest.MonkeyPatch):
    import httpx
    import urllib.request

    def _forbid(*args, **kwargs):
        raise AssertionError("network call forbidden inside lookup_film_poster_art")

    monkeypatch.setattr(httpx, "get", _forbid)
    monkeypatch.setattr(httpx.Client, "request", _forbid)
    monkeypatch.setattr(httpx.AsyncClient, "request", _forbid)
    monkeypatch.setattr(urllib.request, "urlopen", _forbid)

    assert lookup_film_poster_art("The Odyssey", year=2026) is not None
    assert lookup_film_poster_art("Unknown Film 2026", year=2026) is None
