"""#16621 — the final public feed, including projected and cached cards."""

import json
import subprocess
import sys
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from importlib import import_module
from pathlib import Path

import pytest

from app.routes.title_feed_projection import _with_title_projection
from app.utils.container_nfl_leaders_cache import filter_week_leader_cards
from app.utils.feed_quality_debug import build_feed_quality_debug
from app.utils.feed_reasons import humanize_outcome_names_for_feed

flow_sentinel = import_module("app.tasks.flow_sentinel")


@pytest.mark.parametrize(
    "first", ["container_nfl_leaders_cache", "feed_opening_explanations"]
)
def test_cold_feed_check_does_not_load_the_roundup_builder_or_diagnostics(first):
    # A warm pytest process hides cycles. Exercise both the page and the
    # why-now floor, including imports deferred until the first real card.
    subprocess.run(
        [
            sys.executable,
            "-c",
            """
import sys
from importlib import import_module

import_module("app.utils." + sys.argv[1])
from app.utils.container_nfl_leaders_cache import filter_week_leader_cards
from app.utils.feed_market_quality import lacks_a_why_now

card = {"type": "futures", "reason": "", "data": {"name": "Birch result?"}}
assert lacks_a_why_now(card)
assert filter_week_leader_cards({"items": [card], "offset": 0}, 0)["items"] == [card]
for module in ("discover_opening_mix", "roundup_containers", "feed_quality_debug"):
    assert "app.utils." + module not in sys.modules, module
""",
            first,
        ],
        cwd=Path(__file__).resolve().parents[1],
        check=True,
    )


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
    # No substitute available. Preserve the card with no invented caption and report 19/20 honestly.
    short = serve([*cards[:19], item])
    assert short == [*cards[:19], item]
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


@pytest.mark.parametrize(
    "status, expected",
    [
        ("live", [0, 1, 2, 3, 4, 5]),
        ("in_progress", [0, 1, 2, 3, 4, 5]),
        ("completed", [1, 3, 4, 5, 0, 2]),
    ],
)
def test_guest_sports_slices_one_order_without_editing_the_shared_deck(status, expected):
    from app.utils.feed_cache import feed_edition_token, render_feed_page_from_base
    from app.utils.feed_opening_explanations import order_guest_sports_opening

    rows = [
        future(i) if i == 4 else {
            "type": "event",
            "context_summary": "Harbor led by four points at halftime." if i % 2 else "",
            "data": {"id": i, "status": status, "home_team": "Harbor"},
        }
        for i in range(6)
    ]
    base = {"items": rows, "total": len(rows), "edition": feed_edition_token(rows)}
    before = deepcopy(base)
    ordered = order_guest_sports_opening(rows)
    assert [row["data"]["id"] for row in ordered] == expected
    assert all(row is rows[row["data"]["id"]] for row in ordered)
    page = render_feed_page_from_base(base, limit=2, offset=2, guest_sports=True)
    assert page["edition"] == feed_edition_token(ordered)
    served = filter_week_leader_cards(page, 0, sports_mode=True)
    assert [row["data"]["id"] for row in served["items"]] == expected[2:4]
    assert served["items"][1]["reason"] == rows[expected[3]]["context_summary"]
    assert render_feed_page_from_base(base, limit=2, offset=2)["items"] == rows[2:4]
    assert base == before


def test_personalized_repairs_preserve_rank_and_cached_rows_across_both_windows():
    silent = {**future(1), "reason": ""}
    context = "The hearing moved to Friday."
    repairable = {**future(2), "reason": "", "context_summary": context}
    event = {"type": "event", "data": {"name": "Birch vs Vale"}}
    rows = [silent, event, *[future(i) for i in range(3, 21)], repairable]
    before = deepcopy(rows)

    def read(items, offset):
        page = {"items": items, "offset": offset, "personalized": True}
        return filter_week_leader_cards(page, 0)["items"]

    full = read(rows, 0)
    assert full == read(rows[:20], 0) + read(rows[20:], 20)
    assert full[:20] == rows[:20]
    assert full[20] == {**repairable, "reason": context}  # 20th standalone future
    assert rows == before
    assert read(full, 0) is full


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
    assert [c["reason"] for c in served[:2]] == [context, "Vale 2, Birch 4"]
    assert served[2:] == cards[2:]
    assert [c["reason"] for c in served[2:]] == ["Birch 2 result?", "", ""]
    assert measured(served[:2])["explanation_ok_count"] == 1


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
    assert served[1:20] == cards
    assert served[20:] == [rows[-1]]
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
    assert len(served) == 1
    assert served[0]["reason"] == (expected if expected else "")
    card["data"]["outcome_prices_are_independent"] = True
    independent_served = serve([card])
    assert len(independent_served) == 1
    assert independent_served[0]["reason"] == ""


def test_unnamed_future_cannot_hide_in_a_real_deck():
    cards = [future(i) for i in range(20)]
    blank = {"type": "futures", "data": {"id": 901}}
    assert serve([blank, *cards]) == [*cards, blank]
    assert serve([blank, *cards[:19]]) == [*cards[:19], blank]


@pytest.mark.parametrize("movement", [None, 0.0])
@pytest.mark.parametrize("size", [1, 20, 50])
def test_binary_quote_survives_without_claiming_a_move(movement, size):
    # #4079. The feed has already humanized the two Yes/No names.
    card = future(91)
    card.update(reason="", context_summary="")
    data = card["data"]
    data.update(
        name="Will the footbridge reopen?",
        price_observed_at=datetime(2032, 1, 2, 3, 15, tzinfo=UTC).isoformat(),
        outcome_count=2,
        top_outcomes=humanize_outcome_names_for_feed(
            [
                {"name": side, "probability": 0.5, "movement": movement}
                for side in ("Yes", "No")
            ],
            "Will the footbridge reopen?",
        ),
    )
    rows = [card, *(future(i) for i in range(size - 1))]
    before = deepcopy(rows)
    result = serve(rows)
    assert len(result) == size
    assert result[0]["reason"] == (
        "The oldest dated price shown is from Jan 1, 2032 at 7:15 PM PST."
    )
    assert result[0]["context_summary"] == result[0]["reason"]
    assert result[0]["data"] == before[0]["data"]
    assert result[0]["data"]["top_outcomes"][0]["movement"] == movement
    assert rows == before
    assert measured(result)["explanation_ok_count"] == min(size, 20)
    assert serve(result) == result


def test_missing_or_partial_quotes_supply_no_price_context():
    card = future(91)
    card["reason"] = ""
    data = card["data"]
    data["outcome_count"] = 2
    data["top_outcomes"].append({"name": "No", "probability": 0.4})
    for stamp in (None, "invalid", datetime(2032, 1, 2).isoformat()):
        data["price_observed_at"] = stamp
        served = serve([card])
        assert len(served) == 1 and served[0]["reason"] == ""
        assert measured(served)["explanation_ok_count"] == 0
    data["price_observed_at"] = datetime(2032, 1, 2, tzinfo=UTC).isoformat()
    data["top_outcomes"][0]["probability"] = None
    served = serve([card])
    assert len(served) == 1 and served[0]["reason"] == ""
    assert measured(served)["explanation_ok_count"] == 0


def test_scheduled_game_keeps_its_rank_without_records_or_a_movement():
    # #1927. A low score can affect this game's position, never its admission.
    game = {
        "type": "event",
        "score": 8,
        "reason": "",
        "headline": None,
        "data": {
            "id": 44,
            "away_team": "Vale",
            "home_team": "Birch",
            "status": "scheduled",
            "commence_time": datetime(2032, 7, 2, 19, 5, tzinfo=UTC).isoformat(),
            "away_team_data": {"record": "0-0"},
            "home_team_data": None,
        },
    }
    cards = [future(i) for i in range(19)]
    before = deepcopy(game)
    for rows in ([game], [*cards, game], [*cards, game, future(92)]):
        served = serve(rows)
        assert [row["data"] for row in served] == [row["data"] for row in rows]
        scheduled = served[rows.index(game)]
        assert scheduled["score"] == 8
        assert scheduled["reason"] == (
            "Scheduled for Jul 2, 2032 at 12:05 PM PDT."
        )
        assert game == before

    game["data"]["start_is_tbd"] = True
    assert serve([game])[0]["reason"] == "The start time has yet to be confirmed."
    game["data"].update(
        away_team_data={"record": "12-7"}, home_team_data={"record": "8-11"}
    )
    assert serve([game])[0]["reason"] == "Vale 12-7 · Birch 8-11"


@pytest.mark.parametrize(
    "archive, before",
    [
        ("d388-7844b/aftercheck-7844a-feed-200.json", 19),
        ("d392-6985/aftercheck-7844b-feed-2225Z.json", 18),
        ("d393-7872/feed-2315Z.json", 18),
    ],
)
def test_sentinel_archives_keep_all_fifty_and_explain_twenty(archive, before):
    path = Path(__file__).resolve().parents[2] / "artifacts" / archive
    items = json.loads(path.read_text(encoding="utf-8"))["items"][:50]
    assert measured(items)["explanation_ok_count"] == before
    served = serve(items)
    assert len(served) == len(items) == 50
    assert measured(served)["explanation_ok_count"] == 20
