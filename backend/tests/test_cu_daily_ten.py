import pytest
from scripts.cu_daily_ten import arrange, rank_label


def c(i, **kw):
    return dict(
        key=str(i),
        topic="film",
        form="yes",
        members=[dict(id=i, breadth=4, supported=True, **kw)],
    )


@pytest.mark.parametrize("field", ["district", "daily_city_weather"])
def test_held_to_last(field):
    a = c(1, **{field: True})
    b = c(2)
    b["members"][0]["breadth"] = 1
    assert arrange([a, b], 1) == [b]
    assert arrange([a], 1) == [a]


def test_copy():
    assert rank_label("1") == "first"
    assert rank_label("6 or lower") == "sixth or lower"
    for s in ("Port City G", "Mara Qui…", "23"):
        with pytest.raises(ValueError):
            rank_label(s)


def test_contrast():
    a = c(1)
    b = c(2)
    d = dict(
        a,
        form="contrast",
        members=a["members"] + b["members"],
        why="Two very different deadlines.",
    )
    assert not arrange([d])
    d["members"][0]["familiar"] = True
    assert arrange([d, b]) == [d]
    d["why"] = ""
    assert not arrange([d])


def test_field():
    a = dict(c(1), form="lineup")
    assert not arrange([a])
    a["selection"] = "All teams in this draw"
    assert arrange([a]) == [a]
    a["members"][0]["protected"] = True
    assert not arrange([a])
