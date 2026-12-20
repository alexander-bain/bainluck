"""End-to-end and regression tests for 860 A daily ranking scorer, route, and cache (Call 447)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json

from fastapi import HTTPException
import pytest

from app.models.models import FuturesMarket, RankingGrade, RankingSlateSnapshot as Slate
from app.routes import admin_ranking_eval as admin, evals
from app.services import fun_night as night, fun_race, guess_ideas
from app.utils import daily_label_set, fresh_picks, fun_label_batch as fun
from app.utils.ranking_grade_card import build_ranking_grade
from app.utils.unified_labeling import SURFACE_LABEL_TRIAGE, get_mixed_batch_items
from tests.test_daily_real_card_label_set_14562 import _AsyncSessionAdapter
from tests.test_fresh_picks_852 import (
    ANSWER,
    DAY,
    NOW,
    ROOT,
    WEB,
    catalog as catalog,
    client,
    fresh as fresh,
)
from tests.test_fun_race_860 import grade, make

pytestmark = pytest.mark.asyncio


@pytest.fixture
def session(fresh, monkeypatch):
    db, path = fresh
    directory = path.parent / "screened"
    directory.mkdir()
    path.rename(directory / path.name)
    prior = make("2025-03-07")
    for i in range(100):
        row = grade(prior, i, "great" if i % 4 else "dull")
        row.slate_id = fun.IDEAS_PREFIX + "01"
        db.add(row)
    for m in db.query(FuturesMarket).filter(FuturesMarket.id >= 201):
        m.llm_sport_category = "tech"
        m.market_metadata = {
            "discover_llm": dict(
                schema_version=2, subject_resolved=True, subject_ref=f"entity:{m.id}"
            )
        }
    db.commit()
    monkeypatch.setattr(evals, "_daily_scores", {})
    return db, _AsyncSessionAdapter(db)


async def test_freeze_before_display_then_score_once_and_never_serve_rankings(
    session, monkeypatch
):
    db, adapter = session
    batch = fun_race.PREFIX + DAY
    assert await night.blind_spec(adapter, DAY) is None
    assert (await night.nightly(adapter, NOW)) == dict(
        status="frozen", offered=160, latest=None
    )
    assert (await night.nightly(adapter, NOW))["status"] == "already_frozen"
    assert db.query(Slate).filter(Slate.surface.in_(night.SURFACES)).count() == 2
    pair = await night._pair(adapter, DAY)
    spec, race, _ = night.restore(pair)
    assert all(p.subject for p in race.eligible.values())
    assert not await night.blind_spec(adapter, DAY, ["sports"])
    assert await night.blind_spec(adapter, DAY, ["tech"]) == spec
    expected = get_mixed_batch_items(batch, spec_override=spec)
    assert len(expected) == len({i["item_key"] for i in expected}) == 160
    leaders = set(race.champion[:20] + race.challenger[:20])
    visible = [i["item_key"] for i in expected if i["item_key"] in race.eligible]
    assert set(visible[: len(leaders)]) == leaders
    for surface in night.SURFACES:
        with pytest.raises(HTTPException) as err:
            await admin._slate_row(adapter, "latest", surface)
        assert err.value.status_code == 404

    def no_model(*args, **kwargs):
        pytest.fail("Trained during a page read")

    monkeypatch.setattr(night.fun_rank, "fit", no_model)
    async with client() as c:
        assert batch not in (await c.get(WEB)).text
        assert batch in (await c.get(WEB + "&ideas_wording_digest=1")).text
        url = ROOT + "/batch/" + batch
        resp = await c.get(url)
        assert resp.status_code == 200
        assert all(
            s not in resp.text
            for s in (
                "challenger",
                "champion",
                "breadth1",
                "title1",
                "reserved",
                "entity:",
            )
        )
        shown = resp.json()["items"]
        assert [it["item_key"] for it in shown] == [i["item_key"] for i in expected]
        c.headers["Authorization"] = "Bearer h"
        assert (await c.get(url)).status_code == 404
        c.headers["Authorization"] = "Bearer o"
        i = next(i for i in shown if i["item_key"] in race.eligible)
        assert (
            await c.post(
                ANSWER,
                json=dict(
                    batch_id=batch,
                    position=i["position"],
                    item_key=i["item_key"],
                    displayed_title_sha256=guess_ideas.title_sha256("changed wording"),
                    answer="great",
                ),
            )
        ).status_code == 409
        assert db.query(RankingGrade).filter_by(slate_id=batch).count() == 0
        assert (
            await c.post(
                ANSWER,
                json=dict(
                    batch_id=batch,
                    position=i["position"],
                    item_key=i["item_key"],
                    displayed_title_sha256=guess_ideas.title_sha256(i["card"]["title"]),
                    answer="great",
                ),
            )
        ).status_code == 200
        db.query(RankingGrade).filter_by(slate_id=batch).one().graded_at = (
            NOW + timedelta(seconds=30)
        )
        db.commit()
        assert (await c.get("/api/evals/daily-ranking")).json() == {"days": []}
        for item in expected:
            if item["item_key"] == i["item_key"]:
                continue
            db.add(
                build_ranking_grade(
                    slate_id=batch,
                    surface=SURFACE_LABEL_TRIAGE,
                    grader="user:503",
                    expert=False,
                    position=item["position"],
                    item_key=item["item_key"],
                    grade="great",
                    served_card=item,
                    graded_at=NOW + timedelta(minutes=10),
                )
            )
        db.commit()
        closed = NOW + timedelta(days=1)
        monkeypatch.setattr(daily_label_set, "utc_now", lambda: closed)
        response = await c.get("/api/evals/daily-ranking")
        assert response.status_code == 200
        assert not any(
            x in response.text
            for x in (
                "user:",
                "grove",
                "fun:",
                "entity:",
                "orchard",
                "title",
                "item_key",
            )
        )
        report = response.json()["days"][0]
        assert report["decision"] == "baseline" and report["day"] == DAY
        assert report["graded"] == len(race.eligible) < 160
        assert (
            report["champion"]
            == report["challenger"]
            == dict(great_20=20, great_or_keep_20=20, subjects_20=20)
        )
        assert (await night.nightly(adapter, closed))["latest"] == report
        assert (await c.get(url)).status_code == 404


async def test_changed_pool_and_broken_pair_are_not_rebuilt(session):
    db, adapter = session
    await night.nightly(adapter, NOW)
    db.query(FuturesMarket).filter_by(id=201).one().name = "Changed"
    db.commit()
    with pytest.raises(fresh_picks.Incomplete):
        await night.blind_spec(adapter, DAY)
    pair = await night._pair(adapter, DAY)
    pair[0].served_order = list(reversed(pair[0].served_order))
    with pytest.raises(fresh_picks.Incomplete):
        night.restore(pair)
    with pytest.raises(fresh_picks.Incomplete):
        night.restore(pair[:1])


async def test_no_old_archive_refill_for_owner():
    active = dict(batch_id=fun.IDEAS_PREFIX + "11", completed_count=0, total_items=40)
    done = dict(batch_id=fun.IDEAS_PREFIX + "12", completed_count=40, total_items=40)
    assert guess_ideas.window([active, done], owner=True) == [done]
    assert guess_ideas.window([active, done]) == [active, done]


@pytest.mark.parametrize("short", [False, True])
async def test_only_a_complete_win_deals_the_next_night(session, monkeypatch, short):
    db, adapter = session
    directory = fresh_picks.DIRECTORY / "screened"

    def controlled(rows, version, candidates):
        keys = sorted(
            c["item_key"] for c in candidates if night.practice_key(c["item_key"])
        )
        return keys if version.startswith("title1") else keys[20:] + keys[:20]

    monkeypatch.setattr(night, "order", controlled)
    for step in range(3):
        now = NOW + timedelta(days=step)
        day = daily_label_set.today_daily_date_str(now)
        if step:
            entries = []
            for j in range(160):
                mid = 1000 * step + j
                key = f"birch-{mid}"
                title = f"Will birch {mid} flower?"
                entry = ("kalshi", key, mid, title)
                entries.append(entry)
                db.add(
                    FuturesMarket(
                        id=mid,
                        source="kalshi",
                        external_id=key,
                        name=title,
                        status="open",
                        resolution_date=now + timedelta(days=4),
                        market_metadata={
                            "discover_llm": dict(
                                schema_version=2,
                                subject_resolved=True,
                                subject_ref=f"entity:{mid}",
                            )
                        },
                    )
                )
            db.commit()
            path = directory / fresh_picks.filename(day, entries)
            path.write_text(json.dumps([row[:3] for row in entries]))
        receipt = await night.nightly(adapter, now)
        pair = await night._pair(adapter, day)
        if step == 2:
            assert receipt["latest"]["decision"] == (
                "incomplete" if short else "promote"
            )
            assert pair[0].ranker_version == (
                "title1@2025-03-09" if short else "breadth1@2025-03-10"
            )
            assert pair[1].ranker_version == "breadth1@2025-03-11"
            break
        if step == 1:
            assert receipt["latest"]["decision"] == "baseline"
            assert pair[0].ranker_version == "title1@2025-03-09"
        spec, race, _ = night.restore(pair)
        for item in get_mixed_batch_items(race.batch, spec_override=spec):
            k = item["item_key"]
            if k not in race.eligible or (step and short and k == race.champion[-1]):
                continue
            db.add(
                build_ranking_grade(
                    slate_id=race.batch,
                    surface=SURFACE_LABEL_TRIAGE,
                    grader="user:12",
                    expert=True,
                    position=item["position"],
                    item_key=k,
                    grade="great" if k in race.challenger[:20] else "shareable",
                    served_card=item,
                    graded_at=now + timedelta(minutes=10),
                )
            )
        db.commit()


async def test_empty_inventory_route_and_nightly(session):
    db, adapter = session
    for path in (fresh_picks.DIRECTORY / "screened").glob("*.json"):
        path.unlink()
    result = await night.nightly(adapter, NOW)
    assert result == {"status": "no_screened_pool", "latest": None}
    assert db.query(Slate).filter(Slate.surface.in_(night.SURFACES)).count() == 0

    async with client() as c:
        resp = await c.get("/api/evals/daily-ranking")
        assert resp.status_code == 200
        assert resp.json() == {"days": []}


async def test_repeated_nightly_run_is_idempotent(session):
    db, adapter = session
    first = await night.nightly(adapter, NOW)
    second = await night.nightly(adapter, NOW + timedelta(minutes=5))
    assert first == {"status": "frozen", "offered": 160, "latest": None}
    assert second == {"status": "already_frozen", "latest": None}
    assert db.query(Slate).filter(Slate.surface.in_(night.SURFACES)).count() == 2


@pytest.mark.parametrize(
    ("before_midnight", "after_midnight", "expected_first_day", "expected_second_day"),
    [
        # PDT boundary (day after US spring-forward on 2025-03-09).
        (
            datetime(2025, 3, 10, 6, 59, 50, tzinfo=timezone.utc),
            datetime(2025, 3, 10, 7, 0, 10, tzinfo=timezone.utc),
            "2025-03-09",
            "2025-03-10",
        ),
        # PST winter boundary.
        (
            datetime(2025, 1, 15, 7, 59, 50, tzinfo=timezone.utc),
            datetime(2025, 1, 15, 8, 0, 10, tzinfo=timezone.utc),
            "2025-01-14",
            "2025-01-15",
        ),
    ],
)
async def test_daily_ranking_cache_invalidates_on_pacific_day_rollover(
    monkeypatch,
    before_midnight: datetime,
    after_midnight: datetime,
    expected_first_day: str,
    expected_second_day: str,
):
    monkeypatch.setattr(evals, "_daily_scores", {})
    clock_utc = [before_midnight]
    clock_mono = [1000.0]
    calls: list[str] = []

    async def fake_timeline(db, now):
        day = daily_label_set.today_daily_date_str(now)
        calls.append(day)
        return ([{"area": "fun", "day": day, "graded": 0, "eligible": 100, "decision": "incomplete", "champion": None, "challenger": None}], None)

    monkeypatch.setattr(daily_label_set, "utc_now", lambda: clock_utc[0])
    monkeypatch.setattr(evals.time, "monotonic", lambda: clock_mono[0])
    monkeypatch.setattr(night, "timeline", fake_timeline)

    first = await evals.daily_ranking(db=None)  # type: ignore[arg-type]
    assert first["days"][0]["day"] == expected_first_day
    assert calls == [expected_first_day]

    # Advance 20s across Pacific midnight — still well inside 300s TTL.
    clock_utc[0] = after_midnight
    clock_mono[0] = 1020.0
    second = await evals.daily_ranking(db=None)  # type: ignore[arg-type]
    assert second["days"][0]["day"] == expected_second_day
    assert calls == [expected_first_day, expected_second_day]


async def test_daily_ranking_cache_hit_ttl_expiry_and_error_non_poisoning(monkeypatch):
    monkeypatch.setattr(evals, "_daily_scores", {})
    now_utc = datetime(2025, 3, 10, 18, 0, 0, tzinfo=timezone.utc)
    clock_mono = [500.0]
    calls = [0]
    should_fail = [True]

    async def fake_timeline(db, now):
        calls[0] += 1
        if should_fail[0]:
            raise RuntimeError("boom")
        return ([{"area": "fun", "day": f"call-{calls[0]}"}], None)

    monkeypatch.setattr(daily_label_set, "utc_now", lambda: now_utc)
    monkeypatch.setattr(evals.time, "monotonic", lambda: clock_mono[0])
    monkeypatch.setattr(night, "timeline", fake_timeline)

    # Error returns 503 and must not poison _daily_scores.
    with pytest.raises(HTTPException) as err:
        await evals.daily_ranking(db=None)  # type: ignore[arg-type]
    assert err.value.status_code == 503
    assert evals._daily_scores == {}

    # Recovery populates cache.
    should_fail[0] = False
    first = await evals.daily_ranking(db=None)  # type: ignore[arg-type]
    assert first == {"days": [{"area": "fun", "day": "call-2"}]}

    # Inside TTL: cache hit, no extra timeline call.
    clock_mono[0] = 799.0
    cached = await evals.daily_ranking(db=None)  # type: ignore[arg-type]
    assert cached == first
    assert calls[0] == 2

    # At TTL expiry: refreshes.
    clock_mono[0] = 800.0
    refreshed = await evals.daily_ranking(db=None)  # type: ignore[arg-type]
    assert refreshed == {"days": [{"area": "fun", "day": "call-3"}]}
    assert calls[0] == 3
