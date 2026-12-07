"""The preference judge sees playable copy in seeded order."""

from random import Random

import pytest

from scripts.evals.guess_card_comparison import head_to_head


def _card(market, text, *, writer):
    return {
        "id": f"{writer}-{market}",
        "kind": "leader",
        "market_id": market,
        "prompt": text,
        "writer": writer,
        "answer": 80,
        "options": [{"label": "North", "writer": writer, "probability": 0.8}],
    }


class PreferenceJudge:
    def __init__(self):
        self.shown = []

    def judge(self, prompt, payload):
        self.shown.append(payload)
        assert "casual fan rather" in prompt
        if "Tie" in payload["A"]["prompt"] or "Tie" in payload["B"]["prompt"]:
            return {"winner": "tie"}
        return {
            "winner": next(
                slot
                for slot, card in payload.items()
                if card["prompt"].startswith("Clear")
            ),
        }


def test_head_to_head_uses_seeded_order_and_each_shared_market_once():
    first = [
        _card(3, "Clear final three", writer="teacher"),
        _card(1, "Clear final one", writer="teacher"),
        _card(2, "Tie here", writer="teacher"),
        _card(4, "Unpaired card", writer="teacher"),
    ]
    second = [
        _card(1, "Other final one", writer="student"),
        _card(2, "Other final two", writer="student"),
        _card(3, "Other final three", writer="student"),
        _card(5, "Different unpaired card", writer="student"),
    ]
    judge = PreferenceJudge()
    result = head_to_head(
        [*first, first[1]], [*second, second[0]], judge, rng=Random(7)
    )
    assert (result.wins, result.losses, result.ties) == (2, 0, 1)
    assert result.percent == pytest.approx(100 * 2.5 / 3)
    assert len(judge.shown) == 3

    random_slots = Random(7)
    first_copy = ["Clear final one", "Tie here", "Clear final three"]
    for payload, text in zip(judge.shown, first_copy, strict=True):
        assert set(payload) == {"A", "B"}
        assert payload[random_slots.choice(("A", "B"))]["prompt"] == text
        for shown in payload.values():
            assert set(shown) == {"kind", "prompt", "options"}
            assert shown["options"] == [{"label": "North"}]


def test_head_to_head_preserves_an_unjudged_pair_after_a_bad_response():
    class UnreliableJudge:
        def __init__(self):
            self.calls = 0

        def judge(self, prompt, payload):
            self.calls += 1
            if self.calls == 1:
                raise ConnectionError("Fixture failure")
            return {"winner": "tie"}

    first = [_card(i, f"First {i}", writer="teacher") for i in (1, 2)]
    second = [_card(i, f"Second {i}", writer="student") for i in (1, 2)]
    result = head_to_head(first, second, UnreliableJudge(), rng=Random(0))
    assert result.unjudged_markets == (1,)
    assert result.ties == 1
    assert result.percent == 50


def test_head_to_head_requires_shared_markets():
    first = _card(1, "A final", writer="teacher")
    second = _card(2, "Another final", writer="student")
    judge = PreferenceJudge()
    result = head_to_head([first], [second], judge, rng=Random(0))
    assert result.percent is None
    assert judge.shown == []
