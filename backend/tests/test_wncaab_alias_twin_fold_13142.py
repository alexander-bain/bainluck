"""#13142 — Women's college basketball spelling twin fold (one game, one card).

Verifies that adding ``"Connecticut Huskies": "UConn Huskies"`` to
``VENUE_CLUB_SPELLINGS`` collapses the asymmetric Polymarket/Odds API pair onto
the anchored survivor and merges probability sources, while refusing distinct
colleges, mascot false friends (``Washington Huskies`` vs ``UConn Huskies``),
bracket placeholders (``TBD``, ``Winner of ...``), conflicting provider
anchors, and both-sides-differing college pairs.
"""

from datetime import datetime, timezone

from app.models.models import Event, Sport
from app.utils.event_twin_fold import fold_twin_events

WNCAAB = Sport(
    id=42,
    key="basketball_wncaab",
    name="WNCAAB",
    group="Basketball",
    active=True,
)
COMMENCE = datetime(2025, 1, 15, 21, 30, tzinfo=timezone.utc)


def _wncaab_event(
    event_id: int,
    *,
    sport: Sport = WNCAAB,
    away: str,
    home: str,
    external_id: str | None = None,
    espn_id: str | None = None,
    status: str = "scheduled",
    away_score: int | None = None,
    home_score: int | None = None,
    sources: dict | None = None,
) -> Event:
    e = Event(
        id=event_id,
        sport_id=sport.id,
        away_team_name=away,
        home_team_name=home,
        commence_time=COMMENCE,
        external_id=external_id,
        espn_id=espn_id,
        status=status,
        away_score=away_score,
        home_score=home_score,
        win_probability_sources=sources or {},
    )
    e.sport = sport
    return e


def test_folds_uconn_vs_connecticut_huskies_asymmetric_pair():
    """Live #13142 pattern: Connecticut Huskies (id-less PM) + UConn Huskies (anchored) -> 1 card."""
    idless = _wncaab_event(
        15357396,
        away="Connecticut Huskies",
        home="Maryland Terrapins",
        sources={"polymarket": {"value": 0.62}},
    )
    anchored = _wncaab_event(
        15358738,
        away="UConn Huskies",
        home="Maryland Terrapins",
        external_id="odds_uconn_md_1",
        sources={"betting": {"value": 0.65}, "betting_book_count": 3},
    )

    folded = fold_twin_events([idless, anchored])
    assert len(folded.events) == 1
    survivor = folded.events[0]
    assert survivor.id == 15358738
    merged = folded.merged_sources[15358738]
    assert "betting" in merged
    assert "polymarket" in merged


def test_folds_uconn_vs_connecticut_huskies_while_live():
    """Whole-name squash shares the strict key, so the twin stays folded even while live."""
    idless = _wncaab_event(
        15357396,
        away="Connecticut Huskies",
        home="Maryland Terrapins",
        status="live",
        sources={"polymarket": {"value": 0.62}},
    )
    anchored = _wncaab_event(
        15358738,
        away="UConn Huskies",
        home="Maryland Terrapins",
        status="live",
        external_id="odds_uconn_md_1",
        away_score=44,
        home_score=39,
        sources={"betting": {"value": 0.65}, "betting_book_count": 3},
    )

    folded = fold_twin_events([idless, anchored])
    assert len(folded.events) == 1
    assert folded.events[0].id == 15358738
    assert folded.events[0].away_score == 44


def test_folds_st_vs_state_and_nc_state_variants():
    """Original #13142 examples (New Mexico St/State, NC State/North Carolina State) fold cleanly."""
    nm_idless = _wncaab_event(
        15348230,
        away="New Mexico State Aggies",
        home="Arizona Wildcats",
        status="completed",
        away_score=64,
        home_score=71,
        sources={"polymarket": {"value": 0.55}},
    )
    nm_anchored = _wncaab_event(
        15351654,
        away="New Mexico St Aggies",
        home="Arizona Wildcats",
        external_id="odds_nm_az_1",
        status="completed",
        away_score=64,
        home_score=71,
        sources={"betting": {"value": 0.58}, "betting_book_count": 2},
    )
    nc_idless = _wncaab_event(
        15347867,
        away="Georgetown Hoyas",
        home="North Carolina State Wolfpack",
        status="completed",
        away_score=52,
        home_score=78,
        sources={"polymarket": {"value": 0.84}},
    )
    nc_anchored = _wncaab_event(
        15351490,
        away="Georgetown Hoyas",
        home="NC State Wolfpack",
        external_id="odds_gt_ncst_1",
        status="completed",
        away_score=52,
        home_score=78,
        sources={"betting": {"value": 0.86}, "betting_book_count": 4},
    )

    folded = fold_twin_events([nm_idless, nm_anchored, nc_idless, nc_anchored])
    assert [e.id for e in folded.events] == [15351654, 15351490]


def test_refuses_distinct_colleges_and_mascot_false_friends():
    """Georgia/Georgia Tech, Michigan/Michigan State, and Washington/UConn Huskies stay separate."""
    uga = _wncaab_event(
        9001,
        away="Georgia Bulldogs",
        home="Florida Gators",
        sources={"polymarket": {"value": 0.45}},
    )
    gt = _wncaab_event(
        9002,
        away="Georgia Tech Yellow Jackets",
        home="Florida Gators",
        external_id="odds_gt_fla",
        sources={"betting": {"value": 0.35}},
    )
    um = _wncaab_event(
        9003,
        away="Michigan Wolverines",
        home="Indiana Hoosiers",
        sources={"polymarket": {"value": 0.52}},
    )
    msu = _wncaab_event(
        9004,
        away="Michigan State Spartans",
        home="Indiana Hoosiers",
        external_id="odds_msu_iu",
        sources={"betting": {"value": 0.49}},
    )
    uw = _wncaab_event(
        9005,
        away="Washington Huskies",
        home="Maryland Terrapins",
        sources={"polymarket": {"value": 0.41}},
    )
    uconn = _wncaab_event(
        9006,
        away="UConn Huskies",
        home="Maryland Terrapins",
        external_id="odds_uconn_md_2",
        sources={"betting": {"value": 0.72}},
    )

    folded = fold_twin_events([uga, gt, um, msu, uw, uconn])
    assert {e.id for e in folded.events} == {9001, 9002, 9003, 9004, 9005, 9006}


def test_refuses_bracket_placeholders_against_real_team():
    """A bracket placeholder ('TBD', 'Winner of ...') on the disputed side never folds with a real team."""
    tbd_idless = _wncaab_event(
        9301,
        away="TBD",
        home="Maryland Terrapins",
        sources={"polymarket": {"value": 0.5}},
    )
    uconn_anchored = _wncaab_event(
        9302,
        away="UConn Huskies",
        home="Maryland Terrapins",
        external_id="odds_uconn_md_tbd",
        sources={"betting": {"value": 0.65}},
    )
    winner_idless = _wncaab_event(
        9303,
        away="Winner of Semifinal 1",
        home="Notre Dame Fighting Irish",
        sources={"polymarket": {"value": 0.4}},
    )
    real_anchored = _wncaab_event(
        9304,
        away="Connecticut Huskies",
        home="Notre Dame Fighting Irish",
        external_id="odds_uconn_nd_win",
        sources={"betting": {"value": 0.61}},
    )

    folded_tbd = fold_twin_events([tbd_idless, uconn_anchored])
    assert folded_tbd.folded_count == 0
    assert {e.id for e in folded_tbd.events} == {9301, 9302}

    folded_winner = fold_twin_events([winner_idless, real_anchored])
    assert folded_winner.folded_count == 0
    assert {e.id for e in folded_winner.events} == {9303, 9304}


def test_refuses_outside_kickoff_window():
    """Asymmetric UConn/Connecticut rows an hour apart (outside kickoff drift) stay separate."""
    row_a = _wncaab_event(
        9101,
        away="Connecticut Huskies",
        home="Maryland Terrapins",
        sources={"polymarket": {"value": 0.6}},
    )
    row_b = _wncaab_event(
        9102,
        away="UConn Huskies",
        home="Maryland Terrapins",
        external_id="odds_2",
        sources={"betting": {"value": 0.64}},
    )
    row_b.commence_time = datetime(2025, 1, 15, 22, 30, tzinfo=timezone.utc)

    folded = fold_twin_events([row_a, row_b])
    assert {e.id for e in folded.events} == {9101, 9102}


def test_refuses_when_both_sides_differ_in_college_sport():
    """College leagues keep the one-identical-side requirement."""
    left = _wncaab_event(
        9201,
        away="Georgia Bulldogs",
        home="Florida Gators",
        sources={"polymarket": {"value": 0.5}},
    )
    right = _wncaab_event(
        9202,
        away="West Georgia Wolves",
        home="North Florida Ospreys",
        external_id="odds_wga_nf",
        sources={"betting": {"value": 0.5}},
    )

    folded = fold_twin_events([left, right])
    assert {e.id for e in folded.events} == {9201, 9202}
