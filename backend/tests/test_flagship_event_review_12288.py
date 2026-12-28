"""Offline flagship proposals through the real owner inbox. All fixtures are invented."""

import json
import stat
from copy import deepcopy
from datetime import datetime, timedelta
from unittest.mock import Mock

import pytest
from starlette.requests import Request

from app.services import private_card_drafts as drafts
from app.utils import event_hubs
from app.utils.flagship_event_review import flagship_review_batch
from scripts.stage_flagship_event_hubs import main, synthetic_snapshot
from tests.test_private_card_drafts_857 import (
    LIST,
    ROOT,
    WRITE,
    client,
    setup,  # noqa: F401 -- pytest fixture
    upload,
)


def test_deterministic_editions_match_the_worker_and_bind_the_exact_review():
    snapshot = synthetic_snapshot()
    batch = flagship_review_batch(snapshot)
    pages = event_hubs.propose_event_hubs(
        snapshot.markets,
        now=datetime.fromisoformat(snapshot.captured_at),
        covered=set(),
        feedback=(frozenset(), {}, True, True),
    )
    by_title = {p["title"]: p for p in pages}
    assert [d.card.prompt_text for d in batch.drafts] == [
        "Super Bowl",
        "Oscars",
        "NFL Playoffs",
        "PGA opener",
    ]
    assert {d.card.date_line for d in batch.drafts} == {
        "As it looked Jan 8, 2032 · 12:00 PM PT"
    }
    assert len({d.draft_id for d in batch.drafts}) == 4
    markets = {m["id"]: m for m in snapshot.markets}
    for draft in batch.drafts:
        page = by_title[draft.card.prompt_text]
        assert page["state"] == "preview"
        assert (
            page["slug"] in draft.draft_id
            and page["page_fingerprint"] in draft.draft_id
        )
        assert len(page["variants"]) >= 3
        for row, member in zip(draft.card.preview_rows, page["members"], strict=True):
            market = markets[member["id"]]
            outcome = next(
                o for o in market["outcomes"] if o["id"] == member["outcome_id"]
            )
            assert row.label == f"{market['name']} · {outcome['name']}"
            assert (
                row.percent
                == member["rendered_percent"]
                == round(outcome["current_probability"] * 100)
            )
    snapshot.markets.reverse()
    assert flagship_review_batch(snapshot) == batch

    for key, value in (("id", 909090), ("name", "Reworded field")):
        changed = snapshot.model_copy(deep=True)
        changed.markets[0][key] = value
        revision = flagship_review_batch(changed)
        assert revision.batch_id != batch.batch_id
        assert revision.drafts[-1].draft_id != batch.drafts[-1].draft_id


@pytest.mark.parametrize(
    "case",
    [
        "unpriced",
        "settled",
        "stale",
        "covered",
        "killed",
        "excluded",
        "incomplete",
        "duplicate",
        "unrelated",
        "missing",
        "ambiguous",
        "invalid_label",
        "missing_timezone",
    ],
)
def test_a_missing_or_changed_edition_cannot_silently_shrink_the_batch(case):
    snapshot = synthetic_snapshot()
    market = snapshot.markets[0]
    if case == "unpriced":
        market["outcomes"][-1]["current_probability"] = None
    elif case == "settled":
        market["status"] = "closed"
    elif case == "stale":
        old = datetime.fromisoformat(snapshot.captured_at) - timedelta(days=2)
        market["outcomes"][0]["last_updated"] = old.isoformat()
    elif case == "covered":
        snapshot.covered_ids.append(market["id"])
    elif case == "killed":
        snapshot.killed_member_sets["withdrawn"] = [
            m["id"] for m in snapshot.markets[:4]
        ]
    elif case == "excluded":
        snapshot.excluded.append(market["series_title"])
    elif case == "incomplete":
        snapshot.complete = False
    elif case == "duplicate":
        snapshot.markets.append(market)
    elif case == "unrelated":
        # Identical title words cannot establish membership.
        for row in snapshot.markets[:5]:
            row["series_id"] = str(row["id"])
    elif case == "missing":
        snapshot.markets = snapshot.markets[5:]
    elif case == "invalid_label":
        market["name"] += "\x00"
    elif case == "missing_timezone":
        snapshot.captured_at = snapshot.captured_at.split("+")[0]
    elif case == "ambiguous":
        snapshot.markets.extend(
            dict(m, id=m["id"] + 100, season="prior") for m in snapshot.markets[:5]
        )
    with pytest.raises(ValueError):
        flagship_review_batch(snapshot)


def test_one_postseason_slot_accepts_either_competition_but_never_combines_them():
    snapshot = synthetic_snapshot()
    pro = [m for m in snapshot.markets if m["series_title"] == "NFL Playoffs"]
    college = [
        dict(
            m, id=m["id"] + 10, series_title="College Football Playoff", series_id="cfp"
        )
        for m in pro
    ]
    snapshot.markets.extend(college)
    with pytest.raises(ValueError, match="ambiguous_edition"):
        flagship_review_batch(snapshot)
    snapshot.markets = [m for m in snapshot.markets if m not in pro]
    assert (
        flagship_review_batch(snapshot).drafts[2].card.prompt_text
        == "College Football Playoff"
    )


def test_large_edition_keeps_every_member_visible():
    snapshot = synthetic_snapshot()
    for i in range(8):
        extra = deepcopy(snapshot.markets[1])
        extra.update(id=9000 + i, name=f"Additional field {i}")
        for option in extra["outcomes"]:
            option["id"] += 10000 * (i + 1)
        snapshot.markets.append(extra)
    batch = flagship_review_batch(snapshot)
    parts = [row for row in batch.drafts if row.card.prompt_text == "Super Bowl"]
    assert [len(d.card.preview_rows) for d in parts] == [12, 1]
    assert len({d.draft_id for d in parts}) == 2
    assert len({r.label for d in parts for r in d.card.preview_rows}) == 13


@pytest.mark.asyncio
async def test_preview_file_is_private_and_round_trips_through_the_inbox_parser(
    tmp_path, capsys
):
    out = tmp_path / "private.json"
    main(["--synthetic", "--output", str(out)])
    assert json.loads(capsys.readouterr().out) == {
        "editions": 4,
        "drafts": 4,
        "markets": 20,
        "published": 0,
    }
    assert stat.S_IMODE(out.stat().st_mode) == 0o600
    raw = out.read_bytes()

    async def receive():
        return {"type": "http.request", "body": raw}

    batch, items = await drafts._read_import(Request({"type": "http"}, receive))
    assert batch == flagship_review_batch(synthetic_snapshot())
    assert [i["item_key"] for i in items] == [d.draft_id for d in batch.drafts]
    assert all(i["card"]["source"] == "discover" for i in items)
    with pytest.raises(SystemExit):
        main(["--synthetic", "--output", str(out)])
    assert json.loads(capsys.readouterr().err) == {"error": "output_unavailable"}
    assert out.read_bytes() == raw


def test_snapshot_cli_has_no_default_write_and_never_echoes_private_input(
    tmp_path, capsys
):
    inp = tmp_path / "offline.json"
    snapshot = synthetic_snapshot()
    snapshot.origin = "snapshot"
    snapshot.markets[0]["name"] = "Invented private name"
    inp.write_text(snapshot.model_dump_json())
    main(["--snapshot", str(inp)])
    assert list(tmp_path.iterdir()) == [inp]
    result = capsys.readouterr()
    assert json.loads(result.out)["drafts"] == 4
    assert "Invented" not in result.out + result.err
    inp.write_text('{"markets":[],"markets":[],"name":"Invented private name"}')
    out = tmp_path / "private.json"
    with pytest.raises(SystemExit):
        main(["--snapshot", str(inp), "--output", str(out)])
    result = capsys.readouterr()
    assert "Invented" not in result.out + result.err
    assert json.loads(result.err) == {"error": "invalid_snapshot"}
    assert not out.exists()


@pytest.mark.asyncio
@pytest.mark.usefixtures("setup")
async def test_owner_import_reopen_and_grade_leave_public_index_and_pending_hubs_alone(
    monkeypatch,
):
    monkeypatch.delenv("AUTO_EVENT_HUBS_ENABLED", raising=False)
    write = Mock(side_effect=AssertionError("publication is forbidden"))
    monkeypatch.setattr(event_hubs, "write_index", write)
    batch = flagship_review_batch(synthetic_snapshot()).model_dump(exclude_none=True)
    for _ in range(2):
        result = await upload(batch)
        assert result.status_code == 200 and result.json()["count"] == 4
    batch_id = batch["batch_id"]
    path = f"{ROOT}/batch/{batch_id}"
    keys = [d["draft_id"] for d in batch["drafts"]]
    async with client("o") as owner:
        listed = (await owner.get(LIST)).json()["batches"]
        row = next(b for b in listed if b["batch_id"] == batch_id)
        assert row["title"] == "Discover drafts" and row["total_items"] == 4
        items = (await owner.get(path)).json()["items"]
        assert [i["item_key"] for i in items] == keys
        for record, draft in zip(items, batch["drafts"], strict=True):
            assert record["card"]["date_line"] == draft["card"]["date_line"]
            assert record["card"]["headline"] == draft["card"]["prompt_text"]
            assert record["card"]["title"] == draft["card"]["sub_text"]
        response = await owner.post(
            WRITE,
            json={
                "batch_id": batch_id,
                "item_key": keys[0],
                "position": 1,
                "answer": "keep",
            },
        )
        assert response.status_code == 200
    async with client("o") as owner:
        reopened = await owner.get(path)
        assert "no-store" in reopened.headers["cache-control"]
        assert reopened.json()["items"] == items[1:]
    async with client("a") as helper:
        assert batch_id not in (await helper.get(LIST)).text
        assert (await helper.get(path)).status_code == 403
    write.assert_not_called()
    assert not event_hubs.enabled()
    assert await event_hubs.published_hubs() == []
