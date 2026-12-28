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
        "card_5": 1,
        "card_10": 1,
        "card_15_finish": 1,
        "board_posted": 1,
        "share": 1,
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
        "landing=1 card_1_tap=0 card_1=0 card_2=0 card_5=0 card_10=0 card_15_finish=0 board_posted=0 share=0"
    )
    assert " step=card_1_tap landing=2 card_1_tap=1 card_1=0 card_2=0 " in lines[3]
    assert lines[4] == (
        "daily_funnel_count day_pt=2025-06-15 utm_source=meta utm_medium=paid_social "
        "utm_campaign=made_up utm_content=ad_a device=mobile step=card_1 "
        "landing=2 card_1_tap=1 card_1=1 card_2=0 card_5=0 card_10=0 card_15_finish=0 board_posted=0 share=0"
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
        "landing": 7, "card_1_tap": 1, "card_1": 3, "card_2": 0, "card_5": 2, "card_10": 1, "card_15_finish": 1, "board_posted": 0, "share": 0,
    }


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
            "card_5",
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
        assert all(v == 0 for v in body["summary_totals"].values())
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
    }

    # Zero denominators are skipped without dividing by zero.
    empty = guess_funnel.compute_per_card_dropoff(
        {"card_1": 0, "card_2": 0, "card_5": 0, "card_10": 0, "card_15_finish": 0, "share": 0}
    )
    assert empty["biggest_drop"] is None
    assert all(t["retain_pct"] is None and t["drop_pct"] is None for t in empty["transitions"])
