"""The same fictional cards from a nightly freeze through the inbox and totals."""

from datetime import timedelta
import json
import pytest
from fastapi import HTTPException

from app.models.models import RankingGrade, RankingSlateSnapshot as Slate, FuturesMarket
from app.routes import admin_ranking_eval as admin
from app.services import fun_night as night, fun_race, guess_ideas
from app.utils import fresh_picks, fun_label_batch as fun, daily_label_set
from app.utils.unified_labeling import SURFACE_LABEL_TRIAGE, get_mixed_batch_items
from app.utils.ranking_grade_card import build_ranking_grade
from tests.test_daily_real_card_label_set_14562 import _AsyncSessionAdapter
from tests.test_fresh_picks_852 import (
    fresh as fresh,
    catalog as catalog,
    client,
    NOW,
    DAY,
    ROOT,
    WEB,
    ANSWER,
)
from tests.test_fun_race_860 import make, grade

pytestmark = pytest.mark.asyncio


@pytest.fixture
def session(fresh):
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
    spec, race, entries = night.restore(pair)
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
        assert batch in (await c.get(WEB)).text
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
                    answer="great",
                ),
            )
        ).status_code == 200
        db.query(RankingGrade).filter_by(slate_id=batch).one().graded_at = (
            NOW + timedelta(seconds=30)
        )
        db.commit()
        assert await night.timeline(adapter, NOW) == ([], None)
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
        results, _ = await night.timeline(adapter, closed)
        assert not any(
            x in json.dumps(results)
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
        report = results[0]
        assert report["decision"] == "baseline" and report["day"] == DAY
        assert report["graded"] == len(race.eligible) < 160
        assert (
            report["champion"]
            == report["challenger"]
            == dict(great_20=20, great_or_keep_20=20, subjects_20=20)
        )
        assert (await night.nightly(adapter, closed))["latest"] == report
        assert (await c.get(url)).status_code == 404


async def test_incomplete_first_day_still_needs_a_baseline(session):
    _, adapter = session
    await night.nightly(adapter, NOW)
    first = await night._pair(adapter, DAY)
    assert first[1].ranker_version == f"{night.BASELINE}@{DAY}"
    reports, incumbent, pending = await night._replay(adapter, NOW + timedelta(days=1))
    assert pending and reports[0]["decision"] == "incomplete"
    assert incumbent == first[0].ranker_version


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
            # Simulate the existing slate retention job aging out the first day.
            # The same surviving evidence must select the same incumbent even
            # when the oldest visible day was a win or an incomplete effort.
            tomorrow = now + timedelta(days=1)
            reports, incumbent = await night.timeline(adapter, tomorrow)
            assert [row["decision"] for row in reports] == [
                "incomplete",
                "incomplete" if short else "promote",
                "baseline",
            ]
            assert incumbent == pair[0].ranker_version
            for n in (1, 2):
                cutoff = NOW + timedelta(days=n)
                db.query(Slate).filter(
                    Slate.surface.in_(night.SURFACES), Slate.captured_at < cutoff
                ).delete(synchronize_session=False)
                db.commit()
                assert await night.timeline(adapter, tomorrow) == (
                    reports[:-n],
                    incumbent,
                )
                assert (await night.nightly(adapter, tomorrow))["latest"] == reports[0]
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
