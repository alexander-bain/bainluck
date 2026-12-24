"""Tests for promoting open, contested title-owned markets over minor outcome hits in Search."""

from __future__ import annotations

from app.utils.search_instant_page import promote_market


def test_promotes_trump_title_market_over_minor_award_outcome():
    award = {
        "id": 1,
        "name": "Nobel Peace Prize Winner 2027",
        "status": "open",
        "category": "",
        "top_outcomes": [{"name": "Donald Trump", "probability": 0.14}],
    }
    title_hit = {
        "id": 2,
        "name": "Donald Trump out as President? (Excluding death)",
        "status": "open",
        "category": "",
        "top_outcomes": [{"name": "Yes", "probability": 0.22}],
    }
    payload = {
        "query": "trump",
        "pagination": {"page": 1},
        "futures": [award, title_hit],
        "futures_families": [
            {"headline": award, "members": [award]},
            {"headline": title_hit, "members": [title_hit]},
        ],
    }
    out = promote_market(payload)
    assert [m["id"] for m in out["futures"]] == [2, 1]
    assert out["futures_families"][0]["headline"]["id"] == 2


def test_promotes_taylor_swift_title_market_over_non_leading_outcome():
    grammy = {
        "id": 10,
        "name": "Grammy Winner: Song Of The Year",
        "status": "open",
        "category": "",
        "top_outcomes": [
            {"name": "Another Artist", "probability": 0.41},
            {"name": "Taylor Swift", "probability": 0.18},
        ],
    }
    ts_market = {
        "id": 11,
        "name": "Taylor Swift pregnant by...?",
        "status": "open",
        "category": "",
        "top_outcomes": [{"name": "Yes", "probability": 0.30}],
    }
    payload = {
        "query": "taylor swift",
        "pagination": {"page": 1},
        "futures": [grammy, ts_market],
    }
    out = promote_market(payload)
    assert [m["id"] for m in out["futures"]] == [11, 10]


def test_preserves_dominant_leading_outcome_favorite():
    award = {
        "id": 20,
        "name": "Nobel Peace Prize Winner 2027",
        "status": "open",
        "category": "",
        "top_outcomes": [{"name": "Donald Trump", "probability": 0.48}],
    }
    other = {
        "id": 21,
        "name": "Will Donald Trump visit Mars?",
        "status": "open",
        "category": "",
        "top_outcomes": [{"name": "Yes", "probability": 0.08}],
    }
    payload = {
        "query": "trump",
        "pagination": {"page": 1},
        "futures": [award, other],
    }
    out = promote_market(payload)
    assert [m["id"] for m in out["futures"]] == [20, 21]


def test_skips_league_alias_page2_and_settled_candidates():
    non_title = {
        "id": 30,
        "name": "Award Market",
        "status": "open",
        "category": "",
        "top_outcomes": [{"name": "Trump", "probability": 0.10}],
    }
    settled_title = {
        "id": 31,
        "name": "Trump 2026 event",
        "status": "open",
        "category": "",
        "top_outcomes": [{"name": "Yes", "probability": 0.99}],
    }
    assert [
        m["id"]
        for m in promote_market(
            {"query": "trump", "pagination": {"page": 1}, "futures": [non_title, settled_title]}
        )["futures"]
    ] == [30, 31]

    # Page 2 untouched.
    open_title = {
        "id": 32,
        "name": "Trump news",
        "status": "open",
        "category": "",
        "top_outcomes": [{"name": "Yes", "probability": 0.50}],
    }
    assert [
        m["id"]
        for m in promote_market(
            {"query": "trump", "pagination": {"page": 2}, "futures": [non_title, open_title]}
        )["futures"]
    ] == [30, 32]

    # League query untouched.
    assert [
        m["id"]
        for m in promote_market(
            {"query": "nba trump", "pagination": {"page": 1}, "futures": [non_title, open_title]}
        )["futures"]
    ] == [30, 32]
