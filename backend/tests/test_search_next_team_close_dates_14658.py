"""Search shows one ranked next-team board per player (Call 260)."""

from datetime import datetime, timedelta, timezone

import pytest

from app.models.models import FuturesMarket, FuturesOutcome
from app.routes import events


OBSERVED = datetime(2026, 12, 8, 20, tzinfo=timezone.utc)
FIRST_CLOSE = datetime(2026, 12, 31, 4, 59, tzinfo=timezone.utc)
SECOND_CLOSE = datetime(2027, 1, 1, 4, 59, tzinfo=timezone.utc)


def _market(mid, source, name, close, chances, *, shape="field", status="open"):
    market = FuturesMarket(
        id=mid,
        external_id=f"listing-{mid}",
        name=name,
        source=source,
        market_type=shape,
        status=status,
        mutually_exclusive=True,
        resolution_date=close,
        updated_at=OBSERVED,
        category="prop",
        llm_sport_category="football",
        market_tier=5,
    )
    market.sport = None
    market.outcomes = [
        FuturesOutcome(
            id=mid * 10 + rank,
            market_id=mid,
            external_id=f"listing-{mid}-{rank}",
            name=team,
            rank=rank,
            current_probability=chance,
            last_updated=OBSERVED,
        )
        for rank, (team, chance) in enumerate(
            zip(("Kansas City Chiefs", "Buffalo Bills", "Denver Broncos"), chances),
            start=1,
        )
    ]
    return market


@pytest.mark.parametrize("polymarket_first", [False, True])
@pytest.mark.parametrize("second_close", [SECOND_CLOSE, None])
def test_search_keeps_the_ranked_board_for_one_player(
    polymarket_first, second_close, monkeypatch
):
    class FixedClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return OBSERVED.astimezone(tz) if tz else OBSERVED.replace(tzinfo=None)

    monkeypatch.setattr(events, "datetime", FixedClock)
    first = _market(1, "kalshi", "Taylor Reed's Next Team", FIRST_CLOSE, (0.5, 0.3, 0.2))
    second = _market(
        2,
        "polymarket",
        "Pro Football: Taylor Reed Next Team",
        second_close,
        (0.4, 0.35, 0.25),
    )
    for outcome, short_name in zip(second.outcomes, ("Kansas City", "Buffalo", "Denver")):
        outcome.name = short_name
    leader, other = (second, first) if polymarket_first else (first, second)
    seen, sources, boards = set(), {}, []
    assert events._admit_search_future(leader, seen, sources, boards)
    assert not events._admit_search_future(other, seen, sources, boards)
    assert events._search_same_question_folded_ids([leader, other], {}) == {other.id}

    card = events._format_futures_for_search(leader)
    assert card["name"].endswith(" Next Team")
    assert card["top_outcomes"][0]["probability"] == (0.4 if polymarket_first else 0.5)


@pytest.mark.parametrize(
    ("second_title", "second_tier"),
    [
        ("Taylor Reed's Next Team", 5),
        ("Taylor Reed's Next Team", 4),
        ("Taylor Reed Next Team", 5),
    ],
)
def test_search_keeps_one_next_team_board_across_titles_and_tiers(second_title, second_tier):
    first = _market(1, "kalshi", "Taylor Reed's Next Team", FIRST_CLOSE, (0.5, 0.3, 0.2))
    # These are different UTC days and the same Eastern calendar day.
    second = _market(
        2,
        "polymarket",
        second_title,
        FIRST_CLOSE - timedelta(hours=5),
        (0.4, 0.35, 0.25),
    )
    second.market_tier = second_tier
    other = _market(
        3, "polymarket", "Drew Morgan's Next Team", FIRST_CLOSE, (0.4, 0.35, 0.25)
    )
    seen, sources, boards = set(), {}, []

    assert events._admit_search_future(first, seen, sources, boards)
    assert not events._admit_search_future(second, seen, sources, boards)
    assert events._admit_search_future(other, seen, sources, boards)
    assert events._search_same_question_folded_ids([first, second, other], {}) == {
        second.id
    }


@pytest.mark.parametrize(
    ("title", "shape", "status", "close"),
    [
        ("Taylor Reed's Next Team", "claim", "open", FIRST_CLOSE),
        ("Taylor Reed's Next Team", "field", "resolved", FIRST_CLOSE),
        ("Taylor Reed Next Team to Score", "field", "open", FIRST_CLOSE),
        ("Taylor Reed's Next Team's Win Total", "field", "open", FIRST_CLOSE),
    ],
)
def test_other_shapes_do_not_get_a_next_team_key(title, shape, status, close):
    market = _market(
        3, "kalshi", title, close, (0.5, 0.3, 0.2), shape=shape, status=status
    )
    assert events._search_next_team_key(market) is None
