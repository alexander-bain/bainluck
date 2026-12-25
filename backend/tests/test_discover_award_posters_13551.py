"""Invented award markets. Poster evidence is optional and cannot change prices."""

from datetime import UTC, datetime, timedelta

import pytest

from app.utils import film_poster_art as art
from app.utils.discover_award_counts import build_award_counts

NOW = datetime(2020, 1, 1, tzinfo=UTC)
URL = "https://image.tmdb.org/t/p/w185/lake.jpg"


def poster(year=2019, url=URL):
    return art.FilmPosterCandidate(url, year, "")


def slate(wins, month="JAN"):
    series = "KXGGCOUNT" if wins else "KXOSCARNOMSCOUNT"
    return [
        {
            "id": i,
            "source": "kalshi",
            "category": "entertainment",
            "status": "open",
            "name": (
                f"How many awards will {name} win at the 77th Golden Globe Awards?"
                if wins
                else f"How many Oscar nominations will {name} get?"
            ),
            "external_id": f"{series}-20{month}20TITLE{i}",
            "resolution_date": NOW + timedelta(days=60),
            "market_type": "quantity",
            "mutually_exclusive": False,
            "outcomes": [
                {
                    "name": f"At least {n+1}" if wins else f"Above {n}",
                    "id": 10 * i + n,
                    "current_probability": p,
                }
                for n, p in enumerate((0.9, 0.6, 0.2))
            ],
        }
        for i, name in enumerate(["The Glass Lake", "Glass Lake", "Lago"], 1)
    ]


@pytest.mark.parametrize("wins", [True, False])
def test_poster_must_not_change_a_quote_link_or_order(monkeypatch, wins):
    index = {}
    monkeypatch.setattr(art, "_load_film_poster_index", lambda: index)
    rows = slate(wins)
    (original,) = build_award_counts(rows, as_of=NOW)
    index.update({"lago": (poster(None),), "the lake": (poster(),)})
    (result,) = build_award_counts(reversed(rows), as_of=NOW)
    illustrated = [r for r in result["rows"] if "art" in r]
    (row,) = illustrated
    assert row["name"] == "Lago"
    assert row.pop("art") == {"kind": "tmdb_poster", "url": URL, "detail": "2019"}
    assert original == result


@pytest.mark.parametrize(
    "index",
    [
        {"lake": (poster(),)},
        {"lago": (poster(None),)},
        {"lago": (poster(2020),)},
        {"lago": (poster(), poster(url=URL + "2"))},
        {"lago": (poster(),), "other": (poster(1984),)},
        {"lago": (poster(None),), "lake": (poster(url=URL + "2"),)},
        {"lago": (poster(),), "glass lake": (poster(),)},
    ],
)
def test_refuse_partial_ambiguous_or_reused_evidence(monkeypatch, index):
    monkeypatch.setattr(art, "_load_film_poster_index", lambda: index)
    (card,) = build_award_counts(slate(True), as_of=NOW)
    assert all("art" not in r for r in card["rows"])


def test_only_match_full_title_in_supported_ceremony_window(monkeypatch):
    monkeypatch.setattr(
        art, "_load_film_poster_index", lambda: {"glass lake": (poster(),)}
    )
    (jan,) = build_award_counts(slate(False), as_of=NOW)
    assert [r["name"] for r in jan["rows"] if "art" in r] == ["Glass Lake"]
    (feb,) = build_award_counts(slate(False, "FEB"), as_of=NOW)
    assert not any("art" in r for r in feb["rows"])


@pytest.mark.parametrize(
    "title",
    [
        "Glass Lake II",
        "Glass Lake+",
        "Glass Lake 雪",
        "The Glass Lake",
        "My Saga: Glass Lake",
    ],
)
def test_never_drop_part_of_the_award_title(monkeypatch, title):
    monkeypatch.setattr(
        art, "_load_film_poster_index", lambda: {"glass lake": (poster(),)}
    )
    assert art.lookup_award_poster_art(title, film_year=2019) is None
