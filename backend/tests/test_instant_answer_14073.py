"""Public synthetic fixtures. No search logs. Same bounded candidates for both arms.

The Postgres variant materializes the page with full-text ranking in a read-only
SELECT. This is a rerank benchmark, not a measurement of upstream recall.
"""

from __future__ import annotations

import json
import random
from collections import defaultdict
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from app.routes import events
from app.utils.instant_answer_ranking import Candidate, rank_instant_answers

CLOCK = datetime(2019, 1, 1, tzinfo=UTC)
TEAMS = (
    ("niners", "San Francisco 49ers"),
    ("wolves", "Minnesota Timberwolves"),
    ("dubs", "Golden State Warriors"),
    ("bama", "Alabama Crimson Tide"),
    ("ucl", "UEFA Champions League"),
    ("spurs", "San Antonio Spurs"),
    ("yanks", "New York Yankees"),
    ("philly", "Philadelphia Eagles"),
)
PEOPLE = (
    ("Shohei Ohtani", "ohtani", "ohtni"),
    ("Victor Wembanyama", "wemby", "wembanyma"),
    ("Patrick Mahomes", "mahomes", "mahommes"),
    ("Timothée Chalamet", "chalamet", "chalamett"),
    ("Serena Williams", "williams", "willams"),
    ("Lionel Messi", "messi", "messsi"),
    ("Taylor Swift", "swift", "swifft"),
    ("Simone Biles", "biles", "biiles"),
    ("Coco Gauff", "gauff", "gaufff"),
    ("Naomi Osaka", "osaka", "osakaa"),
    ("Kylian Mbappé", "mbappe", "mbappee"),
    ("Stephen Curry", "curry", "currry"),
    ("Cristiano Ronaldo", "ronaldo", "ronldo"),
    ("Sabrina Carpenter", "carpenter", "carpentr"),
    ("Lewis Hamilton", "hamilton", "hamiltn"),
    ("Jannik Sinner", "sinner", "sinnner"),
)
TOPICS = (
    ("gta 6", "Grand Theft Auto VI"),
    ("fed cut", "Federal Reserve rate cut"),
    ("oscars", "Academy Awards"),
    ("tariffs", "US tariffs"),
    ("super bowl", "Super Bowl"),
    ("cpi", "Consumer Price Index"),
    ("world cup", "World Cup"),
    ("box office", "Box office"),
)
NAMES = [v for _, v in TEAMS] + [v for v, *_ in PEOPLE] + [v for _, v in TOPICS]


def cases():
    for kind, items, ends in (
        ("team", TEAMS, ("", " winner", " final", " odds")),
        ("culture", TOPICS, ("", " date", " forecast", " this year")),
    ):
        for alias, name in items:
            for end in ends:
                yield (
                    kind,
                    alias + end,
                    name,
                    end,
                    (alias,) if alias in {"philly", "yanks", "cpi"} else (),
                )
    for name, last, typo in PEOPLE:
        for term in (last, typo):
            yield "person", term, name, "", ()
    for i, name in enumerate(NAMES):
        yield (
            "status",
            name + (" 2017" if i % 4 == 0 else " today"),
            name,
            (" today" if i % 2 else " today odds"),
            (),
        )
        yield "volume", name + " outlook", name, " outlook", ()
        yield "twin", name + " market", name, " market", ()
        word = next(
            w for w in (name.split() if i >= 8 else name.split()[::-1]) if len(w) >= 3
        )
        yield "prefix", word[: 3 + i % 2], name, "", ()
        yield (
            "negative",
            "z" + word.lower() + "x" if i % 2 else word + " university",
            name,
            "",
            (),
        )


def _rows(case):
    kind, q, name, end, aliases = case
    old = "2017" in q

    def row(
        key,
        title,
        volume,
        *,
        status="open",
        group="",
        twin="",
        past=False,
        sources=1,
        entities=None,
    ):
        return Candidate(
            key,
            title,
            status,
            volume,
            sources,
            (name, *aliases) if entities is None else entities,
            group,
            twin,
            CLOCK - timedelta(days=5) if past else None,
            2017 if past else 2019,
        )

    if kind == "negative":
        return None, [
            row(
                "x",
                "International " + q.replace(" ", "land ") + "shire",
                100000,
                entities=(name,),
            ),
            row("y", name + " regional", 40),
            row("z", "University invitational", 300, entities=("University",)),
        ]
    rows = [
        row(
            "main",
            name + end + (" winner" if kind == "volume" else ""),
            50000,
            group="headline" if kind == "twin" else "",
            twin="same" if kind == "twin" else "",
            sources=4,
        )
    ]
    if kind == "status":
        rows.extend(
            [
                row("prior", name + " 2017" + end, 200000, past=True, status="settled"),
                row("expired", name + " 2018" + end, 180000, past=True),
            ]
        )
        rows[-1] = replace(rows[-1], year=2018)
    if kind == "twin":
        rows.extend(
            [
                row(
                    "parallel",
                    name + end + " international",
                    41000,
                    twin="same",
                    group="second",
                ),
                row("rung", name + end + " above line", 39000, group="second"),
            ]
        )
    if kind == "volume":
        rows.extend(
            [
                row("prop", name + end + " third period", 80),
                row("thin", name + end + " first minute", 30),
            ]
        )
    rows.extend(
        [
            row("other", name + end + " next season", 6500),
            row("prop2", name + end + " special", 300),
            row(
                "noise",
                "Pre" + q.replace(" ", "extra ") + "ville",
                120000,
                entities=("Preview",),
            ),
        ]
    )
    return ("prior" if old else "main"), rows


def _pages():
    by_kind = defaultdict(list)
    for case in cases():
        by_kind[case[0]].append(case)
    negatives = by_kind.pop("negative")
    for kind, group in by_kind.items():
        for i in range(8):
            shared = group[i::8]
            if kind == "team":
                shared += negatives[i::8]
            yield tuple(shared)


PAGES = {case: page for page in _pages() for case in page}


def pool(case):
    # Four distinct winners on each immutable page. The exact same team
    # inventory must also serve four unrelated no-answer searches.
    page = PAGES[case]
    rows = []
    expected = None
    for j, probe in enumerate(page):
        answer, hits = _rows(probe)
        if case == probe and answer:
            expected = f"{j}/{answer}"
        rows.extend(
            replace(
                r,
                key=f"{j}/{r.key}",
                event=f"{j}/{r.event}" if r.event else "",
                twin=f"{j}/{r.twin}" if r.twin else "",
            )
            for r in hits
        )
    for i, title in enumerate(("Annual outlook", "Trade awards", "Regional player")):
        rows.append(
            Candidate(
                f"d{i}",
                title,
                "open",
                350000 + i * 1000,
                4,
                ("Regional",),
                event=f"regional-{i}",
                twin="regional" if i < 2 else "",
            )
        )
    rows.extend(
        Candidate(f"fill{i}", value + " regional", "open", 500 + i, 2, (value,))
        for i, value in enumerate(NAMES[: 44 - len(rows)])
    )
    assert len(rows) == 44
    rng = random.Random(page[0][1])
    counts = [1, 2, 3, 4] * 11
    rng.shuffle(counts)
    # Every page also contains several four-source distractors.
    for i in range(len(rows)):
        if rows[i].key in {"d0", "d1", "d2"}:
            j = next(
                j
                for j, n in enumerate(counts)
                if n == 4 and rows[j].key not in {"d0", "d1", "d2"}
            )
            counts[j], counts[i] = counts[i], counts[j]
    rows = [replace(r, sources=n) for r, n in zip(rows, counts, strict=True)]
    return expected, sorted(rows, key=lambda c: (-c.volume, c.key))


def incumbent(q, rows):
    terms = events._strip_search_scaffolding(q.split())
    terms = events._strip_search_scaffolding(events._clean_search_terms(terms))
    expanded = events._apply_search_synonyms(events.expand_search_terms(terms))
    markets = [
        SimpleNamespace(
            id=i,
            name=c.name,
            volume=c.volume,
            status=c.status,
            end_date=c.expires,
            event_key=c.event or c.key,
            outcomes=[],
            updated_at=None,
            sport_key=None,
            market_tier=1,
        )
        for i, c in enumerate(rows)
    ]
    ordered = events._rerank_search_futures(markets, expanded, raw_query=q)
    return [rows[m.id] for m in ordered]


def pg_order(cursor, q, rows):
    cursor.execute(
        """
      WITH hits AS (
       SELECT ord, to_tsvector('simple', name) AS doc, volume
       FROM jsonb_to_recordset(%s::jsonb) AS t(ord int,name text,volume float8)
      )
      SELECT ord FROM hits ORDER BY ts_rank_cd(doc,websearch_to_tsquery('simple', %s)) DESC,
        volume DESC, ord
    """,
        (
            json.dumps(
                [
                    {"ord": i, "name": c.name, "volume": c.volume}
                    for i, c in enumerate(rows)
                ]
            ),
            q,
        ),
    )
    return [rows[i] for (i,) in cursor.fetchall()]


def evaluate(cursor=None, *, candidate=rank_instant_answers):
    result = defaultdict(list)
    for case in cases():
        kind, q, *_ = case
        expected, rows = pool(case)
        # Mask fixture roles for both arms. Neither tie breaks nor a query-blind
        # control can see which key denotes the headline or the expected twin.
        shuffled = list(range(len(rows)))
        random.Random("ids/" + PAGES[case][0][1]).shuffle(shuffled)
        roles = {str(i): r.key for i, r in zip(shuffled, rows, strict=True)}
        rows = [replace(r, key=str(i)) for i, r in zip(shuffled, rows, strict=True)]
        if cursor is not None:
            rows = pg_order(cursor, q, rows)
        for arm, page in (
            ("current", incumbent(q, rows)),
            ("candidate", candidate(q, rows, now=CLOCK)),
        ):
            keys = [roles[c.key] for c in page]
            rank = keys.index(expected) + 1 if expected in keys else 0
            # Check stale hits and duplicates only for the requested family.
            prefix = expected.split("/")[0] if expected else None
            keys = [k.split("/")[-1] if k.split("/")[0] == prefix else "" for k in keys]

            stale = None
            if kind == "status" and expected.endswith("/main"):
                stale = int(
                    not rank or any(v in keys[: rank - 1] for v in ("expired", "prior"))
                )
            twin = None
            if kind == "twin":
                twin = int(
                    len(keys) < 3
                    or len({"main", "parallel", "rung"} & set(keys[:3])) > 1
                )
            result[arm].append((kind, rank, expected is None, not keys, stale, twin))
    return result


def metrics(values):
    positives = [rank for _, rank, empty, *_ in values if not empty]

    def rate(col):
        data = [v[col] for v in values if v[col] is not None]
        return sum(data) / len(data) if data else None

    n = len(positives)
    return {
        "n": len(values),
        "answerable": n,
        "hit1": sum(r == 1 for r in positives) / n if n else None,
        "recall5": sum(1 <= r <= 5 for r in positives) / n if n else None,
        "mrr": sum(1 / r if r else 0 for r in positives) / n if n else None,
        "stale": rate(4),
        "twin": rate(5),
        "correct_empty": sum(
            empty and abstained for _, _, empty, abstained, *_ in values
        ),
    }


def check(data):
    assert len({q for _, q, *_ in cases()}) >= 250
    a, b = map(metrics, (data["current"], data["candidate"]))
    assert b["n"] == 256 and b["answerable"] == 224
    assert b["hit1"] > a["hit1"] and b["mrr"] > a["mrr"]
    assert b["recall5"] >= a["recall5"]
    assert a["twin"] > b["twin"] == 0
    assert b["stale"] == 0
    assert b["correct_empty"] >= 30
    volume = metrics([v for v in data["candidate"] if v[0] == "volume"])
    assert volume["hit1"] == 1.0


def test_rank_on_fixed_inventory():
    check(evaluate())


@pytest.mark.parametrize(
    "term",
    [
        "niners",
        "dubs",
        "wolves",
        "ucl",
        "bama",
        "mahommes",
        "wemby",
        "chalamet",
        "fed cut",
        "gta 6",
        "oscars",
        "tariffs",
        "super bowl",
    ],
)
def test_specific_rescues(term):
    case = next(v for v in cases() if v[1] == term)
    expected, rows = pool(case)
    actual = rank_instant_answers(term, rows, now=CLOCK)
    assert actual and actual[0].key == expected
    assert actual == rank_instant_answers(term, rows[::-1], now=CLOCK)


def test_clock_and_duplicate_mutants():
    main = Candidate("one", "Winter finals", "live", 10, 2, ("Winter",))
    for change in ({"status": "closed"}, {"status": "settled"}, {"expires": CLOCK}):
        stale = replace(main, key="two", volume=1e8, **change)
        assert rank_instant_answers("winter", [stale, main], now=CLOCK)[0] == main
    assert not rank_instant_answers("winery", [main], now=CLOCK)
    assert not rank_instant_answers("", [main], now=CLOCK)
    for other in (
        replace(main, volume=float("nan"), key="two"),
        main,
        replace(main, key="two", expires=CLOCK.replace(tzinfo=None)),
    ):
        with pytest.raises(ValueError):
            rank_instant_answers("winter", [main, other], now=CLOCK)


def test_partial_alias_offpage_bridge_and_volume_mutations():
    head = Candidate(
        "a", "Academy Awards winner", "open", 2000, 3, ("Academy Awards",), "a", "x"
    )
    cousin = replace(head, key="b", event="b", twin="y", volume=20)
    missing = replace(head, key="c", event="b", name="Alternate spelling", entities=())
    assert rank_instant_answers(
        "oscars winner", [cousin, missing, head], now=CLOCK
    ) == [head]
    # Similar names with no authoritative link are never silently merged.
    assert rank_instant_answers("oscars", [cousin, head], now=CLOCK) == [head, cousin]
    deep = replace(cousin, volume=head.volume, sources=10)
    assert rank_instant_answers("oscars", [head, deep], now=CLOCK) == [deep, head]
    assert not rank_instant_answers("oscarss ceremony", [head], now=CLOCK)
    assert not rank_instant_answers("academy 2017 2018", [head], now=CLOCK)


@pytest.mark.parametrize(
    "mode", ["no_text", "flat", "reverse", "short", "group", "group_year"]
)
def test_planted_shortcuts_fail_the_benchmark(mode):
    def mutant(q, rows, *, now):
        if mode in {"group", "group_year"}:
            grouped = [r for r in rows if r.event or r.twin]
            if not grouped:
                return []
            if mode == "group_year" and "2017" in q.split():
                return sorted(
                    (r for r in rows if r.year == 2017), key=lambda r: -r.volume
                )
            return [
                max(grouped, key=lambda r: r.volume),
                *sorted(
                    (r for r in rows if not r.event and not r.twin),
                    key=lambda r: -r.volume,
                ),
            ]
        if mode == "no_text":
            return sorted(rows, key=lambda r: (-r.sources, -r.volume))[:2]
        if mode == "short":
            return rank_instant_answers(q, rows, now=now)[:2]
        if mode == "flat":
            rows = [replace(r, volume=1, sources=1) for r in rows]
        else:
            rows = [
                replace(r, volume=500000 - r.volume, sources=5 - r.sources)
                for r in rows
            ]
        return rank_instant_answers(q, rows, now=now)

    data = evaluate(candidate=mutant)
    if mode in {"group", "group_year"}:
        assert metrics(data["candidate"])["hit1"] < 0.05
        assert metrics(data["candidate"])["correct_empty"] == 0
    if mode in {"flat", "reverse"}:
        assert metrics([v for v in data["candidate"] if v[0] == "volume"])["hit1"] < 0.8
    with pytest.raises(AssertionError):
        check(data)


def test_distinct_winners_on_identical_pages():
    for page in _pages():
        winners = set()
        _, inventory = pool(page[0])
        assert max(inventory, key=lambda r: r.volume).event
        for case in page:
            expected, rows = pool(case)
            assert rows == inventory
            if expected:
                winners.add(expected)
                if case[0] != "twin":
                    assert not next(r for r in rows if r.key == expected).event
        assert len(winners) == 4
