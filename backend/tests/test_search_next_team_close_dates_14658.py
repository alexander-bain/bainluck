"""Next-team boards with different rules need their own dates and prices."""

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


@pytest.mark.parametrize(
    "second_title", ["Taylor Reed's Next Team", "Pro Football: Taylor Reed Next Team"]
)
def test_search_keeps_two_cutoffs_for_the_same_player(second_title, monkeypatch):
    class FixedClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return OBSERVED.astimezone(tz) if tz else OBSERVED.replace(tzinfo=None)

    monkeypatch.setattr(events, "datetime", FixedClock)
    first = _market(1, "kalshi", "Taylor Reed's Next Team", FIRST_CLOSE, (0.5, 0.3, 0.2))
    second = _market(2, "polymarket", second_title, SECOND_CLOSE, (0.4, 0.35, 0.25))
    seen, sources, boards = set(), {}, []
    assert events._admit_search_future(first, seen, sources, boards)
    assert events._admit_search_future(second, seen, sources, boards)
    assert not events._admit_search_future(first, seen, sources, boards)
    assert events._search_same_question_folded_ids([first, second], {}) == set()

    first_card, second_card = [
        events._format_futures_for_search(m, include_next_team_close=True)
        for m in (first, second)
    ]
    assert first_card["name"].endswith("(closes Dec 30, 2026)")
    assert second_card["name"].endswith("(closes Dec 31, 2026)")
    assert first_card["top_outcomes"][0]["probability"] == 0.5
    assert second_card["top_outcomes"][0]["probability"] == 0.4
    assert events._format_futures_for_search(first)["name"] == first.name


@pytest.mark.parametrize(
    ("second_title", "second_tier"),
    [
        ("Taylor Reed's Next Team", 5),
        ("Taylor Reed's Next Team", 4),
        ("Taylor Reed Next Team", 5),
    ],
)
def test_search_lists_same_close_date_once(second_title, second_tier):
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
        ("Taylor Reed's Next Team", "field", "open", None),
        ("Taylor Reed Next Team to Score", "field", "open", FIRST_CLOSE),
    ],
)
def test_other_search_names_keep_their_titles(title, shape, status, close):
    market = _market(
        3, "kalshi", title, close, (0.5, 0.3, 0.2), shape=shape, status=status
    )
    assert events._search_futures_reader_name(market) == title
