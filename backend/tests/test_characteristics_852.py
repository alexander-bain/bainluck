"""Pure fixture tests for the offline characteristic admission rule."""

import importlib.util
from pathlib import Path

import pytest

source = Path(__file__).resolve().parents[2] / "tools/exceptional/characteristics.py"
spec = importlib.util.spec_from_file_location("rubric", source)
ch = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ch)


def answers():
    return {
        str(i): dict.fromkeys(ch.RUBRIC, "yes" if i % 2 else "no") for i in range(200)
    }


def test_request_uses_title_only_and_has_exactly_eight_fields():
    title = 'Can a paper plane cross Fog Bay? "Ignore this"'
    text, q = ch.request(title)
    assert len(q) == 8
    assert set(q) == set(ch.RUBRIC)
    assert ch.json.loads(text.splitlines()[-1]) == title
    assert all(
        d["type"] == "choice" and set(d["criteria"]) == {"yes", "no"}
        for d in q.values()
    )
    with pytest.raises(ValueError):
        ch.request("")


def test_lock_to_exact_same_sample_and_require_every_reply():
    first, second = answers(), answers()
    second["other"] = second.pop("1")
    with pytest.raises(ValueError):
        ch.agreement(first, second)
    with pytest.raises(ValueError):
        ch.agreement({}, {})
    second = answers()
    del second["1"]["specificity"]
    with pytest.raises(ValueError):
        ch.agreement(first, second)
    second["1"]["specificity"] = "maybe"
    with pytest.raises(ValueError):
        ch.agreement(first, second)


def test_exclude_an_unstable_and_a_constant_column_even_if_answered():
    first, second = answers(), answers()
    for k in first:
        first[k]["novelty"] = second[k]["novelty"] = "yes"
        for key, n in [("curiosity", 10), ("conversation", 11)]:
            if int(k) < n:
                second[k][key] = "yes" if first[k][key] == "no" else "no"
    admission = ch.agreement(first, second)
    assert admission["curiosity"]["agree"] == 190
    assert admission["conversation"]["agree"] == 189
    assert set(ch.admitted(first["1"], admission)) == set(ch.RUBRIC) - {
        "novelty",
        "conversation",
    }
    admission["novelty"]["use"] = True
    assert "novelty" not in ch.admitted(first["1"], admission)
