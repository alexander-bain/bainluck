import pytest
from scripts.cu_slate_tournament import rank, comparison


def item(k, topic="sports", scope="mainstream", **kw):
    return dict(
        item_key=k,
        title="Port City",
        probability=0.43,
        card={"data": {"discover_llm": dict(topic=topic, audience_scope=scope)}},
        price_age_s=120,
        **kw,
    )


def test_priority_and_replay():
    rows = [
        item("C", scope="broad", settled=True),
        item("D", scope="niche"),
        item("B", scope="broad"),
        item("A", stale=True),
    ]
    assert rank(rows) == rank(rows[::-1]) == ["B", "D", "A", "C"]


def test_repeat_topic_and_no_grade_leakage():
    rows = [item("A"), item("B", grade="keep", served_position=1), item("C", "film")]
    assert rank(rows) == ["A", "C", "B"]
    with pytest.raises(ValueError):
        rank(rows + rows)


def test_pairs_in_common_pool():
    grades = {"A": "kill", "B": "keep", "C": "kill", "D": "keep"}
    assert comparison("ABC", grades) == {"correct": 1, "pairs": 2}
    assert comparison("D", grades) == {"correct": 0, "pairs": 0}


def test_flags_and_freshness():
    a, b, c, d = [item(k) for k in "ABCD"]
    a["card"]["data"]["discover_llm"]["junk_flags"] = ["ladder"]
    b["price_age_s"] = 172801
    d["price_age_s"] = None
    assert rank([a, b, c, d]) == ["C", "B", "D", "A"]
