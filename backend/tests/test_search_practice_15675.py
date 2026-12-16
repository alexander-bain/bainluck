"""Generated inputs only. Never open the owner's snapshot in CI."""

from __future__ import annotations

import json
from itertools import count

import pytest

from app.utils.search_eval_batch import is_held_back_search, normalize_search_key
from scripts.evals import search_practice as practice


def words(reserved=False):
    for i in count():
        text = f"Cloudglass unit {i}"
        if is_held_back_search(normalize_search_key(text)) == reserved:
            yield text


def card(i, title, kind="market"):
    return {"card_id": f"{kind}:{i}", "kind": kind, "id": str(i), "title": title}


@pytest.fixture
def rows():
    texts = words()
    result = []
    for group, size in practice.PRACTICE.items():
        for _ in range(size):
            i = len(result) + 1
            query = next(texts)
            item = {
                "holdout": False,
                "item_key": str(i),
                "draw_index": i,
                "query": query,
                "group": group,
                "count": 1,
                "cards": [card(1, query + " extra"), card(2, query)],
                "served_first_card_id": "market:1",
                "served_incomplete": False,
            }
            result.append({"item": item, "answer": "unclear", "chosen_card_id": None})
    return result


def test_private_aggregate_uses_matching_denominators_and_counts_losses(rows):
    for i, choice in enumerate(["market:2", "market:1", "market:2", "market:1"]):
        rows[i].update(answer="pick", chosen_card_id=choice)
    rows[0]["item"]["count"] = 11
    rows[1]["item"]["count"] = 3
    rows[2]["item"]["served_incomplete"] = True
    rows[3]["item"]["served_first_card_id"] = "market:unseen"
    rows[4]["answer"] = "nothing_fits"
    rows[5]["item"].update(cards=[], served_first_card_id=None)
    rows[5]["answer"] = "nothing_fits"
    rows[6]["item"]["served_first_card_id"] = None
    rows[6].update(answer="pick", chosen_card_id="market:1")
    result = practice.report(rows)
    assert result["paired"] == 150
    assert result["excluded"] == {"incomplete": 1, "empty_needs_regrade": 1}
    for scorer in ("served", "unique_title_trial"):
        totals = result[scorer]["weighted_headline"]
        assert totals["total_weight"] == 162
        assert totals["not_judged"] == 1
        assert totals["nothing_shown_something_fit"] == 1
    assert result["wrong_first"] == {"exact_title": 1, "rejected_list": 1}
    assert result["changes"] == {
        "wrong_first_to_right_first": 1,
        "right_first_to_wrong_first": 1,
    }
    assert result["changes_by_frequency"] == {
        "wrong_first_to_right_first": 11,
        "right_first_to_wrong_first": 3,
    }
    data = json.dumps(result)
    assert all(
        secret not in data
        for secret in ("Cloudglass", "market:", "query", "chosen_card_id")
    )


@pytest.mark.parametrize(
    "bad",
    ["flag", "hidden", "missing", "duplicate", "group", "grade", "empty", "screen"],
)
def test_bad_inputs_fail_closed_without_echoing_any_data(
    rows, bad, monkeypatch, capsys
):
    item = rows[-1]["item"]
    if bad == "flag":
        item["holdout"] = True
    elif bad == "hidden":
        item["query"] = next(words(True))
    elif bad == "missing":
        del item["holdout"]
    elif bad == "duplicate":
        item["query"] = rows[0]["item"]["query"].upper()
    elif bad == "group":
        item["group"] = "private"
    elif bad == "grade":
        rows[-1].update(answer="pick", chosen_card_id="market:private")
    elif bad == "empty":
        rows.pop()
    else:
        item["query"] = "@private"
    monkeypatch.setattr("sys.argv", ["practice", "--read-only"])
    monkeypatch.setattr(practice, "read_practice", lambda: rows)
    assert practice.main() == 1
    output = capsys.readouterr()
    assert output.out == ""
    assert output.err == "Practice input refused. No scores released.\n"


def test_unique_title_never_breaks_a_tie_or_drops_a_comparator():
    title = next(words())
    cards = [card(1, title + " < 5"), card(2, title + " > 5")]
    choose = practice.proposed_first
    assert choose(title, cards, "market:1") == "market:1"
    assert choose(title.upper() + " > 5", cards, "market:1") == "market:2"
    assert choose(title + " > 5", cards, None) is None
    cards.append(card(3, title + " > 5"))
    assert choose(title + " > 5", cards, "market:1") == "market:1"


def test_aggregate_wrong_first_worklist(rows):
    for row in rows[:4]:
        row.update(answer="pick", chosen_card_id="market:2")
    rows[0]["item"]["cards"][0]["title"] = rows[0]["item"]["query"]
    rows[1]["item"]["cards"][1] = card(2, "unit")
    rows[1]["item"]["cards"][1]["outcomes"] = [rows[1]["item"]["query"]]
    rows[2]["item"]["cards"][1] = card(2, "unit", "team")
    rows[2]["chosen_card_id"] = "team:2"
    rows[3]["item"]["cards"][1]["title"] = rows[3]["item"]["cards"][0]["title"]
    assert practice.report(rows)["wrong_first"] == {
        "tied_exact_title": 1,
        "outcome_name": 1,
        "different_result_type": 1,
        "same_title_different_item": 1,
    }


@pytest.mark.asyncio
async def test_private_select_returns_only_practice_and_latest_mark(rows):
    import os
    import asyncpg

    url = os.environ.get("SEARCH_TEST_DATABASE_URL")
    if not url:
        pytest.skip("Requires the isolated search test database")
    db = await asyncpg.connect(url.replace("postgresql+asyncpg:", "postgresql:"))
    try:
        async with db.transaction():
            await db.execute(
                """
                SET LOCAL search_path = pg_temp;
                CREATE TEMP TABLE ranking_slate_snapshots (
                    surface text, slate_id text, ranker_version text, captured_at int,
                    id int, candidates jsonb
                ) ON COMMIT DROP;
                CREATE TEMP TABLE ranking_grades (
                    surface text, slate_id text, item_key text, expert bool,
                    id int, graded_at int, note text
                ) ON COMMIT DROP;
            """
            )
            # Invalid reserved notes cannot be parsed. Reading any would fail.
            total = 200
            items = [row["item"] for row in rows] + [
                {"item_key": str(i), "holdout": True}
                for i in range(len(rows) + 1, total + 1)
            ]
            await db.execute(
                """
                INSERT INTO ranking_slate_snapshots
                VALUES ('label_search','search-first-200-v1','15675-first-200',1,1,$1)
                """,
                json.dumps(items),
            )
            await db.execute(
                """
                INSERT INTO ranking_grades
                SELECT 'label_search','search-first-200-v1',i::text,true,i,1,
                    CASE WHEN i > 152 THEN 'unreadable'
                         ELSE '{"answer":"unclear","note":"never exported"}' END
                FROM generate_series(1,199) i
            """
            )
            with pytest.raises(ValueError):  # final answer missing
                await practice.load_rows(db)
            await db.execute(
                """
                INSERT INTO ranking_grades VALUES
                ('label_search','search-first-200-v1','200',true,200,1,'unreadable'),
                ('label_search','search-first-200-v1','1',true,201,2,'{"answer":"nothing_fits"}'),
                ('label_search','search-first-200-v1','1',true,202,2,'{"answer":"pick","chosen_card_id":"market:2"}'),
                ('label_search','search-first-200-v1','1',true,203,1,'{"answer":"unclear"}'),
                ('label_search','search-first-200-v1','1',false,204,3,'{"answer":"unclear"}')
            """
            )
            payload = await practice.load_rows(db)
            assert "never exported" not in json.dumps(payload)
            result = practice.report(payload)
            assert result["practice"] == result["paired"] == 152
            assert result["wrong_first"] == {"exact_title": 1}
            assert result["changes"] == {"wrong_first_to_right_first": 1}
            # Swapping flags leaves group sizes unchanged. The hash check must
            # refuse the input before the invalid reserved note is decoded.
            items[152] = {
                **items[0],
                "draw_index": 153,
                "item_key": "153",
                "query": next(words(True)),
            }
            items[0]["holdout"] = True
            await db.execute(
                "UPDATE ranking_slate_snapshots SET candidates=$1", json.dumps(items)
            )
            with pytest.raises(ValueError, match="verification"):
                await practice.load_rows(db)
    finally:
        await db.close()


def test_operator_output_stays_aggregate_and_requires_an_explicit_read(
    monkeypatch, capsys, rows
):
    calls = []

    def serve():
        calls.append(True)
        return rows

    monkeypatch.setattr(practice, "read_practice", serve)
    monkeypatch.setattr("sys.argv", ["practice"])
    assert practice.main() == 2 and not calls
    capsys.readouterr()
    monkeypatch.setattr("sys.argv", ["practice", "--read-only"])
    assert practice.main() == 0
    output = capsys.readouterr()
    assert json.loads(output.out)["paired"] == 152
    assert "Cloudglass" not in output.out and "private" not in output.err

    def failed(*args, **kwargs):
        raise OSError("private")

    monkeypatch.setattr(practice, "read_practice", failed)
    assert practice.main() == 1
    output = capsys.readouterr()
    assert not output.out and "private" not in output.err


def test_new_missed_empty_cannot_be_scored_as_an_expected_empty(rows):
    row = rows[0]
    row["item"].update(cards=[], served_first_card_id=None)
    row.update(answer="something_should_have_come_up", empty_search_v2=True)
    # #15929 changes the scorer. Before it lands this combination must fail
    # closed. After it lands both sides must use the new verdict.
    baseline = practice.score_search_eval_grades(
        [row["item"]], [{"item_key": "1", "answer": row["answer"]}]
    )
    if baseline["weighted_headline"]["nothing_shown_something_fit"] == 0:
        with pytest.raises(ValueError, match="verification"):
            practice.report(rows)
    else:
        result = practice.report(rows)
        for side in ("served", "unique_title_trial"):
            assert result[side]["weighted_headline"]["nothing_shown_something_fit"] == 1
