"""Identity refusals for optional artwork. All contracts and prices are synthetic."""

from copy import deepcopy
from datetime import UTC, datetime
from unittest.mock import Mock

import pytest

from app.routes import discover_comparisons as feed
from app.utils import discover_comparison_marks as marks


def fields(series, code, name):
    parents = {}
    for i in (1, 2):
        ticker = f"{series}-30R{i}"
        parents["kalshi", str(i)] = dict(
            external_id=ticker,
            outcomes=[dict(id=i * 10, name=name, external_id=f"{ticker}-{code}")],
        )
    return (
        dict(
            kind="milestones",
            source="kalshi",
            market_ids=["1", "2"],
            rows=[dict(name=name, outcome_ids=["10", "20"])],
        ),
        parents,
    )


@pytest.mark.parametrize(
    "series,code,name,ending",
    [
        ("KXMARMADROUND", "MIA", "Miami (FL)", "ncaa/500/2390.png"),
        ("KXNCAAMBKENPOMTOP", "TTU", "Texas Tech", "ncaa/500/2641.png"),
        ("KXUCLROUND", "MCI", "Manchester City", "soccer/500/382.png"),
        ("KXUCLROUND", "BAR", "Barcelona", "soccer/500/83.png"),
        ("KXUCLROUND", "RMA", "Real Madrid", "soccer/500/86.png"),
        ("KXUCLROUND", "PSG", "PSG", "soccer/500/160.png"),
        ("KXUCLROUND", "BAR", "Barcelona B", None),
        ("KXUCLROUND", "RMA", "Atletico", None),
        ("KXUCLROUND", "PSG", "Paris FC", None),
        ("KXUCLROUND", "MUN", "Bayern Munich", None),
        ("KXUCLROUND", "BMU", "Manchester United", None),
        ("KXNCAAMBTOPAPRANK", "MIA", "Miami (OH)", None),
        ("KXMARMADROUND", "TTU", "Texas", None),
        ("KXUCLROUND", "MCI", "Manchester United", None),
        ("KXUCLROUND", "MIA", "Miami (FL)", None),
    ],
)
def test_crest_needs_exact_competition_code_and_name(series, code, name, ending):
    card, parents = fields(series, code, name)
    marks.add_comparison_marks(card, parents, {})
    row = card["rows"][0]
    if ending:
        assert row["mark"]["url"].endswith(ending)
    else:
        assert "mark" not in row


@pytest.mark.parametrize("second_code", ["BMU", "MUN"])
def test_bayern_needs_the_venue_code_in_both_qualification_columns(second_code):
    card, parents = fields("KXUCLROUND", "BMU", "Bayern Munich")
    other = parents["kalshi", "2"]
    other["external_id"] = "KXUCLTOP8-30"
    other["outcomes"][0]["external_id"] = f"KXUCLTOP8-30-{second_code}"
    marks.add_comparison_marks(card, parents, {})
    row = card["rows"][0]
    if second_code == "BMU":
        assert row["mark"]["url"].endswith("soccer/500/132.png")
    else:
        assert "mark" not in row


@pytest.mark.parametrize(
    "code,city,file",
    [
        ("NY", "New York", "ny"),
        ("LV", "Las Vegas", "lv"),
        ("IND", "Indiana", "ind"),
        ("MIN", "Minnesota", "min"),
        ("NY", "New York Knicks", None),
        ("MIN", "Indiana", None),
        ("ATL", "Atlanta", None),
    ],
)
def test_wnba_crest_requires_the_same_team_in_all_three_rounds(code, city, file):
    parents = {}
    for i, series in enumerate(("KXWNBAPLAYOFF", "KXWNBASEMIFINAL", "KXWNBAFINAL"), 1):
        ticker = f"{series}-30"
        parents["kalshi", str(i)] = dict(
            external_id=ticker,
            outcomes=[dict(id=10 * i, name=city, external_id=f"{ticker}-{code}")],
        )
    row = dict(name=city, outcome_ids=["10", "20", "30"])
    card = dict(kind="milestones", source="kalshi", market_ids=["1", "2", "3"], rows=[row])
    marks.add_comparison_marks(card, parents, {})
    if file:
        assert row.pop("mark") == {
            "kind": "crest",
            "url": f"https://a.espncdn.com/i/teamlogos/wnba/500/{file}.png",
        }
    assert "mark" not in row
    last = parents["kalshi", "3"]
    last.update(external_id="KXNBAFINAL-30")
    last["outcomes"][0]["external_id"] = f"KXNBAFINAL-30-{code}"
    marks.add_comparison_marks(card, parents, {})
    assert "mark" not in row


@pytest.mark.parametrize(
    "bad",
    [
        {"id": 99},
        {"external_id": "KXUCLROUND-30R1-ARS"},
        {"external_id": "KXUCLROUND-30R2-ARS2"},
        {"name": "Arsenal U21"},
    ],
)
def test_one_conflicting_column_or_duplicate_prevents_crest(bad):
    card, parents = fields("KXUCLROUND", "ARS", "Arsenal")
    rows = parents["kalshi", "2"]["outcomes"]
    original = rows[0]
    rows[0] = {**original, **bad}
    marks.add_comparison_marks(card, parents, {})
    assert "mark" not in card["rows"][0]
    rows[:] = [original, original]
    marks.add_comparison_marks(card, parents, {})
    assert "mark" not in card["rows"][0]


def test_subject_art_uses_same_parent_and_release_year(monkeypatch):
    calls = []

    def lookup(name, film_year):
        calls.append((name, film_year))
        return dict(
            kind="tmdb_poster",
            url="https://image.tmdb.org/t/p/w342/film.jpg",
            detail=str(film_year),
        )

    monkeypatch.setattr(marks, "lookup_award_poster_art", lookup)
    card, parents = fields("KXCCCOUNT", "X", "First")
    card.update(by_subject=True, rows=[dict(name="First"), dict(name="Other")])
    for mid, name in zip(card["market_ids"], ("First", "Other"), strict=True):
        parents["kalshi", mid].update(
            external_id="KXCCCOUNT-05JAN30" + mid,
            name=f"How many awards will {name} win at the 35th Critics Choice Awards?",
        )
    marks.add_comparison_marks(card, parents, {})
    assert calls == [("First", 2029), ("Other", 2029)]
    assert all("mark" not in row for row in card["rows"])  # same poster for two names
    parents["kalshi", "2"]["name"] = parents["kalshi", "1"]["name"]
    marks.add_comparison_marks(card, parents, {})
    assert card["rows"][0]["mark"]["detail"] == "2029"
    assert "mark" not in card["rows"][1]


def test_nba_never_inferred_from_a_shared_city():
    card, parents = fields("KXNBAPLAYOFFHOST", "X", "New York")
    card.update(by_subject=True, rows=[dict(name="New York"), dict(name="LA Lakers")])
    for mid, code, name in [("1", "NYK", "New York"), ("2", "LAC", "Los Angeles L")]:
        parents["kalshi", mid].update(
            external_id="KXNBAPLAYOFFHOST-30" + code,
            name=f"{name}: Number of Home Playoff Games",
        )
    marks.add_comparison_marks(card, parents, {})
    assert card["rows"][0]["mark"] == {"kind": "nba", "detail": "New York"}
    assert "mark" not in card["rows"][1]


def test_route_decorates_only_approved_player_and_leaves_all_quotes_intact(monkeypatch):
    clock = Mock(wraps=datetime)
    clock.now.return_value = datetime(2030, 1, 1, tzinfo=UTC)
    monkeypatch.setattr(feed, "datetime", clock)
    now = feed.datetime.now(UTC)
    quotes = []
    for mid, n, price in [(1, 40, 0.65), (2, 50, 0.42)]:
        ticker = f"KXNHLSEASONGOALS-30C{n}"
        for i, (code, name) in enumerate(
            [
                ("CMCDAVID97", "Connor McDavid"),
                ("ASH", "Ash"),
                ("ELM", "Elm"),
                ("FIR", "Fir"),
            ]
        ):
            quotes.append(
                dict(
                    id=mid,
                    source="kalshi",
                    external_id=ticker,
                    status="open",
                    name=f"NHL: {n}+ Goals Season",
                    category="championship",
                    market_type="field",
                    mutually_exclusive=False,
                    expiration_time=None,
                    resolution_date=datetime(2030, 4, 11, tzinfo=UTC),
                    outcome_id=10 * mid + i,
                    outcome_name=name,
                    outcome_external_id=f"{ticker}-{code}",
                    is_winner=False,
                    resolution_source=None,
                    last_updated=now,
                    current_probability=price,
                    current_yes_bid=price - 0.05,
                    current_yes_ask=price + 0.05,
                )
            )
    entry = dict(
        kind="person",
        presentation="portrait",
        credit="ESPN NHL",
        source_page="https://www.espn.com/nhl/player/_/id/123",
        url="https://a.espncdn.com/i/headshots/nhl/players/full/123.png",
    )
    register = {}
    monkeypatch.setattr(feed, "_load_verified_register", lambda: register)

    def render():
        (table,) = feed._cards([], feed.datetime.now(UTC), milestone_quotes=quotes)
        return table

    plain = render()
    register["key:connor-mcdavid-nhl"] = register["connor mcdavid"] = entry
    illustrated = render()
    player = next(r for r in illustrated["rows"] if r["name"] == "Connor McDavid")
    assert player.pop("mark") == dict(kind="portrait", url=entry["url"])
    assert illustrated == plain
    register["connor mcdavid"] = deepcopy(entry)
    assert render() == plain
    register["connor mcdavid"] = entry
    entry["source_page"] = "https://www.espn.com/nhl/player/_/id/124"
    assert render() == plain
