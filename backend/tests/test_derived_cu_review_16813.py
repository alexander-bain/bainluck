"""Owner-only derived previews. No live data or grade submissions."""

import json
import stat
from collections import Counter
from copy import deepcopy
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.models.models import RankingGrade
from app.utils import derived_cu_review as review
from scripts import local_review_inbox as inbox
from scripts import stage_derived_cu_candidates as stage
from scripts.derived_cu_fixtures import synthetic_markets
from tests.test_private_card_drafts_857 import (
    LIST,
    ROOT,
    client,
    setup,  # noqa: F401 -- pytest fixture
    upload,
)


def _batch(cards, limit=30):
    return review.review_batch(cards, max_derived_per_run=limit, synthetic=True)


@pytest.fixture(scope="module")
def cards():
    catalog = stage.load_catalog()
    markets = synthetic_markets(catalog)
    # The same pinned rehearsal rules that --synthetic uses.
    result = stage.stage(markets, catalog, include_rodeo=True, practice=True)
    assert (
        stage.stage(markets[::-1], catalog, include_rodeo=True, practice=True) == result
    )
    return result["cards"]


def test_balanced_replay_keeps_answers_and_provenance_private(cards):
    batch = _batch(cards)
    assert _batch(cards + cards) == batch
    rows = batch["drafts"]
    assert len({r["draft_id"] for r in rows}) == len(rows) == 30
    assert Counter(r["card"]["category"] for r in rows) == {
        "Rodeo": 25,
        "Shared fact duel": 5,
    }
    assert _batch(cards, 3)["drafts"] == rows[:3]
    assert all(row["draft_id"].startswith("practice:") for row in rows)
    for row in rows:
        card = row["card"]
        assert set(card) <= {
            "source",
            "category",
            "prompt_text",
            "sub_text",
            "date_line",
            "layout",
            "preview_rows",
        }
        assert card["date_line"] == "Practice · simulated markets"
        assert "%" not in json.dumps(card)
        if card["category"] == "Shared fact duel":
            assert card["layout"] == "binary"
            assert len(card["preview_rows"]) == 2
            assert all(set(line) == {"label"} for line in card["preview_rows"])


def test_both_sides_of_a_duel_reserve_their_markets(cards):
    duel = next(c for c in cards if c["card_kind"] == review.DUEL)
    template = next(c for c in cards if c["card_kind"] == "one_of_two")
    singles = [
        dict(template, market_id=duel[key]["market_id"]) for key in ("side_a", "side_b")
    ]
    assert _batch([duel, *singles]) == _batch([duel])
    assert _batch(
        [duel, dict(duel, side_a=duel["side_b"], side_b=duel["side_a"])]
    ) == _batch([duel])


def test_practice_keys_are_disjoint_and_review_binds_exact_copy_and_formula(cards):
    card = next(c for c in cards if c["card_kind"] == "group_by_fact")

    def identity(data, synthetic=False):
        batch = review.review_batch([data], max_derived_per_run=1, synthetic=synthetic)
        return batch["drafts"][0]["draft_id"]

    assert (
        len(
            {
                identity(card),
                identity(card, True),
                identity(dict(card, sub="A different line.")),
                identity(
                    dict(card, formula={**card["formula"], "matched_outcome_ids": [99]})
                ),
            }
        )
        == 4
    )


@pytest.mark.parametrize("limit", [True, 0, -1, 501, 1.5])
def test_invalid_review_caps_are_refused(limit):
    with pytest.raises(ValueError, match="invalid_review_limit"):
        _batch([], limit)


def test_short_input_is_never_padded(cards):
    assert len(_batch(cards[:1] * 30)["drafts"]) == 1
    with pytest.raises(ValueError, match="no_eligible"):
        _batch([])


def test_cli_default_is_a_new_private_file_only(tmp_path, monkeypatch, capsys, cards):
    save = AsyncMock(return_value=30)
    monkeypatch.setattr(inbox, "save_and_verify", save)
    target = tmp_path / "review.json"
    args = ["--synthetic", "--review-batch", "--output", str(target)]
    stage.main(args)
    assert json.loads(capsys.readouterr().out) == {"Rodeo": 25, "Shared fact duel": 5}
    assert stat.S_IMODE(target.stat().st_mode) == 0o600
    assert json.loads(target.read_text()) == _batch(cards)
    with pytest.raises(SystemExit):
        stage.main(args)
    save.assert_not_awaited()
    assert json.loads(target.read_text()) == _batch(cards)


def test_evidence_export_cannot_use_the_local_inbox(tmp_path, monkeypatch, capsys):
    save = AsyncMock()
    monkeypatch.setattr(inbox, "save_and_verify", save)
    target = tmp_path / "private.json"
    with pytest.raises(SystemExit) as stopped:
        stage.main(
            [
                str(tmp_path / "snapshot.json"),
                "--output",
                str(target),
                "--local-inbox-socket",
                str(tmp_path),
            ]
        )
    assert stopped.value.code == 2
    assert "require --review-batch" in capsys.readouterr().err
    assert not target.exists()
    save.assert_not_awaited()


def test_cli_sends_only_the_capped_preview_to_the_requested_socket(
    tmp_path, monkeypatch, capsys, cards
):
    save = AsyncMock(return_value=2)
    monkeypatch.setattr(inbox, "save_and_verify", save)
    target = tmp_path / "batch.json"
    stage.main(
        [
            "--synthetic",
            "--review-batch",
            "--output",
            str(target),
            "--max-derived-per-run",
            "2",
            "--local-inbox-socket",
            str(tmp_path),
        ]
    )
    save.assert_awaited_once_with(_batch(cards, 2), tmp_path)
    assert json.loads(capsys.readouterr().out) == {
        "Rodeo": 1,
        "Shared fact duel": 1,
        "reopened": 2,
    }


@pytest.mark.asyncio
@pytest.mark.usefixtures("setup")
async def test_owner_can_reopen_and_another_admin_cannot_read_the_preview(
    request, cards
):
    db, _, _ = request.getfixturevalue("setup")
    batch = _batch(cards)
    key = batch["batch_id"]
    detail = ROOT + "/batch/" + key
    for _ in range(2):
        response = await upload(batch)
        assert response.status_code == 200
        assert response.json() == {"batch_id": key, "count": 30}
        async with client("o") as owner:
            listing = (await owner.get(LIST)).json()["batches"]
            assert [b["total_items"] for b in listing if b["batch_id"] == key] == [30]
            body = (await owner.get(detail)).json()
            assert body["title"] == "Rodeo and duel drafts"
            assert len(body["items"]) == 30
            for item, draft in zip(body["items"], batch["drafts"], strict=True):
                assert item["item_key"] == draft["draft_id"]
                assert item["card"]["headline"] == draft["card"]["prompt_text"]
                assert item["card"]["title"] == draft["card"]["sub_text"]
                if "preview_rows" in draft["card"]:
                    assert [r["label"] for r in item["card"]["preview_rows"]] == [
                        r["label"] for r in draft["card"]["preview_rows"]
                    ]
    async with client("a") as other:
        assert key not in (await other.get(LIST)).text
        assert (await other.get(detail)).status_code == 403
    assert db.query(RankingGrade).count() == 0


@pytest.mark.asyncio
async def test_local_handoff_requires_private_socket(tmp_path):
    with pytest.raises(ValueError, match="private_local_socket_required"):
        await inbox.save_and_verify({}, tmp_path)


@pytest.mark.asyncio
async def test_fresh_read_verifies_copy_and_order_even_if_count_matches(
    monkeypatch, cards
):
    batch = _batch(cards, 2)
    expected = await inbox.validate_batch(batch)
    key = batch["batch_id"]
    sessions = MagicMock()
    monkeypatch.setattr(
        inbox.drafts,
        "import_batch",
        AsyncMock(return_value={"batch_id": key, "count": 2}),
    )
    actual = deepcopy(expected)

    async def reopened(*args):
        return [inbox.drafts._spec(key, actual)]

    monkeypatch.setattr(inbox.drafts, "listing", reopened)
    assert await inbox._save_and_reopen(batch, sessions) == 2
    assert sessions.call_count == 2
    actual.reverse()
    with pytest.raises(ValueError, match="review_mismatch"):
        await inbox._save_and_reopen(batch, sessions)
    actual.reverse()
    actual[0]["card"]["title"] = "Changed"
    with pytest.raises(ValueError, match="review_mismatch"):
        await inbox._save_and_reopen(batch, sessions)


@pytest.mark.asyncio
async def test_local_inbox_refuses_a_server_listening_on_tcp(
    monkeypatch, tmp_path, cards
):
    import socket

    import asyncpg

    conn = AsyncMock()
    conn.fetchval.return_value = False
    connect = AsyncMock(return_value=conn)
    monkeypatch.setattr(asyncpg, "connect", connect)
    with socket.socket(socket.AF_UNIX) as sock:
        sock.bind(str(tmp_path / ".s.PGSQL.5432"))
        with pytest.raises(ValueError, match="isolated_review_database_required"):
            await inbox.save_and_verify(_batch(cards, 1), tmp_path)
    assert connect.await_args.kwargs["host"] == str(tmp_path.resolve())
    assert connect.await_args.kwargs["database"] == "bainluck_review"
    conn.close.assert_awaited_once()
    conn.execute.assert_not_awaited()
