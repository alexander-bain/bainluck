"""Card 1 leads with two household claims from different worlds (two sports, or two topics)."""

from __future__ import annotations

import copy
import json
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app.utils import guess_daily_writer as writer
from app.utils.guess_daily import build_daily_pack

NOW = datetime(2024, 1, 1, 12, 0, tzinfo=timezone.utc)
DAY = date(2024, 1, 2)
DODGERS, SPURS, CUBS, OPENAI, LANTERN, BRIDGE, FERRY, SHOWDOWN = 7001, 7002, 7003, 7004, 7005, 7006, 7007, 7008


def _market(mid: int, name: str, pct: int, *, category: str, closes: str) -> dict:
    stamp = (NOW - timedelta(hours=1)).isoformat()
    return {
        "id": mid,
        "name": name,
        "category": category,
        "status": "open",
        "representation": "verified_title",
        "resolution_date": f"{closes}T23:59:00+00:00",
        "outcomes": [
            {"id": mid * 10 + 1, "name": "Yes", "probability": pct / 100, "rendered_percent": pct, "last_updated": stamp},
            {"id": mid * 10 + 2, "name": "No", "probability": 1 - pct / 100, "rendered_percent": 100 - pct, "last_updated": stamp},
        ],
    }


def _markets() -> dict[int, dict]:
    return {
        DODGERS: _market(DODGERS, "Will the Dodgers win the 2024 World Series?", 24, category="baseball", closes="2024-11-05"),
        SPURS: _market(SPURS, "Will the Spurs win the 2024 NBA championship?", 41, category="basketball", closes="2024-06-25"),
        CUBS: _market(CUBS, "Will the Cubs win the 2024 World Series?", 12, category="baseball", closes="2024-11-05"),
        OPENAI: _market(OPENAI, "Will OpenAI file for bankruptcy in 2024?", 30, category="tech", closes="2024-12-31"),
        LANTERN: _market(LANTERN, "Will Copper Lantern release a vinyl?", 40, category="music", closes="2024-11-05"),
        BRIDGE: _market(BRIDGE, "Will North Bridge hold a parade?", 60, category="local", closes="2024-11-05"),
    }


def _pair_card(left: int, right: int, labels: tuple[str, str], context: str, *, topic: str = "Sports") -> dict:
    return {
        "id": f"pair_{left}_{right}",
        "kind": "versus",
        "topic": topic,
        "emoji": "🏆",
        "prompt": "Which is more likely?",
        "short": f"{labels[0]}, or {labels[1]}",
        "context": context,
        "options": [
            {"market_id": left, "outcome_name": "Yes", "label": labels[0], "short": labels[0], "emoji": "⚾"},
            {"market_id": right, "outcome_name": "Yes", "label": labels[1], "short": labels[1], "emoji": "🏀"},
        ],
    }


def _dodgers_spurs() -> dict:
    return _pair_card(
        DODGERS,
        SPURS,
        ("Dodgers win the 2024 World Series", "Spurs win the 2024 NBA championship"),
        "The basketball market closes June 25, 2024 and the baseball market closes November 5, 2024.",
    )


def _refusals(card: dict, markets: dict[int, dict]) -> list[str]:
    reasons: list[str] = []
    writer.validate_written_card(
        card,
        expected_step="easy",
        market_details=markets,
        reference_time=NOW,
        day_seed=DAY.isoformat(),
        played_fps=set(),
        reasons_out=reasons,
        enforce_pairing_groups=True,
    )
    return reasons


@pytest.mark.parametrize(
    ("left", "right", "expected"),
    [
        # Two sports, then a sport beside a company.
        (("Dodgers win the World Series", "Sports"), ("Spurs win the NBA championship", "Sports"), True),
        (("Cubs win the World Series", "Sports"), ("OpenAI files for bankruptcy", "Odd stuff"), True),
        (("Taylor Swift wins at the Grammys", "Stars"), ("Super Bowl goes to overtime", "Sports"), True),
        # One sport, and one topic.
        (("Cubs win the World Series", "Sports"), ("Dodgers win the World Series", "Sports"), False),
        # Two competitions in one sport are still one sport.
        (("Lakers win the NBA championship", "Sports"), ("Duke wins March Madness", "Sports"), False),
        (("Celtics win the NBA title", "Sports"), ("Curry coaches the WNBA champions", "Sports"), False),
        (("Chiefs win the Super Bowl", "Sports"), ("A freshman wins the Heisman", "Sports"), False),
        (("Messi wins the World Cup", "Sports"), ("Messi wins the MLS title", "Sports"), False),
        (("Lakers win the NBA championship", "Sports"), ("LeBron wins Olympic basketball gold", "Sports"), False),
        (("Chiefs win the Super Bowl", "Sports"), ("Super Bowl ad stars Beyoncé", "Stars"), False),
        (("Lakers win the NBA Finals", "Sports"), ("Latvia wins the FIBA World Cup", "Sports"), False),
        # Several sports play a World Cup, so those words alone name none.
        (("Lakers win the NBA Finals", "Sports"), ("Latvia wins the World Cup", "Sports"), False),
        (("Lakers win the NBA Finals", "Sports"), ("Latvia wins the World Cup", "Odd stuff"), False),
        (("Lakers win the NBA Finals", "Sports"), ("Latvia wins the FIFA World Cup", "Sports"), True),
        # A claim about two sports shares a world with either.
        (("Dodgers win the World Series", "Sports"), ("LeBron plays golf with Ohtani", "Sports"), False),
        (("Dodgers win the World Series", "Sports"), ("Duke wins March Madness", "Sports"), True),
        (("Apple ships a foldable", "Odd stuff"), ("OpenAI files for bankruptcy", "Odd stuff"), False),
        # A side that a casual fan would have to look up.
        (("Dodgers win the World Series", "Sports"), ("Copper Lantern releases a vinyl", "Stars"), False),
        # A sport nobody can name from the words, and a missing topic.
        (("Lakers win the NBA title", "Sports"), ("Netflix airs the final", "Sports"), False),
        (("Dodgers win the World Series", "Sports"), ("OpenAI files for bankruptcy", ""), False),
    ],
)
def test_two_worlds_needs_two_household_claims_from_different_worlds(left, right, expected):
    assert writer.is_two_worlds_pair(*left, *right) is expected
    assert writer.is_two_worlds_pair(*right, *left) is expected


@pytest.mark.parametrize(
    ("left", "right", "expected"),
    [
        ("basketball", "basketball", False),
        ("basketball_nba", "basketball_other", False),
        ("basketball", "soccer", True),
        ("basketball", "soccer_fifa_world_cup", True),
        ("basketball", "cricket", False),
        ("basketball", "championship", False),
    ],
)
def test_the_stored_category_settles_which_sport_a_world_cup_is(left, right, expected):
    claims = ("Lakers win the NBA Finals", "Sports", "Latvia wins the World Cup", "Sports")
    assert writer.is_two_worlds_pair(*claims, category_a=left, category_b=right) is expected


def test_the_choose_step_is_offered_two_worlds_pairs_first_by_default(monkeypatch):
    monkeypatch.delenv("LIVE_TASTE_SCORING_ENABLED", raising=False)
    candidates = [
        {"id": DODGERS, "t": "Sports", "q": "Will the Dodgers win the 2024 World Series?", "o": [["Yes", 24]]},
        {"id": SPURS, "t": "Sports", "q": "Will the Spurs win the 2024 NBA championship?", "o": [["Yes", 41]]},
        {"id": 7010, "t": "Odd stuff", "q": "Will Apple announce a foldable phone?", "o": [["Yes", 40]]},
        {"id": 7011, "t": "Odd stuff", "q": "Will Apple announce new headset hardware?", "o": [["Yes", 58]]},
    ]
    messages = writer._build_choose_messages(
        target_day=DAY,
        candidates=candidates,
        steps=("easy",),
        enforce_pairing_groups=True,
        market_details=_markets(),
    )
    offered = json.loads(messages[1]["content"])["suggested_easy_versus_pairs"]
    assert offered[0]["two_worlds"] is True
    assert {DODGERS, SPURS} in [set(p["market_ids"]) for p in offered if p["two_worlds"]]
    assert [set(p["market_ids"]) for p in offered if not p["two_worlds"]] == [{7010, 7011}]


def test_many_two_worlds_pairs_leave_room_for_the_other_kinds():
    candidates = [
        {"id": 1 + i, "t": "Stars", "q": f"Will Netflix release hit number {i}?", "o": [["Yes", 40 + i]]} for i in range(8)
    ] + [
        {"id": 100 + i, "t": "Sports", "q": f"Will the Super Bowl set record {i}?", "o": [["Yes", 58 + i]]} for i in range(8)
    ] + [
        {"id": 200, "t": "Odd stuff", "q": "Will Copper Lantern open in May?", "o": [["Yes", 90]]},
        {"id": 201, "t": "Odd stuff", "q": "Will Copper Lantern close in June?", "o": [["Yes", 72]]},
    ]
    pairs = writer.suggest_daily_relational_versus_pairs(candidates, max_pairs=9)
    assert len(pairs) == 9
    assert all(p["two_worlds"] for p in pairs[:6])
    # The one other pair is kept, though dozens of two-worlds pairs score above it.
    assert pairs[6]["pair_key"] == (200, 201)


def test_a_two_worlds_card_needs_no_shared_story_but_keeps_every_other_check():
    markets = _markets()
    labels = ("Cubs win the 2024 World Series", "OpenAI files for bankruptcy in 2024")
    stated = _pair_card(
        CUBS, OPENAI, labels, "Baseball closes November 5, 2024 and the filing window closes December 31, 2024."
    )
    assert not [r for r in _refusals(stated, markets) if r.startswith("pair_") or ":" in r]

    hidden = {**stated, "context": "One is settled on a field and one in a courthouse."}
    hidden["options"] = [
        {**stated["options"][0], "label": "Cubs win it all", "short": "Cubs"},
        {**stated["options"][1], "label": "OpenAI goes bankrupt", "short": "OpenAI"},
    ]
    assert _refusals(hidden, markets) == ["pair_deadline_difference_hidden"]


def test_an_obscure_pair_still_needs_a_shared_story():
    card = _pair_card(
        LANTERN, BRIDGE, ("Copper Lantern releases a vinyl", "North Bridge holds a parade"), "Two separate calls."
    )
    assert _refusals(card, _markets()) == ["pair_no_valid_relation"]


def test_the_markets_decide_the_worlds_and_not_the_copy():
    dressed_up = ("Dodgers win the World Series", "OpenAI files for bankruptcy")
    assert not writer._is_two_worlds_card(_pair_card(LANTERN, BRIDGE, dressed_up, "Two calls."), _markets())
    assert writer._is_two_worlds_card(_dodgers_spurs(), _markets())
    assert not writer._is_two_worlds_card(_dodgers_spurs(), {})


def _day_with_pair() -> tuple[dict[str, list[dict]], dict[int, dict]]:
    from tests.test_guess_daily_writer_14482 import _market_details_for_sample, _sample_written_cards

    markets = {**_market_details_for_sample(NOW), **_markets()}
    cards = [{"id": f"w_{idx}", **c} for idx, c in enumerate(_sample_written_cards())]
    by_step = {
        # The pair is written last, so its place on the day comes from the choice and not the order.
        "easy": [c for c in cards if c["kind"] in ("side", "versus")] + [_dodgers_spurs()],
        "medium": [c for c in cards if c["kind"] in ("four", "leader")],
        "hard": [c for c in cards if c["kind"] == "chance"],
    }
    return by_step, markets


def _assemble(by_step, markets, **kwargs):
    return writer._assemble_day_entry(
        by_step, day_pt=DAY, market_details=markets, reference_time=NOW, max_daily_pairs=2, **kwargs
    )


@pytest.mark.parametrize("taste_flag", ["0", "1"])
def test_card_one_is_the_two_worlds_pair(monkeypatch, taste_flag):
    monkeypatch.setenv("LIVE_TASTE_SCORING_ENABLED", taste_flag)
    by_step, markets = _day_with_pair()
    entry = _assemble(by_step, markets)
    assert entry is not None
    assert entry["step_cards"]["easy"][0]["id"] == _dodgers_spurs()["id"]
    pack, _ = build_daily_pack(DAY, entry, markets, NOW)
    assert pack["cards"][0]["id"] == _dodgers_spurs()["id"]
    assert not any(a["ours"] and b["ours"] for a, b in zip(pack["cards"], pack["cards"][1:]))


def test_the_set_is_built_as_before_when_the_pair_cannot_lead():
    by_step, markets = _day_with_pair()
    plain = _assemble({**by_step, "easy": by_step["easy"][:-1]}, markets)
    # A market that led a recent day may not be one of the day's main cards.
    entry = _assemble(by_step, markets, avoid_main_market_ids={DODGERS})
    assert plain is not None and entry is not None
    assert [c["id"] for c in entry["step_cards"]["easy"]] == [c["id"] for c in plain["step_cards"]["easy"]]


def _day_with_two_pairs(second: dict) -> tuple[dict[str, list[dict]], dict[int, dict]]:
    by_step, markets = _day_with_pair()
    # The nightly job allows one two-market pair a day, so the easy step needs one more single.
    single = {**copy.deepcopy(by_step["easy"][0]), "id": "single", "topic": "Odd stuff"}
    single.update(prompt="Zeta Harbor opens a ferry line", short="A ferry at Zeta Harbor", context="It runs in spring.")
    single["source"] = {"market_id": FERRY, "outcome_name": "Yes"}
    markets[FERRY] = _market(FERRY, "Will Zeta Harbor open a ferry line?", 66, category="local", closes="2024-11-05")
    by_step["easy"] += [single, second]
    return by_step, markets


@pytest.mark.parametrize("taste_flag", ["0", "1"])
@pytest.mark.parametrize("flip", [False, True])
def test_a_pair_graded_great_has_first_claim_on_the_days_one_pair(monkeypatch, taste_flag, flip):
    monkeypatch.setenv("LIVE_TASTE_SCORING_ENABLED", taste_flag)
    cubs_openai = _pair_card(CUBS, OPENAI, ("Cubs win the World Series", "OpenAI files for bankruptcy"), "Two calls.")
    bridge_lantern = _pair_card(BRIDGE, LANTERN, ("A parade", "A vinyl"), "Two calls.", topic="Odd stuff")
    for great in (cubs_openai, bridge_lantern):
        by_step, markets = _day_with_two_pairs(great)
        if flip:
            by_step["easy"].reverse()
        ids = tuple(sorted(o["market_id"] for o in great["options"]))
        for approved, winner in ((frozenset({ids}), great["id"]), (frozenset(), None)):
            entry = writer._assemble_day_entry(
                by_step,
                day_pt=DAY,
                market_details=markets,
                reference_time=NOW,
                max_daily_pairs=1,
                approved_pairs=approved,
            )
            assert entry is not None
            easy = entry["step_cards"]["easy"]
            chosen = [c["id"] for c in easy if writer._cross_market_pair_ids(c)]
            assert len(chosen) == 1
            if winner is not None:
                assert chosen == [winner]
            if winner != bridge_lantern["id"]:
                # Whichever two-worlds pair is in the set, it is card 1.
                assert easy[0]["id"] == chosen[0]


def test_a_great_pair_that_cannot_be_a_main_card_does_not_hold_the_place():
    great = _pair_card(BRIDGE, LANTERN, ("A parade", "A vinyl"), "Two calls.", topic="Odd stuff")
    by_step, markets = _day_with_two_pairs(great)
    entry = writer._assemble_day_entry(
        by_step,
        day_pt=DAY,
        market_details=markets,
        reference_time=NOW,
        max_daily_pairs=1,
        avoid_main_market_ids={BRIDGE},
        approved_pairs=frozenset({(LANTERN, BRIDGE)}),
    )
    assert entry["step_cards"]["easy"][0]["id"] == _dodgers_spurs()["id"]


def _final_easy_ids(entry: dict, markets: dict[int, dict]) -> list[str]:
    pack, _ = build_daily_pack(DAY, entry, markets, NOW)
    return [card["id"] for card in pack["cards"][:5]]


def _showdown_market() -> dict:
    from tests.test_guess_daily_writer_14482 import _detail_for

    return _detail_for(
        SHOWDOWN,
        [("Alder", 0.55), ("Birch", 0.30), ("Cedar", 0.15)],
        stamp=(NOW - timedelta(hours=1)).isoformat(),
        name="Which float wins the harbor pageant?",
        resolution_date="2024-11-05",
    )


def _showdown_card() -> dict:
    """Two contenders in one market: a `versus` card that isn't a two-market pair."""
    card = _pair_card(SHOWDOWN, SHOWDOWN, ("Alder float", "Birch float"), "One float wins.", topic="Stars")
    for option, name in zip(card["options"], ("Alder", "Birch")):
        option["outcome_name"] = name
    card["context"] = "The harbor pageant names one winning float."
    return card


@pytest.mark.parametrize("flip", [False, True])
@pytest.mark.parametrize("best", range(5))
def test_a_better_scored_opener_never_costs_the_great_pair_its_place(monkeypatch, best, flip):
    """A `versus` moved to card 1 can land beside the pair, and the final check then drops the pair."""
    monkeypatch.setenv("LIVE_TASTE_SCORING_ENABLED", "1")
    great = _pair_card(BRIDGE, LANTERN, ("A parade", "A vinyl"), "Two calls.", topic="Odd stuff")
    by_step, markets = _day_with_two_pairs(great)
    if flip:
        by_step["easy"].reverse()
    showdown = _showdown_card()
    markets[SHOWDOWN] = _showdown_market()
    by_step["easy"].append(showdown)
    singles = [c["id"] for c in by_step["easy"] if writer._cross_market_pair_ids(c) is None]
    favorite = singles[best]
    monkeypatch.setattr(
        "app.utils.live_taste_model.score_daily_card_taste",
        # The one side under 50% scores next best, so it is in the set and every card can open it.
        lambda c: {favorite: 0.9}.get(c.get("id"), 0.6 if c.get("id") == "w_2" else 0.5),
    )
    entry = writer._assemble_day_entry(
        by_step,
        day_pt=DAY,
        market_details=markets,
        reference_time=NOW,
        max_daily_pairs=1,
        approved_pairs=frozenset({(LANTERN, BRIDGE)}),
    )
    final = _final_easy_ids(entry, markets)
    assert great["id"] in final
    assert final[0] == favorite


def test_a_single_card_on_the_same_market_does_not_use_up_the_great_pair():
    great = _pair_card(BRIDGE, LANTERN, ("A parade", "A vinyl"), "Two calls.", topic="Odd stuff")
    by_step, markets = _day_with_two_pairs(great)
    rival = {**copy.deepcopy(by_step["easy"][-2]), "id": "a_rival", "topic": "Odd stuff"}
    rival["source"] = {"market_id": BRIDGE, "outcome_name": "Yes"}
    by_step["easy"].insert(0, rival)
    entry = writer._assemble_day_entry(
        by_step,
        day_pt=DAY,
        market_details=markets,
        reference_time=NOW,
        max_daily_pairs=1,
        approved_pairs=frozenset({(LANTERN, BRIDGE)}),
    )
    assert great["id"] in _final_easy_ids(entry, markets)


def _candidate(mid: int, question: str, pct: int, topic: str) -> dict:
    return {"id": mid, "q": question, "t": topic, "o": [["Yes", pct], ["No", 100 - pct]]}


def _choose_candidates() -> list[dict]:
    return [
        _candidate(DODGERS, "Will the Dodgers win the World Series?", 40, "Sports"),
        _candidate(SPURS, "Will the Spurs win the NBA championship?", 22, "Sports"),
        _candidate(BRIDGE, "Will the old bridge host a parade?", 61, "Odd stuff"),
        _candidate(LANTERN, "Will Lantern Row sell a vinyl?", 40, "Odd stuff"),
    ]


def test_the_choose_step_plans_a_great_pair_ahead_of_a_two_worlds_pair(monkeypatch):
    monkeypatch.setenv("LIVE_TASTE_SCORING_ENABLED", "1")
    system, user = writer._build_choose_messages(
        target_day=DAY, candidates=_choose_candidates(), approved_pairs=frozenset({(LANTERN, BRIDGE)})
    )
    offered = json.loads(user["content"])["suggested_easy_versus_pairs"]
    assert sorted(offered[0]["market_ids"]) == [LANTERN, BRIDGE]
    # The gap is between the two claims, 61 and 40, though "No" is likelier on one of them.
    assert (offered[0]["outcome_names"], offered[0]["spread_pts"]) == (["Yes", "Yes"], 21)
    assert [row["owner_great"] for row in offered] == [True] + [False] * (len(offered) - 1)
    assert any(row["two_worlds"] for row in offered[1:])
    text = system["content"]
    assert text.index('"owner_great":true') < text.index('"two_worlds":true')


def test_the_plan_gets_the_great_pair_even_when_the_chooser_leaves_it_out():
    chosen = {
        "easy": [
            {"kind": "side", "market_id": 1},
            {"kind": "versus", "market_ids": [DODGERS, SPURS], "outcome_names": ["Yes", "Yes"]},
        ],
        "medium": [{"kind": "four", "market_id": 2}],
        "hard": [{"kind": "chance", "market_id": BRIDGE}, {"kind": "chance", "market_id": 3}],
    }
    graded = frozenset({(LANTERN, BRIDGE)})
    plan = writer._plan_great_pair_first(chosen, candidates=_choose_candidates(), approved_pairs=graded)
    assert [sorted(writer._plan_entry_market_ids(e)) for e in plan["easy"]] == [
        [LANTERN, BRIDGE],
        [1],
        [DODGERS, SPURS],  # Kept as a backup.
    ]
    assert plan["medium"] == chosen["medium"]
    # Its markets are played once in the day.
    assert plan["hard"] == [{"kind": "chance", "market_id": 3}]
    # Planned already, not graded, or not playable tonight: the plan stays the chooser's own.
    assert writer._plan_great_pair_first(plan, candidates=_choose_candidates(), approved_pairs=graded) is plan
    assert writer._plan_great_pair_first(chosen, candidates=_choose_candidates(), approved_pairs=None) is chosen
    assert writer._plan_great_pair_first(chosen, candidates=_choose_candidates()[:3], approved_pairs=graded) is chosen


async def _final_pairs_of_a_night(
    cards, markets, *, left_out=(), **kwargs
) -> tuple[list[tuple[int, int]], set[int], dict]:
    """Run the whole night with a scripted model. Return the final easy pairs, selected market IDs and metrics.

    The model plans every card but ``left_out``, and writes the cards it is asked for.
    """
    from tests.test_guess_daily_writer_14482 import _plan_from_cards

    def reply(**call):
        payload = json.loads(call["messages"][-1]["content"])
        if payload["stage"] == "choose":
            body = {"plan": _plan_from_cards([c for c in cards if c not in left_out], ())}
        else:
            asked = {c["id"] for c in payload["candidates"]}
            written = [c for c in cards if set(writer._referenced_market_ids(c)) <= asked]
            body = {"cards": [{k: v for k, v in c.items() if k != "id"} for c in written]}
        return SimpleNamespace(
            content=[SimpleNamespace(text=json.dumps(body))],
            choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(body)))],
            usage=SimpleNamespace(input_tokens=10, output_tokens=10, prompt_tokens=10, completion_tokens=10),
        )

    client = SimpleNamespace(
        messages=SimpleNamespace(create=reply), chat=SimpleNamespace(completions=SimpleNamespace(create=reply))
    )
    entry, metrics = await writer.write_guess_daily_day(
        target_day=DAY,
        candidates=[
            {
                "id": mid,
                "q": m["name"],
                "t": "Sports",
                "o": [[o["name"], o["rendered_percent"]] for o in m["outcomes"]],
            }
            for mid, m in markets.items()
        ],
        market_details=markets,
        played_fps=set(),
        reference_time=NOW,
        client=client,
        second_look_enabled=False,
        today=NOW.date(),
        max_daily_pairs=1,
        **kwargs,
    )
    assert entry is not None, metrics
    by_id = {c["id"]: c for c in entry["step_cards"]["easy"]}
    final = [by_id[cid] for cid in _final_easy_ids(entry, markets)]
    pairs = [writer._cross_market_pair_ids(card) for card in final]
    assert not any(pair == (DODGERS, SPURS) for pair in pairs[1:])
    selected = {mid for card in final for mid in writer._referenced_market_ids(card)}
    return [pair for pair in pairs if pair], selected, metrics


@pytest.mark.asyncio
@pytest.mark.parametrize("taste_flag", ["0", "1"])
@pytest.mark.parametrize("graded", [False, True])
async def test_a_great_pair_goes_from_the_choice_to_the_finished_set(monkeypatch, graded, taste_flag):
    """The model always plans the two-worlds pair and leaves out the graded one."""
    monkeypatch.setenv("LIVE_TASTE_SCORING_ENABLED", taste_flag)
    by_step, markets = _day_with_two_pairs(_showdown_card())
    markets[SHOWDOWN] = _showdown_market()
    cards = [card for step in by_step.values() for card in step]
    great = next(c for c in cards if writer._cross_market_pair_ids(c) == (900005, 900006))
    pairs, _, _ = await _final_pairs_of_a_night(
        cards, markets, left_out=[great], approved_pairs=frozenset({(900005, 900006)} if graded else ())
    )
    assert pairs == [(900005, 900006) if graded else (DODGERS, SPURS)]


@pytest.mark.asyncio
@pytest.mark.parametrize("taste_flag", [None, "0", "1"], ids=["default", "disabled", "enabled"])
@pytest.mark.parametrize("flip", [False, True])
@pytest.mark.parametrize(
    ("cup", "category", "opens"),
    [
        ("FIBA World Cup", "basketball", False),
        ("FIBA World Cup", "", False),
        ("World Cup", "basketball", False),
        ("World Cup", "", False),
        ("World Cup", "soccer", True),
    ],
)
async def test_one_sport_under_two_names_never_takes_the_days_pair(monkeypatch, cup, category, opens, flip, taste_flag):
    if taste_flag is None:
        monkeypatch.delenv("LIVE_TASTE_SCORING_ENABLED", raising=False)
    else:
        monkeypatch.setenv("LIVE_TASTE_SCORING_ENABLED", taste_flag)
    by_step, markets = _day_with_two_pairs(_showdown_card())
    markets[SHOWDOWN] = _showdown_market()
    markets[DODGERS] = _market(DODGERS, "Will Alderport win the NBA Finals?", 24, category="basketball", closes="2024-06-25")
    markets[SPURS] = _market(SPURS, f"Will Birchmere win the {cup}?", 41, category=category, closes="2024-06-25")
    markets[SPURS]["sport_category"] = category or "sports"
    pair = _pair_card(DODGERS, SPURS, ("Alderport", "Birchmere"), "Alderport needs four wins and Birchmere needs one.")
    markets[DODGERS]["description"] = "Alderport needs four wins."
    markets[SPURS]["description"] = "Birchmere needs one win."
    if flip:
        pair["options"].reverse()
    by_step["easy"] = [pair if c["id"] == _dodgers_spurs()["id"] else c for c in by_step["easy"]]
    cards = [card for step in by_step.values() for card in step]
    pairs, selected, metrics = await _final_pairs_of_a_night(
        cards, markets, enforce_pairing_groups=True
    )
    if not opens:
        assert SHOWDOWN in selected
    assert ({DODGERS, SPURS} in [set(p) for p in pairs]) is opens, metrics["rejections"]
    assert ("pair_no_valid_relation" in metrics["rejections"]) is not opens, metrics["rejections"]


@pytest.mark.parametrize("taste_flag", [None, "0"], ids=["default", "disabled"])
@pytest.mark.parametrize("flip", [False, True])
def test_two_leagues_of_one_sport_are_refused_and_never_lead(monkeypatch, taste_flag, flip):
    if taste_flag is None:
        monkeypatch.delenv("LIVE_TASTE_SCORING_ENABLED", raising=False)
    else:
        monkeypatch.setenv("LIVE_TASTE_SCORING_ENABLED", taste_flag)
    by_step, markets = _day_with_pair()
    markets[DODGERS]["name"] = "Will the Lakers win the NBA championship?"
    markets[SPURS]["name"] = "Will Duke win March Madness?"
    one_sport = ("Lakers win the NBA championship", "Duke wins March Madness")
    card = _pair_card(DODGERS, SPURS, one_sport, _dodgers_spurs()["context"])
    by_step["easy"][-1] = card
    assert _refusals(card, markets) == ["pair_no_valid_relation"]
    if flip:
        by_step["easy"].reverse()
    assert _assemble(by_step, markets)["step_cards"]["easy"][0]["id"] != card["id"]
