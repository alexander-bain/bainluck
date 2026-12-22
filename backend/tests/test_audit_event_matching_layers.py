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
            return b'{"items": []}'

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
    assert receipt["layer1_event_existence"]["events"] == 0
