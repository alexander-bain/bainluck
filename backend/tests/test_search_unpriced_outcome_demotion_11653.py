"""#11653 — searching a player leads with boards that show him with a price."""

from __future__ import annotations

from app.routes.events import _rerank_search_futures


class _Outcome:
    def __init__(self, name: str, prob: float | None):
        self.name = name
        self.current_probability = prob


class _Market:
    def __init__(self, mid: int, name: str, volume: float, outcomes: list[tuple[str, float | None]]):
        self.id = mid
        self.source = "kalshi"
        self.name = name
        self.market_tier = 1
        self.volume = volume
        self.outcomes = [_Outcome(n, p) for n, p in outcomes]
        self.canonical_market_key = None
        self.external_id = None
        self.llm_sport_category = "basketball"
        self.sport = None
        self.resolved_outcome = None
        self.status = "open"


def test_unpriced_outcome_award_boards_yield_to_priced_player_boards():
    teammate = _Market(
        65521750,
        "NBA Teammate of the Year Winner",
        500_000,
        [("DeAndre Jordan", 0.08), ("Mike Conley", 0.07), ("Nikola Jokic", None)],
    )
    social = _Market(
        65521752,
        "NBA Kareem Abdul-Jabbar Social Justice Champion Winner",
        400_000,
        [("Jaylen Brown", 0.10), ("Nikola Jokic", None)],
    )
    mvp = _Market(
        66031970,
        "NBA MVP",
        250_000,
        [("Nikola Jokic", 0.21), ("Shai Gilgeous-Alexander", 0.30)],
    )
    named = _Market(
        70000001,
        "Nikola Jokic Points Leader?",
        10_000,
        [("Yes", 0.45), ("No", 0.55)],
    )

    ranked = _rerank_search_futures([teammate, social, mvp, named], [("jokic", None)])
    assert [m.id for m in ranked] == [named.id, mvp.id, teammate.id, social.id]
