"""Regression tests for #14142 MLS LAFC / Los Angeles FC spelling twin (15355810 / 15355871)."""

from datetime import datetime, timezone
from types import SimpleNamespace

from app.utils.event_twin_fold import _squash_for_league, fold_twin_events, league_identity
from app.utils.name_normalization import names_match
from app.utils.prediction_market_matching import _fuzzy_team_match
from app.utils.venue_club_spellings import venue_spellings_of

_MLS_LEAGUE = league_identity("soccer_usa_mls")

_KICKOFF = datetime(2025, 6, 15, 1, 30, tzinfo=timezone.utc)


def _event(
    event_id: int,
    sport_key: str,
    away: str,
    home: str,
    sources: dict,
    *,
    sport_id: int = 10,
    espn_id: str | None = None,
    external_id: str | None = None,
) -> SimpleNamespace:
    return SimpleNamespace(
        id=event_id,
        sport_id=sport_id,
        sport=SimpleNamespace(key=sport_key),
        away_team_name=away,
        home_team_name=home,
        commence_time=_KICKOFF,
        commence_time_source="espn" if espn_id else "odds_api",
        espn_id=espn_id,
        external_id=external_id,
        win_probability_sources=sources,
        status="scheduled",
        home_score=None,
        away_score=None,
        opening_home_prob=None,
        opening_away_prob=None,
    )


def test_mls_lafc_twin_folds_to_one_event_with_both_sources():
    """Exact 15355810 (ESPN LAFC) + 15355871 (Odds API Los Angeles FC) pair folds to 1."""
    espn_row = _event(
        15355810,
        "soccer_usa_mls",
        "LAFC",
        "St. Louis CITY SC",
        {},
        espn_id="401933735",
    )
    odds_row = _event(
        15355871,
        "soccer_usa_mls",
        "Los Angeles FC",
        "St. Louis CITY SC",
        {
            "betting": {"value": 0.358, "display_name": "Betting Odds", "type": "market"},
            "betting_book_count": {"value": 11.0, "type": "model"},
            "polymarket": {"value": 0.365, "display_name": "Polymarket", "type": "market"},
        },
        external_id="3774e9d166bf244dff3b36a77d128780",
    )

    fold = fold_twin_events([espn_row, odds_row])
    assert len(fold.events) == 1
    assert fold.folded_count == 1
    assert fold.events[0].id == 15355810
    assert fold.dropped_ids == [15355871]

    merged = fold.merged_sources[15355810]
    assert merged["betting"]["value"] == 0.358
    assert merged["polymarket"]["value"] == 0.365
    assert names_match("LAFC", "Los Angeles FC")


def test_mls_lafc_league_spelling_squash_catchall_and_fuzzy_match():
    """LEAGUE_CLUB_SPELLINGS bridges LAFC <-> Los Angeles FC in squash, catch-all, and PM matching."""
    assert _squash_for_league("Los Angeles FC", _MLS_LEAGUE) == _squash_for_league(
        "LAFC", _MLS_LEAGUE
    )
    assert _squash_for_league("Los Angeles FC", _MLS_LEAGUE) == "lafc"
    assert _squash_for_league(
        "Los Angeles FC", league_identity("soccer_epl")
    ) != _squash_for_league("LAFC", league_identity("soccer_epl"))
    assert venue_spellings_of("LAFC", sport_key="soccer_usa_mls") == frozenset(
        {"los angeles fc"}
    )
    assert _fuzzy_team_match("LAFC", "Los Angeles FC")
    assert _fuzzy_team_match("Los Angeles FC", "LAFC")

    mls_row = _event(
        15355810,
        "soccer_usa_mls",
        "LAFC",
        "St. Louis CITY SC",
        {"betting": {"value": 0.358}},
        sport_id=10,
        espn_id="401933735",
    )
    catchall_row = _event(
        15359999,
        "soccer_other",
        "Los Angeles FC",
        "St. Louis CITY SC",
        {"kalshi": {"value": 0.36}},
        sport_id=99,
    )
    catchall_fold = fold_twin_events([mls_row, catchall_row])
    assert len(catchall_fold.events) == 1
    assert catchall_fold.events[0].id == 15355810


def test_mls_lafc_negative_guards_galaxy_and_reserve_squads():
    """LAFC / Los Angeles FC never folds onto LA Galaxy or reserve squads."""
    assert _squash_for_league("LA Galaxy", _MLS_LEAGUE) != _squash_for_league(
        "LAFC", _MLS_LEAGUE
    )
    assert not _fuzzy_team_match("LAFC", "LA Galaxy")
    assert not _fuzzy_team_match("Los Angeles FC", "Los Angeles Galaxy")
    assert not names_match("LAFC", "LA Galaxy")

    lafc_row = _event(
        15355810,
        "soccer_usa_mls",
        "LAFC",
        "St. Louis CITY SC",
        {"betting": {"value": 0.358}},
        espn_id="401933735",
    )
    galaxy_row = _event(
        15355899,
        "soccer_usa_mls",
        "LA Galaxy",
        "St. Louis CITY SC",
        {"betting": {"value": 0.41}},
    )
    assert len(fold_twin_events([lafc_row, galaxy_row]).events) == 2

    reserve_row = _event(
        15355900,
        "soccer_other",
        "LAFC II",
        "St. Louis CITY SC",
        {"kalshi": {"value": 0.4}},
        sport_id=99,
    )
    reserve_row_2 = _event(
        15355901,
        "soccer_usa_mls",
        "Los Angeles FC 2",
        "St. Louis CITY SC",
        {"betting": {"value": 0.42}},
    )
    assert len(fold_twin_events([lafc_row, reserve_row]).events) == 2
    assert len(fold_twin_events([lafc_row, reserve_row_2]).events) == 2
