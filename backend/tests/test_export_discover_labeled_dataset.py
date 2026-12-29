from argparse import Namespace
from datetime import datetime, timezone
from decimal import Decimal
from io import StringIO

from sqlalchemy.dialects import postgresql

from scripts.export_discover_labeled_dataset import (
    EXPORT_FIELDS,
    build_labeled_dataset_statement,
    format_labeled_row,
    summarize_fixable_interest,
    write_rows,
)


NOW = datetime(2026, 5, 23, 12, 0, tzinfo=timezone.utc)


def test_build_labeled_dataset_statement_filters_and_joins():
    statement = build_labeled_dataset_statement(
        since=NOW,
        limit=100,
        surface="discover",
        reviewer="alex",
        labels=("love", "bad"),
    )
    compiled = str(
        statement.compile(
            dialect=postgresql.dialect(),
            compile_kwargs={"literal_binds": True},
        )
    )

    assert "ranking_judgments" in compiled
    assert "futures_markets" in compiled
    assert "futures_outcomes" in compiled
    assert "discover_interactions" in compiled
    assert "LATERAL" in compiled
    assert "ranking_judgments.surface = 'discover'" in compiled
    assert "ranking_judgments.reviewer = 'alex'" in compiled
    assert "ranking_judgments.label IN ('love', 'bad')" in compiled


def test_format_labeled_row_flattens_metadata_and_fixable_interest():
    row = {
        "judgment_id": 9,
        "created_at": NOW,
        "reviewer": "alex",
        "surface": "discover",
        "rank_seen": 4,
        "item_type": "futures",
        "market_id": 123,
        "event_id": None,
        "name": "Will the #2 Netflix movie stay #2?",
        "label": "bad",
        "reason_tags": ["wrong_variant", "interesting_if_fixed"],
        "notes": "Wrong rank",
        "score_at_review": Decimal("82.5"),
        "category": "entertainment",
        "archetype": "streaming",
        "quality_class": "normal",
        "headline": "A streaming market",
        "label_metadata": {
            "tapworthy_score": 2,
            "boring": False,
            "clarity": "clear",
            "card_snapshot": {
                "schema_version": "discover-card-v1",
                "batch_id": "batch-1",
                "feed_request_id": "feed-1",
                "name": "Will the #2 Netflix movie stay #2?",
                "source": "polymarket",
                "story_key": "story:netflix",
                "family_key": "entertainment:streaming",
                "group_id": "group-netflix",
                "context": "Streaming context",
                "image_url": "https://example.com/snapshot.jpg",
                "hook_description": "Snapshot hook",
                "rendered_probability": Decimal("0.61"),
                "top_outcomes": [{"name": "Yes", "probability": 0.61}],
            },
            "fixable_interest": {
                "would_be_interesting_if": "It were about #1",
                "fixable_interest_score": 5,
                "fix_type": "wrong_entity_rank",
                "desired_entity_or_variant": "#1 Netflix movie",
                "current_entity_or_variant": "#2 Netflix movie",
                "create_issue_candidate": True,
            },
        },
        "source": "polymarket",
        "market_status": "open",
        "group_id": "story:netflix",
        "leader_probability": Decimal("0.61"),
        "movement_24h": Decimal("0.08"),
        "volume_24h": Decimal("12000"),
        "resolution_date": NOW,
        "image_url": "https://example.com/image.jpg",
        "hook_description": "Streaming hook",
        "impressions": 20,
        "positive_engagements": 3,
        "negative_engagements": 5,
        "avg_rank": Decimal("12.5"),
        "avg_feed_score": Decimal("82.5"),
    }

    formatted = format_labeled_row(row)

    assert formatted["id"] == "futures:123"
    assert formatted["label"] == "bad"
    assert formatted["reason_tags"] == "wrong_variant,interesting_if_fixed"
    assert formatted["tapworthy_score"] == 2
    assert formatted["boring"] is False
    assert '"schema_version": "discover-card-v1"' in formatted["card_snapshot"]
    assert formatted["snapshot_batch_id"] == "batch-1"
    assert formatted["snapshot_feed_request_id"] == "feed-1"
    assert formatted["snapshot_story_key"] == "story:netflix"
    assert formatted["snapshot_group_id"] == "group-netflix"
    assert formatted["snapshot_context"] == "Streaming context"
    assert formatted["snapshot_image_url"] == "https://example.com/snapshot.jpg"
    assert formatted["snapshot_hook_description"] == "Snapshot hook"
    assert formatted["snapshot_rendered_probability"] == 0.61
    assert '"name": "Yes"' in formatted["snapshot_top_outcomes"]
    assert formatted["would_be_interesting_if"] == "It were about #1"
    assert formatted["fixable_interest_score"] == 5
    assert formatted["fix_type"] == "wrong_entity_rank"
    assert formatted["create_issue_candidate"] is True
    assert formatted["positive_rate"] == 0.15
    assert formatted["negative_rate"] == 0.25


def test_summarize_fixable_interest_counts_types_and_issue_candidates():
    summary = summarize_fixable_interest(
        [
            {
                "fix_type": "staleness",
                "would_be_interesting_if": "fresh",
                "create_issue_candidate": "true",
            },
            {
                "fix_type": "wrong_entity_rank",
                "would_be_interesting_if": "#1",
                "create_issue_candidate": False,
            },
            {"fix_type": "", "would_be_interesting_if": ""},
        ]
    )

    assert summary == {
        "rows": 3,
        "fixable_rows": 2,
        "issue_candidates": 1,
        "by_fix_type": {"staleness": 1, "wrong_entity_rank": 1},
    }


def test_format_labeled_row_canonicalizes_reason_tag_aliases():
    formatted = format_labeled_row(
        {
            "judgment_id": 10,
            "item_type": "futures",
            "market_id": 456,
            "label": "bad",
            "reason_tags": ["important", "needs_context", "bucket", "important"],
        }
    )

    assert formatted["reason_tags"] == "high_stakes,unclear,repetitive"


def test_write_rows_supports_csv_and_jsonl():
    row = {
        "id": "futures:1",
        "judgment_id": 1,
        "label": "love",
        "fix_type": "staleness",
    }
    csv_handle = StringIO()
    write_rows([row], csv_handle, fmt="csv")
    assert csv_handle.getvalue().splitlines()[0].startswith("id,judgment_id")
    assert "futures:1" in csv_handle.getvalue()

    jsonl_handle = StringIO()
    write_rows([row], jsonl_handle, fmt="jsonl")
    assert '"fix_type": "staleness"' in jsonl_handle.getvalue()

    assert "fix_type" in EXPORT_FIELDS
    assert "card_snapshot" in EXPORT_FIELDS


def test_format_labeled_row_and_export_rows_reconstruct_revisions_as_of_cutoff():
    """#16314 / 905 A: edits at or after --before never leak into CSV/JSONL training exports."""
    import asyncio
    import csv
    import json
    from zoneinfo import ZoneInfo

    from scripts.export_discover_labeled_dataset import export_rows

    pt = ZoneInfo("America/Los_Angeles")
    t_first = datetime(2024, 7, 10, 16, 59, 0, tzinfo=pt).astimezone(timezone.utc)
    t_before_edit = datetime(2024, 7, 10, 16, 59, 30, tzinfo=pt).astimezone(timezone.utc)
    t_cutoff = datetime(2024, 7, 10, 17, 0, 0, tzinfo=pt).astimezone(timezone.utc)
    t_after_1 = datetime(2024, 7, 10, 17, 0, 30, tzinfo=pt).astimezone(timezone.utc)
    t_after_2 = datetime(2024, 7, 10, 17, 1, 0, tzinfo=pt).astimezone(timezone.utc)

    def _base(jid: int, mid: int, label: str, meta: dict, created_at: datetime = t_first):
        return {
            "judgment_id": jid,
            "created_at": created_at,
            "reviewer": "owner@example.invalid",
            "surface": "discover",
            "rank_seen": jid,
            "item_type": "futures",
            "market_id": mid,
            "event_id": None,
            "name": f"Made up market {mid}",
            "label": label,
            "label_metadata": meta,
        }

    # All 20 ordered pairs across the 5 Discover buttons, revised after cutoff.
    ranking_map = {"great": "love", "keep": "fine", "fix": "bad", "dull": "bad", "drop": "bad"}
    buttons = ["great", "keep", "fix", "dull", "drop"]
    rows = []
    jid = 1
    for before_ans in buttons:
        for after_ans in buttons:
            if before_ans == after_ans:
                continue
            rows.append(
                _base(
                    jid,
                    100 + jid,
                    ranking_map[after_ans],
                    {
                        "discover_answer": after_ans,
                        "revised_at": t_after_2.isoformat(),
                        "earlier_answers": [{"answer": before_ans, "at": t_first.isoformat()}],
                    },
                )
            )
            jid += 1

    # Edit strictly AT cutoff (must keep pre-cutoff answer).
    rows.append(
        _base(
            101,
            201,
            "love",
            {
                "discover_answer": "great",
                "revised_at": t_cutoff.isoformat(),
                "earlier_answers": [{"answer": "keep", "at": t_first.isoformat()}],
            },
        )
    )
    # Repeated edits spanning before and after cutoff.
    rows.append(
        _base(
            102,
            202,
            "love",
            {
                "discover_answer": "great",
                "revised_at": t_after_2.isoformat(),
                "earlier_answers": [
                    {"answer": "keep", "at": t_first.isoformat()},
                    {"answer": "fix", "at": t_before_edit.isoformat()},
                    {"answer": "dull", "at": t_after_1.isoformat()},
                ],
            },
        )
    )
    # Unchanged control.
    rows.append(_base(103, 203, "fine", {"discover_answer": "keep"}))
    # New row created strictly at cutoff (must be excluded).
    rows.append(_base(104, 204, "love", {"discover_answer": "great"}, created_at=t_cutoff))

    class _FakeResult:
        def __init__(self, items):
            self._items = items

        def all(self):
            return self._items

    class _FakeSession:
        async def execute(self, _stmt):
            return _FakeResult(rows)

    exported = asyncio.run(
        export_rows(
            _FakeSession(),
            since=t_first - timedelta_minutes(10),
            limit=500,
            surface="discover",
            reviewer=None,
            labels=None,
            before=t_cutoff,
        )
    )
    by_mid = {r["market_id"]: r for r in exported}
    assert 204 not in by_mid

    # Verify all 20 button changes round-trip cleanly through both CSV and JSONL.
    csv_buf = StringIO()
    write_rows(exported, csv_buf, fmt="csv")
    csv_by_mid = {int(r["market_id"]): r for r in csv.DictReader(StringIO(csv_buf.getvalue()))}
    jsonl_buf = StringIO()
    write_rows(exported, jsonl_buf, fmt="jsonl")
    jsonl_by_mid = {
        int(json.loads(line)["market_id"]): json.loads(line)
        for line in jsonl_buf.getvalue().splitlines()
    }

    expected_jid = 1
    for before_ans in buttons:
        for after_ans in buttons:
            if before_ans == after_ans:
                continue
            mid = 100 + expected_jid
            for store in (csv_by_mid, jsonl_by_mid):
                meta = json.loads(store[mid]["label_metadata"])
                assert store[mid]["label"] == ranking_map[before_ans]
                assert meta["discover_answer"] == before_ans
                assert "revised_at" not in meta
                assert "earlier_answers" not in meta
            expected_jid += 1

    # Strictly-at-cutoff edit kept the 4:59 PM answer.
    at_meta = json.loads(by_mid[201]["label_metadata"])
    assert by_mid[201]["label"] == "fine"
    assert at_meta == {"discover_answer": "keep"}

    # Repeated edits kept the 4:59:30 PM answer ("fix"), hiding 5:00:30 and 5:01.
    rep_meta = json.loads(by_mid[202]["label_metadata"])
    assert by_mid[202]["label"] == "bad"
    assert rep_meta["discover_answer"] == "fix"
    assert rep_meta["revised_at"] == t_before_edit.isoformat()
    assert rep_meta["earlier_answers"] == [{"answer": "keep", "at": t_first.isoformat()}]

    # Unchanged control stays untouched.
    assert by_mid[203]["label"] == "fine"
    assert json.loads(by_mid[203]["label_metadata"]) == {"discover_answer": "keep"}

    # Unbounded export preserves the current choice, revised_at, and full history.
    unbounded = asyncio.run(
        export_rows(
            _FakeSession(),
            since=t_first - timedelta_minutes(10),
            limit=500,
            surface="discover",
            reviewer=None,
            labels=None,
            before=None,
        )
    )
    rep_full = next(r for r in unbounded if r["market_id"] == 202)
    rep_full_meta = json.loads(rep_full["label_metadata"])
    assert rep_full["label"] == "love"
    assert rep_full_meta["discover_answer"] == "great"
    assert rep_full_meta["revised_at"] == t_after_2.isoformat()
    assert len(rep_full_meta["earlier_answers"]) == 3


def timedelta_minutes(n: int):
    from datetime import timedelta

    return timedelta(minutes=n)
