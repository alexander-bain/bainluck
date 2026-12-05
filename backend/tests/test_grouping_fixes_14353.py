"""Tests for the four owner-approved #14353 grouping quality fixes (Dec 4 morning batch)."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from app.utils.container_machinery import (
    _CANDIDATES_DIR,
    _compute_member_number_parity,
    _twin_market_key,
    build_container_machinery_producer,
    discover_machinery_candidate_paths,
    load_machinery_definition,
    produce_container_machinery,
)
from app.utils.discover_fun_tags import clear_fun_markets_cache
from app.utils.roundup_containers import (
    compose_roundup_container,
    compose_roundup_feed_item,
)

NOW_PAST = datetime(2024, 1, 10, 12, 0, tzinfo=timezone.utc)


def _mk_market(
    mid: int,
    name: str,
    category: str,
    outcomes: list[tuple[str, float]],
    *,
    resolution_date: str = "2024-06-15T00:00:00Z",
) -> dict:
    return {
        "id": mid,
        "name": name,
        "status": "open",
        "source": "polymarket",
        "category": category,
        "sport": None,
        "llm_sport_category": category,
        "market_tier": 1,
        "volume": 250_000.0,
        "lifetime_volume": 250_000.0,
        "resolution_date": resolution_date,
        "newest_outcome_updated_at": NOW_PAST.isoformat(),
        "outcomes": [
            {"id": mid * 100 + i, "name": oname, "probability": prob}
            for i, (oname, prob) in enumerate(outcomes)
        ],
    }


@pytest.mark.asyncio
async def test_item1_slate_cards_show_up_to_5_rows_and_cosmic_risks_shows_multi_row_slate() -> None:
    clear_fun_markets_cache()
    bond_def = load_machinery_definition(_CANDIDATES_DIR / "machinery-next-james-bond.json")
    assert bond_def["rule"]["card_rows"] == 5

    bond_markets = [
        _mk_market(910001, "Next James Bond film: Actor cast as James Bond", "entertainment", [("Aaron Taylor-Johnson", 0.41), ("Henry Cavill", 0.22), ("Theo James", 0.14)]),
        _mk_market(910002, "Next James Bond film: Director chosen", "entertainment", [("Edward Berger", 0.34), ("Christopher Nolan", 0.19), ("Denis Villeneuve", 0.12)]),
        _mk_market(910003, "Next James Bond film: Theme song artist", "entertainment", [("Dua Lipa", 0.28), ("Billie Eilish", 0.15), ("Raye", 0.11)]),
        _mk_market(910004, "Next James Bond film: Villain cast", "entertainment", [("Cillian Murphy", 0.22), ("Ralph Fiennes", 0.14), ("Mark Strong", 0.10)]),
        _mk_market(910005, "Next James Bond film: Bond Girl cast", "entertainment", [("Zendaya", 0.18), ("Florence Pugh", 0.16), ("Margaret Qualley", 0.12)]),
    ]
    db_bond = {"events": [], "markets": bond_markets, "paired_sets": {}, "market_histories": {}}
    bond_res = await produce_container_machinery(db_bond, bond_def, now=NOW_PAST)
    assert hasattr(bond_res, "machinery_card"), bond_res
    assert len(bond_res.machinery_card["rows"]) == 5

    cosmic_def = load_machinery_definition(_CANDIDATES_DIR / "machinery-the-big-one-and-cosmic-risks.json")
    assert cosmic_def["rule"]["card_section_key"] == "cosmic_risks_slate"
    cosmic_markets = [
        _mk_market(114132, "5kt meteor strike?", "tech", [("Yes", 0.13)]),
        _mk_market(112828, "Major meteor strike hit Earth?", "tech", [("Yes", 0.43)]),
        _mk_market(114131, "Major meteor strike (10kt+)?", "tech", [("Yes", 0.05)]),
        _mk_market(114162, "1 megaton meteor strike?", "weather", [("Yes", 0.04)]),
    ]
    db_cosmic = {"events": [], "markets": cosmic_markets, "paired_sets": {}, "market_histories": {}}
    cosmic_res = await produce_container_machinery(db_cosmic, cosmic_def, now=NOW_PAST)
    assert hasattr(cosmic_res, "machinery_card"), cosmic_res
    assert len(cosmic_res.machinery_card["rows"]) == 3


@pytest.mark.asyncio
async def test_item2_music_and_grammys_diversifies_prefixes_across_top_5_rows() -> None:
    clear_fun_markets_cache()
    music_def = load_machinery_definition(_CANDIDATES_DIR / "machinery-music-and-grammys-2026.json")
    assert music_def["rule"]["card_rows"] == 5
    assert music_def["rule"].get("card_diversify_prefixes") is True

    markets = [
        _mk_market(52755801, "Grammy Winner: Album of the Year", "entertainment", [("Lux", 0.90)]),
        _mk_market(56775571, "Grammy Winner: Best New Artist", "entertainment", [("Ella Langley", 0.85)]),
        _mk_market(62368119, "Grammy Winner: Best Contemporary Country Album", "entertainment", [("Dandelion", 0.80)]),
        _mk_market(114301, "Billboard #1 Artist", "entertainment", [("Taylor Swift", 0.60)]),
        _mk_market(109508, "Most streamed global song on Spotify", "entertainment", [("Die With A Smile", 0.55)]),
        _mk_market(52755612, "Top-selling vinyl album", "entertainment", [("Midnights", 0.45)]),
    ]
    db = {
        "events": [],
        "markets": markets,
        "paired_sets": {},
        "market_histories": {
            6123482400: [
                {"timestamp": "2024-01-03T12:00:00Z", "probability": 0.45},
                {"timestamp": "2024-01-10T12:00:00Z", "probability": 0.65},
            ],
            2297975800: [
                {"timestamp": "2024-01-03T12:00:00Z", "probability": 0.40},
                {"timestamp": "2024-01-10T12:00:00Z", "probability": 0.55},
            ],
        },
    }
    res = await produce_container_machinery(db, music_def, now=NOW_PAST)
    rows = res.machinery_card["rows"]
    # k = 4 kinds with L = 5 rows -> floor(5 / 4) = 1 per kind (4 rows, balanced 1+1+1+1)
    assert len(rows) == 4
    grammy_count = sum(1 for r in rows if "grammy" in r["name"].lower())
    assert grammy_count == 1, rows

    from app.utils.container_machinery import _filter_card_benchmark_items

    sample_items = [
        {"market_id": 1, "title": "Grammy Winner: Album of the Year"},
        {"market_id": 2, "title": "Grammy Winner: Best New Artist"},
        {"market_id": 3, "title": "Grammy Winner: Song of the Year"},
        {"market_id": 4, "title": "Grammy Winner: Record of the Year"},
        {"market_id": 5, "title": "Grammy Winner: Best Country Album"},
        {"market_id": 6, "title": "Billboard #1 Artist"},
        {"market_id": 7, "title": "Billboard Hot 100"},
        {"market_id": 8, "title": "Most streamed global song on Spotify"},
        {"market_id": 9, "title": "Spotify #1 Podcast"},
        {"market_id": 10, "title": "Top-selling vinyl album"},
    ]
    rule = {"card_diversify_prefixes": True, "card_rows": 5}
    # k = 1 kind -> 5 rows
    one_kind = _filter_card_benchmark_items(sample_items[:5], rule, max_rows=5)
    assert len(one_kind) == 5
    # k = 2 kinds -> 4 rows (2 + 2)
    two_kinds = _filter_card_benchmark_items(sample_items[:7], rule, max_rows=5)
    assert len(two_kinds) == 4
    assert sum(1 for x in two_kinds if "Grammy" in x["title"]) == 2
    assert sum(1 for x in two_kinds if "Billboard" in x["title"]) == 2
    # k = 3 kinds -> 3 rows (1 + 1 + 1)
    three_kinds = _filter_card_benchmark_items(sample_items[:9], rule, max_rows=5)
    assert len(three_kinds) == 3
    assert sum(1 for x in three_kinds if "Grammy" in x["title"]) == 1
    assert sum(1 for x in three_kinds if "Billboard" in x["title"]) == 1
    assert sum(1 for x in three_kinds if "Spotify" in x["title"]) == 1
    # k = 4 kinds -> 4 rows (1 + 1 + 1 + 1)
    four_kinds = _filter_card_benchmark_items(sample_items, rule, max_rows=5)
    assert len(four_kinds) == 4
    assert sum(1 for x in four_kinds if "Grammy" in x["title"]) == 1
    # Unequal kinds (3 rows of one kind + 1 row of another) with limit 5 -> 1 and 1 (never 2 and 1)
    unequal_two = [
        {"market_id": 1, "title": "Grammy Winner: Album of the Year"},
        {"market_id": 2, "title": "Grammy Winner: Best New Artist"},
        {"market_id": 3, "title": "Grammy Winner: Song of the Year"},
        {"market_id": 6, "title": "Billboard #1 Artist"},
    ]
    balanced_unequal = _filter_card_benchmark_items(unequal_two, rule, max_rows=5)
    assert len(balanced_unequal) == 2
    assert sum(1 for x in balanced_unequal if "Grammy" in x["title"]) == 1
    assert sum(1 for x in balanced_unequal if "Billboard" in x["title"]) == 1

    # Production music shape: 4 open Grammy + 1 open Vinyl (with min_items=3) must not refuse;
    # set page keeps all 5 markets while Discover card balances 1 Grammy + 1 Vinyl (2 rows).
    prod_music_markets = [
        _mk_market(52755801, "Grammy Winner: Album of the Year", "entertainment", [("Lux", 0.90)]),
        _mk_market(56775571, "Grammy Winner: Best New Artist", "entertainment", [("Ella Langley", 0.85)]),
        _mk_market(58492244, "Grammys 2027: Best Rap Album Winner", "entertainment", [("Clipse", 0.80)]),
        _mk_market(62368119, "Grammy Winner: Best Contemporary Country Album", "entertainment", [("Dandelion", 0.75)]),
        _mk_market(52755612, "Top-selling vinyl album", "entertainment", [("Midnights", 0.58)]),
    ]
    prod_res = await produce_container_machinery(
        {"events": [], "markets": prod_music_markets, "paired_sets": {}, "market_histories": {}},
        music_def,
        now=NOW_PAST,
    )
    assert hasattr(prod_res, "machinery_card"), prod_res
    assert len(prod_res.sections[0]["visual_block"]["items"]) == 5
    card_rows = prod_res.machinery_card["rows"]
    assert len(card_rows) == 2
    assert sum(1 for r in card_rows if "grammy" in r["name"].lower()) == 1


@pytest.mark.asyncio
async def test_item3_fed_and_macro_surfaces_resolution_date_when_year_missing() -> None:
    import re
    from datetime import timedelta
    from tests.test_container_machinery_slice1_12288 import FIXED_NOW, _sample_snapshot

    clear_fun_markets_cache()
    fed_def = load_machinery_definition(_CANDIDATES_DIR / "machinery-fed-and-macro.json")
    assert fed_def["rule"].get("append_resolution_date_if_missing") is True

    snap = _sample_snapshot()
    for m in snap["markets"]:
        if int(m["id"]) == 57574217:
            m["resolution_date"] = (FIXED_NOW + timedelta(days=60)).isoformat()
        elif int(m["id"]) == 61234824:
            m["resolution_date"] = (FIXED_NOW + timedelta(days=25)).isoformat()
    res = await produce_container_machinery(snap, fed_def, now=FIXED_NOW)
    assert hasattr(res, "sections"), res
    jan_item = res.sections[0]["visual_block"]["items"][0]
    assert re.search(r"\([A-Z][a-z]{2} 20\d{2}\)", jan_item["title"]), jan_item["title"]
    all_items = [
        it
        for sec in res.sections
        for it in (sec.get("visual_block") or {}).get("items") or ()
    ]
    rate_path_items = next(s["visual_block"]["items"] for s in res.sections if s["class"] == "rate_path")
    assert any(
        re.search(r"\([A-Z][a-z]{2} 20\d{2}\)", str(it.get("title") or ""))
        or re.search(r"\b20\d{2}\b", str(it.get("title") or ""))
        for it in rate_path_items
    ), rate_path_items
    assert _twin_market_key("Fed Decision in December? (Dec 2024)") == "fomc:december"
    assert len(all_items) >= 4

    from app.utils.container_machinery import _resolved_month_year_label

    # Real year-end close stored as next-day 04:59Z (11:59 PM ET Dec 31) renders Dec of closing year
    assert _resolved_month_year_label("2025-01-01T04:59:00+00:00") == "Dec 2024"
    # Declared UTC calendar days preserve their UTC day without backward shift
    assert _resolved_month_year_label("2024-12-31T00:00:00Z") == "Dec 2024"
    assert _resolved_month_year_label("2025-01-01T00:00:00Z") == "Jan 2025"


@pytest.mark.asyncio
async def test_item4_critics_choice_vs_oscars_pairs_same_films_across_shows() -> None:
    clear_fun_markets_cache()
    paths_by_slug = {p.stem: p for p in discover_machinery_candidate_paths()}
    defn = load_machinery_definition(paths_by_slug["machinery-critics-choice-and-oscars-2027"])
    prod = build_container_machinery_producer(defn)

    markets = [
        _mk_market(
            72150366,
            "Critics Choice Awards 2027: Best Picture Winner",
            "entertainment",
            [("You Can See Everything", 0.66), ("The Odyssey", 0.20), ("Dune: Part Three", 0.14)],
        ),
        _mk_market(
            57313556,
            "Oscars 2027: Best Picture Winner",
            "entertainment",
            [("The Odyssey", 0.42), ("You Can See Everything", 0.24), ("Dune: Part Three", 0.15)],
        ),
        _mk_market(65536357, "Critics Choice Awards: Best Director", "entertainment", [("Christopher Nolan", 0.75), ("Denis Villeneuve", 0.12), ("Edward Berger", 0.08)]),
        _mk_market(58495125, "Oscars Best Supporting Actor", "entertainment", [("Paul Giamatti", 0.41), ("Andrew Garfield", 0.40), ("Sean Penn", 0.09)]),
        _mk_market(58492242, "Oscars Best International Feature", "entertainment", [("La Bola Negra", 0.83), ("All of a Sudden", 0.05)]),
        _mk_market(58492241, "Oscars Best Original Score", "entertainment", [("The Odyssey", 0.69), ("Dune: Part Three", 0.12)]),
        _mk_market(58495122, "Oscars Best Adapted Screenplay", "entertainment", [("La Bola Negra", 0.62), ("The Invite", 0.24)]),
    ]
    db = {"events": [], "markets": markets, "paired_sets": {}, "market_histories": {}}
    res = await produce_container_machinery(db, defn, now=NOW_PAST)
    assert hasattr(res, "machinery_card"), res
    mc = res.machinery_card
    assert mc["title"] == "Critics Choice vs. Oscars"
    assert mc["form_id"] == "paired_stage_bars"
    pms = res.paired_metric_set
    assert pms["stage_1_settled"] is False
    assert res.sections[0]["visual_block"]["paired_metric_set"]["subtitle"] == (
        "Each film's chance at the Critics Choice Awards, beside its chance at the Oscars."
    )
    assert pms["stage_1_label"] == "Critics Choice"
    assert pms["stage_2_label"] == "Oscars"
    subjects = [e["subject"] for e in pms["entries"]]
    assert subjects == ["The Odyssey", "You Can See Everything", "Dune: Part Three"]

    fi = compose_roundup_feed_item(prod, res)
    cp = compose_roundup_container(prod, res)
    c_p, p_p = _compute_member_number_parity(fi, cp)
    assert c_p["passes"] is True and p_p["passes"] is True

    # Stage 1 settled: shows Critics Choice winner beside Oscars chance
    settled_cc = dict(markets[0])
    settled_cc["status"] = "settled"
    settled_cc["outcomes"] = [
        {"id": 7215036600, "name": "You Can See Everything", "probability": 1.0, "is_winner": True},
        {"id": 7215036601, "name": "The Odyssey", "probability": 0.0, "is_winner": False},
        {"id": 7215036602, "name": "Dune: Part Three", "probability": 0.0, "is_winner": False},
    ]
    res_settled = await produce_container_machinery(
        {"events": [], "markets": [settled_cc, *markets[1:]], "paired_sets": {}, "market_histories": {}},
        defn,
        now=NOW_PAST,
    )
    assert hasattr(res_settled, "paired_metric_set"), res_settled
    pms_s = res_settled.paired_metric_set
    assert pms_s["stage_1_settled"] is True
    assert res_settled.sections[0]["visual_block"]["paired_metric_set"]["subtitle"] == (
        "Who won at the Critics Choice Awards, beside each film's chance at the Oscars."
    )
    by_subj = {e["subject"]: e for e in pms_s["entries"]}
    assert by_subj["You Can See Everything"]["stage_1_settled_state"] == "yes"
    assert by_subj["The Odyssey"]["stage_1_settled_state"] == "no"
    assert by_subj["Dune: Part Three"]["stage_1_settled_state"] == "no"

    # Ambiguous (>1 open market matching tokens) returns refusal instead of picking by volume
    dup_cc = _mk_market(
        99990001,
        "Critics Choice Awards 2027: Best Picture Duplicate",
        "entertainment",
        [("You Can See Everything", 0.50), ("The Odyssey", 0.50)],
    )
    res_dup = await produce_container_machinery(
        {"events": [], "markets": [*markets, dup_cc], "paired_sets": {}, "market_histories": {}},
        defn,
        now=NOW_PAST,
    )
    assert not hasattr(res_dup, "machinery_card")
