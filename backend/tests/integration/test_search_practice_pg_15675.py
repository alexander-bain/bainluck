"""Verify the practice-only SQL against synthetic rows in temporary tables."""

import json
import os

import asyncpg
import pytest

from scripts.evals import search_practice as practice
from tests.test_search_practice_15675 import generated_rows, words


@pytest.mark.asyncio
async def test_private_select_returns_only_practice_and_latest_mark():
    rows = generated_rows()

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
