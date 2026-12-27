"""#16621 — the final public feed, including projected and cached cards."""

from copy import deepcopy
from datetime import UTC, datetime, timedelta
from importlib import import_module

import pytest

from app.routes.title_feed_projection import _with_title_projection
from app.utils.container_nfl_leaders_cache import filter_week_leader_cards
from app.utils.feed_quality_debug import build_feed_quality_debug

flow_sentinel = import_module("app.tasks.flow_sentinel")


def future(key):
    return {
        "type": "futures",
        "reason": f"Birch {key} gained five points today",
        "headline": None,
        "data": {
            "id": key,
            "name": f"Birch {key} result?",
            "status": "open",
            "top_outcomes": [{"name": "Yes", "probability": 0.6}],
        },
    }


def measured(items):
    futures = [i for i in items if i.get("type") == "futures"]
    return build_feed_quality_debug(futures, ground_truth_items=[], top_n=20)["summary"]


def serve(items, offset=0):
    return filter_week_leader_cards({"items": items, "offset": offset}, 0)["items"]


def test_projected_field_loses_old_copy_but_gets_a_fact_from_the_new_rows():
    rows = [
        {"id": i, "name": name, "probability": p}
        for i, (name, p) in enumerate(
            [("Cedar", 0.384), ("Linden", 0.352), ("Elm", 0.264)], 1
        )
    ]
    projected = _with_title_projection(
        future(19),
        {
            "top_outcomes": rows,
            "sources": ["venue"],
            "outcome_prices_are_independent": False,
        },
    )
    items = [future(i) for i in range(19)] + [projected]
    assert measured(items)["explanation_ok_count"] == 19
    assert {"metric": "explanation-coverage@20", "value": 19, "target": 20} in (
        flow_sentinel.feed_quality_failures(measured(items))
    )
    before = deepcopy(items)
    served = serve(items)
    assert measured(served)["explanation_ok_count"] == 20
    assert served[-1]["reason"] == "3 percentage points separate Cedar and Linden."
    assert served[-1]["data"] == projected["data"]
    assert served[-1]["headline"] is None
    assert items == before
    assert serve(served) == served


@pytest.mark.parametrize(
    "kind",
    [
        "futures",
        "event",
        "tournament",
        "concept",
        "collection",
        "theme",
        "comparison",
        "roundup",
    ],
)
def test_no_explanation_yields_the_slot_without_reordering_good_cards(kind):
    item = future(23)
    item.update(
        type="bundle" if kind in ("theme", "comparison", "roundup") else kind,
        headline="Live",
        reason="  ",
        data={"name": "North field", "kind": kind},
    )
    cards = [future(i) for i in range(20)]
    served = serve([*cards[:7], item, *cards[7:]])
    assert served[:20] == cards
    assert served[20:] == [item]
    assert measured(served)["explanation_ok_count"] == 20
    # No substitute available. No filler, phantom twentieth card, or false pass.
    short = serve([*cards[:19], item])
    assert short == cards[:19]
    assert measured(short)["explanation_ok_count"] == 19


def test_mixed_page_and_first_twenty_standalone_futures_are_different_windows():
    bundles = [
        {
            "type": "bundle",
            "headline": None,
            "reason": "",
            "data": {
                "title": "Regional results",
                "kind": "comparison",
                "shared_question": "Which region has the closest result?",
                "items": [future(i), future(i + 10)],
            },
        }
        for i in range(8)
    ]
    cards = [future(i) for i in range(20)]
    silent = {**future(40), "headline": "New favorite", "reason": ""}
    served = serve(bundles + cards[:15] + [silent] + cards[15:])
    assert measured(served)["explanation_ok_count"] == 20
    assert [c for c in served if c["type"] == "futures"] == cards + [silent]
    assert served[0]["reason"] == bundles[0]["data"]["shared_question"]


def test_context_and_score_survive_without_turning_a_status_or_title_into_copy():
    context = "An appeal was filed this morning."
    cards = [
        {**future(1), "reason": "", "context_summary": context},
        {
            "type": "event",
            "headline": "Live",
            "reason": "",
            "data": {
                "home_team": "Birch",
                "away_team": "Vale",
                "home_score": 4,
                "away_score": 2,
                "status": "completed",
            },
        },
        {**future(2), "reason": "Birch 2 result?"},
        {**future(3), "reason": "", "headline": "  "},
        {**future(4), "reason": "", "headline": "60% chance"},
    ]
    served = serve(cards)
    assert [c["reason"] for c in served] == [context, "Vale 2, Birch 4"]
    assert measured(served)["explanation_ok_count"] == 1


@pytest.mark.parametrize("size, blank", [(19, False), (20, True), (22, False)])
async def test_sentinel_reports_missing_sample_separately_from_missing_copy(
    monkeypatch, size, blank
):
    rows = [future(i) for i in range(size)]
    if blank:
        rows[4]["reason"] = ""

    async def offline(client, path, *args, **kwargs):
        if path == "/api/feed":
            return {"items": [{"type": "bundle", "data": {"title": "Field"}}] + rows}
        if "weather" in path:
            return [{}]
        return {"total_markets": 1}

    monkeypatch.setattr(flow_sentinel, "_get_json", offline)
    result = await flow_sentinel._run_category_discover(None)
    assert result["evidence"]["futures_examined"] == min(size, 20)
    assert result["evidence"]["unexplained_futures"] == int(blank)
    assert result["evidence"]["futures_shortfall"] == max(0, 20 - size)
    assert any(
        "explanation-coverage@20=19" in f["detail"] for f in result["failures"]
    ) == (blank or size < 20)


def test_context_only_and_missing_keys_cannot_bypass_either_window():
    cards = [future(i) for i in range(19)]
    rows = [
        {
            "type": "bundle",
            "data": {
                "title": "Regional results",
                "roundup": {
                    "rows": [{"label": "Coast"}, {"label": "Valley"}],
                },
            },
        },
        *cards,
        {"type": "futures", "data": {"id": 90, "name": "Who wins?", "status": "open"}},
    ]
    served = serve(rows)
    assert served[0]["reason"] == "Compare Coast and Valley."
    assert served[1:] == cards
    assert measured(served)["explanation_ok_count"] == 19
    assert serve(rows, offset=20) is rows
    assert serve([rows[-1], *cards], offset=19) == [cards[0], rows[-1], *cards[1:]]


@pytest.mark.parametrize(
    "second, expected",
    [
        (0.355, "One percentage point separates Cedar and Elm."),
        (0.369, "Cedar and Elm are both shown at 37%."),
        (None, None),
        (0.38, None),
    ],
)
def test_only_explain_a_supported_gap_in_the_visible_order(second, expected, monkeypatch):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            stamp = datetime(2032, 1, 1, tzinfo=UTC)
            return stamp.astimezone(tz) if tz else stamp.replace(tzinfo=None)

    monkeypatch.setattr("app.utils.feed_reasons.datetime", Clock)
    card = future(31)
    card.update(reason="", context_summary="Resolves within a month")
    card["data"].update(
        representation="verified_title",
        resolution_date=(Clock.now(UTC) + timedelta(days=20)).isoformat(),
        top_outcomes=[
            {"name": "Cedar", "probability": 0.372},
            {"name": "Elm", "probability": second},
        ],
    )
    served = serve([card])
    assert [row["reason"] for row in served] == ([expected] if expected else [])
    card["data"]["outcome_prices_are_independent"] = True
    assert serve([card]) == []


def test_unnamed_future_cannot_hide_in_a_real_deck():
    cards = [future(i) for i in range(20)]
    blank = {"type": "futures", "data": {"id": 901}}
    assert serve([blank, *cards]) == [*cards, blank]
    assert serve([blank, *cards[:19]]) == cards[:19]
