"""Guard tests for #15863 (Choice A): no raw backend tokens on labeling cards."""

from __future__ import annotations

from datetime import date
import re
from types import SimpleNamespace

from app.utils.cu_label_inbox import Exercise, Panel, Row
from app.utils.daily_label_set import feed_candidate_to_triage_card
from app.utils.game_cards_label_batch import (
    _items_from_ended_daily_editions,
    _items_from_rodeo_cards,
    build_game_cards_triage_spec,
)
from app.utils.rodeo_in_play_label_batch import (
    _item_from_served_rodeo_card,
    build_rodeo_in_play_spec,
)
from app.utils.unified_labeling import UNIFIED_LABEL_BATCHES, build_batch_payload

RAW_TOKEN_RE = re.compile(r"\b(?:[a-z]{2,}_[a-z0-9_]+|active|inactive|true|false|null)\b")


def _scan_card_raw_tokens(set_name: str, item: dict) -> list[tuple[str, str, str, list[str], str]]:
    card = item.get("card") or {}
    texts: list[tuple[str, str]] = []
    for side_key in (None, "card_a", "card_b"):
        sub = card if side_key is None else (card.get(side_key) or {})
        if not isinstance(sub, dict):
            continue
        pfx = "" if side_key is None else f"{side_key}."
        for k in ("category", "date_line", "eyebrow_date", "footer_note", "rules_note", "context_line"):
            if sub.get(k):
                texts.append((f"{pfx}{k}", str(sub[k])))
        for i, row in enumerate(sub.get("preview_rows") or ()):
            if isinstance(row, dict):
                for rk in ("label", "display_value", "value", "secondary", "note"):
                    if row.get(rk) not in (None, ""):
                        texts.append((f"{pfx}preview_rows[{i}].{rk}", str(row[rk])))
        for i, o in enumerate(sub.get("outcomes") or ()):
            if isinstance(o, str) and o:
                texts.append((f"{pfx}outcomes[{i}]", o))

    hits: list[tuple[str, str, str, list[str], str]] = []
    for field, val in texts:
        matches = RAW_TOKEN_RE.findall(val)
        if matches:
            hits.append((set_name, str(item.get("item_key") or ""), field, matches, val))
    return hits


def test_rodeo_candidate_card_omits_card_status_row():
    rodeo_rows = [
        (
            SimpleNamespace(
                id=101,
                prompt="Will Harbor City Transit open Station B?",
                sub="Metro expansion vote",
                topic="Space and tech",
                card_kind="single_outcome",
                active=False,
                market_id=501,
                tags={"source": "machine"},
            ),
            0.44,
        ),
        (
            SimpleNamespace(
                id=102,
                prompt="Will Silver Lake reach $5B?",
                sub="",
                topic="World and money",
                card_kind="single_outcome",
                active=True,
                market_id=502,
                tags={"source": "daily_stock"},
            ),
            0.72,
        ),
    ]
    machine_items, stock_items = _items_from_rodeo_cards(
        rodeo_rows,
        today=date(2026, 5, 10),
        blocked_daily_market_ids=set(),
        machine_cards_cleared=False,
    )
    assert len(machine_items) == 1
    assert len(stock_items) == 1
    for item in machine_items + stock_items:
        rows = item["card"]["preview_rows"]
        assert [r["label"] for r in rows] == ["The answer"]
        blob = str(item)
        assert "Card status" not in blob
        assert "single_outcome" not in blob
        assert "inactive" not in blob.lower()
        assert "active" not in blob.lower()


def test_every_label_set_card_builder_emits_no_raw_tokens():
    all_hits: list[tuple[str, str, str, list[str], str]] = []

    # 1. Static batches registered in UNIFIED_LABEL_BATCHES
    for bid in UNIFIED_LABEL_BATCHES:
        payload = build_batch_payload(bid)
        for it in payload["items"]:
            all_hits.extend(_scan_card_raw_tokens(bid, it))

    # 2. Game cards batch: Daily ended + Daily draft + Rodeo candidates
    ed = SimpleNamespace(
        day_pt=date(2026, 5, 1),
        source_snapshot=[{"card_id": "e1", "market_id": 100}],
        pack_json={
            "cards": [
                {
                    "id": "e1",
                    "topic": "Sports",
                    "kind": "side",
                    "prompt": "Harbor City wins the cup?",
                    "sub": "Playoff context",
                    "answer": 62,
                    "context": "Reveal line at {pct}%",
                    "extras": [],
                },
                {
                    "id": "m1",
                    "topic": "Sports",
                    "kind": "four",
                    "prompt": "How high does Metro City finish?",
                    "sub": "",
                    "options": [10, 20, 30, 40],
                    "answer": 20,
                },
                {
                    "id": "w_1",
                    "topic": "Space and tech",
                    "kind": "chance",
                    "prompt": "Silver Lake launches satellite?",
                    "sub": "",
                    "answer": 35,
                },
            ],
            "draft_day_entry": {
                "cards": [
                    {
                        "id": "e2",
                        "topic": "Space and tech",
                        "kind": "versus",
                        "prompt": "Which team opens first?",
                        "options": [{"label": "Harbor City", "market_id": 2}],
                    }
                ]
            },
        },
    )
    m_d, h_d = _items_from_ended_daily_editions([ed], today=date(2026, 5, 10))
    m_r, s_r = _items_from_rodeo_cards(
        [
            (
                SimpleNamespace(
                    id=1,
                    prompt="Harbor City wins Cup?",
                    sub="Sub line",
                    topic="Sports",
                    card_kind="single_outcome",
                    active=False,
                    market_id=10,
                    tags={"source": "machine"},
                ),
                0.44,
            ),
            (
                SimpleNamespace(
                    id=2,
                    prompt="Silver Lake launches?",
                    sub="Sub line",
                    topic="World and money",
                    card_kind="single_outcome",
                    active=True,
                    market_id=11,
                    tags={"source": "daily_stock"},
                ),
                0.72,
            ),
        ],
        today=date(2026, 5, 10),
        blocked_daily_market_ids=set(),
        machine_cards_cleared=False,
    )
    gc_spec = build_game_cards_triage_spec(m_d + h_d + m_r + s_r)
    gc_payload = build_batch_payload(gc_spec["batch_id"], spec_override=gc_spec)
    for it in gc_payload["items"]:
        all_hits.extend(_scan_card_raw_tokens("game_cards", it))

    # 3. Rodeo in-play labeling batch
    rodeo_in_play_items = [
        _item_from_served_rodeo_card(rc)
        for rc in (
            {
                "card_id": 11,
                "id": "srv-11",
                "source": "machine",
                "topic": "Sports",
                "prompt": "Harbor City wins?",
                "sub": "Sub line",
                "answer": 44,
                "market_id": 10,
            },
            {
                "card_id": 12,
                "id": "srv-12",
                "source": "daily_stock",
                "topic": "Space and tech",
                "prompt": "Silver Lake opens?",
                "sub": "Sub line",
                "answer": 70,
                "market_id": 11,
                "version": 2,
            },
        )
    ]
    rip_spec = build_rodeo_in_play_spec([it for it in rodeo_in_play_items if it])
    rip_payload = build_batch_payload(rip_spec["batch_id"], spec_override=rip_spec)
    for it in rip_payload["items"]:
        all_hits.extend(_scan_card_raw_tokens("rodeo_in_play", it))

    # 4. Daily Discover feed candidate set (futures / event / bundle)
    for cand in (
        {
            "type": "futures",
            "data": {
                "id": 1,
                "name": "Harbor City Cup winner?",
                "headline": "Harbor City up 5 points today",
                "llm_sport_category": "politics",
                "resolution_date": "2026-05-20",
                "top_outcomes": [
                    {"name": "Yes", "probability": 0.4},
                    {"name": "No", "probability": 0.6},
                ],
                "sources": ["polymarket"],
            },
        },
        {
            "type": "event",
            "data": {
                "id": 2,
                "home_team": "Harbor City",
                "away_team": "Silver Lake",
                "sport_label": "NBA",
                "hero_probability": 0.55,
                "commence_time": "2026-05-20T00:00:00Z",
            },
        },
        {
            "type": "bundle",
            "data": {
                "id": 3,
                "title": "Metro elections roundup",
                "category": "politics",
                "items": [{"data": {"name": "Northbridge race", "top_outcomes": [{"probability": 0.5}]}}],
            },
        },
    ):
        it = feed_candidate_to_triage_card(cand)
        assert it is not None
        all_hits.extend(_scan_card_raw_tokens("daily_discover", it))

    # 5. CU inbox exercises
    for ex in (
        Exercise(
            purpose="group",
            category="sports",
            source_day="2026-05-01",
            source="public_market",
            refs=[1],
            prompt="Does this collection belong together?",
            panels=[
                Panel(
                    title="Harbor Cup",
                    foot="Different markets",
                    rows=[
                        Row(label="Harbor City", percent=45),
                        Row(label="Silver Lake", percent=35),
                        Row(label="Northbridge", percent=20),
                    ],
                )
            ],
        ),
        Exercise(
            purpose="search",
            category="politics",
            source_day="2026-05-01",
            source="public_market",
            refs=[3],
            prompt="Which search result fits?",
            methods=["method_a", "method_b"],
            panels=[
                Panel(title="Harbor City search", foot="Top result", rows=[Row(label="Harbor City", percent=50)]),
                Panel(title="Silver Lake search", foot="Alt result", rows=[Row(label="Silver Lake", percent=50)]),
            ],
        ),
        Exercise(
            purpose="visual",
            category="tech",
            source_day="2026-05-01",
            source="public_market",
            refs=[4],
            prompt="Which display fits?",
            panels=[
                Panel(
                    title="Silver Lake milestone?",
                    foot="Chart view",
                    rows=[Row(label="Yes", percent=60), Row(label="No", percent=40)],
                )
            ],
        ),
        Exercise(
            purpose="fact",
            category="tech",
            source_day="2026-05-01",
            source="public_market",
            refs=[5],
            prompt="Is this claim right?",
            claim="Silver Lake reached $5B.",
            expected="true",
            panels=[Panel(title="Silver Lake valuation?", foot="Settled by filing", rows=[])],
        ),
        Exercise(
            purpose="identity",
            category="tech",
            source_day="2026-05-01",
            source="public_market",
            refs=[6],
            prompt="Same event?",
            claim="Harbor City fixture?",
            panels=[Panel(title="Harbor City event?", foot="Event match", rows=[])],
        ),
    ):
        all_hits.extend(_scan_card_raw_tokens(f"cu_{ex.purpose}", ex.item(f"cu-{ex.purpose}", 0, False)))

    assert all_hits == [], f"raw tokens found in label card builders: {all_hits}"
