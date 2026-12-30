"""Reproduce the side, complement and visible-date checks with invented rows."""

import csv
import json
import sqlite3
import sys
from collections import Counter
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from types import SimpleNamespace

from tests.test_research_loop import _build_fixture_catalog
from tools.research_loop import atomize
from tools.research_loop.card_faces import (
    check_frozen_faces,
    from_market,
    horizon,
    leg_index,
    visible_key,
)
from tools.research_loop.schema import init_warehouse
from tools.research_loop.split_guard import excluded_stories


def _quote_cases():
    panels = {
        "above": ([("Amber", 0.951), ("Cobalt", 0.031), ("Violet", 0.018)], [95, 3, 2]),
        "high": ([("Amber", 0.96), ("Cobalt", 0.024), ("Violet", 0.016)], [96, 2, 2]),
        "ceiling": (
            [("Amber", 0.95), ("Cobalt", 0.031), ("Violet", 0.019)],
            [95, 3, 2],
        ),
        "below": ([("Amber", 0.949), ("Cobalt", 0.031), ("Violet", 0.020)], [95, 3, 2]),
        "allocation": (
            [("Amber", 0.70), ("Cobalt", 0.285), ("Violet", 0.015)],
            [70, 29, 1],
        ),
        # The independently rounded board totals 101, while the visible
        # three total exactly 100. The feed adjusts before hiding the tail.
        "hidden_overflow": (
            [("Amber", 0.427), ("Cobalt", 0.375), ("Violet", 0.187), ("Tan", 0.01)],
            [43, 37, 19],
        ),
    }
    for i, (no, expected) in enumerate(
        ((0.439, [56, 44]), (0.421, [58, 42]), (0.43, [57, 43]))
    ):
        quotes = [("Yes", 0.57), ("No", no)]
        panels[f"quoted{i}"] = quotes, expected
        panels[f"reverse{i}"] = quotes[::-1], expected
        panels[f"named{i}"] = [("Amber", 0.57), ("Cobalt", no)], expected
    panels.update(
        {
            "named_over": ([("Amber", 0.625), ("Cobalt", 0.445)], [58, 42]),
            "named_under": ([("Amber", 0.625), ("Cobalt", 0.355)], [64, 36]),
            "absent": (
                [("Amber", 0.625), ("Cobalt", 0.355), ("Violet", None)],
                [63, 36],
            ),
            "one_percent": (
                [("Amber", 0.57), ("Cobalt", 0.42), ("Violet", 0.01)],
                [57, 42],
            ),
            "half": ([("Yes", 0.565), ("No", 0.435)], [56, 44]),
            "half_reverse": ([("No", 0.435), ("Yes", 0.565)], [56, 44]),
        }
    )
    return panels


def feed_values(outcomes, labels, *, exclusive=True):
    """Run the feed's full-field allocation and preview stages offline."""
    from app.routes.feed import _apply_card_percents, _normalize_feed_probabilities

    full = [
        SimpleNamespace(name=name, id=i, current_probability=price)
        for i, (name, price) in enumerate(outcomes)
    ]
    full.sort(key=lambda side: -(side.current_probability or 0))
    preview = [
        {"name": r.name, "id": r.id, "probability": r.current_probability} for r in full
    ]
    _normalize_feed_probabilities(preview, full, mutually_exclusive=exclusive)
    _apply_card_percents(preview, mutually_exclusive=exclusive)
    by_name = {r["name"]: r["rendered_percent"] for r in preview}
    return [by_name[name] for name in labels]


@pytest.mark.parametrize(
    ("spelling", "exclusive"), [("t", True), ("f", False), ("true", True), ("1", True)]
)
def test_copy_boolean_survives_export_to_reader(tmp_path, spelling, exclusive):
    """PostgreSQL COPY emits t/f. Test the CSV boundary and the rendered rows."""
    from tools.research_loop.bainluck_export_v2 import FIELDS, build_sqlite_from_csv

    path = tmp_path / "export.csv"
    catalog = tmp_path / "catalog.sqlite"
    warehouse = tmp_path / "atoms.sqlite"
    # Distinct fixture stories keep every panel represented outside the sealed split.
    panels = _quote_cases()
    examples = list(panels.items()) * 8
    as_of = "2000-01-01T00:00:00Z"
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, FIELDS, restval=r"\N")
        writer.writeheader()
        for i, (_, (sides, _)) in enumerate(examples, 1):
            for j, (label, price) in enumerate(sides):
                writer.writerow(
                    {
                        "read_at": as_of,
                        "all_market_rows": len(examples),
                        "event_linked_rows": 0,
                        "explicit_prop_rows": 0,
                        "market_id": i,
                        "market_external_id": i,
                        "source": "kalshi",
                        "market_title": f"Which dye wins contest {i}?",
                        "category": "culture",
                        "market_type": "binary",
                        "status": "open",
                        "event_linked": 0,
                        "mutually_exclusive": spelling,
                        "resolution_date": "2000-09-17",
                        "outcome_id": 10 * i + j,
                        "outcome_external_id": j,
                        "outcome_title": label,
                        "raw_probability": price if price is not None else r"\N",
                    }
                )
    build_sqlite_from_csv(path, catalog)
    atomize.atomize_catalog(catalog, warehouse, as_of_iso=as_of)
    with closing(init_warehouse(warehouse)) as conn:
        excluded = excluded_stories(conn)
        legs = leg_index(conn, excluded)
        seen = set()
        for row in conn.execute(
            "SELECT * FROM market_atoms WHERE atom_kind!='field_outcome_leg'"
        ):
            name, (sides, _) = examples[row["market_id"] - 1]
            if row["story_cluster_id"] in excluded or name in seen:
                continue
            assert json.loads(row["source_quotes_json"])["exclusive"] is exclusive
            rows = from_market(dict(row), legs)["preview_rows"]
            labels = (
                ["Yes", "No"]
                if row["atom_kind"] == "binary_market"
                else [s for s, p in sides if (p or 0) >= 0.015]
            )
            assert [r["label"] for r in rows] == labels
            assert [r["percent"] for r in rows] == feed_values(
                sides, labels, exclusive=exclusive
            )
            seen.add(name)
        assert seen == panels.keys()


def _cases(i):
    p = (505 + 10 * (i % 45)) / 1000
    other = (1000 - round(p * 1000)) / 1000
    named = [("Amber", 0.37), ("Cobalt", 0.63)]
    binary = [("Yes", 0.37), ("No", 0.63)]
    return {
        **{k: v[0] for k, v in _quote_cases().items()},
        "named": named,
        "equal": [("Cobalt", 0.5), ("Amber", 0.5)],
        "equal_rev": [("Amber", 0.5), ("Cobalt", 0.5)],
        "equal_top": [("Cobalt", 0.4), ("Amber", 0.4), ("Violet", 0.2)],
        "unpriced_tail": named + [("Violet", None)],
        "no_only": [("Yes", None), ("No", 0.63)],
        "ordinary": binary,
        "reversed": binary[::-1],
        "zero": [("Amber", p), ("Cobalt", other), ("Violet", 0.0)],
        "tiny": [("Amber", p), ("Cobalt", other), ("Violet", 0.005)],
        "ambiguous": [("Amber", 0.37), ("No", 0.63)],
        "missing": [("Amber", 0.37), ("Cobalt", None)],
        "duplicate": [("Yes", 0.37), ("YES", 0.63)],
    }


@pytest.mark.parametrize("venue", ["kalshi", "polymarket"])
def test_atomized_choices_survive_reader_compilation(tmp_path, venue):
    catalog = _build_fixture_catalog(tmp_path / "fixture.sqlite")
    wh = tmp_path / "warehouse.sqlite"
    with closing(sqlite3.connect(catalog)) as db, db:
        db.execute("DELETE FROM outcomes")
        db.execute("DELETE FROM markets")
        examples = {}
        for i in range(100):
            for name, outcomes in _cases(i).items():
                idx = len(examples) + 1
                examples[idx] = name, outcomes
                db.execute(
                    """INSERT INTO markets VALUES(?,?,?,?, 'culture', NULL, 'binary',
                       NULL,'true',0,'open','2000-09-17',NULL,0,NULL)""",
                    (idx, venue, str(idx), f"Which dye wins contest {idx}?"),
                )
                db.executemany(
                    "INSERT INTO outcomes VALUES(?,?,?,?,?,NULL,NULL,NULL)",
                    [
                        (idx, 10 * idx + j, str(j), label, p)
                        for j, (label, p) in enumerate(outcomes)
                    ],
                )
    atomize.atomize_catalog(catalog, wh, as_of_iso="2000-01-01T00:00:00Z")
    with closing(init_warehouse(wh)) as conn:
        excluded = excluded_stories(conn)
        legs = leg_index(conn, excluded)
        seen, cards = Counter(), []
        for item in conn.execute(
            "SELECT * FROM market_atoms WHERE atom_kind!='field_outcome_leg'"
        ):
            atom = dict(item)
            name, outcomes = examples[atom["market_id"]]
            if name in ("ambiguous", "missing", "duplicate"):
                assert atom["book_valid"] == 0
                continue
            if atom["story_cluster_id"] in excluded or seen[name] == 50:
                continue
            assert atom["book_valid"] == 1
            face = from_market(atom, legs)
            rows = face["preview_rows"]
            assert face["date_line"] == "Sep 17, 2000"
            if name in _quote_cases():
                sides, expected = _quote_cases()[name]
                labels = (
                    ["Yes", "No"]
                    if atom["atom_kind"] == "binary_market"
                    else [x for x, price in sides if (price or 0) >= 0.015]
                )
                assert [r["label"] for r in rows] == labels
                assert (
                    [r["percent"] for r in rows]
                    == expected
                    == feed_values(outcomes, labels)
                )
                if name in {"above", "high"}:
                    key = (atom["snapshot_id"], atom["source"], atom["market_id"])
                    with pytest.raises(ValueError, match="missing or reordered"):
                        from_market(atom, {key: legs[key][1:]})
                    assert (
                        conn.execute(
                            "SELECT book_valid FROM market_atoms WHERE market_id=? AND atom_kind='field_outcome_leg' AND p_market>0.95",
                            (atom["market_id"],),
                        ).fetchone()[0]
                        == 0
                    )
                if name == "quoted0":
                    assert atom["p_market"] == 0.57
                    with pytest.raises(ValueError, match="missing source quotes"):
                        from_market(dict(atom, source_quotes_json=None), legs)
            elif name in ("ordinary", "reversed", "no_only"):
                assert atom["atom_kind"] == "binary_market"
                assert [(r["label"], r["percent"]) for r in rows] == [
                    ("Yes", 37),
                    ("No", 63),
                ]
            else:
                assert atom["atom_kind"] == "field_market"
                expected = sorted(
                    ((k, p) for k, p in outcomes if p and p >= 0.015),
                    key=lambda r: (-r[1], r[0]),
                )
                labels = [r[0] for r in expected]
                assert [r["label"] for r in rows] == labels
                assert [r["percent"] for r in rows] == feed_values(outcomes, labels)
                # A third low-probability outcome can receive the final point.
                if name != "tiny":
                    assert sum(r["percent"] for r in rows) == 100
            seen[name] += 1
            cards.append(
                {
                    "atom_ids": [atom["atom_id"]],
                    "right_atom_ids": [],
                    "display": {"face": face, "prompt": atom["raw_title"]},
                }
            )
        assert len(seen) == 10 + len(_quote_cases()) and set(seen.values()) == {50}
        check_frozen_faces(conn, cards, excluded, 1)
        # A previous inventory cannot supply evidence for which side it priced.
        conn.execute(
            "UPDATE run_metadata SET value_json=json_remove(value_json,'$.outcome_policy') WHERE key='atomize_summary'"
        )
        with pytest.raises(ValueError, match="source outcome sides"):
            check_frozen_faces(conn, cards, excluded, 1)


def test_visible_key_matches_reader_across_pacific_calendar():
    def visible(label):
        return visible_key(
            {
                "face": {
                    "category": "Science",
                    "date_line": label,
                    "prompt_text": "What?",
                    "footer_note": None,
                    "preview_rows": [],
                }
            }
        )

    previous_day = 0
    for month in range(1, 13):
        base = datetime(2000, month, 17, tzinfo=UTC)
        day = f"{base:%b} 17, 2000"
        prior = f"{base:%b} 16, 2000"
        for label in (
            base.date().isoformat(),
            base.isoformat(),
            base.strftime("%Y-%m-%dT00:00:00.000Z"),
        ):
            assert visible(label) == visible(day)
        # On the 17th in 2000, daylight saving time covers April to October.
        offset = 7 if 4 <= month <= 10 else 8
        for half in range(1, 48):
            instant = base + timedelta(minutes=30 * half)
            expected = prior if half < 2 * offset else day
            previous_day += int(expected == prior)
            label = instant.isoformat().replace("+00:00", "Z")
            assert horizon({"resolution_date": label}) == expected
            assert visible(label) == visible(expected)
            assert visible(label) != visible(day if expected == prior else prior)
    assert previous_day == 166
    assert visible("2000-01-16T16:00:00-08:00") == visible("Jan 16, 2000")
    assert visible("2000-01-17T14:00:00Z") == visible("Jan 17, 2000")
    assert visible("2000-01-17T01:00:00Z") != visible("Jan 17, 2000")


@pytest.mark.parametrize(
    "char", ["\u200b", "\u00ad", "\u034f", "\ufe0e", "\ufe0f", "\u034f" * 3]
)
def test_invisible_differences_do_not_create_a_treatment(char):
    face = dict(
        category="Science",
        date_line="",
        prompt_text="Which garden?",
        footer_note=None,
        preview_rows=[],
    )
    assert visible_key({"face": face}) == visible_key(
        {"face": dict(face, prompt_text=f"Which{char} garden?")}
    )

    for base in ("Which,", "Which?", "Which!", "Which—", "Which’", "Which…", "Which–"):
        assert (
            len(
                {
                    visible_key(
                        {"face": dict(face, prompt_text=base + char * n + " one?")}
                    )
                    for n in range(4)
                }
            )
            == 1
        )
    for base in ("Café", "Cafe\u0301", "Menü", "α", "अ", "ना"):
        keys = {
            visible_key({"face": dict(face, prompt_text=f"Which {base}{char * n}?")})
            for n in range(4)
        }
        assert len(keys) == 1
    for a, b in (
        ("cafe", "café"),
        ("☀︎", "☀️"),
        ("न", "ना"),
        ("ℹ︎", "ℹ️"),
        ("#︎", "#️"),
        ("漢", "漢\ufe00"),
    ):
        assert visible_key({"face": dict(face, prompt_text=a)}) != visible_key(
            {"face": dict(face, prompt_text=b)}
        )


def test_ordinary_cased_letters_ignore_padding_but_math_variants_survive():
    def key(prompt):
        return visible_key(
            {
                "face": dict(
                    category="Culture",
                    date_line="",
                    prompt_text=prompt,
                    footer_note=None,
                    preview_rows=[],
                )
            }
        )

    for base in ("Café", "Menü", "α", "Я"):
        for code in range(0xFE00, 0xFE10):
            assert key(base) == key(base + chr(code) * 2)
    from string import ascii_uppercase
    from unicodedata import lookup

    for letter in ascii_uppercase:
        try:
            script = lookup(f"MATHEMATICAL SCRIPT CAPITAL {letter}")
        except KeyError:
            script = lookup(f"SCRIPT CAPITAL {letter}")
        assert key(script + "\ufe00") != key(script + "\ufe01")
        assert key(script + "\ufe0e") == key(script)
