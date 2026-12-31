"""Unit & route tests for cookieless Daily Challenge funnel & UTM attribution."""

from __future__ import annotations

from datetime import date, datetime, timezone
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.routes import guess_funnel
from app.routes.admin_utils import admin_account_identity
from app.services import get_db, get_db_rw
from app.services.durable_snapshots import STATUS_CAS_MISS
from app.utils.durable_state import DurableEnvelope, EnvelopeRead

FIXED_UTC = datetime(2025, 6, 15, 20, 0, tzinfo=timezone.utc)  # 1:00 PM PT, 2025-06-15
FIXED_PT_DAY = date(2025, 6, 15)


class _FakeDb:
    pass


def _make_fake_store():
    store: dict[str, DurableEnvelope] = {}
    cas_misses_remaining = {"count": 0}

    async def fake_read(_db, identity, *, expected_version=None, max_age_s=None, now=None):
        env = store.get(identity)
        if env is None:
            return EnvelopeRead(status="missing", tier="durable")
        if expected_version and env.schema_version != expected_version:
            return EnvelopeRead(status="version_mismatch", tier="durable", envelope=env)
        return EnvelopeRead(status="ok", tier="durable", envelope=env)

    async def fake_publish_cas(_db, envelope, *, expected_generation):
        if cas_misses_remaining["count"] > 0:
            cas_misses_remaining["count"] -= 1
            return {"status": STATUS_CAS_MISS, "identity": envelope.identity, "generation": envelope.generation}
        existing = store.get(envelope.identity)
        current_gen = existing.generation if existing is not None else None
        if current_gen != expected_generation:
            return {"status": STATUS_CAS_MISS, "identity": envelope.identity, "generation": envelope.generation}
        store[envelope.identity] = envelope
        return {"status": "ok", "identity": envelope.identity, "generation": envelope.generation}

    return store, fake_read, fake_publish_cas, cas_misses_remaining


def _build_app(admin_ok: bool = True) -> FastAPI:
    app = FastAPI()
    app.include_router(guess_funnel.router)
    app.include_router(guess_funnel.admin_router)
    fake_db = _FakeDb()

    async def _db():
        yield fake_db

    app.dependency_overrides[get_db] = _db
    app.dependency_overrides[get_db_rw] = _db
    if admin_ok:
        async def _admin():
            return SimpleNamespace(email="owner@example.test", access_level="owner")

        app.dependency_overrides[admin_account_identity] = _admin
    return app


def test_post_records_aggregate_counts_without_pii():
    store, fake_read, fake_publish_cas, _ = _make_fake_store()
    app = _build_app()
    with patch.object(guess_funnel, "_now_utc", return_value=FIXED_UTC), \
         patch.object(guess_funnel, "read_snapshot", side_effect=fake_read), \
         patch.object(guess_funnel, "publish_cas_snapshot", side_effect=fake_publish_cas):
        client = TestClient(app)
        for step in (
            "landing",
            "card_1_tap",
            "card_1",
            "card_2",
            "card_3",
            "card_4",
            "card_5",
            "five_card_result",
            "five_card_continue",
            "five_card_share",
            "card_6",
            "card_10",
            "card_15_finish",
            "board_posted",
            "share",
            "results_card_share",
            "question_share",
            "five_card_app_seen",
            "five_card_app_tap",
            "five_card_remind_seen",
            "five_card_remind_tap",
        ):
            res = client.post(
                "/api/guess/funnel/event",
                json={
                    "step": step,
                    "utm_source": "Meta",
                    "utm_medium": "paid_social",
                    "utm_campaign": "Launch_Dec",
                    "utm_content": "Video_A",
                    "device_class": "mobile",
                },
                headers={"User-Agent": "SecretBrowser/99.0", "X-Forwarded-For": "203.0.113.42"},
            )
            assert res.status_code == 202, res.text
            assert res.json()["utm_source"] == "meta"
            assert res.json()["day_pt"] == FIXED_PT_DAY.isoformat()
            assert res.json()["capped"] is False

    env = store[guess_funnel.snapshot_identity_for_day(FIXED_PT_DAY)]
    payload = env.payload
    raw_text = str(payload)
    assert "SecretBrowser" not in raw_text
    assert "203.0.113.42" not in raw_text
    assert "cookie" not in raw_text.lower()
    assert "user_id" not in raw_text.lower()
    assert "ip" not in raw_text.lower()
    assert payload["distinct_keys"] == 1
    assert payload["rows"]["meta|paid_social|launch_dec|video_a|mobile"] == {
        "landing": 1,
        "card_1_tap": 1,
        "card_1": 1,
        "card_2": 1,
        "card_3": 1,
        "card_4": 1,
        "card_5": 1,
        "five_card_result": 1,
        "five_card_continue": 1,
        "five_card_share": 1,
        "card_6": 1,
        "card_10": 1,
        "card_15_finish": 1,
        "board_posted": 1,
        "share": 1,
        "results_card_share": 1,
        "question_share": 1,
        "five_card_app_seen": 1,
        "five_card_app_tap": 1,
        "five_card_remind_seen": 1,
        "five_card_remind_tap": 1,
    }


def test_extra_identifying_fields_and_invalid_steps_rejected():
    app = _build_app()
    client = TestClient(app)
    for bad_body in (
        {"step": "landing", "user_id": 123},
        {"step": "landing", "ip": "198.51.100.1"},
        {"step": "landing", "user_agent": "Mozilla/5.0"},
        {"step": "landing", "email": "person@example.test"},
        {"step": "unknown_step"},
        {"step": "landing", "device_class": "smart_fridge"},
        {"step": "landing", "day_pt": "2020-01-01"},
    ):
        with patch.object(guess_funnel, "_now_utc", return_value=FIXED_UTC):
            res = client.post("/api/guess/funnel/event", json=bad_body)
        assert res.status_code == 422, f"expected 422 for {bad_body}, got {res.status_code}"


def test_sanitizes_utm_and_collapses_untagged_or_unsafe_to_direct():
    store, fake_read, fake_publish_cas, _ = _make_fake_store()
    app = _build_app()
    with patch.object(guess_funnel, "_now_utc", return_value=FIXED_UTC), \
         patch.object(guess_funnel, "read_snapshot", side_effect=fake_read), \
         patch.object(guess_funnel, "publish_cas_snapshot", side_effect=fake_publish_cas):
        client = TestClient(app)
        client.post("/api/guess/funnel/event", json={"step": "landing"})
        client.post(
            "/api/guess/funnel/event",
            json={
                "step": "landing",
                "utm_source": "user@example.com",
                "utm_medium": "bad value with spaces",
                "utm_campaign": "a" * 80,
                "utm_content": "<script>alert(1)</script>",
                "device_class": "desktop",
            },
        )
    rows = store[guess_funnel.snapshot_identity_for_day(FIXED_PT_DAY)].payload["rows"]
    assert rows["direct|none|none|none|unknown"]["landing"] == 1
    assert rows["direct|none|none|none|desktop"]["landing"] == 1
    assert "script" not in str(rows).lower()
    assert "example.com" not in str(rows).lower()


def test_cardinality_cap_collapses_random_utm_spam():
    payload = None
    for i in range(guess_funnel.MAX_DISTINCT_KEYS_PER_DAY):
        payload, capped, _ = guess_funnel._apply_increment_to_payload(
            payload,
            day_pt=FIXED_PT_DAY,
            utm_source="reddit",
            utm_medium="paid",
            utm_campaign=f"spam_{i}",
            utm_content="none",
            device_class="mobile",
            step="landing",
        )
        assert capped is False

    payload, capped, dim_key = guess_funnel._apply_increment_to_payload(
        payload,
        day_pt=FIXED_PT_DAY,
        utm_source="reddit",
        utm_medium="paid",
        utm_campaign="spam_overflow",
        utm_content="none",
        device_class="mobile",
        step="landing",
    )
    assert capped is True
    assert payload["capped"] is True
    assert dim_key == "other|other|other|other|mobile"
    assert payload["distinct_keys"] == guess_funnel.MAX_DISTINCT_KEYS_PER_DAY + 1

    # A second overflow key collapses into the SAME overflow bucket.
    payload, capped_2, dim_key_2 = guess_funnel._apply_increment_to_payload(
        payload,
        day_pt=FIXED_PT_DAY,
        utm_source="random",
        utm_medium="paid",
        utm_campaign="spam_overflow_2",
        utm_content="none",
        device_class="mobile",
        step="landing",
    )
    assert capped_2 is True
    assert dim_key_2 == "other|other|other|other|mobile"
    assert payload["distinct_keys"] == guess_funnel.MAX_DISTINCT_KEYS_PER_DAY + 1
    assert payload["rows"]["other|other|other|other|mobile"]["landing"] == 2


def test_pt_day_bucketing_across_utc_midnight():
    # 2025-06-16 03:30 UTC is still 2025-06-15 8:30 PM PT
    late_pt = datetime(2025, 6, 16, 3, 30, tzinfo=timezone.utc)
    store, fake_read, fake_publish_cas, _ = _make_fake_store()
    app = _build_app()
    with patch.object(guess_funnel, "_now_utc", return_value=late_pt), \
         patch.object(guess_funnel, "read_snapshot", side_effect=fake_read), \
         patch.object(guess_funnel, "publish_cas_snapshot", side_effect=fake_publish_cas):
        client = TestClient(app)
        res = client.post("/api/guess/funnel/event", json={"step": "landing", "utm_source": "meta"})
    assert res.status_code == 202
    assert res.json()["day_pt"] == "2025-06-15"
    assert guess_funnel.snapshot_identity_for_day(date(2025, 6, 15)) in store


def test_cas_retry_succeeds_after_transient_miss():
    store, fake_read, fake_publish_cas, misses = _make_fake_store()
    misses["count"] = 2
    app = _build_app()
    with patch.object(guess_funnel, "_now_utc", return_value=FIXED_UTC), \
         patch.object(guess_funnel, "read_snapshot", side_effect=fake_read), \
         patch.object(guess_funnel, "publish_cas_snapshot", side_effect=fake_publish_cas):
        client = TestClient(app)
        res = client.post("/api/guess/funnel/event", json={"step": "card_1", "utm_source": "reddit"})
    assert res.status_code == 202
    assert misses["count"] == 0
    assert store[guess_funnel.snapshot_identity_for_day(FIXED_PT_DAY)].payload["rows"]["reddit|none|none|none|unknown"]["card_1"] == 1


def _count_lines(caplog) -> list[str]:
    return [
        rec.getMessage()
        for rec in caplog.records
        if rec.getMessage().startswith("daily_funnel_count ")
    ]


def test_each_stored_count_logs_running_totals_per_ad_without_pii(caplog):
    _, fake_read, fake_publish_cas, _ = _make_fake_store()
    app = _build_app()
    with caplog.at_level("INFO", logger=guess_funnel.logger.name), \
         patch.object(guess_funnel, "_now_utc", return_value=FIXED_UTC), \
         patch.object(guess_funnel, "read_snapshot", side_effect=fake_read), \
         patch.object(guess_funnel, "publish_cas_snapshot", side_effect=fake_publish_cas):
        client = TestClient(app)
        for step, ad in (("landing", "ad_a"), ("landing", "ad_b"), ("landing", "ad_a"), ("card_1_tap", "ad_a"), ("card_1", "ad_a")):
            res = client.post(
                "/api/guess/funnel/event",
                json={
                    "step": step,
                    "utm_source": "Meta",
                    "utm_medium": "paid_social",
                    "utm_campaign": "made_up",
                    "utm_content": ad,
                    "device_class": "mobile",
                },
                headers={"User-Agent": "SecretBrowser/99.0", "X-Forwarded-For": "203.0.113.42"},
            )
            assert res.status_code == 202, res.text

    lines = _count_lines(caplog)
    assert len(lines) == 5
    # Each ad keeps its own totals, and the newest line carries every step so far.
    assert lines[1] == (
        "daily_funnel_count day_pt=2025-06-15 utm_source=meta utm_medium=paid_social "
        "utm_campaign=made_up utm_content=ad_b device=mobile step=landing "
        "landing=1 card_1_tap=0 card_1=0 card_2=0 card_3=0 card_4=0 card_5=0 five_card_result=0 five_card_continue=0 five_card_share=0 card_6=0 card_10=0 card_15_finish=0 board_posted=0 share=0 question_share=0 five_card_app_seen=0 five_card_app_tap=0 five_card_remind_seen=0 five_card_remind_tap=0"
    )
    assert " step=card_1_tap landing=2 card_1_tap=1 card_1=0 card_2=0 " in lines[3]
    assert lines[4] == (
        "daily_funnel_count day_pt=2025-06-15 utm_source=meta utm_medium=paid_social "
        "utm_campaign=made_up utm_content=ad_a device=mobile step=card_1 "
        "landing=2 card_1_tap=1 card_1=1 card_2=0 card_3=0 card_4=0 card_5=0 five_card_result=0 five_card_continue=0 five_card_share=0 card_6=0 card_10=0 card_15_finish=0 board_posted=0 share=0 question_share=0 five_card_app_seen=0 five_card_app_tap=0 five_card_remind_seen=0 five_card_remind_tap=0"
    )
    assert "SecretBrowser" not in " ".join(lines)
    assert "203.0.113.42" not in " ".join(lines)


def test_unsafe_tags_never_reach_the_count_log(caplog):
    _, fake_read, fake_publish_cas, _ = _make_fake_store()
    app = _build_app()
    with caplog.at_level("INFO", logger=guess_funnel.logger.name), \
         patch.object(guess_funnel, "_now_utc", return_value=FIXED_UTC), \
         patch.object(guess_funnel, "read_snapshot", side_effect=fake_read), \
         patch.object(guess_funnel, "publish_cas_snapshot", side_effect=fake_publish_cas):
        res = TestClient(app).post(
            "/api/guess/funnel/event",
            json={
                "step": "landing",
                "utm_source": "meta\nfake line",
                "utm_campaign": "person@example.test",
                "utm_content": "a landing=999",
            },
        )
    assert res.status_code == 202
    (line,) = _count_lines(caplog)
    assert "\n" not in line
    assert "person@example.test" not in line
    assert "999" not in line
    assert "utm_source=direct utm_medium=none utm_campaign=none utm_content=none device=unknown" in line


def test_a_day_stored_before_the_tap_step_keeps_its_counts():
    before = {
        "rows": {
            "meta|paid_social|made_up|ad_a|mobile": {
                "landing": 7, "card_1": 3, "card_5": 2, "card_10": 1, "card_15_finish": 1, "board_posted": 0,
            }
        }
    }
    payload, _, dim_key = guess_funnel._apply_increment_to_payload(
        before,
        day_pt=FIXED_PT_DAY,
        utm_source="meta",
        utm_medium="paid_social",
        utm_campaign="made_up",
        utm_content="ad_a",
        device_class="mobile",
        step="card_1_tap",
    )
    assert payload["rows"][dim_key] == {
        "landing": 7, "card_1_tap": 1, "card_1": 3, "card_5": 2, "card_10": 1, "card_15_finish": 1, "board_posted": 0,
    }

    # A fresh row measures every step from its first count.
    fresh, _, fresh_key = guess_funnel._apply_increment_to_payload(
        None,
        day_pt=FIXED_PT_DAY,
        utm_source="meta",
        utm_medium="paid_social",
        utm_campaign="made_up",
        utm_content="ad_b",
        device_class="mobile",
        step="landing",
    )
    # A fresh row measures every wired step from its first count, without backfilling unwired steps.
    assert fresh["rows"][fresh_key] == {
        step: int(step == "landing") for step in guess_funnel.WIRED_FUNNEL_STEPS
    }
    assert "results_card_share" not in fresh["rows"][fresh_key]
    assert "results_card_share" not in fresh["row_tracked_steps"][fresh_key]
    assert {"five_card_result", "five_card_continue", "five_card_share", "card_6"} <= set(
        fresh["row_tracked_steps"][fresh_key]
    )


def test_only_the_stored_attempt_logs_a_count(caplog):
    _, fake_read, fake_publish_cas, misses = _make_fake_store()
    app = _build_app()
    with caplog.at_level("INFO", logger=guess_funnel.logger.name), \
         patch.object(guess_funnel, "_now_utc", return_value=FIXED_UTC), \
         patch.object(guess_funnel, "read_snapshot", side_effect=fake_read), \
         patch.object(guess_funnel, "publish_cas_snapshot", side_effect=fake_publish_cas):
        client = TestClient(app)
        misses["count"] = 2
        stored = client.post("/api/guess/funnel/event", json={"step": "landing", "utm_source": "meta"})
        misses["count"] = guess_funnel.MAX_CAS_RETRIES
        refused = client.post("/api/guess/funnel/event", json={"step": "landing", "utm_source": "meta"})

    assert (stored.status_code, refused.status_code) == (202, 503)
    (line,) = _count_lines(caplog)
    assert "landing=1 card_1_tap=0 card_1=0" in line


def test_admin_read_requires_auth_refuses_query_secret_and_filters_correctly():
    store, fake_read, fake_publish_cas, _ = _make_fake_store()
    unauth_app = _build_app(admin_ok=False)
    unauth_client = TestClient(unauth_app)
    assert unauth_client.get("/api/admin/analytics/daily-funnel").status_code in (401, 403)

    app = _build_app(admin_ok=True)
    with patch.object(guess_funnel, "_now_utc", return_value=FIXED_UTC), \
         patch.object(guess_funnel, "read_snapshot", side_effect=fake_read), \
         patch.object(guess_funnel, "publish_cas_snapshot", side_effect=fake_publish_cas), \
         patch.object(guess_funnel, "_check_admin_secret", return_value=None):
        client = TestClient(app)
        # Seed meta (2 landing -> 1 card_1 -> 1 card_2 -> ... -> 1 finish -> 1 board -> 1 share) and reddit (1 landing)
        for step in (
            "landing",
            "card_1_tap",
            "card_1",
            "card_2",
            "card_3",
            "card_4",
            "card_5",
            "five_card_result",
            "five_card_share",
            "card_10",
            "card_15_finish",
            "board_posted",
            "share",
        ):
            client.post(
                "/api/guess/funnel/event",
                json={
                    "step": step,
                    "utm_source": "meta",
                    "utm_medium": "paid_social",
                    "utm_campaign": "winter_test",
                    "device_class": "mobile",
                },
            )
        client.post(
            "/api/guess/funnel/event",
            json={
                "step": "landing",
                "utm_source": "meta",
                "utm_medium": "paid_social",
                "utm_campaign": "winter_test",
                "device_class": "mobile",
            },
        )
        client.post(
            "/api/guess/funnel/event",
            json={
                "step": "landing",
                "utm_source": "reddit",
                "utm_medium": "paid_social",
                "utm_campaign": "reddit_q1",
                "device_class": "desktop",
            },
        )

        # Query-string secret must be refused
        assert client.get("/api/admin/analytics/daily-funnel?secret=nope").status_code == 403

        full = client.get("/api/admin/analytics/daily-funnel?days=7")
        assert full.status_code == 200
        body = full.json()
        assert body["summary_totals"]["landing"] == 3
        assert body["summary_totals"]["card_15_finish"] == 1
        assert body["summary_totals"]["board_posted"] == 1
        assert body["filters"]["utm_sources"] == ["meta", "reddit"]
        assert body["filters"]["utm_campaigns"] == ["reddit_q1", "winter_test"]
        assert len(body["by_day"]) == 7

        filtered = client.get(
            "/api/admin/analytics/daily-funnel?days=7&utm_source=meta&device_class=mobile"
        ).json()
        assert filtered["summary_totals"]["landing"] == 2
        assert filtered["summary_totals"]["card_1"] == 1
        assert filtered["conversion_rates"]["landing_to_card_1_tap"] == 50.0
        assert filtered["conversion_rates"]["landing_to_card_1"] == 50.0
        assert filtered["conversion_rates"]["card_1_to_card_2"] == 100.0
        assert filtered["conversion_rates"]["card_2_to_card_5"] == 100.0
        assert filtered["conversion_rates"]["finish_to_share"] == 100.0
        assert filtered["conversion_rates"]["landing_to_finish"] == 50.0
        assert filtered["conversion_rates"]["finish_to_board"] == 100.0
        assert filtered["conversion_rates"]["landing_to_share"] == 50.0
        assert filtered["per_card_dropoff"]["steps"] == [
            "card_1",
            "card_2",
            "card_5",
            "card_10",
            "card_15_finish",
            "share",
        ]
        assert filtered["per_card_dropoff"]["biggest_drop"] is None
        assert len(filtered["rows"]) == 1
        assert filtered["rows"][0]["utm_source"] == "meta"


def test_admin_read_returns_zeros_for_missing_and_503_for_unavailable_or_malformed(caplog):
    app = _build_app(admin_ok=True)
    client = TestClient(app)

    async def read_missing(*args, **kwargs):
        return EnvelopeRead(status="missing", tier="durable")

    async def read_unavailable(*args, **kwargs):
        return EnvelopeRead(status="unavailable", tier="durable")

    async def read_malformed(*args, **kwargs):
        return EnvelopeRead(status="malformed", tier="durable")

    with patch.object(guess_funnel, "_now_utc", return_value=FIXED_UTC), \
         patch.object(guess_funnel, "_check_admin_secret", return_value=None):
        with patch.object(guess_funnel, "read_snapshot", side_effect=read_missing):
            res = client.get("/api/admin/analytics/daily-funnel?days=2")
        assert res.status_code == 200
        body = res.json()
        assert all(
            v == 0
            for k, v in body["summary_totals"].items()
            if k not in guess_funnel.UNWIRED_FUNNEL_STEPS
        )
        assert body["summary_totals"]["results_card_share"] is None
        assert len(body["by_day"]) == 2

        with caplog.at_level("WARNING", logger=guess_funnel.logger.name):
            with patch.object(guess_funnel, "read_snapshot", side_effect=read_unavailable):
                res_unavail = client.get("/api/admin/analytics/daily-funnel?days=1")
            assert res_unavail.status_code == 503
            assert "unavailable" in res_unavail.json()["detail"].lower()

            with patch.object(guess_funnel, "read_snapshot", side_effect=read_malformed):
                res_malformed = client.get("/api/admin/analytics/daily-funnel?days=1")
            assert res_malformed.status_code == 503
            assert "could not be read" in res_malformed.json()["detail"].lower()

    assert any("unavailable" in rec.message for rec in caplog.records)
    assert any("status=malformed" in rec.message for rec in caplog.records)


def test_write_path_logs_malformed_snapshot_status_and_preserves_generation(caplog):
    captured: dict[str, int | None] = {}

    async def read_malformed_with_env(*args, **kwargs):
        env = DurableEnvelope.build(
            identity=guess_funnel.snapshot_identity_for_day(FIXED_PT_DAY),
            schema_version="999",
            payload={"corrupt": True},
            generated_at=FIXED_UTC,
            generation=42,
            complete=True,
            source="guess_funnel",
        )
        return EnvelopeRead(status="malformed", tier="durable", envelope=env)

    async def fake_publish(db, envelope, *, expected_generation=None):
        captured["expected_generation"] = expected_generation
        captured["generation"] = envelope.generation
        return {"status": "ok"}

    app = _build_app()
    with caplog.at_level("WARNING", logger=guess_funnel.logger.name), \
         patch.object(guess_funnel, "_now_utc", return_value=FIXED_UTC), \
         patch.object(guess_funnel, "read_snapshot", side_effect=read_malformed_with_env), \
         patch.object(guess_funnel, "publish_cas_snapshot", side_effect=fake_publish):
        res = TestClient(app).post(
            "/api/guess/funnel/event",
            json={"step": "landing", "utm_source": "meta"},
        )

    assert res.status_code == 202
    assert captured["expected_generation"] == 42
    assert captured["generation"] > 42
    assert any("write read returned status=malformed" in rec.message for rec in caplog.records)


def test_compute_per_card_dropoff_picks_largest_adjacent_drop_and_skips_zero_denominators():
    dropoff = guess_funnel.compute_per_card_dropoff(
        {
            "card_1": 100,
            "card_2": 58,   # -42.0% (42 dropped) -> biggest
            "card_5": 46,   # -20.7% (12 dropped)
            "card_10": 38,  # -17.4% (8 dropped)
            "card_15_finish": 30,  # -21.1% (8 dropped)
            "share": 21,    # -30.0% (9 dropped)
        }
    )
    assert dropoff["steps"] == [
        "card_1",
        "card_2",
        "card_5",
        "card_10",
        "card_15_finish",
        "share",
    ]
    assert len(dropoff["transitions"]) == 5
    assert dropoff["biggest_drop"] == {
        "from_step": "card_1",
        "to_step": "card_2",
        "from_count": 100,
        "to_count": 58,
        "drop_count": 42,
        "retain_pct": 58.0,
        "drop_pct": 42.0,
        "available": True,
        "measured_days": 1,
        "excluded_days": 0,
    }

    # Zero denominators are skipped without dividing by zero.
    empty = guess_funnel.compute_per_card_dropoff(
        {"card_1": 0, "card_2": 0, "card_5": 0, "card_10": 0, "card_15_finish": 0, "share": 0}
    )
    assert empty["biggest_drop"] is None
    assert all(t["retain_pct"] is None and t["drop_pct"] is None for t in empty["transitions"])


def _seed_day_snapshot(store: dict, day: date, rows: dict, *, tracked_steps=None):
    payload: dict = {
        "day_pt": day.isoformat(),
        "distinct_keys": len(rows),
        "capped": False,
        "rows": rows,
    }
    if tracked_steps is not None:
        payload["tracked_steps"] = list(tracked_steps)
    identity = guess_funnel.snapshot_identity_for_day(day)
    store[identity] = DurableEnvelope.build(
        identity=identity,
        schema_version=guess_funnel.DAILY_FUNNEL_SCHEMA_VERSION,
        payload=payload,
        generated_at=FIXED_UTC,
        generation=10,
        complete=True,
        source="guess_funnel",
    )


def test_mixed_period_keeps_raw_totals_and_matches_measured_day_priority():
    """Coordinator #16854 repro: 1 measured day + 6 pre-tracking days (paid only, excluding direct)."""
    from datetime import timedelta

    store, fake_read, fake_publish_cas, _ = _make_fake_store()
    # Measured day (FIXED_PT_DAY): C2 -> C5 (-50.0%) is the largest paid drop.
    _seed_day_snapshot(
        store,
        FIXED_PT_DAY,
        {
            "meta|paid_social|winter_test|video_a|mobile": {
                "landing": 120,
                "card_1_tap": 110,
                "card_1": 100,
                "card_2": 90,   # -10.0%
                "card_5": 45,   # -50.0% -> BIGGEST
                "card_10": 40,  # -11.1%
                "card_15_finish": 36,  # -10.0%
                "board_posted": 18,
                "share": 28,    # -22.2%
            },
            # Direct traffic on the same day would skew things if filter broke.
            "direct|none|none|none|mobile": {
                "landing": 500,
                "card_1_tap": 450,
                "card_1": 400,
                "card_2": 100,
                "card_5": 95,
                "card_10": 90,
                "card_15_finish": 85,
                "board_posted": 40,
                "share": 80,
            },
        },
        tracked_steps=guess_funnel.DAILY_FUNNEL_STEPS,
    )
    # Six pre-tracking days (no tracked_steps, no card_2 or share keys):
    # Naive 7-day pooling would show C1=700 -> C2=90 (-87.1%) and falsely pick C1 -> C2!
    for offset in range(1, 7):
        pre_day = FIXED_PT_DAY - timedelta(days=offset)
        _seed_day_snapshot(
            store,
            pre_day,
            {
                "meta|paid_social|winter_test|video_a|mobile": {
                    "landing": 120,
                    "card_1_tap": 110,
                    "card_1": 100,
                    "card_5": 80,
                    "card_10": 20,  # Huge older drop must NOT beat common measured day
                    "card_15_finish": 18,
                    "board_posted": 9,
                },
            },
        )

    app = _build_app(admin_ok=True)
    with patch.object(guess_funnel, "_now_utc", return_value=FIXED_UTC), \
         patch.object(guess_funnel, "read_snapshot", side_effect=fake_read), \
         patch.object(guess_funnel, "publish_cas_snapshot", side_effect=fake_publish_cas), \
         patch.object(guess_funnel, "_check_admin_secret", return_value=None):
        client = TestClient(app)
        one_day = client.get(
            f"/api/admin/analytics/daily-funnel?days=1&end_day={FIXED_PT_DAY.isoformat()}&utm_source=meta"
        ).json()
        seven_day = client.get(
            f"/api/admin/analytics/daily-funnel?days=7&end_day={FIXED_PT_DAY.isoformat()}&utm_source=meta"
        ).json()

    # Raw 7-day totals remain intact (no silent data loss).
    assert seven_day["summary_totals"]["card_1"] == 700
    assert seven_day["summary_totals"]["card_2"] == 90
    assert seven_day["summary_totals"]["card_5"] == 525
    assert seven_day["summary_totals"]["share"] == 28

    # Priority ranking matches the 1 measured day (C2 -> C5, NOT C1 -> C2).
    assert one_day["per_card_dropoff"]["biggest_drop"]["from_step"] == "card_2"
    assert one_day["per_card_dropoff"]["biggest_drop"]["to_step"] == "card_5"
    assert seven_day["per_card_dropoff"]["comparison_scope"] == "common_window"
    assert seven_day["per_card_dropoff"]["measured_days"] == 1
    assert seven_day["per_card_dropoff"]["excluded_days"] == 6
    assert seven_day["per_card_dropoff"]["has_unmeasured_days"] is True
    for key in ("from_step", "to_step", "from_count", "to_count", "drop_count", "retain_pct", "drop_pct", "available", "measured_days"):
        assert seven_day["per_card_dropoff"]["biggest_drop"][key] == one_day["per_card_dropoff"]["biggest_drop"][key]
    assert seven_day["per_card_dropoff"]["biggest_drop"]["excluded_days"] == 6
    assert one_day["per_card_dropoff"]["biggest_drop"]["excluded_days"] == 0
    assert seven_day["conversion_rates"]["card_1_to_card_2"] == 90.0
    assert seven_day["conversion_rates"]["card_2_to_card_5"] == 50.0
    assert seven_day["conversion_rates"]["finish_to_share"] == 77.8


def test_old_snapshots_exclude_untracked_steps_from_ranking_while_preserving_totals():
    store, fake_read, fake_publish_cas, _ = _make_fake_store()
    # Old day stored strictly before card_2 / share existed (no keys, no tracked_steps).
    _seed_day_snapshot(
        store,
        FIXED_PT_DAY,
        {
            "meta|paid_social|legacy_campaign|video_a|mobile": {
                "landing": 100,
                "card_1": 80,
                "card_5": 60,
                "card_10": 30,  # -50.0% -> BIGGEST among tracked steps
                "card_15_finish": 27,  # -10.0%
                "board_posted": 12,
            }
        },
    )

    app = _build_app(admin_ok=True)
    with patch.object(guess_funnel, "_now_utc", return_value=FIXED_UTC), \
         patch.object(guess_funnel, "read_snapshot", side_effect=fake_read), \
         patch.object(guess_funnel, "publish_cas_snapshot", side_effect=fake_publish_cas), \
         patch.object(guess_funnel, "_check_admin_secret", return_value=None):
        body = TestClient(app).get(
            f"/api/admin/analytics/daily-funnel?days=1&end_day={FIXED_PT_DAY.isoformat()}&utm_source=meta"
        ).json()

    assert body["summary_totals"]["card_1"] == 80
    assert body["summary_totals"]["card_2"] == 0
    assert body["summary_totals"]["share"] == 0
    assert body["conversion_rates"]["card_1_to_card_2"] is None
    assert body["conversion_rates"]["finish_to_share"] is None

    dropoff = body["per_card_dropoff"]
    assert dropoff["comparison_scope"] == "available_pairs"
    assert dropoff["has_unmeasured_days"] is True
    by_pair = {(t["from_step"], t["to_step"]): t for t in dropoff["transitions"]}
    assert by_pair[("card_1", "card_2")]["available"] is False
    assert by_pair[("card_2", "card_5")]["available"] is False
    assert by_pair[("card_15_finish", "share")]["available"] is False
    assert by_pair[("card_5", "card_10")]["available"] is True
    assert dropoff["biggest_drop"]["from_step"] == "card_5"
    assert dropoff["biggest_drop"]["to_step"] == "card_10"
    assert dropoff["biggest_drop"]["drop_pct"] == 50.0


def test_measured_zero_on_tracked_day_counts_as_100_percent_drop():
    store, fake_read, fake_publish_cas, _ = _make_fake_store()
    # Explicitly tracked day (even without tracked_steps list, keys present with value 0).
    _seed_day_snapshot(
        store,
        FIXED_PT_DAY,
        {
            "meta|paid_social|launch_zero|video_a|mobile": {
                "landing": 60,
                "card_1_tap": 55,
                "card_1": 50,
                "card_2": 40,
                "card_5": 35,
                "card_10": 30,
                "card_15_finish": 25,
                "board_posted": 10,
                "share": 0,  # Genuine measured zero on a tracked day!
            }
        },
    )

    app = _build_app(admin_ok=True)
    with patch.object(guess_funnel, "_now_utc", return_value=FIXED_UTC), \
         patch.object(guess_funnel, "read_snapshot", side_effect=fake_read), \
         patch.object(guess_funnel, "publish_cas_snapshot", side_effect=fake_publish_cas), \
         patch.object(guess_funnel, "_check_admin_secret", return_value=None):
        body = TestClient(app).get(
            f"/api/admin/analytics/daily-funnel?days=1&end_day={FIXED_PT_DAY.isoformat()}&utm_source=meta"
        ).json()

    dropoff = body["per_card_dropoff"]
    assert dropoff["comparison_scope"] == "common_window"
    assert dropoff["has_unmeasured_days"] is False
    assert dropoff["excluded_days"] == 0
    assert body["conversion_rates"]["finish_to_share"] == 0.0
    assert dropoff["biggest_drop"] == {
        "from_step": "card_15_finish",
        "to_step": "share",
        "from_count": 25,
        "to_count": 0,
        "drop_count": 25,
        "retain_pct": 0.0,
        "drop_pct": 100.0,
        "available": True,
        "measured_days": 1,
        "excluded_days": 0,
    }


def test_transition_day_post_upgrade_direct_landing_does_not_contaminate_paid_ranking():
    """Checker #16854 transition-day repro across writer, summary, and grouped rates."""
    from datetime import timedelta

    day1 = FIXED_PT_DAY - timedelta(days=1)
    day2 = FIXED_PT_DAY
    store, fake_read, fake_publish_cas, _ = _make_fake_store()

    # Day 1 starts pre-upgrade (paid mobile row lacks card_2 & share; no tracked_steps).
    pre_upgrade_paid = {
        "landing": 120,
        "card_1_tap": 110,
        "card_1": 100,
        "card_5": 80,
        "card_10": 60,
        "card_15_finish": 50,
        "board_posted": 20,
    }
    _seed_day_snapshot(
        store,
        day1,
        {"meta|paid_social|winter_test|video_a|mobile": dict(pre_upgrade_paid)},
    )

    # Day 2 is fully measured by the PR writer (largest paid drop is Card 2 -> Card 5).
    _seed_day_snapshot(
        store,
        day2,
        {
            "meta|paid_social|winter_test|video_a|mobile": {
                "landing": 120,
                "card_1_tap": 110,
                "card_1": 100,
                "card_2": 90,   # -10.0%
                "card_5": 45,   # -50.0% -> BIGGEST
                "card_10": 40,  # -11.1%
                "card_15_finish": 36,  # -10.0%
                "board_posted": 18,
                "share": 28,    # -22.2%
            }
        },
        tracked_steps=guess_funnel.DAILY_FUNNEL_STEPS,
    )

    app = _build_app(admin_ok=True)
    with patch.object(guess_funnel, "_now_utc", return_value=FIXED_UTC), \
         patch.object(guess_funnel, "read_snapshot", side_effect=fake_read), \
         patch.object(guess_funnel, "publish_cas_snapshot", side_effect=fake_publish_cas), \
         patch.object(guess_funnel, "_check_admin_secret", return_value=None):
        client = TestClient(app)

        # Baseline before unrelated post-upgrade direct desktop landing on Day 1.
        before_two_day = client.get(
            f"/api/admin/analytics/daily-funnel?days=2&end_day={day2.isoformat()}&utm_source=meta"
        ).json()
        assert before_two_day["per_card_dropoff"]["biggest_drop"]["from_step"] == "card_2"
        assert before_two_day["per_card_dropoff"]["biggest_drop"]["to_step"] == "card_5"
        assert before_two_day["per_card_dropoff"]["excluded_days"] == 1
        assert before_two_day["per_card_dropoff"]["has_unmeasured_days"] is True

        # Post-upgrade unrelated event: direct desktop landing on Day 1!
        res = client.post(
            "/api/guess/funnel/event",
            json={
                "step": "landing",
                "utm_source": "direct",
                "device_class": "desktop",
                "day_pt": day1.isoformat(),
            },
        )
        assert res.status_code == 202, res.text

        # Pre-upgrade paid row MUST NOT be backfilled with card_2:0 or share:0.
        upgraded_day1 = store[guess_funnel.snapshot_identity_for_day(day1)].payload
        paid_row = upgraded_day1["rows"]["meta|paid_social|winter_test|video_a|mobile"]
        assert "card_2" not in paid_row
        assert "share" not in paid_row
        assert "card_2" not in upgraded_day1["tracked_steps"]
        assert "share" not in upgraded_day1["tracked_steps"]
        # Newly created direct row has all tracked steps initialized.
        direct_row = upgraded_day1["rows"]["direct|none|none|none|desktop"]
        assert direct_row["landing"] == 1
        assert direct_row["card_2"] == 0
        assert direct_row["share"] == 0

        # 2-day paid-only view MUST remain identical to before the direct visit.
        after_two_day = client.get(
            f"/api/admin/analytics/daily-funnel?days=2&end_day={day2.isoformat()}&utm_source=meta"
        ).json()
        assert after_two_day["per_card_dropoff"] == before_two_day["per_card_dropoff"]
        assert after_two_day["summary_totals"]["card_1"] == 200
        assert after_two_day["summary_totals"]["card_2"] == 90
        assert after_two_day["summary_totals"]["share"] == 28
        assert after_two_day["conversion_rates"] == before_two_day["conversion_rates"]
        # Single grouped row rates MUST match filtered summary conversion_rates.
        assert len(after_two_day["rows"]) == 1
        assert after_two_day["rows"][0]["rates"] == after_two_day["conversion_rates"]

        # Day 1 alone (paid-only): card_1 -> card_2 and finish -> share stay unavailable.
        after_day1_paid = client.get(
            f"/api/admin/analytics/daily-funnel?days=1&end_day={day1.isoformat()}&utm_source=meta"
        ).json()
        d1_pairs = {
            (t["from_step"], t["to_step"]): t
            for t in after_day1_paid["per_card_dropoff"]["transitions"]
        }
        assert d1_pairs[("card_1", "card_2")]["available"] is False
        assert d1_pairs[("card_2", "card_5")]["available"] is False
        assert d1_pairs[("card_15_finish", "share")]["available"] is False
        assert after_day1_paid["per_card_dropoff"]["has_unmeasured_days"] is True
        assert after_day1_paid["rows"][0]["rates"] == after_day1_paid["conversion_rates"]

        # Day 1 unfiltered: intersection across [meta, direct] still protects meta from fake 100% loss.
        after_day1_all = client.get(
            f"/api/admin/analytics/daily-funnel?days=1&end_day={day1.isoformat()}"
        ).json()
        all_pairs = {
            (t["from_step"], t["to_step"]): t
            for t in after_day1_all["per_card_dropoff"]["transitions"]
        }
        assert all_pairs[("card_1", "card_2")]["available"] is False
        assert all_pairs[("card_15_finish", "share")]["available"] is False


def test_same_group_post_upgrade_completion_through_share_keeps_day_partial():
    """Checker #16854 repro: same-group post-upgrade visit through card_2 and share."""
    from datetime import timedelta

    day1 = FIXED_PT_DAY - timedelta(days=1)
    day2 = FIXED_PT_DAY
    paid_key = "meta|paid_social|winter_test|video_a|mobile"
    store, fake_read, fake_publish_cas, _ = _make_fake_store()

    # Day 1 starts pre-upgrade (paid mobile completions lack card_2 & share).
    _seed_day_snapshot(
        store,
        day1,
        {
            paid_key: {
                "landing": 120,
                "card_1_tap": 110,
                "card_1": 100,
                "card_5": 80,
                "card_10": 60,
                "card_15_finish": 50,
                "board_posted": 20,
            }
        },
    )
    # Day 2 is fully measured post-upgrade (biggest drop is Card 2 -> Card 5).
    _seed_day_snapshot(
        store,
        day2,
        {
            paid_key: {
                "landing": 120,
                "card_1_tap": 110,
                "card_1": 100,
                "card_2": 90,   # -10.0%
                "card_5": 45,   # -50.0% -> BIGGEST
                "card_10": 40,  # -11.1%
                "card_15_finish": 36,  # -10.0%
                "board_posted": 18,
                "share": 28,    # -22.2%
            }
        },
        tracked_steps=guess_funnel.DAILY_FUNNEL_STEPS,
    )

    app = _build_app(admin_ok=True)
    with patch.object(guess_funnel, "_now_utc", return_value=FIXED_UTC), \
         patch.object(guess_funnel, "read_snapshot", side_effect=fake_read), \
         patch.object(guess_funnel, "publish_cas_snapshot", side_effect=fake_publish_cas), \
         patch.object(guess_funnel, "_check_admin_secret", return_value=None):
        client = TestClient(app)
        before_two_day = client.get(
            f"/api/admin/analytics/daily-funnel?days=2&end_day={day2.isoformat()}&utm_source=meta"
        ).json()

        # Replay a complete post-upgrade paid visit through Share in the EXACT SAME group.
        for step in (
            "landing",
            "card_1_tap",
            "card_1",
            "card_2",
            "card_3",
            "card_4",
            "card_5",
            "card_10",
            "card_15_finish",
            "board_posted",
            "share",
        ):
            res = client.post(
                "/api/guess/funnel/event",
                json={
                    "step": step,
                    "utm_source": "meta",
                    "utm_medium": "paid_social",
                    "utm_campaign": "winter_test",
                    "utm_content": "video_a",
                    "device_class": "mobile",
                    "day_pt": day1.isoformat(),
                },
            )
            assert res.status_code == 202, res.text

        # Raw increments ARE recorded accurately on Day 1's existing row dict,
        # while row_tracked_steps stays frozen to the pre-upgrade steps.
        upgraded_day1 = store[guess_funnel.snapshot_identity_for_day(day1)].payload
        assert upgraded_day1["rows"][paid_key]["card_2"] == 1
        assert upgraded_day1["rows"][paid_key]["share"] == 1
        assert upgraded_day1["rows"][paid_key]["card_5"] == 81
        assert "card_2" not in upgraded_day1["row_tracked_steps"][paid_key]
        assert "share" not in upgraded_day1["row_tracked_steps"][paid_key]
        assert "card_2" not in upgraded_day1["tracked_steps"]
        assert "share" not in upgraded_day1["tracked_steps"]

        # 2-day paid-only view: raw totals reflect the new visit, while priority,
        # warning, excluded_days, and matched conversion_rates stay strictly on Day 2!
        after_two_day = client.get(
            f"/api/admin/analytics/daily-funnel?days=2&end_day={day2.isoformat()}&utm_source=meta"
        ).json()
        assert after_two_day["summary_totals"]["card_1"] == 201
        assert after_two_day["summary_totals"]["card_2"] == 91
        assert after_two_day["summary_totals"]["card_5"] == 126
        assert after_two_day["summary_totals"]["share"] == 29
        assert after_two_day["per_card_dropoff"] == before_two_day["per_card_dropoff"]
        assert after_two_day["per_card_dropoff"]["biggest_drop"]["from_step"] == "card_2"
        assert after_two_day["per_card_dropoff"]["biggest_drop"]["to_step"] == "card_5"
        assert after_two_day["per_card_dropoff"]["has_unmeasured_days"] is True
        assert after_two_day["per_card_dropoff"]["excluded_days"] == 1
        assert after_two_day["conversion_rates"]["card_1_to_card_2"] == 90.0
        assert after_two_day["conversion_rates"]["card_2_to_card_5"] == 50.0
        assert after_two_day["conversion_rates"]["finish_to_share"] == 77.8
        assert after_two_day["rows"][0]["rates"] == after_two_day["conversion_rates"]

        # Day 1 alone (paid-only): raw card_2=1 and share=1 are visible, yet
        # card_1 -> card_2, card_2 -> card_5, and finish -> share stay unavailable.
        after_day1_paid = client.get(
            f"/api/admin/analytics/daily-funnel?days=1&end_day={day1.isoformat()}&utm_source=meta"
        ).json()
        assert after_day1_paid["summary_totals"]["card_2"] == 1
        assert after_day1_paid["summary_totals"]["share"] == 1
        assert after_day1_paid["conversion_rates"]["card_1_to_card_2"] is None
        assert after_day1_paid["conversion_rates"]["card_2_to_card_5"] is None
        assert after_day1_paid["conversion_rates"]["finish_to_share"] is None
        d1_pairs = {
            (t["from_step"], t["to_step"]): t
            for t in after_day1_paid["per_card_dropoff"]["transitions"]
        }
        assert d1_pairs[("card_1", "card_2")]["available"] is False
        assert d1_pairs[("card_2", "card_5")]["available"] is False
        assert d1_pairs[("card_15_finish", "share")]["available"] is False
        assert after_day1_paid["per_card_dropoff"]["has_unmeasured_days"] is True
        assert after_day1_paid["rows"][0]["rates"] == after_day1_paid["conversion_rates"]

        # A brand-new desktop row on Day 1 starts from zero post-upgrade and IS fully tracked.
        res_desktop = client.post(
            "/api/guess/funnel/event",
            json={
                "step": "landing",
                "utm_source": "meta",
                "utm_medium": "paid_social",
                "utm_campaign": "winter_test",
                "utm_content": "video_a",
                "device_class": "desktop",
                "day_pt": day1.isoformat(),
            },
        )
        assert res_desktop.status_code == 202
        desktop_key = "meta|paid_social|winter_test|video_a|desktop"
        upgraded_again = store[guess_funnel.snapshot_identity_for_day(day1)].payload
        assert "card_2" in upgraded_again["row_tracked_steps"][desktop_key]
        assert "share" in upgraded_again["row_tracked_steps"][desktop_key]
        assert "card_2" not in upgraded_again["row_tracked_steps"][paid_key]
        assert "share" not in upgraded_again["row_tracked_steps"][paid_key]


def test_pinned_mobile_visit_shows_no_false_loss_while_new_tablet_and_real_stop_stay_accurate():
    """#15273 / 916: pinned mobile visit shows 100% kept across Mobile and All devices.

    - Completed paid mobile visit (rotated physically to 768/844 mid-game, so client
      pins device_class="mobile") shows zero false drop-off in Mobile and All devices.
    - Separate fresh tablet visit records under Tablet without polluting Mobile.
    - Distinct ad tag stays separate.
    - Real stop after card_1 still counts as a drop-off in both Mobile and All devices.
    """
    store, fake_read, fake_publish_cas, _ = _make_fake_store()
    app = _build_app(admin_ok=True)
    day = FIXED_PT_DAY
    seq_five = ("landing", "card_1_tap", "card_1", "card_2", "card_3", "card_4", "card_5", "five_card_result")

    with patch.object(guess_funnel, "_now_utc", return_value=FIXED_UTC), \
         patch.object(guess_funnel, "read_snapshot", side_effect=fake_read), \
         patch.object(guess_funnel, "publish_cas_snapshot", side_effect=fake_publish_cas), \
         patch.object(guess_funnel, "_check_admin_secret", return_value=None):
        client = TestClient(app)

        def _send(step: str, source: str, content: str, device_class: str):
            res = client.post(
                "/api/guess/funnel/event",
                json={
                    "step": step,
                    "utm_source": source,
                    "utm_medium": "paid_social",
                    "utm_campaign": "rotate_check",
                    "utm_content": content,
                    "device_class": device_class,
                    "day_pt": day.isoformat(),
                },
            )
            assert res.status_code == 202, res.text

        # Visit 1: complete 5-card game pinned to mobile (ad_a).
        for step in seq_five:
            _send(step, "meta", "ad_a", "mobile")
        # Visit 2: genuinely new tablet visit (ad_a) stops after card_2.
        for step in ("landing", "card_1_tap", "card_1", "card_2"):
            _send(step, "meta", "ad_a", "tablet")
        # Visit 3: distinct ad tag (ad_b, mobile) stops after card_1 (real stop).
        for step in ("landing", "card_1_tap", "card_1"):
            _send(step, "reddit", "ad_b", "mobile")

        ad_a_mobile = client.get(
            f"/api/admin/analytics/daily-funnel?days=1&end_day={day.isoformat()}&utm_source=meta&utm_content=ad_a&device_class=mobile"
        ).json()
        assert ad_a_mobile["summary_totals"]["landing"] == 1
        assert ad_a_mobile["summary_totals"]["card_1"] == 1
        assert ad_a_mobile["summary_totals"]["card_2"] == 1
        assert ad_a_mobile["summary_totals"]["card_5"] == 1
        assert ad_a_mobile["conversion_rates"]["card_1_to_card_2"] == 100.0
        assert ad_a_mobile["conversion_rates"]["card_2_to_card_5"] == 100.0

        ad_a_tablet = client.get(
            f"/api/admin/analytics/daily-funnel?days=1&end_day={day.isoformat()}&utm_source=meta&utm_content=ad_a&device_class=tablet"
        ).json()
        assert ad_a_tablet["summary_totals"]["landing"] == 1
        assert ad_a_tablet["summary_totals"]["card_2"] == 1
        assert ad_a_tablet["summary_totals"]["card_5"] == 0
        assert ad_a_tablet["conversion_rates"]["card_2_to_card_5"] == 0.0

        ad_a_all = client.get(
            f"/api/admin/analytics/daily-funnel?days=1&end_day={day.isoformat()}&utm_source=meta&utm_content=ad_a"
        ).json()
        assert ad_a_all["summary_totals"]["landing"] == 2
        assert ad_a_all["summary_totals"]["card_2"] == 2
        assert ad_a_all["summary_totals"]["card_5"] == 1
        assert ad_a_all["conversion_rates"]["card_1_to_card_2"] == 100.0
        assert ad_a_all["conversion_rates"]["card_2_to_card_5"] == 50.0

        ad_b_mobile = client.get(
            f"/api/admin/analytics/daily-funnel?days=1&end_day={day.isoformat()}&utm_source=reddit&utm_content=ad_b&device_class=mobile"
        ).json()
        assert ad_b_mobile["summary_totals"]["card_1"] == 1
        assert ad_b_mobile["summary_totals"]["card_2"] == 0
        assert ad_b_mobile["conversion_rates"]["card_1_to_card_2"] == 0.0


def test_checkpoint_bridge_card_6_and_results_card_share_and_partial_day_safety():
    """PR 1 (#15273, Checker #8222472986): five_card_continue population match, unwired results_card_share null, and #16854 safety."""
    day_legacy = date(2024, 12, 10)
    day_tracked = date(2024, 12, 11)
    store: dict[str, dict] = {}
    gens: dict[str, int] = {}

    # Seed a legacy pre-upgrade row missing five_card_continue, card_6, and results_card_share.
    legacy_key = "meta|paid_social|camp_b|ad_1|mobile"
    legacy_steps = {
        s: 0
        for s in guess_funnel.DAILY_FUNNEL_STEPS
        if s not in ("five_card_continue", "card_6", "results_card_share")
    }
    legacy_steps.update(
        {
            "landing": 100,
            "card_5": 50,
            "five_card_result": 40,
            "five_card_share": 8,
            "card_10": 20,
            "card_15_finish": 10,
            "share": 2,
        }
    )
    store[guess_funnel.snapshot_identity_for_day(day_legacy)] = {
        "day_pt": day_legacy.isoformat(),
        "distinct_keys": 1,
        "capped": False,
        "rows": {legacy_key: legacy_steps},
    }
    gens[guess_funnel.snapshot_identity_for_day(day_legacy)] = 1

    async def _fake_read(_db, identity, **_kw):
        payload = store.get(identity)
        if payload is None:
            return SimpleNamespace(status="missing", ok=False, envelope=None)
        return SimpleNamespace(
            status="ok",
            ok=True,
            envelope=SimpleNamespace(payload=payload, generation=gens[identity]),
        )

    async def _fake_publish(_db, envelope, expected_generation=None):
        store[envelope.identity] = envelope.payload
        gens[envelope.identity] = envelope.generation
        return {"status": "ok"}

    app = _build_app()
    with patch.object(guess_funnel, "read_snapshot", side_effect=_fake_read), \
         patch.object(guess_funnel, "publish_cas_snapshot", side_effect=_fake_publish), \
         patch.object(guess_funnel, "_now_utc", return_value=datetime(2024, 12, 11, 20, 0, tzinfo=timezone.utc)), \
         patch.object(guess_funnel, "_check_admin_secret", return_value=None):
        client = TestClient(app)

        # Extra identifying fields rejected (extra="forbid").
        bad = client.post(
            "/api/guess/funnel/event",
            json={"step": "five_card_continue", "user_id": "nope"},
        )
        assert bad.status_code == 422

        # Post-upgrade event hitting legacy day row MUST freeze its old row_tracked_steps
        # and never backfill 0 for untracked steps.
        with patch.object(guess_funnel, "_now_utc", return_value=datetime(2024, 12, 10, 20, 0, tzinfo=timezone.utc)):
            mid_upgrade = client.post(
                "/api/guess/funnel/event",
                json={
                    "step": "card_6",
                    "utm_source": "meta",
                    "utm_medium": "paid_social",
                    "utm_campaign": "camp_b",
                    "utm_content": "ad_1",
                    "device_class": "mobile",
                },
            )
        assert mid_upgrade.status_code == 202
        legacy_payload = store[guess_funnel.snapshot_identity_for_day(day_legacy)]
        assert "five_card_continue" not in legacy_payload["rows"][legacy_key]
        assert "results_card_share" not in legacy_payload["rows"][legacy_key]
        assert "five_card_continue" not in legacy_payload["row_tracked_steps"][legacy_key]
        assert "card_6" not in legacy_payload["row_tracked_steps"][legacy_key]
        assert "results_card_share" not in legacy_payload["row_tracked_steps"][legacy_key]

        # Legacy day alone: ratios requiring newly added/unwired steps MUST be None.
        legacy_res = client.get(
            f"/api/admin/analytics/daily-funnel?days=1&end_day={day_legacy.isoformat()}"
        )
        assert legacy_res.status_code == 200, legacy_res.text
        legacy_summary = legacy_res.json()
        ls1 = legacy_summary["checkpoint_bridge"]["stage_1_five_card"]
        ls2 = legacy_summary["checkpoint_bridge"]["stage_2_fifteen_card"]
        assert ls1["five_card_completion_rate"] == 50.0
        assert ls1["five_card_share_rate"] == 20.0
        assert ls1["round_2_continuation_from_five_card_result"] is None
        assert ls1["round_2_continuation_from_card_5"] is None
        assert ls1["round_2_survival_rate"] is None
        assert ls1["measured_days"] == 0
        assert ls2["full_finish_from_card_5"] == 20.0
        assert ls2["full_finish_from_card_6"] is None
        assert ls2["results_total_share_rate"] is None
        assert ls2["measured_days"] == 0
        assert legacy_summary["summary_totals"]["results_card_share"] is None

        # Tracked post-upgrade day with wired steps only (no results_card_share sent):
        # landing=10, card_5=8, five_card_result=5, five_card_continue=4, five_card_share=2,
        # card_6=4, card_10=2, card_15_finish=2, share=1.
        events = [
            ("landing", 10), ("card_5", 8), ("five_card_result", 5), ("five_card_continue", 4),
            ("five_card_share", 2), ("card_6", 4), ("card_10", 2), ("card_15_finish", 2), ("share", 1),
        ]
        for step, count in events:
            for _ in range(count):
                r = client.post(
                    "/api/guess/funnel/event",
                    json={
                        "step": step,
                        "utm_source": "meta",
                        "utm_medium": "paid_social",
                        "utm_campaign": "camp_b",
                        "utm_content": "ad_1",
                        "device_class": "mobile",
                    },
                )
                assert r.status_code == 202

        # Mixed 2-day window: ratios involving five_card_continue / card_6 use ONLY day_tracked,
        # while unwired results_card_share stays None (never 0 or 0.0%).
        mixed = client.get(
            f"/api/admin/analytics/daily-funnel?days=2&end_day={day_tracked.isoformat()}"
        ).json()
        s1 = mixed["checkpoint_bridge"]["stage_1_five_card"]
        s2 = mixed["checkpoint_bridge"]["stage_2_fifteen_card"]
        assert s1["measured_days"] == 1
        assert s2["measured_days"] == 1
        assert s1["five_card_completion_rate"] == 52.7  # (50+8)/(100+10) = 58/110
        assert s1["round_2_continuation_from_five_card_result"] == 80.0  # 4/5
        assert s1["round_2_continuation_from_card_5"] == 50.0  # 4/8
        assert s1["round_2_survival_rate"] == 50.0  # 2/4
        assert s1["five_card_share_rate"] == 22.2  # (8+2)/(40+5) = 10/45
        assert s2["full_finish_from_card_5"] == 20.7  # (10+2)/(50+8) = 12/58
        assert s2["full_finish_from_card_6"] == 50.0  # 2/4
        assert s2["results_total_share_rate"] is None  # unwired results_card_share stays null
        assert mixed["summary_totals"]["results_card_share"] is None
        assert "results_card_share" not in mixed["tracked_steps"]
        assert mixed["rows"][0]["counts"]["results_card_share"] is None
        assert "results_card_share" not in mixed["rows"][0]["tracked_steps"]

        by_day_map = {d["day_pt"]: d for d in mixed["by_day"]}
        assert by_day_map[day_legacy.isoformat()]["checkpoint_bridge"]["stage_1_five_card"]["round_2_survival_rate"] is None
        assert by_day_map[day_tracked.isoformat()]["checkpoint_bridge"]["stage_1_five_card"]["round_2_survival_rate"] == 50.0
        assert by_day_map[day_tracked.isoformat()]["counts"]["results_card_share"] is None

        # Zero-denominator safety.
        zero_bridge = guess_funnel.compute_checkpoint_bridge(
            [{"day_pt": "2024-12-12", "counts": guess_funnel._empty_step_counts(), "tracked_steps": set(guess_funnel.WIRED_FUNNEL_STEPS)}]
        )
        assert zero_bridge["stage_1_five_card"]["round_2_continuation_from_five_card_result"] is None
        assert zero_bridge["stage_1_five_card"]["round_2_survival_rate"] is None
        assert zero_bridge["stage_2_fifteen_card"]["results_total_share_rate"] is None


def test_five_card_continue_matches_eligible_population_across_mixed_paid_and_direct_days():
    """Checker #8222472986: direct card_6 visits never inflate paid 5-card continuation above 0% / 100%."""
    day_stop_mixed = date(2024, 12, 12)
    day_both_continue = date(2024, 12, 13)
    day_paid_only_stop = date(2024, 12, 14)
    day_paid_only_go = date(2024, 12, 15)
    store, fake_read, fake_publish, _ = _make_fake_store()
    app = _build_app()

    paid_tags = {
        "utm_source": "meta",
        "utm_medium": "paid_social",
        "utm_campaign": "winter_test",
        "utm_content": "ad_1",
        "device_class": "mobile",
    }
    direct_tags = {
        "utm_source": "direct",
        "utm_medium": "none",
        "utm_campaign": "none",
        "utm_content": "none",
        "device_class": "mobile",
    }

    with patch.object(guess_funnel, "read_snapshot", side_effect=fake_read), \
         patch.object(guess_funnel, "publish_cas_snapshot", side_effect=fake_publish), \
         patch.object(guess_funnel, "_check_admin_secret", return_value=None):
        client = TestClient(app)

        def post_steps(target_day: date, tags: dict, steps: list[str]):
            with patch.object(
                guess_funnel,
                "_now_utc",
                return_value=datetime(target_day.year, target_day.month, target_day.day, 20, 0, tzinfo=timezone.utc),
            ):
                for s in steps:
                    r = client.post("/api/guess/funnel/event", json={"step": s, **tags})
                    assert r.status_code == 202, r.text

        # Day 1: 1 paid solo stops at five_card_result + 1 direct game plays through card_6.
        post_steps(day_stop_mixed, paid_tags, ["landing", "card_5", "five_card_result"])
        post_steps(day_stop_mixed, direct_tags, ["landing", "card_5", "card_6"])

        # Day 2: 1 paid solo continues (card_6 + five_card_continue) + 1 direct plays card_6.
        post_steps(day_both_continue, paid_tags, ["landing", "card_5", "five_card_result", "card_6", "five_card_continue"])
        post_steps(day_both_continue, direct_tags, ["landing", "card_5", "card_6"])

        # Day 3: Paid-only stop.
        post_steps(day_paid_only_stop, paid_tags, ["landing", "card_5", "five_card_result"])

        # Day 4: Paid-only continuation.
        post_steps(day_paid_only_go, paid_tags, ["landing", "card_5", "five_card_result", "card_6", "five_card_continue"])

        with patch.object(
            guess_funnel,
            "_now_utc",
            return_value=datetime(2024, 12, 15, 20, 0, tzinfo=timezone.utc),
        ):
            res = client.get(f"/api/admin/analytics/daily-funnel?days=4&end_day={day_paid_only_go.isoformat()}")
            assert res.status_code == 200, res.text
            body = res.json()

        by_day = {d["day_pt"]: d for d in body["by_day"]}

        # Day 1 (mixed stop): paid continuation MUST be 0.0% (NOT 100.0%).
        d1 = by_day[day_stop_mixed.isoformat()]
        assert d1["counts"]["five_card_result"] == 1
        assert d1["counts"]["five_card_continue"] == 0
        assert d1["counts"]["card_6"] == 1
        assert d1["checkpoint_bridge"]["stage_1_five_card"]["round_2_continuation_from_five_card_result"] == 0.0
        assert d1["checkpoint_bridge"]["stage_1_five_card"]["round_2_continuation_from_card_5"] == 50.0

        # Day 2 (mixed both continue): paid continuation MUST be 100.0% (NOT 200.0%).
        d2 = by_day[day_both_continue.isoformat()]
        assert d2["counts"]["five_card_result"] == 1
        assert d2["counts"]["five_card_continue"] == 1
        assert d2["counts"]["card_6"] == 2
        assert d2["checkpoint_bridge"]["stage_1_five_card"]["round_2_continuation_from_five_card_result"] == 100.0

        # Day 3 (paid-only stop): 0.0%.
        d3 = by_day[day_paid_only_stop.isoformat()]
        assert d3["checkpoint_bridge"]["stage_1_five_card"]["round_2_continuation_from_five_card_result"] == 0.0

        # Day 4 (paid-only continuation): 100.0%.
        d4 = by_day[day_paid_only_go.isoformat()]
        assert d4["checkpoint_bridge"]["stage_1_five_card"]["round_2_continuation_from_five_card_result"] == 100.0

        # Overall 4-day summary: 2 continuations / 4 five_card_results = 50.0%.
        assert body["summary_totals"]["five_card_result"] == 4
        assert body["summary_totals"]["five_card_continue"] == 2
        assert body["summary_totals"]["card_6"] == 4
        assert body["summary_totals"]["results_card_share"] is None
        assert body["checkpoint_bridge"]["stage_1_five_card"]["round_2_continuation_from_five_card_result"] == 50.0
        assert body["checkpoint_bridge"]["stage_2_fifteen_card"]["results_total_share_rate"] is None
