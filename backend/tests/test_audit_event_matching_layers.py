"""#12516 — the four-layer event matching audit reads the SERVED shape.

`scripts/audit_event_matching.py` audits the public payloads, so its schema is
what `/api/feed`, `/api/events/{id}/game-markets` and `/related-futures` serve.
It had drifted silently (no error, wrong count): L1 read two keys the feed card
no longer carries and counted the derived blend as a source, and L2/L4 walked
five of the seven game-markets sections.

Two kinds of guard live here:

* CONTRACT — each read is tied to its producer (`format_event_data`, the
  registry, `_build_game_markets`), so the next rename fails this file instead
  of quietly zeroing a layer.
* PLANTED DEFECTS — one synthetic defect per layer, each detected, with a
  healthy sibling that stays healthy (gotcha #42/#43: both directions).
"""

from __future__ import annotations

import inspect
import json
import re
from datetime import datetime, timezone

import pytest

import scripts.audit_event_matching as aem
from app.config.win_prob_sources import WIN_PROB_SOURCES
from app.utils.feed_scoring import format_event_data

# A fixed, far-past clock: nothing in this file branches on today (gotcha #44).
FROZEN_NOW = datetime(2020, 3, 4, 5, 6, tzinfo=timezone.utc)


def _card(**overrides) -> dict:
    """A real feed game card from the real producer."""
    kwargs = dict(
        event_id=101,
        external_id="ext-101",
        sport_key="baseball_mlb",
        sport_name="MLB",
        home_team="Home Club",
        away_team="Away Club",
        commence_time=FROZEN_NOW,
        status="scheduled",
        home_score=None,
        away_score=None,
        current_home_prob=0.6,
        current_away_prob=0.4,
        opening_home_prob=None,
        opening_away_prob=None,
        opening_favorite=None,
        win_probability_sources=None,
        prob_source="aggregate",
        game_clock=None,
        period=None,
        broadcast_info=None,
        highlight_label=None,
        raw_ei=None,
        inline_tags=[],
        ended_at=None,
    )
    kwargs.update(overrides)
    return format_event_data(**kwargs)


# ── CONTRACT ────────────────────────────────────────────────────────────────


def test_l1_reads_sources_off_a_real_feed_card():
    card = _card(
        win_probability_sources={
            "kalshi": {"value": 0.61, "updated_at": "2020-03-04T05:00:00Z"},
            "espn": 0.58,
            "bainluck_aggregate": 0.6,  # the blend — not a source
            "final_result": 1.0,  # the settlement — not a source
            "stat_model": 0.55,  # ours — not an outside source
        },
        bookmaker_count=7,
    )
    assert aem.event_sources(card) == ["betting", "espn", "kalshi"]


def test_l1_bookmaker_consensus_is_read_where_the_card_serves_it():
    card = _card(bookmaker_count=5)
    assert "bookmaker_odds" not in card  # the key the old audit read
    assert aem.event_sources(card) == ["betting"]
    assert aem.event_sources(_card(bookmaker_count=0)) == []


def test_coverage_sources_are_registry_keys_and_never_derived_ones():
    assert aem.COVERAGE_SOURCES <= set(WIN_PROB_SOURCES)
    for derived in ("bainluck_aggregate", "final_result", "stat_model"):
        assert derived in WIN_PROB_SOURCES
        assert derived not in aem.COVERAGE_SOURCES
    market = {
        k for k, v in WIN_PROB_SOURCES.items() if v.get("source_type") == "market"
    }
    assert aem.MARKET_SOURCES == market


def test_game_market_sections_match_what_the_route_serves():
    from app.routes import events

    src = inspect.getsource(events._build_game_markets)
    # The empty-book branch lists every list-valued section literally.
    empty_lists = set(re.findall(r'"(\w+)": \[\]', src))
    not_market_sections = {"props_script", "closed_winner_market_ids"}
    assert empty_lists - not_market_sections == set(aem.GAME_MARKET_SECTIONS)
    for section in aem.GAME_MARKET_SECTIONS:
        assert f'"{section}":' in src


def test_related_futures_keys_match_what_the_route_serves():
    from app.routes import events

    src = inspect.getsource(events._build_related_futures)
    for key in ("home_team_futures", "away_team_futures"):
        assert f'"{key}"' in src


# ── LAYER 1 — event existence ───────────────────────────────────────────────


def test_l1_planted_unpriced_card_is_flagged_and_covered_card_is_not():
    covered = _card(
        event_id=1,
        win_probability_sources={"kalshi": 0.6, "polymarket": 0.62},
        bookmaker_count=4,
    )
    blend_only = _card(  # PLANTED: only derived keys, no outside price
        event_id=2,
        current_home_prob=None,
        current_away_prob=None,
        win_probability_sources={"bainluck_aggregate": 0.6, "final_result": 1.0},
    )
    out = aem.evaluate_layer1([covered, blend_only])
    assert out["events"] == 2
    assert out["full_coverage"] == 1
    assert out["partial_coverage"] == 1
    assert out["no_market_source"] == 1
    assert out["by_source_count"] == {"0": 1, "3": 1}


# ── LAYER 2 — market → event linkage ────────────────────────────────────────

EVENT = {
    "id": 7,
    "sport": "baseball_mlb",
    "home_team": "Home Club",
    "away_team": "Away Club",
}


def _gm(event_id=7, home="Home Club", away="Away Club", **sections):
    body = {"event_id": event_id, "home_team": home, "away_team": away}
    for s in aem.GAME_MARKET_SECTIONS:
        body[s] = sections.get(s, [])
    return body


K_HITS = {"source": "kalshi", "market_name": "Player A: Hits"}
K_HR = {"source": "kalshi", "market_name": "Player B: Home Run"}
K_K = {"source": "kalshi", "market_name": "Player C: Strikeouts"}
TOTAL = {"source": "betting", "market_name": "Total Runs"}
SPREAD = {"source": "betting", "market_name": "Run Line"}


def test_l2_linked_sibling_stays_linked():
    out = aem.evaluate_layer2_event(EVENT, _gm(player_props=[K_HITS]))
    assert out == {"status": "linked", "kalshi_markets": 1, "items": 1}


def test_l2_planted_unlinked_game_is_flagged():
    out = aem.evaluate_layer2_event(EVENT, _gm(totals=[TOTAL]))
    assert out["status"] == "unlinked"


@pytest.mark.parametrize(
    "gm",
    [
        _gm(event_id=8, player_props=[K_HITS]),  # PLANTED: answers for another event
        _gm(home="Other Side", player_props=[K_HITS]),  # PLANTED: other teams
    ],
)
def test_l2_planted_mislinked_payload_is_flagged(gm):
    assert aem.evaluate_layer2_event(EVENT, gm)["status"] == "mislinked"


def test_l2_failed_fetch_is_its_own_status_never_unlinked():
    assert aem.evaluate_layer2_event(EVENT, {})["status"] == "endpoint_failed"


@pytest.mark.parametrize("section", ["period_markets", "matchups"])
def test_l2_reads_the_sections_the_old_audit_could_not_see(section):
    out = aem.evaluate_layer2_event(EVENT, _gm(**{section: [K_HITS]}))
    assert out["status"] == "linked"
    assert out["kalshi_markets"] == 1


# ── LAYER 3 — futures surfacing ─────────────────────────────────────────────

FULL_MLB = [
    {"clean_label": "World Series Champion", "source": "kalshi"},
    {"clean_label": "NL Champion", "source": "kalshi"},
    {"clean_label": "NL East Winner", "source": "polymarket"},
    {"clean_label": "Make Playoffs", "source": "kalshi"},
]


def test_l3_complete_sibling_stays_complete():
    rf = {"home_team_futures": FULL_MLB, "away_team_futures": FULL_MLB}
    assert aem.evaluate_layer3_event(EVENT, rf) == {
        "status": "complete",
        "missing": [],
        "leaks": 0,
    }


def test_l3_planted_missing_future_is_named_by_side_and_type():
    rf = {
        "home_team_futures": FULL_MLB,
        "away_team_futures": FULL_MLB[:1] + FULL_MLB[2:],
    }
    out = aem.evaluate_layer3_event(EVENT, rf)
    assert out["status"] == "missing"
    assert out["missing"] == ["away_pennant"]


def test_l3_planted_wrong_sport_leak_is_flagged():
    leak = {"clean_label": "Stanley Cup Champion", "source": "kalshi"}
    rf = {"home_team_futures": FULL_MLB + [leak], "away_team_futures": FULL_MLB}
    out = aem.evaluate_layer3_event(EVENT, rf)
    assert out["status"] == "leak"
    assert out["leaks"] == 1


def test_l3_failed_fetch_is_its_own_status():
    assert aem.evaluate_layer3_event(EVENT, {})["status"] == "endpoint_failed"


# ── LAYER 4 — market completeness ───────────────────────────────────────────


def test_l4_complete_sibling_stays_complete():
    gm = _gm(player_props=[K_HITS, K_HR, K_K], totals=[TOTAL], spreads=[SPREAD])
    out = aem.evaluate_layer4_event(EVENT, gm)
    assert out == {
        "status": "complete",
        "missing_sections": [],
        "missing_kalshi_types": [],
    }


def test_l4_planted_missing_section_is_named():
    gm = _gm(player_props=[K_HITS, K_HR, K_K], totals=[TOTAL])
    out = aem.evaluate_layer4_event(EVENT, gm)
    assert out["status"] == "incomplete"
    assert out["missing_sections"] == ["spreads"]
    assert out["missing_kalshi_types"] == []


def test_l4_planted_missing_kalshi_type_is_named():
    gm = _gm(player_props=[K_HITS, K_HR], totals=[TOTAL], spreads=[SPREAD])
    out = aem.evaluate_layer4_event(EVENT, gm)
    assert out["status"] == "incomplete"
    assert out["missing_kalshi_types"] == ["strikeouts"]


# ── RECEIPT — deterministic and aggregate-only ──────────────────────────────


def _frozen_world():
    live_ok = {
        **EVENT,
        "id": 1,
        "status": "live",
        "win_probability_sources": {"kalshi": 0.6, "espn": 0.55},
    }
    live_bad = {
        **EVENT,
        "id": 2,
        "status": "live",
        "win_probability_sources": {"bainluck_aggregate": 0.6},
    }
    gms = {
        1: _gm(
            event_id=1,
            player_props=[K_HITS, K_HR, K_K],
            totals=[TOTAL],
            spreads=[SPREAD],
        ),
        2: _gm(event_id=2, totals=[TOTAL]),
    }
    rfs = {
        1: {"home_team_futures": FULL_MLB, "away_team_futures": FULL_MLB},
        2: {"home_team_futures": FULL_MLB, "away_team_futures": []},
    }
    return [live_ok, live_bad], gms, rfs


def test_receipt_counts_every_planted_defect_once():
    events, gms, rfs = _frozen_world()
    receipt = aem.build_four_layer_receipt(
        events,
        gms.get,
        rfs.get,
        now=FROZEN_NOW,
    )
    assert receipt["measured_at"] == "2020-03-04T05:06Z"
    assert receipt["layer1_event_existence"]["no_market_source"] == 1
    l2 = receipt["layer2_market_linkage"]
    assert (l2["linked"], l2["unlinked"], l2["sampled"]) == (1, 1, 2)
    l3 = receipt["layer3_futures_surfacing"]
    assert (l3["complete"], l3["missing"]) == (1, 1)
    assert l3["missing_by_type"] == {
        "championship": 1,
        "pennant": 1,
        "division": 1,
        "make_playoffs": 1,
    }
    l4 = receipt["layer4_market_completeness"]
    assert l4["games"] == "live"
    assert (l4["complete"], l4["incomplete"]) == (1, 1)
    assert l4["missing_sections"] == {"player_props": 1, "spreads": 1}


def test_receipt_is_deterministic_and_names_no_market_or_team():
    events, gms, rfs = _frozen_world()
    first = aem.build_four_layer_receipt(events, gms.get, rfs.get, now=FROZEN_NOW)
    second = aem.build_four_layer_receipt(events, gms.get, rfs.get, now=FROZEN_NOW)
    assert first == second
    text = json.dumps(first)
    for private in ("Home Club", "Away Club", "Player A", "World Series", '"id"'):
        assert private not in text


def test_api_base_flag_reaches_the_fetcher(monkeypatch, capsys):
    """The old override set the attribute on a second module object."""
    seen: list[str] = []

    class _Resp:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self):
            # One game of a sport the later layers do not read: a single request.
            return json.dumps(
                {"items": [{"type": "event", "data": _card(sport_key="soccer_epl")}]}
            ).encode()

    def _fake_urlopen(req, timeout=0):
        seen.append(req.full_url)
        return _Resp()

    monkeypatch.setattr(aem, "API_BASE", aem.API_BASE)  # restored after the test
    monkeypatch.setattr(aem, "urlopen", _fake_urlopen)
    monkeypatch.setattr(
        "sys.argv",
        [
            "audit_event_matching.py",
            "--self-check",
            "--json",
            "--api-base",
            "http://audit.test",
        ],
    )
    aem.main()
    assert seen and all(u.startswith("http://audit.test/") for u in seen)
    receipt = json.loads(capsys.readouterr().out)
    assert receipt["layer1_event_existence"]["events"] == 1


def test_l4_takes_games_being_played_first_and_the_next_to_start_when_none_is():
    def _event(event_id: int, status: str, start: str, sport: str = "basketball_nba"):
        return {
            "id": event_id,
            "sport": sport,
            "status": status,
            "commence_time": start,
        }

    late = _event(1, "scheduled", "2020-03-05T03:00:00+00:00")
    early = _event(2, "scheduled", "2020-03-04T23:00:00+00:00")
    over = _event(3, "completed", "2020-03-04T01:00:00+00:00")
    other = _event(4, "live", "2020-03-04T04:00:00+00:00", sport="soccer_epl")
    live = _event(5, "live", "2020-03-04T04:30:00+00:00")

    kind, games = aem.layer4_games([late, over, other, early], 3)
    assert (kind, [g["id"] for g in games]) == ("next_to_start", [2, 1])
    kind, games = aem.layer4_games([late, over, other, early, live], 3)
    assert (kind, [g["id"] for g in games]) == ("live", [5])
    assert aem.layer4_games([over, other], 3) == ("none", [])


# ── LAYER 4 — full-game types only (review of #16337 at 60175db45f) ─────────
#
# The old name-only classifier read any title containing "winner" or "game" as
# the game's moneyline: an NHL period winner completed L4, and so did a game
# total. Types are now read the way the game page reads them: the served
# section and `market_type`, then the page's own classifier; segments never
# stand for the full game.

NHL_EVENT = {
    "id": 9,
    "sport": "icehockey_nhl",
    "home_team": "Home",
    "away_team": "Away",
}
NBA_EVENT = {
    "id": 10,
    "sport": "basketball_nba",
    "home_team": "Home",
    "away_team": "Away",
}
NHL_PROP = {"source": "kalshi", "market_name": "Player D: Goals"}
NHL_TOTAL = {"source": "betting", "market_name": "Total Goals"}
PERIOD_WINNER = {"source": "kalshi", "market_name": "Away vs Home: 2nd Period Winner"}
GAME_WINNER = {"source": "kalshi", "market_name": "Away vs Home: Game Winner"}
NBA_TOTAL = {"source": "kalshi", "market_name": "Away vs Home: Total Points"}


def _nhl(**sections):
    return _gm(
        event_id=9,
        home="Home",
        away="Away",
        player_props=[NHL_PROP],
        totals=[NHL_TOTAL],
        **sections,
    )


def test_l4_nhl_without_a_full_game_winner_is_incomplete():
    out = aem.evaluate_layer4_event(NHL_EVENT, _nhl())
    assert out["missing_kalshi_types"] == ["moneyline"]


def test_l4_a_period_winner_never_stands_for_the_game():
    out = aem.evaluate_layer4_event(NHL_EVENT, _nhl(other=[PERIOD_WINNER]))
    assert out["status"] == "incomplete"
    assert out["missing_kalshi_types"] == ["moneyline"]


def test_l4_positive_control_a_real_game_winner_completes_it():
    for extra in ([GAME_WINNER], [PERIOD_WINNER, GAME_WINNER]):
        out = aem.evaluate_layer4_event(NHL_EVENT, _nhl(other=extra))
        assert out == {
            "status": "complete",
            "missing_sections": [],
            "missing_kalshi_types": [],
        }


def test_l4_a_game_total_never_stands_for_the_winner():
    gm = _gm(event_id=10, home="Home", away="Away", totals=[NBA_TOTAL])
    assert aem.kalshi_types_in_payload(gm) == {"total_runs"}
    out = aem.evaluate_layer4_event(NBA_EVENT, gm)
    assert "moneyline" in out["missing_kalshi_types"]


@pytest.mark.parametrize(
    "row,section,expected",
    [
        (GAME_WINNER, "other", {"moneyline"}),
        (PERIOD_WINNER, "other", set()),
        # A served label wins over the title's words.
        ({**GAME_WINNER, "market_type": "half_winner"}, "other", set()),
        ({**PERIOD_WINNER, "market_type": "moneyline"}, "other", set()),
        # A period section is never the full game, whatever the row says.
        ({**GAME_WINNER, "market_type": "moneyline"}, "period_markets", set()),
        (
            {"source": "kalshi", "market_name": "Away vs Home: Spread"},
            "spreads",
            {"spread"},
        ),
        (
            {"source": "kalshi", "market_name": "Away vs Home: First 5 Innings Total"},
            "other",
            {"first_5"},
        ),
        ({**GAME_WINNER, "source": "polymarket"}, "other", set()),
    ],
)
def test_l4_row_types_follow_the_served_section_and_label(row, section, expected):
    assert aem.kalshi_row_types(row, section) == expected


# ── LAYER 4 — combined stats never stand for standalone hits ────────────────
# (review of #16337 at 38ee3f4b24: a hits + runs + RBIs row made the required
# standalone hits market look present.)

COMBINED_HRR = {
    "source": "kalshi",
    "market_name": "Away Club vs Home Club: Player A: Hits + Runs + RBIs",
    "outcome_name": "Player A: 2+",
    "threshold": 1.5,
    "probability": 0.41,
}
STANDALONE_HITS = {
    "source": "kalshi",
    "market_name": "Away Club vs Home Club: Player A: Hits",
    "outcome_name": "Player A: 1+",
    "threshold": 0.5,
    "probability": 0.62,
}


def test_l4_three_game_receipt_counts_only_standalone_hits():
    events, gms = [], {}
    for gid, extra in ((21, []), (22, [COMBINED_HRR]), (23, [STANDALONE_HITS])):
        events.append({**EVENT, "id": gid, "status": "live"})
        gms[gid] = _gm(
            event_id=gid,
            player_props=[K_HR, K_K, *extra],
            totals=[TOTAL],
            spreads=[SPREAD],
        )
    receipt = aem.build_four_layer_receipt(
        events,
        gms.get,
        lambda _id: {},
        l2_sample=0,
        l3_sample=0,
        l4_sample=3,
        now=FROZEN_NOW,
    )
    l4 = receipt["layer4_market_completeness"]
    assert (l4["sampled"], l4["complete"], l4["incomplete"]) == (3, 1, 2)
    assert l4["missing_kalshi_types"] == {"player_hits": 2}
    assert l4["missing_sections"] == {}
    assert receipt["layer2_market_linkage"]["sampled"] == 0
    assert receipt["layer3_futures_surfacing"]["sampled"] == 0


@pytest.mark.parametrize(
    "name,expected",
    [
        ("Player A: Hits", {"player_hits"}),
        ("Player A: 2+ Hits", {"player_hits"}),  # a threshold, not a combination
        ("Player A: Hits + Runs + RBIs", {"hits_runs_rbis"}),
        ("Hits + Runs + RBIs", {"hits_runs_rbis"}),  # no player prefix
        ("Away vs Home: Player A Hits + Runs + RBIs", {"hits_runs_rbis"}),
        ("Player A: H+R+RBI", {"hits_runs_rbis"}),
        ("Player A: Hits, Runs & RBIs", {"hits_runs_rbis"}),
        ("Player B: 1+ Home Runs", {"home_runs"}),
        ("Player C: Strikeouts", {"strikeouts"}),
    ],
)
def test_l4_player_prop_stat_is_read_whole(name, expected):
    row = {"source": "kalshi", "market_name": name}
    assert aem.kalshi_row_types(row, "player_props") == expected
