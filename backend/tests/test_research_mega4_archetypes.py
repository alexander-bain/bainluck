import sys
from dataclasses import replace
from datetime import timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from tools.research_loop import archetype_expansion as m


def market(i, p=0.2, **kwargs):
    k = str(i)
    return replace(
        m.Market(
            k,
            k,
            k,
            k,
            k,
            k,
            "arena",
            "award_win",
            p,
            theme="shared",
            quality=3,
            polarity=1,
        ),
        **kwargs,
    )


def test_all_six_reachable_and_cross_arena_boundary():
    a, b = market(1), market(2, 0.4)
    alt = replace(b, domain="other arena", theme="")
    examples = [
        (a, replace(b, predicate="ceo_or_coach_exit", polarity=-1)),
        (replace(a, geo="same", window="w"), replace(alt, geo="same", window="w")),
        (a, b),
        (
            replace(a, predicate="consumer_price_threshold", unit="cost"),
            replace(alt, unit="cost"),
        ),
        (a, replace(alt, probability=0.24)),
        (a, alt),
    ]
    for j, (x, y) in enumerate(examples):
        links = frozenset({frozenset(("1", "2"))}) if j == 5 else frozenset()
        assert (
            m.families(x, y, links=links)
            == m.families(y, x, links=links)
            == (m.FAMILIES[j],)
        )
    assert not m.families(a, alt)
    assert not m.families(a, replace(alt, probability=0.240001))
    assert not m.families(a, replace(b, probability=0.24))


def test_multiple_matches_keep_stable_priority():
    a, b = market(1), market(2, 0.4)
    links = {frozenset((a.key, b.key))}
    expected = (m.FAMILIES[2], m.FAMILIES[5])
    assert m.families(a, b, links=links) == m.families(b, a, links=links) == expected
    assert m.families(a, a, links=links) == ()


@pytest.mark.parametrize(
    "field", ["key", "event", "subject", "group", "entailment", "proposition"]
)
def test_alias_collision(field):
    a = replace(market(1), **{field: " Alpha "})
    b = replace(market(2, 0.4), **{field: "alpha"})
    assert not m.families(a, b)


def test_three_required_edges_and_quality():
    a, b, c = market(1), market(2, 0.3), market(3, 0.4)

    def run(x, ok=m.distinct):
        return list(m.lineups([b, x, a], safe=ok))

    assert run(c) == [(a, b, c)]
    assert not run(c, lambda x, y: y != c or x != a)
    for change in (
        {"group": "2"},
        {"probability": 0.29},
        {"quality": 2},
        {"predicate": "general"},
        {"theme": "elsewhere"},
    ):
        assert not run(replace(c, **change))


def test_wallet_cap_and_exact_packing():
    pytest.importorskip("scipy")
    items = []
    for i in range(8):
        changes = {"theme": str(i + 1)}
        x = market(i * 2, **changes)
        y = market(i * 2 + 1, 0.4, **changes)
        if i < 5:
            x = replace(x, predicate="consumer_price_threshold", unit=str(i + 1))
            y = replace(y, domain="different", unit=str(i + 1))
        items.extend([x, y])

    def safe(a, b):
        return a.theme == b.theme

    result, _ = m.pack(items, safe=safe)
    assert len(result) == 5
    assert sum(k == m.FAMILIES[3] for k, a, b in result) == 2
    assert m.pack(items[::-1], safe=safe)[0] == result
    assert m.pack(items, safe=lambda a, b: False)[0] == []


def test_clock():
    t = m._utc("2020-01-01T12:00:00Z")
    for hours, ok in ((-1, False), (0, True), (24, True), (25, False)):
        c = {
            "volume_updated_at": (t - timedelta(hours=hours)).isoformat(),
            "resolution_date": (t + timedelta(days=2)).isoformat(),
        }
        assert m.eligible_clock(c, t, t) == ok
        assert not m.eligible_clock(c, t, t + timedelta(days=2))


def projection_fixture(alias, stamp, reason):
    from types import SimpleNamespace

    class Graph:
        def __init__(self):
            self.parent = {}

        def find(self, k):
            while self.parent.setdefault(k, k) != k:
                k = self.parent[k]
            return k

        def join(self, keys):
            roots = {self.find(k) for k in keys}
            for r in roots:
                self.parent[r] = min(roots)

    g = Graph()
    rows = {}
    clears = []
    for i, p in enumerate((0.20, 0.21, 0.32, 0.43)):
        k = str(i)
        rows[k] = {
            "atom_id": k,
            "market_id": i,
            "source": "fixture",
            "external_id": k,
            "atom_kind": "binary_market",
            "book_valid": 1,
            "taste_valid": 1,
            "p_market": p,
            "is_sealed_eval": int(i == 0 and reason == "holdout"),
            "event_linked": 0,
            "active_game": i == 0 and reason == "active",
            "sem__macro_domain": "a" if i != 2 else "b",
            "sem__predicate_family": "award_win",
            "sem__geo_state": "same",
            "sem__life_domain": "theme",
            "sem__familiarity_score": 3,
            "alias_subject_id": k if i else alias,
            "sem__secondary_entity": "Alpha Beta" if i == 1 else "",
            "parent_group_id": k,
            "entailment_group_id": k,
            "twin_equivalence_id": k,
        }
        clears.append(
            {
                "market_id": i,
                "market_external_id": k,
                "source": "fixture",
                "status": "open",
                "mutually_exclusive": "f",
                "event_linked": int(i == 0 and reason == "event"),
                "volume_24h": 1,
                "volume_updated_at": "2020-05-01T00:00:00Z",
                "resolution_date": stamp if i == 2 else "2020-06-01T00:01:00Z",
            }
        )
    blocked = {("atom", "0")}
    a = SimpleNamespace(
        groups=g,
        linked=True,
        atoms=rows,
        seen=blocked if reason == "seen" else set(),
        reserved=blocked if reason == "reserved" else set(),
    )
    return m.projection(
        a,
        lambda _: clears,
        stamp="2020-05-01T12:00:00Z",
        through="2020-05-02T00:00:00Z",
    )[0]


@pytest.mark.parametrize(
    "alias", ["Alpha Beta", "Alpha-Beta", "ent_alpha_beta", "ent_will_alpha_beta"]
)
@pytest.mark.parametrize("reason", ["seen", "reserved", "holdout", "active", "event"])
def test_conservative_exclusions(alias, reason):
    pool = projection_fixture(alias, "2020-06-01T00:01:00Z", reason)
    assert {x.key for x in pool} == {"2", "3"}


def test_instant_not_local_month():
    a = projection_fixture("different", "2020-06-01T00:01:00Z", "seen")
    b = projection_fixture("different", "2020-05-31T17:01:00-07:00", "seen")
    assert b == a and m.FAMILIES[1] in m.families(b[0], b[1])
