"""#15983: a college game that arrives under two spellings is one game.

The nightly schedule check kept a list of college spellings the product did not
share, so ESPN's "Long Island University Sharks" and the sportsbook feed's "LIU
Sharks" became two rows. And its ticket went on naming the first game it ever
found while each night's comment held only a count.

Here every spelling the check folds is one school to the three places that decide:
the strict team check (ingest), the display fold (lists) and the venue link
(markets). Invented ids, dates in 2020.
"""

import importlib
import re
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app.services import event_registry
from app.services.event_registry import EventClaim
from app.utils.event_twin_fold import fold_twin_events
from app.utils.name_normalization import names_match
from app.utils.prediction_market_matching import _fuzzy_team_match

# The package exports the scheduled task under this name; the module is what we test.
ss = importlib.import_module("app.tasks.schedule_sentinel")

TIP_OFF = datetime(2020, 12, 16, 23, 30, tzinfo=timezone.utc)
NCAAB = next(spec for spec in ss.SCHEDULE_LEAGUES if spec.slug == "ncaab")

#: (one feed's spelling, the other's, a different school that must stay apart)
SPELLINGS = [
    ("UAlbany Great Danes", "Albany Great Danes", "Albany State Golden Rams"),
    (
        "Cal State Bakersfield Roadrunners",
        "CSU Bakersfield Roadrunners",
        "UTSA Roadrunners",
    ),
    ("Cal State Fullerton Titans", "CSU Fullerton Titans", "Detroit Mercy Titans"),
    (
        "Cal State Northridge Matadors",
        "CSU Northridge Matadors",
        "Cal State Fullerton Titans",
    ),
    ("Long Island University Sharks", "LIU Sharks", "Long Beach State Beach"),
    (
        "George Washington Revolutionaries",
        "GW Revolutionaries",
        "George Mason Patriots",
    ),
    ("IU Indianapolis Jaguars", "IUPUI Jaguars", "South Alabama Jaguars"),
    ("UT Martin Skyhawks", "Tenn-Martin Skyhawks", "Tennessee Volunteers"),
    ("Grand Canyon Lopes", "Grand Canyon Antelopes", "Grand Valley State Lakers"),
    ("Massachusetts-Lowell River Hawks", "UMass Lowell River Hawks", "UMass Minutemen"),
    ("California Baptist Lancers", "Cal Baptist Lancers", "Houston Baptist Huskies"),
    ("Northern Colorado Bears", "N Colorado Bears", "Colorado Buffaloes"),
]
two_spellings = pytest.mark.parametrize("espn, ours, other_school", SPELLINGS)


def _row(event_id, away, home="Penn State Nittany Lions", start=TIP_OFF, **ids):
    return SimpleNamespace(
        id=event_id,
        sport_id=1,
        sport=SimpleNamespace(id=1, key="basketball_ncaab"),
        home_team_name=home,
        away_team_name=away,
        commence_time=start,
        commence_time_source=None,
        status="scheduled",
        home_score=None,
        away_score=None,
        espn_id=ids.get("espn_id"),
        external_id=ids.get("external_id"),
        statpal_fixture_id=None,
        event_tags=[],
        win_probability_sources=ids.get("sources", {}),
        opening_home_probability=None,
        opening_away_probability=None,
    )


def _one_card(away_a, away_b, start_b=TIP_OFF):
    rows = [
        _row(1, away_a, espn_id="made-up-1", sources={"espn": {"home_prob": 0.8}}),
        _row(2, away_b, start=start_b, external_id="book-2", sources={"betting": {}}),
    ]
    return len(fold_twin_events(rows).events) == 1


@two_spellings
def test_two_spellings_are_one_school(espn, ours, other_school):
    assert names_match(espn, ours, allow_token_overlap=False)
    assert names_match(ours, espn, allow_token_overlap=False)
    assert _fuzzy_team_match(espn, ours) and _fuzzy_team_match(ours, espn)
    assert _one_card(espn, ours)


@two_spellings
def test_a_different_school_stays_apart(espn, ours, other_school):
    for name in (espn, ours):
        assert not names_match(name, other_school, allow_token_overlap=False)
        assert not _fuzzy_team_match(name, other_school)
        assert not _one_card(name, other_school)


@two_spellings
def test_another_day_is_another_game(espn, ours, other_school):
    assert not _one_card(espn, ours, start_b=TIP_OFF + timedelta(days=1))


def test_the_nightly_check_holds_no_spelling_the_product_lacks():
    """Add a fold to the check and this asks for the pair above."""
    known = " | ".join(ss._norm_name(name) for pair in SPELLINGS for name in pair[:2])
    missing = [f for f in ss._COLLEGE_NAME_FOLDS if not re.search(rf"\b{f}\b", known)]
    assert missing == []


class _Session:
    """The registry's lock statement, then its candidate rows."""

    def __init__(self, rows):
        self.answers = [[], rows]

    async def execute(self, _statement):
        rows = self.answers.pop(0)
        return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: rows))


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "espn, ours",
    [(e, o) for e, o, _ in SPELLINGS if o.split()[0] in ("LIU", "GW", "IUPUI")],
)
async def test_espns_game_joins_the_sportsbook_row(espn, ours):
    """The three that matched nothing: each of these games was stored twice."""
    row = _row(2, ours, external_id="book-2")
    found = await event_registry._structured_matches(
        _Session([row]),
        1,
        row.home_team_name,
        espn,
        TIP_OFF,
        claim=EventClaim("espn", "made-up-1", schedule_derived=True),
        same_game_only=True,
    )
    assert [event.id for event in found] == [2]


# ── the nightly check says which games ───────────────────────────────────────


def _truth(key, away, home):
    return ss.TruthGame(
        key=key,
        home=home,
        away=away,
        start=TIP_OFF,
        state="scheduled",
        raw_state="STATUS_SCHEDULED",
    )


def _ours(event_id, away, home, *, espn_id=None, copy_of=None):
    return ss.OurEvent(
        id=event_id,
        home_name=home,
        away_name=away,
        home_team_id=1,
        away_team_id=2,
        home_fk_name=home,
        away_fk_name=away,
        status="scheduled",
        home_score=None,
        away_score=None,
        commence_time=TIP_OFF,
        espn_id=espn_id,
        external_id=f"book-{event_id}",
        copy_of=copy_of,
    )


def _classified(truth, ours):
    findings, _stats = ss.reconcile(truth, ours, NCAAB, now=TIP_OFF)
    return ss.classify_findings(findings, NCAAB, now=TIP_OFF)


def _filed(monkeypatch, truth, ours):
    seen = {}
    monkeypatch.setattr(
        "app.tasks.sentinel_filing.reconcile_issue",
        lambda **kw: seen.update(kw) or {"action": "commented"},
    )
    ss.file_schedule_issue(
        {"classified": _classified(truth, ours), "window": "2020-12-15..2020-12-17"}
    )
    return seen


def test_each_run_names_the_game_it_found(monkeypatch):
    game = _truth("401", "Harbor Gulls", "Penn State Nittany Lions")
    rows = [
        _ours(71, "Harbor Gulls", "Penn State Nittany Lions", espn_id="401"),
        _ours(72, "Harbor Gulls", "Penn State Nittany Lions"),
    ]
    first = _filed(monkeypatch, [game], rows)

    game = _truth("402", "Ridge Otters", "Ohio State Buckeyes")
    rows = [
        _ours(81, "Ridge Otters", "Ohio State Buckeyes", espn_id="402"),
        _ours(82, "Ridge Otters", "Ohio State Buckeyes"),
    ]
    second = _filed(monkeypatch, [game], rows)

    for text in (first["red_comment"], first["red_body"]):
        assert "event 72 — Harbor Gulls @ Penn State" in text and "event 71" in text
    for text in (second["red_comment"], second["red_body"]):
        assert "event 82 — Ridge Otters @ Ohio State" in text and "event 81" in text
        assert "Harbor Gulls" not in text
    # The ticket is found, and closed, by this line; a refresh must keep it.
    assert ss.schedule_fingerprint("ncaab") in second["red_body"]


def test_a_long_list_is_cut_in_the_comment_and_says_so():
    lines = ss._found_lines([{"detail": f"event {i}"} for i in range(12)]).splitlines()
    assert lines[:2] == ["- event 0", "- event 1"]
    assert lines[-1].startswith("- …and 2 more")


class TestARowAlreadyMarkedAsACopy:
    """Readers get the kept game from it, so it is told, not counted."""

    GAME = _truth("401", "Harbor Gulls", "Penn State Nittany Lions")

    def test_it_is_explained_and_the_kept_row_still_pairs(self):
        found = _classified(
            [self.GAME],
            [
                _ours(72, "Harbor Gulls", "Penn State Nittany Lions", copy_of=71),
                _ours(71, "Harbor Gulls", "Penn State Nittany Lions", espn_id="401"),
            ],
        )
        assert found["real"] == []
        assert [f["event_id"] for f in found["explained"]] == [72]
        assert "copy of event 71" in found["explained"][0]["explained_by"]

    def test_without_the_mark_it_is_still_a_defect(self):
        found = _classified(
            [self.GAME],
            [
                _ours(72, "Harbor Gulls", "Penn State Nittany Lions"),
                _ours(71, "Harbor Gulls", "Penn State Nittany Lions", espn_id="401"),
            ],
        )
        assert [f["check"] for f in found["real"]] == ["schedule_duplicate"]

    def test_a_copy_of_nothing_does_not_hide_a_missing_game(self):
        findings, _ = ss.reconcile(
            [self.GAME],
            [_ours(72, "Harbor Gulls", "Penn State Nittany Lions", copy_of=99)],
            NCAAB,
            now=TIP_OFF,
        )
        assert "schedule_missing" in {f["check"] for f in findings}

    @pytest.mark.asyncio
    async def test_the_mark_is_read_from_the_rows_own_tags(self, monkeypatch):
        stored = SimpleNamespace(
            id=72,
            status="scheduled",
            home_team_name="A",
            away_team_name="B",
            home_team_id=1,
            away_team_id=2,
            home_score=None,
            away_score=None,
            commence_time=TIP_OFF,
            home_fk_name="A",
            away_fk_name="B",
            home_fk_espn_id=None,
            away_fk_espn_id=None,
            espn_id=None,
            statpal_fixture_id=None,
            external_id="book-72",
            event_tags=["provenance:source:odds_api", "provenance:duplicate-of:71"],
        )

        class _Ctx:
            async def __aenter__(self):
                async def execute(statement):
                    assert "event_tags" in str(statement)
                    return SimpleNamespace(all=lambda: [stored])

                return SimpleNamespace(execute=execute)

            async def __aexit__(self, *_exc):
                return False

        monkeypatch.setattr("app.tasks.base.get_task_session", lambda: _Ctx())
        rows = await ss.load_our_events(NCAAB, [TIP_OFF.date()])
        assert [(row.id, row.copy_of) for row in rows] == [(72, 71)]
