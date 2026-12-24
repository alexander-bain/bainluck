"""#11538 — Kalshi's men's college hockey title board is not an NHL board.

``KXNCAAH-27`` named no league, so the hockey-wide team match bound "Colorado
College" to the Colorado Avalanche (whose page then printed it as its
championship chance) and three Minnesota schools to the Minnesota Wild.
"""

from __future__ import annotations

from sqlalchemy.orm import Session

from app.models.models import FuturesMarket, FuturesOutcome, Sport, Team
from app.utils.market_team_sport import link_crosses_league, market_league_sport_key
from tests.test_team_link_drain_advances_7307 import _make_engine
from tests.test_team_link_fcs_league_9663 import _drain, _links

AVALANCHE, WILD = 119, 575

# id, name, stored team_id
OUTCOMES = [
    (1, "Colorado College", AVALANCHE),
    (2, "Minnesota Duluth", WILD),
    (3, "Minnesota", None),
    (4, "Colorado Avalanche", AVALANCHE),  # the Stanley Cup board: untouched
]


def _seed(session: Session) -> None:
    session.add(Sport(id=1, key="icehockey_nhl", name="NHL", active=True))
    session.add(
        Team(
            id=AVALANCHE,
            sport_id=1,
            name="Colorado Avalanche",
            alternate_names=["Colorado", "Avalanche"],
        )
    )
    session.add(
        Team(
            id=WILD,
            sport_id=1,
            name="Minnesota Wild",
            alternate_names=["Minnesota", "Wild"],
        )
    )
    for mid, ext, name in (
        (65521867, "KXNCAAH-27", "2026–27 Men's College Hockey Winner"),
        (52755659, "KXNHL-27", "Stanley Cup Champion"),
    ):
        session.add(
            FuturesMarket(
                id=mid,
                source="kalshi",
                external_id=ext,
                name=name,
                category="championship",
                llm_sport_category="hockey",
                status="open",
                market_tier=1,
            )
        )
    session.flush()
    for oid, name, team_id in OUTCOMES:
        session.add(
            FuturesOutcome(
                id=oid,
                market_id=52755659 if oid == 4 else 65521867,
                external_id=f"o{oid}",
                name=name,
                team_id=team_id,
            )
        )
    session.commit()


def test_the_college_hockey_series_refuses_nhl_teams():
    assert market_league_sport_key("kalshi", "KXNCAAH-27") == "icehockey_ncaa"
    assert link_crosses_league("kalshi", "KXNCAAH-27", "icehockey_nhl")
    assert not link_crosses_league("kalshi", "KXNHL-27", "icehockey_nhl")


def test_the_linker_takes_college_legs_off_nhl_clubs_and_never_rebinds_them():
    with Session(_make_engine()) as session:
        _seed(session)
        stats = _drain(session)
        links = _links(session)

    assert stats["errors"] == []
    assert links == {1: None, 2: None, 3: None, 4: AVALANCHE}
    assert stats["outcomes_unlinked_outside_market_league"] == 2
