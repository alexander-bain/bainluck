"""Guard tests for #15061 (695: A): live first-screen examples + GET /api/guess/examples."""

from __future__ import annotations

from datetime import date, datetime, timezone

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.exc import OperationalError

import app.routes.guess as guess_routes
from app.routes.guess import _reset_rate_limits_for_tests
from app.utils import guess_daily
from app.utils.guess_examples import (
    MAX_EXAMPLE_PERCENT,
    MIN_EXAMPLE_PERCENT,
    collect_excluded_subject_text,
    load_first_screen_examples_config,
    resolve_first_screen_examples,
)
from tests.test_guess_daily_443a_12619 import (  # noqa: F401 - shared fixture
    _make_detail,
    guess_test_env,
)


def _example_details(ref_utc: datetime) -> dict[int, dict]:
    stamp = ref_utc.isoformat()
    cfg = load_first_screen_examples_config()
    claude_outcome = next(
        str(e["outcome"])
        for g in cfg["groups"]
        for e in g["entries"]
        if int(e["market_id"]) == 60197872
    )
    return {
        20569230: _make_detail(20569230, [("Boston Celtics", 0.071)], name="NBA: 2027 Champion", last_updated=stamp),
        129037: _make_detail(129037, [("Buffalo Bills", 0.145)], name="Pro Football: 2027 Champion", last_updated=stamp),
        67792267: _make_detail(67792267, [("1+ major championship wins", 0.33)], name="Scottie Scheffler: Golf Majors in 2027", last_updated=stamp),
        108273: _make_detail(108273, [("Yes", 0.28)], name="SpaceX Mars before 2030?", last_updated=stamp),
        12924898: _make_detail(12924898, [("Yes", 0.265)], name="Recession in 2027?", last_updated=stamp),
        60197872: _make_detail(60197872, [(claude_outcome, 0.71)], name="Claude 6 released?", last_updated=stamp),
        6173044: _make_detail(6173044, [("The Odyssey", 0.425)], name="Oscar Winner: Best Picture", last_updated=stamp),
        108263: _make_detail(108263, [("Zendaya", 0.195)], name="Next James Bond film", last_updated=stamp),
    }


def test_first_screen_examples_json_shape():
    cfg = load_first_screen_examples_config()
    groups = cfg["groups"]
    assert len(groups) == 3
    assert [g["key"] for g in groups] == ["sports", "the_world", "stars"]
    for g in groups:
        assert len(g["entries"]) >= 5
        for e in g["entries"]:
            assert isinstance(e["market_id"], int)
            assert isinstance(e["outcome"], str) and e["outcome"].strip()
            assert isinstance(e["clause"], str) and e["clause"].strip()
            words = e.get("subject_words")
            assert isinstance(words, list) and len(words) >= 1
            for w in words:
                assert isinstance(w, str) and w.strip() and w == w.lower()


@pytest.mark.asyncio
async def test_happy_path_returns_three_examples_and_reads_three_by_id(monkeypatch):
    ref_utc = datetime(2025, 11, 15, 22, 0, tzinfo=timezone.utc)
    all_details = _example_details(ref_utc)
    read_calls: list[int] = []

    async def fake_load(db, market_ids):
        for mid in market_ids:
            read_calls.append(int(mid))
        return {int(mid): all_details[int(mid)] for mid in market_ids if int(mid) in all_details}

    monkeypatch.setattr(guess_daily, "load_site_market_details", fake_load)

    class DummySession:
        async def execute(self, *_args, **_kwargs):
            class Res:
                def scalars(self):
                    class Scalars:
                        def first(self):
                            return None
                    return Scalars()
            return Res()

    examples = await resolve_first_screen_examples(
        DummySession(),
        today_pt=date(2025, 11, 15),
        now=ref_utc,
        schedule={"version": 1, "days": {}},
    )
    assert examples == [
        {"percent": 7, "clause": "the Celtics win the 2027 NBA Finals"},
        {"percent": 28, "clause": "SpaceX lands something on Mars before 2030"},
        {"percent": 43, "clause": "The Odyssey wins Best Picture at the 2027 Oscars"},
    ]
    assert read_calls == [20569230, 108273, 6173044]


@pytest.mark.asyncio
async def test_excludes_frozen_edition_and_coming_hand_written_day_markets(
    guess_test_env,  # noqa: F811
):
    client, db, _details, _sched, clock = guess_test_env
    day_str = (await client.get("/api/guess/today")).json()["day"]
    day_pt = date.fromisoformat(day_str)
    ref_utc = clock["now"]

    # Market 20569230 appears in today's frozen edition; 108273 appears in a coming scheduled day.
    future_day = date.fromordinal(day_pt.toordinal() + 1).isoformat()
    schedule = {
        "version": 1,
        "days": {
            "2025-01-01": {"step_cards": {"easy": [{"source": {"market_id": 6173044}}]}},
            future_day: {"step_cards": {"easy": [{"source": {"market_id": 108273}}]}},
        },
    }

    from sqlalchemy import select
    from app.models.models import GuessDailyEdition

    edition = db.execute(
        select(GuessDailyEdition).where(GuessDailyEdition.day_pt == day_pt)
    ).scalars().first()
    assert edition is not None
    edition.source_snapshot = list(edition.source_snapshot or []) + [
        {"card_id": "extra_test", "market_id": 20569230}
    ]
    db.flush()

    examples = await resolve_first_screen_examples(
        db,
        today_pt=day_pt,
        now=ref_utc,
        schedule=schedule,
        market_details=_example_details(ref_utc),
    )
    assert examples == [
        {"percent": 15, "clause": "the Bills win the Super Bowl in February"},
        # 108273 excluded by future market_id, 12924898 ("recession") excluded by frozen card text -> picks 60197872
        {"percent": 71, "clause": "Claude 6 is out by the end of June"},
        # Past scheduled day (2025-01-01) does NOT exclude 6173044
        {"percent": 43, "clause": "The Odyssey wins Best Picture at the 2027 Oscars"},
    ]


@pytest.mark.asyncio
async def test_skips_extreme_percents_0_and_100_and_enforces_3_to_97_bounds():
    ref_utc = datetime(2025, 11, 15, 22, 0, tzinfo=timezone.utc)
    stamp = ref_utc.isoformat()
    config = {
        "version": 1,
        "groups": [
            {
                "key": "sports",
                "entries": [
                    {"market_id": 9001, "outcome": "Harbor Comets", "clause": "Harbor Comets win"},
                    {"market_id": 9002, "outcome": "Silver Bay", "clause": "Silver Bay win"},
                    {"market_id": 9003, "outcome": "Oak Valley", "clause": "Oak Valley win"},
                ],
            },
            {
                "key": "the_world",
                "entries": [
                    {"market_id": 9011, "outcome": "Yes", "clause": "event A happens"},
                    {"market_id": 9012, "outcome": "Yes", "clause": "event B happens"},
                    {"market_id": 9013, "outcome": "Yes", "clause": "event C happens"},
                ],
            },
            {
                "key": "stars",
                "entries": [
                    {"market_id": 9021, "outcome": "North Film", "clause": "North Film wins"},
                ],
            },
        ],
    }
    # 0%, 2% -> rejected; 3% -> accepted. 98%, 100% -> rejected; 97% -> accepted.
    details = {
        9001: _make_detail(9001, [("Harbor Comets", 0.004)], name="Zero", last_updated=stamp),
        9002: _make_detail(9002, [("Silver Bay", 0.02)], name="Two", last_updated=stamp),
        9003: _make_detail(9003, [("Oak Valley", 0.03)], name="Three", last_updated=stamp),
        9011: _make_detail(9011, [("Yes", 0.999)], name="Hundred", last_updated=stamp),
        9012: _make_detail(9012, [("Yes", 0.98)], name="NinetyEight", last_updated=stamp),
        9013: _make_detail(9013, [("Yes", 0.97)], name="NinetySeven", last_updated=stamp),
        9021: _make_detail(9021, [("North Film", 0.43)], name="Mid", last_updated=stamp),
    }

    examples = await resolve_first_screen_examples(
        None,
        today_pt=date(2025, 11, 15),
        now=ref_utc,
        config=config,
        schedule={"version": 1, "days": {}},
        market_details=details,
    )
    assert [e["percent"] for e in examples] == [MIN_EXAMPLE_PERCENT, MAX_EXAMPLE_PERCENT, 43]
    for e in examples:
        assert 0 < e["percent"] < 100
        assert MIN_EXAMPLE_PERCENT <= e["percent"] <= MAX_EXAMPLE_PERCENT


@pytest.mark.asyncio
async def test_two_usable_groups_returns_empty_list():
    ref_utc = datetime(2025, 11, 15, 22, 0, tzinfo=timezone.utc)
    details = _example_details(ref_utc)
    stamp = ref_utc.isoformat()
    # Close both markets in the stars group -> only 2 groups usable -> must return []
    details[6173044] = _make_detail(6173044, [("The Odyssey", 0.42)], name="Closed", status="closed", last_updated=stamp)
    details[108263] = _make_detail(108263, [("Zendaya", 0.01)], name="Low", last_updated=stamp)

    examples = await resolve_first_screen_examples(
        None,
        today_pt=date(2025, 11, 15),
        now=ref_utc,
        schedule={"version": 1, "days": {}},
        market_details=details,
    )
    assert examples == []


@pytest.mark.asyncio
async def test_route_caches_ten_minutes_per_day_and_makes_no_llm_call(
    guess_test_env,  # noqa: F811
    monkeypatch,
):
    client, _db, _details, _sched, clock = guess_test_env
    _reset_rate_limits_for_tests()
    from app.main import app
    from app.services.database import get_db, get_db_rw

    app.dependency_overrides[get_db] = app.dependency_overrides[get_db_rw]
    try:
        ref_utc = datetime.now(timezone.utc)
        example_details = _example_details(ref_utc)
        fetch_calls = 0

        async def fake_load(_db_arg, market_ids):
            nonlocal fetch_calls
            fetch_calls += 1
            return {int(mid): example_details[int(mid)] for mid in market_ids if int(mid) in example_details}

        monkeypatch.setattr(guess_daily, "load_site_market_details", fake_load)
        monkeypatch.setattr(guess_daily, "load_daily_schedule", lambda: {"version": 1, "days": {}})

        # Guard: route must never invoke any LLM client/completion helper.
        import openai

        def forbid_openai(*_args, **_kwargs):
            raise AssertionError("GET /api/guess/examples must never invoke an LLM client.")

        monkeypatch.setattr(openai, "OpenAI", forbid_openai)
        monkeypatch.setattr(openai, "AsyncOpenAI", forbid_openai)

        r1 = await client.get("/api/guess/examples")
        assert r1.status_code == 200
        assert r1.headers.get("cache-control") == "public, max-age=600"
        body1 = r1.json()
        assert body1["examples"] == [
            {"percent": 7, "clause": "the Celtics win the 2027 NBA Finals"},
            {"percent": 28, "clause": "SpaceX lands something on Mars before 2030"},
            {"percent": 43, "clause": "The Odyssey wins Best Picture at the 2027 Oscars"},
        ]
        assert isinstance(body1.get("read_at"), str) and body1["read_at"].endswith("Z")
        assert fetch_calls == 3

        # Second call on the same PT day hits 10-minute cache -> zero additional market reads.
        r2 = await client.get("/api/guess/examples")
        assert r2.status_code == 200
        assert r2.json() == r1.json()
        assert fetch_calls == 3

        # Advance clock to next PT day: cache key names the day, so new edition's market drops out at once.
        next_day = date.fromordinal(guess_daily.today_pt().toordinal() + 1)
        monkeypatch.setattr(guess_daily, "today_pt", lambda: next_day)
        monkeypatch.setattr(guess_routes, "today_pt", lambda: next_day)
        monkeypatch.setattr(
            guess_daily,
            "load_daily_schedule",
            lambda: {"version": 1, "days": {next_day.isoformat(): {"step_cards": {"easy": [{"source": {"market_id": 20569230}}]}}}},
        )
        r3 = await client.get("/api/guess/examples")
        assert r3.status_code == 200
        assert r3.json()["examples"][0] == {
            "percent": 15,
            "clause": "the Bills win the Super Bowl in February",
        }
        assert fetch_calls == 6
    finally:
        app.dependency_overrides.pop(get_db, None)


@pytest.mark.asyncio
async def test_skips_entries_matching_subject_words_under_other_market_ids():
    ref_utc = datetime(2025, 11, 15, 22, 0, tzinfo=timezone.utc)
    stamp = ref_utc.isoformat()
    config = {
        "version": 1,
        "groups": [
            {
                "key": "sports",
                "entries": [
                    {
                        "market_id": 9101,
                        "outcome": "Harbor Gulls",
                        "clause": "the Harbor Gulls win the 2027 cup",
                        "subject_words": ["harbor gulls"],
                    },
                    {
                        "market_id": 9102,
                        "outcome": "Oak Valley",
                        "clause": "Oak Valley wins the 2027 shield",
                        "subject_words": ["oak valley"],
                    },
                ],
            },
            {
                "key": "the_world",
                "entries": [
                    {
                        "market_id": 9111,
                        "outcome": "Yes",
                        "clause": "the North Tunnel opens before 2030",
                        "subject_words": ["north tunnel"],
                    },
                    {
                        "market_id": 9112,
                        "outcome": "Yes",
                        "clause": "the East Bridge opens in 2027",
                        "subject_words": ["east bridge"],
                    },
                ],
            },
            {
                "key": "stars",
                "entries": [
                    {
                        "market_id": 9121,
                        "outcome": "Silver Screen",
                        "clause": "Silver Screen wins Best Film in 2027",
                        "subject_words": ["silver screen"],
                    },
                    {
                        "market_id": 9122,
                        "outcome": "Golden Stage",
                        "clause": "Golden Stage wins Best Play in 2027",
                        "subject_words": ["golden stage"],
                    },
                ],
            },
        ],
    }
    details = {
        9101: _make_detail(9101, [("Harbor Gulls", 0.22)], name="Gulls 2027", last_updated=stamp),
        9102: _make_detail(9102, [("Oak Valley", 0.35)], name="Oak 2027", last_updated=stamp),
        9111: _make_detail(9111, [("Yes", 0.44)], name="Tunnel", last_updated=stamp),
        9112: _make_detail(9112, [("Yes", 0.55)], name="Bridge", last_updated=stamp),
        9121: _make_detail(9121, [("Silver Screen", 0.29)], name="Film", last_updated=stamp),
        9122: _make_detail(9122, [("Golden Stage", 0.41)], name="Play", last_updated=stamp),
    }
    # Different market_ids (8801..8803) mention Harbor Gulls (choice label), North Tunnel (short), Silver Screen (sub)
    schedule = {
        "version": 1,
        "days": {
            "2025-11-16": {
                "step_cards": {
                    "easy": [
                        {
                            "market_id": 8801,
                            "prompt": "Which team wins the trophy?",
                            "short": "Trophy race",
                            "options": [
                                {"label": "Harbor Gulls beat Silver Bay", "short": "Gulls"},
                                {"label": "Pine Crest", "short": "Crest"},
                            ],
                        },
                        {
                            "market_id": 8802,
                            "prompt": "Major transit milestone this decade",
                            "short": "North Tunnel completion",
                        },
                    ],
                    "medium": [
                        {
                            "market_id": 8803,
                            "prompt": "Top festival pick",
                            "short": "Festival pick",
                            "sub": "Watch for Silver Screen at the awards.",
                        },
                    ],
                },
            },
        },
    }

    examples = await resolve_first_screen_examples(
        None,
        today_pt=date(2025, 11, 15),
        now=ref_utc,
        config=config,
        schedule=schedule,
        market_details=details,
    )
    assert examples == [
        {"percent": 35, "clause": "Oak Valley wins the 2027 shield"},
        {"percent": 55, "clause": "the East Bridge opens in 2027"},
        {"percent": 41, "clause": "Golden Stage wins Best Play in 2027"},
    ]


@pytest.mark.asyncio
async def test_real_schedule_returns_three_examples_without_subject_overlap():
    import re

    cfg = load_first_screen_examples_config()
    sched = guess_daily.load_daily_schedule()
    real_today = guess_daily.today_pt()
    stamp = datetime.now(timezone.utc).isoformat()
    all_details = {
        int(e["market_id"]): _make_detail(
            int(e["market_id"]),
            [(str(e["outcome"]), 0.42)],
            name=f"Synthetic {e['market_id']}",
            last_updated=stamp,
        )
        for g in cfg["groups"]
        for e in g["entries"]
    }

    scheduled_dates = sorted(
        date.fromisoformat(d) for d in (sched.get("days") or {}) if date.fromisoformat(d) >= real_today
    )
    probe_days = [real_today]
    if scheduled_dates:
        next_scheduled = next((d for d in scheduled_dates if d > real_today), scheduled_dates[0])
        if next_scheduled not in probe_days:
            probe_days.append(next_scheduled)
    else:
        probe_days.append(date.fromordinal(real_today.toordinal() + 1))

    clause_to_subjects = {
        str(e["clause"]).strip(): [str(w).strip().lower() for w in e["subject_words"]]
        for g in cfg["groups"]
        for e in g["entries"]
    }

    for day_pt in probe_days:
        examples = await resolve_first_screen_examples(
            None,
            today_pt=day_pt,
            now=datetime.now(timezone.utc),
            config=cfg,
            schedule=sched,
            market_details=all_details,
        )
        assert len(examples) == 3
        excluded_text = collect_excluded_subject_text(day_pt, schedule=sched)
        for ex in examples:
            for sw in clause_to_subjects[ex["clause"]]:
                assert not re.search(rf"(?<!\w){re.escape(sw)}(?!\w)", excluded_text)


@pytest.mark.asyncio
async def test_route_returns_empty_and_no_store_on_db_error(monkeypatch):
    _reset_rate_limits_for_tests()
    from app.main import app
    from app.services.database import get_db

    async def failing_resolver(_db, **_kwargs):
        raise OperationalError("SELECT 1", {}, Exception("db down"))

    monkeypatch.setattr("app.routes.guess.resolve_first_screen_examples", failing_resolver)

    class BrokenDb:
        async def rollback(self):
            return None

    async def _override():
        yield BrokenDb()

    app.dependency_overrides[get_db] = _override
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
            res = await c.get("/api/guess/examples")
            assert res.status_code == 200
            body = res.json()
            assert body["examples"] == []
            assert isinstance(body.get("read_at"), str) and body["read_at"].endswith("Z")
            assert res.headers.get("cache-control") == "no-store"
    finally:
        app.dependency_overrides.pop(get_db, None)


@pytest.mark.asyncio
async def test_skips_entries_matching_subject_words_under_other_market_ids():
    ref_utc = datetime(2025, 11, 15, 22, 0, tzinfo=timezone.utc)
    stamp = ref_utc.isoformat()
    config = {
        "version": 1,
        "groups": [
            {
                "key": "sports",
                "entries": [
                    {
                        "market_id": 9101,
                        "outcome": "Harbor Gulls",
                        "clause": "the Harbor Gulls win the 2027 cup",
                        "subject_words": ["harbor gulls"],
                    },
                    {
                        "market_id": 9102,
                        "outcome": "Oak Valley",
                        "clause": "Oak Valley wins the 2027 shield",
                        "subject_words": ["oak valley"],
                    },
                ],
            },
            {
                "key": "the_world",
                "entries": [
                    {
                        "market_id": 9111,
                        "outcome": "Yes",
                        "clause": "the North Tunnel opens before 2030",
                        "subject_words": ["north tunnel"],
                    },
                    {
                        "market_id": 9112,
                        "outcome": "Yes",
                        "clause": "the East Bridge opens in 2027",
                        "subject_words": ["east bridge"],
                    },
                ],
            },
            {
                "key": "stars",
                "entries": [
                    {
                        "market_id": 9121,
                        "outcome": "Silver Screen",
                        "clause": "Silver Screen wins Best Film in 2027",
                        "subject_words": ["silver screen"],
                    },
                    {
                        "market_id": 9122,
                        "outcome": "Golden Stage",
                        "clause": "Golden Stage wins Best Play in 2027",
                        "subject_words": ["golden stage"],
                    },
                ],
            },
        ],
    }
    details = {
        9101: _make_detail(9101, [("Harbor Gulls", 0.22)], name="Gulls 2027", last_updated=stamp),
        9102: _make_detail(9102, [("Oak Valley", 0.35)], name="Oak 2027", last_updated=stamp),
        9111: _make_detail(9111, [("Yes", 0.44)], name="Tunnel", last_updated=stamp),
        9112: _make_detail(9112, [("Yes", 0.55)], name="Bridge", last_updated=stamp),
        9121: _make_detail(9121, [("Silver Screen", 0.29)], name="Film", last_updated=stamp),
        9122: _make_detail(9122, [("Golden Stage", 0.41)], name="Play", last_updated=stamp),
    }
    # Different market_ids (8801..8803) mention Harbor Gulls (choice label), North Tunnel (short), Silver Screen (sub)
    schedule = {
        "version": 1,
        "days": {
            "2025-11-16": {
                "step_cards": {
                    "easy": [
                        {
                            "market_id": 8801,
                            "prompt": "Which team wins the trophy?",
                            "short": "Trophy race",
                            "options": [
                                {"label": "Harbor Gulls beat Silver Bay", "short": "Gulls"},
                                {"label": "Pine Crest", "short": "Crest"},
                            ],
                        },
                        {
                            "market_id": 8802,
                            "prompt": "Major transit milestone this decade",
                            "short": "North Tunnel completion",
                        },
                    ],
                    "medium": [
                        {
                            "market_id": 8803,
                            "prompt": "Top festival pick",
                            "short": "Festival pick",
                            "sub": "Watch for Silver Screen at the awards.",
                        },
                    ],
                },
            },
        },
    }

    examples = await resolve_first_screen_examples(
        None,
        today_pt=date(2025, 11, 15),
        now=ref_utc,
        config=config,
        schedule=schedule,
        market_details=details,
    )
    assert examples == [
        {"percent": 35, "clause": "Oak Valley wins the 2027 shield"},
        {"percent": 55, "clause": "the East Bridge opens in 2027"},
        {"percent": 41, "clause": "Golden Stage wins Best Play in 2027"},
    ]


@pytest.mark.asyncio
async def test_real_schedule_returns_three_examples_without_subject_overlap():
    import re

    cfg = load_first_screen_examples_config()
    sched = guess_daily.load_daily_schedule()
    real_today = guess_daily.today_pt()
    stamp = datetime.now(timezone.utc).isoformat()
    all_details = {
        int(e["market_id"]): _make_detail(
            int(e["market_id"]),
            [(str(e["outcome"]), 0.42)],
            name=f"Synthetic {e['market_id']}",
            last_updated=stamp,
        )
        for g in cfg["groups"]
        for e in g["entries"]
    }

    scheduled_dates = sorted(
        date.fromisoformat(d) for d in (sched.get("days") or {}) if date.fromisoformat(d) >= real_today
    )
    probe_days = [real_today]
    if scheduled_dates:
        next_scheduled = next((d for d in scheduled_dates if d > real_today), scheduled_dates[0])
        if next_scheduled not in probe_days:
            probe_days.append(next_scheduled)
    else:
        probe_days.append(date.fromordinal(real_today.toordinal() + 1))

    clause_to_subjects = {
        str(e["clause"]).strip(): [str(w).strip().lower() for w in e["subject_words"]]
        for g in cfg["groups"]
        for e in g["entries"]
    }

    for day_pt in probe_days:
        examples = await resolve_first_screen_examples(
            None,
            today_pt=day_pt,
            now=datetime.now(timezone.utc),
            config=cfg,
            schedule=sched,
            market_details=all_details,
        )
        assert len(examples) == 3
        excluded_text = collect_excluded_subject_text(day_pt, schedule=sched)
        for ex in examples:
            for sw in clause_to_subjects[ex["clause"]]:
                assert not re.search(rf"(?<!\w){re.escape(sw)}(?!\w)", excluded_text)
