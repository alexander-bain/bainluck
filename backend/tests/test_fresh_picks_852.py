"""A dated blind set is all or nothing. Synthetic identities and votes only."""

import hashlib
import json
import re
from datetime import date, datetime, timedelta, timezone
from unittest.mock import AsyncMock

import httpx
import pytest

from app.main import app
from app.models.models import FuturesMarket, RankingGrade
from app.routes import admin_ranking_eval as routes
from app.utils import daily_label_set, fun_label_batch as fun, fresh_picks as picks
from tests.test_fun_label_batch_832 import ROOT, catalog as catalog

NOW = datetime(2025, 3, 9, 22, tzinfo=timezone.utc)
DAY = "2025-03-09"
BATCH = "label-exceptional-picks-" + DAY
DETAIL = ROOT + "/batch/" + BATCH
WEB = ROOT + "/batches?cu_inbox=1&fun_compare=1"
ANSWER = ROOT + "/answers"
EXPORT = ROOT + "/answers-export"


@pytest.fixture
def fresh(catalog, monkeypatch, tmp_path):
    class FixedDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return NOW.astimezone(tz) if tz else NOW.replace(tzinfo=None)

    monkeypatch.setattr(daily_label_set, "datetime", FixedDateTime)
    monkeypatch.setattr(routes, "datetime", FixedDateTime)
    directory = tmp_path / "new"
    directory.mkdir()
    monkeypatch.setattr(picks, "DIRECTORY", directory)
    monkeypatch.setattr(
        routes.discover_round, "answered_between", AsyncMock(return_value=False)
    )
    rows = []
    for i in range(160):
        key = f"plum-{i}"
        title = f"Will tree {i} bloom in spring?"
        catalog.add(
            FuturesMarket(
                id=i + 201,
                source="kalshi",
                external_id=key,
                name=title,
                status="open",
                resolution_date=NOW + timedelta(days=3),
            )
        )
        rows.append(("kalshi", key, i + 201, title))
    catalog.commit()
    manifest = directory / picks.filename(DAY, rows)
    manifest.write_text(json.dumps([list(row[:3]) for row in rows]))
    return catalog, manifest


def client():
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
        headers={"Authorization": "Bearer o"},
    )


def vote(item):
    return dict(
        batch_id=BATCH,
        item_key=item["item_key"],
        position=item["position"],
        answer="great",
    )


@pytest.mark.asyncio
async def test_fresh_singles_in_owner_web_only_and_never_in_live_flags(
    fresh, monkeypatch
):
    from app.utils.fun_flag import load_fun_flagged_market_ids
    from tests.test_daily_real_card_label_set_14562 import _AsyncSessionAdapter

    db, _ = fresh
    async with client() as c:
        assert BATCH not in (await c.get(ROOT + "/batches")).text
        listed = (await c.get(WEB)).json()
        assert any(b["id"] == BATCH for b in listed["inbox_order"])
        first = (await c.get(DETAIL)).json()
        assert first["total_items"] == len(first["items"]) == 160
        assert not db.query(RankingGrade).count()
        assert (
            first["choices"]
            == (await c.get(ROOT + "/batch/" + fun.FUN_BASELINE)).json()["choices"]
        )
        assert all(not item["card"].get("probability") for item in first["items"])
        assert not any(
            word in json.dumps(first)
            for word in ("reserved", "finder", "assignment", "attribution")
        )
        hidden, practice = [
            next(
                item
                for item in first["items"]
                if fun.fun_reserved(fun.FUN_SINGLES, item["item_key"]) == side
            )
            for side in (True, False)
        ]
        for role in ("h", "a"):
            c.headers["Authorization"] = "Bearer " + role
            assert BATCH not in (await c.get(WEB)).text
            assert (await c.get(DETAIL)).status_code == 403
            assert (
                await c.get(ROOT + "/summary", params={"batch_id": BATCH})
            ).status_code == 403
            assert (await c.post(ANSWER, json=vote(practice))).status_code == 403
        c.headers["Authorization"] = "Bearer o"
        for item in (hidden, practice):
            assert (await c.post(ANSWER, json=vote(item))).status_code == 200
        after = (await c.get(DETAIL)).json()
        assert after["already_completed"] == 2 and len(after["items"]) == 158
        assert not await load_fun_flagged_market_ids(_AsyncSessionAdapter(db))
        monkeypatch.setattr(daily_label_set, "utc_now", lambda: NOW + timedelta(days=1))
        assert BATCH not in (await c.get(WEB)).text
        assert (await c.get(DETAIL)).status_code == 404
        assert (await c.post(ANSWER, json=vote(after["items"][0]))).status_code == 404
        # The explicit export must identify what was graded even after a rename.
        saved_title = practice["card"]["title"]
        market = db.query(FuturesMarket).filter_by(name=saved_title).one()
        market.name = "Will the plum trees bloom again?"
        db.commit()
        for params in ({}, {"batch_id": BATCH}):
            export = (await c.get(EXPORT, params=params)).json()
            rows = [x for x in export["rows"] if x["set"] == BATCH]
            assert [x["item_key"] for x in rows] == [practice["item_key"]]
            assert saved_title not in json.dumps(export)
            if params:
                assert (
                    rows[0]["saved_title_sha256"]
                    == hashlib.sha256(saved_title.encode("utf-8")).hexdigest()
                )
            else:
                assert "saved_title_sha256" not in rows[0]
        assert db.query(RankingGrade).count() == 2


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "change",
    [
        "missing",
        "renamed",
        "closed",
        "short",
        "swapped",
        "duplicate",
        "expired",
        "second_file",
        "malformed",
    ],
)
async def test_no_shortened_or_substituted_deal(fresh, change):
    db, path = fresh
    async with client() as c:
        first = (await c.get(DETAIL)).json()["items"]
        assert (await c.post(ANSWER, json=vote(first[0]))).status_code == 200
        row = db.get(FuturesMarket, 201)
        if change == "missing":
            row.id = 900
        elif change == "renamed":
            row.name = "Will the pine return?"
        elif change == "closed":
            row.status = "resolved"
        elif change == "expired":
            row.resolution_date = NOW - timedelta(minutes=2)
        elif change == "second_file":
            path.with_name(DAY + "-other.json").write_text(path.read_text())
        elif change == "malformed":
            path.write_text("{")
        else:
            ids = json.loads(path.read_text())
            if change == "short":
                ids = ids[:118]
            elif change == "duplicate":
                ids[-1] = ids[0]
            else:
                ids[0][2], ids[1][2] = ids[1][2], ids[0][2]
            path.write_text(json.dumps(ids))
        db.commit()
        listing = await c.get(WEB)
        assert BATCH not in listing.text and fun.FUN_BASELINE in listing.text
        assert "New picks is unavailable" in listing.json()["daily_status_message"]
        assert (await c.get(DETAIL)).status_code == 409
        assert (await c.post(ANSWER, json=vote(first[1]))).status_code == 409
        assert db.query(RankingGrade).count() == 1


@pytest.mark.asyncio
async def test_same_day_close_never_opens_and_only_owner_gets_a_notice(
    fresh, monkeypatch
):
    db, path = fresh
    # March 9 has a 23-hour Pacific day. 22:00 UTC is 3 PM in California.
    market = db.get(FuturesMarket, 201)
    market.resolution_date = NOW
    db.commit()
    async with client() as c:
        for hour in (19, 23):
            monkeypatch.setattr(
                daily_label_set, "utc_now", lambda: NOW.replace(hour=hour)
            )
            assert (await c.get(DETAIL)).status_code == 409
            listing = (await c.get(WEB)).json()
            assert "New picks is unavailable" in listing["daily_status_message"]
            assert not any(b["id"] == BATCH for b in listing["inbox_order"])
        for role in ("h", "a"):
            c.headers["Authorization"] = "Bearer " + role
            assert "New picks is unavailable" not in (await c.get(WEB)).text
        c.headers["Authorization"] = "Bearer o"
        market.resolution_date = NOW + timedelta(hours=9)
        db.commit()
        assert (await c.get(DETAIL)).status_code == 200
        assert "New picks is unavailable" not in (await c.get(WEB)).text
        path.rename(path.with_suffix(".off"))
        assert (await c.get(DETAIL)).status_code == 404
        assert "New picks is unavailable" not in (await c.get(WEB)).text


def test_only_ids_in_dated_sets_and_no_prior_exposures():
    singles, pairs = fun.fun_manifest()
    previous = set(singles).union(
        *pairs, map(tuple, json.loads(fun.ROUND_TWO_MANIFEST.read_bytes()))
    )
    baseline = json.loads(fun.BASELINE_MANIFEST.read_bytes())
    previous.update((v, k) for v, k, _ in baseline)
    mids = {mid for _, _, mid in baseline}
    days = set()
    for path in sorted(picks.DIRECTORY.glob("*.json")):
        assert re.fullmatch(r"\d{4}-\d{2}-\d{2}-[0-9a-f]{64}\.json", path.name)
        day = date.fromisoformat(path.name[:10])
        assert day not in days
        days.add(day)
        index = picks.identities(json.loads(path.read_bytes()))
        assert previous.isdisjoint(index.values()) and mids.isdisjoint(index)
        previous.update(index.values())
        mids.update(index)


def test_manifest_enforces_unique_ids_coverage_and_no_extra_data(fresh):
    _, path = fresh
    rows = json.loads(path.read_bytes())
    assert len(picks.identities(rows)) == len(rows)
    for changed in (
        [rows[0] + ["extra"], *rows[1:]],
        [[*rows[0][:2], True], *rows[1:]],
        [[*rows[1][:2], rows[0][2]], *rows[1:]],
        [[*rows[0][:2], rows[1][2]], *rows[1:]],
        rows[:100],
    ):
        with pytest.raises(picks.Incomplete):
            picks.identities(changed)


@pytest.mark.asyncio
async def test_dated_set_waits_for_pacific_midnight_and_refuses_mixer_loss(
    fresh, monkeypatch
):
    monkeypatch.setattr(
        daily_label_set, "utc_now", lambda: NOW.replace(hour=7, minute=59)
    )
    async with client() as c:
        assert BATCH not in (await c.get(WEB)).text
        assert (await c.get(DETAIL)).status_code == 404
        monkeypatch.setattr(
            daily_label_set, "utc_now", lambda: NOW.replace(hour=8, minute=0)
        )
        assert (await c.get(DETAIL)).status_code == 200
        mix = picks.get_mixed_batch_items
        monkeypatch.setattr(
            picks, "get_mixed_batch_items", lambda *a, **kw: mix(*a, **kw)[:-1]
        )
        assert (await c.get(DETAIL)).status_code == 409


def test_dated_picks_and_practice_keep_distinct_priority_and_reservation():
    from app.utils.fun_label_batch import IDEAS_PREFIX, fun_reserved
    from app.utils.label_inbox_order import DRAFTS, FUN_CHOICE, PAIR, inbox_list

    practice = IDEAS_PREFIX + "01"
    order = [DRAFTS + "sample", FUN_CHOICE, BATCH, practice, PAIR]
    batches = [
        dict(batch_id=k, total_items=2, completed_count=0) for k in reversed(order)
    ]
    slots = inbox_list(batches, "owner")["inbox_order"]
    assert [slot["id"] for slot in slots] == order
    assert [slot["id"] for slot in slots if slot["start_here"]] == order[:1]
    splits = {
        (fun_reserved(BATCH, str(i)), fun_reserved(practice, str(i))) for i in range(30)
    }
    assert splits == {(False, False), (True, True)}
