"""#11545 — a team page's Prop Races leads with a race still in play.

Arsenal's page led with eight finished "First Team to Score" rows, two marked
"✓ WON" for Chelsea's and Brighton's goals, and the Avalanche page led with a
finished Olympic award. A finished race keeps its result below the live ones;
a win that belongs to another side is not printed on this team's page.
"""

from app.utils.prop_families import group_prop_families


def _market(mid, name, status, legs):
    return {
        "market_id": mid,
        "name": name,
        "source": "kalshi",
        "group_id": None,
        "status": status,
        "page_team_names": ("Arsenal",),
        "outcomes": [
            {"outcome_id": mid * 10 + i, "name": n, "probability": p, "is_winner": w}
            for i, (n, p, w) in enumerate(legs)
        ],
    }


def _first_goal(mid, opponent, winner):
    return _market(
        mid,
        f"Arsenal FC vs {opponent}: First Team to Score",
        "resolved",
        [(n, 1.0 if n == winner else 0.0, n == winner) for n in ("Arsenal", opponent)],
    )


def _live(mid, player):
    return _market(mid, f"{player} Next Team", "open", [("Arsenal", 0.2, False)])


def test_an_opponents_win_never_reads_won_on_this_page():
    families = group_prop_families(
        [
            _first_goal(1, "Chelsea FC", "Chelsea FC"),
            _first_goal(2, "Leeds United FC", "Arsenal"),
            _first_goal(3, "Everton Football Club", "Arsenal"),
        ]
    )
    rows = [r for f in families for r in f["rows"]]
    assert {r["market_id"] for r in rows} == {2, 3}
    assert all(r["settled"] and r["result"] == "won" for r in rows)


def test_a_finished_family_sinks_below_a_live_one_even_when_larger():
    families = group_prop_families(
        [
            _first_goal(1, "Leeds United FC", "Arsenal"),
            _first_goal(2, "Everton Football Club", "Arsenal"),
            _first_goal(3, "Fulham Football Club", "Arsenal"),
            _live(4, "Alex Example"),
            _live(5, "Sam Sample"),
        ]
    )
    assert [all(r["settled"] for r in f["rows"]) for f in families] == [False, True]
    assert families[1]["entity_count"] == 3


def test_a_player_winner_is_not_judged_by_the_team_name():
    markets = [
        _market(i, f"{player} to score 2+ goals", "resolved", [(player, 1.0, True)])
        for i, player in enumerate(("Alex Example", "Sam Sample"), start=1)
    ]
    assert group_prop_families(markets)[0]["entity_count"] == 2
