from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from app.routes import admin_engagement


class _Result:
    def __init__(self, row=None, rowcount=None, scalar=None):
        self._row = row
        self.rowcount = rowcount
        self._scalar = scalar

    def first(self):
        return self._row

    def scalar_one_or_none(self):
        return self._scalar


class _ScalarsResult:
    def __init__(self, rows):
        self._rows = rows

    def scalars(self):
        return self

    def all(self):
        return self._rows


class _Session:
    def __init__(self, *results):
        self.results = list(results)
        self.executed = []
        self.commit_count = 0

    async def execute(self, statement):
        self.executed.append(statement)
        return self.results.pop(0)

    async def commit(self):
        self.commit_count += 1


@pytest.fixture(autouse=True)
def allow_admin_auth(monkeypatch):
    async def check_admin_auth(secret, request, db, allow_readonly=False):
        return True

    monkeypatch.setattr(admin_engagement, "_check_admin_auth", check_admin_auth)


@pytest.fixture
def sent_tasks(monkeypatch):
    calls = []

    def send_task(name, args=None, kwargs=None):
        calls.append({"name": name, "args": args, "kwargs": kwargs})
        return SimpleNamespace(id="task-123")

    from app.tasks import celery_app

    monkeypatch.setattr(celery_app, "send_task", send_task)
    return calls


async def _update_report(db, report_id=123, **overrides):
    params = {
        "report_id": report_id,
        "request": SimpleNamespace(),
        "secret": None,
        "status": None,
        "category": None,
        "admin_notes": None,
        "resolution_summary": None,
        "backlog_ref": None,
        "user_email": None,
        "db": db,
    }
    params.update(overrides)
    return await admin_engagement.update_bug_report(**params)


async def _list_reports(db, **overrides):
    params = {
        "request": SimpleNamespace(),
        "secret": None,
        "status": None,
        "limit": 50,
        "db": db,
    }
    params.update(overrides)
    return await admin_engagement.list_bug_reports(**params)


def test_suggest_bug_report_category_returns_decisive_deterministic_category():
    category = admin_engagement._suggest_bug_report_category(
        "The Celtics game probability is stale and the wrong score is showing.",
        {"page": "event_detail"},
    )

    assert category == "data_quality"


def test_suggest_bug_report_category_returns_none_for_unknown_metadata():
    category = admin_engagement._suggest_bug_report_category(
        "Something feels off.",
        {"page": "discover"},
    )

    assert category is None


@pytest.mark.asyncio
async def test_list_bug_reports_backfills_missing_decisive_category():
    report = SimpleNamespace(
        id=42,
        user_id=7,
        session_id="session-1",
        description="The chart text is cut off and overlaps the card.",
        screenshot_base64=None,
        app_state={"page": "discover"},
        status="new",
        category=None,
        admin_notes=None,
        backlog_ref=None,
        resolution_summary=None,
        user_email=None,
        notification_sent_at=None,
        created_at=datetime(2026, 5, 18, tzinfo=timezone.utc),
    )
    db = _Session(_ScalarsResult([report]), _Result(rowcount=1))

    response = await _list_reports(db)

    assert response["reports"][0]["category"] == "ui"
    assert report.category == "ui"
    assert db.commit_count == 1
    assert len(db.executed) == 2


@pytest.mark.asyncio
async def test_list_bug_reports_leaves_unknown_category_unset():
    report = SimpleNamespace(
        id=43,
        user_id=None,
        session_id="session-2",
        description="This felt weird.",
        screenshot_base64="abc123",
        app_state={"page": "discover"},
        status="new",
        category=None,
        admin_notes=None,
        backlog_ref=None,
        resolution_summary=None,
        user_email=None,
        notification_sent_at=None,
        created_at=None,
    )
    db = _Session(_ScalarsResult([report]))

    response = await _list_reports(db)

    assert response["reports"][0]["category"] is None
    assert report.category is None
    assert db.commit_count == 0
    assert len(db.executed) == 1


@pytest.mark.asyncio
async def test_update_bug_report_enqueues_fixed_email_on_fixed_transition(sent_tasks):
    db = _Session(
        _Result(
            SimpleNamespace(
                status="in_progress",
                resolution_summary=None,
                notification_sent_at=None,
            )
        ),
        _Result(rowcount=1),
    )

    response = await _update_report(
        db,
        report_id=123,
        status="fixed",
        resolution_summary="Fixed the blank Discover card.",
    )

    assert response == {"status": "ok"}
    assert db.commit_count == 1
    assert sent_tasks == [
        {
            "name": "app.tasks.send_bug_fixed_email",
            "args": [123],
            "kwargs": None,
        }
    ]


@pytest.mark.asyncio
async def test_update_bug_report_enqueues_actioned_email_with_existing_summary(sent_tasks):
    db = _Session(
        _Result(
            SimpleNamespace(
                status="reviewed",
                resolution_summary="Shipped the missing fallback image.",
                notification_sent_at=None,
            )
        ),
        _Result(rowcount=1),
    )

    await _update_report(
        db,
        report_id=456,
        status="actioned",
    )

    assert sent_tasks == [
        {
            "name": "app.tasks.send_bug_fixed_email",
            "args": [456],
            "kwargs": None,
        }
    ]


@pytest.mark.asyncio
async def test_update_bug_report_does_not_enqueue_without_non_empty_summary(sent_tasks):
    db = _Session(
        _Result(
            SimpleNamespace(
                status="in_progress",
                resolution_summary="Previously useful summary",
                notification_sent_at=None,
            )
        ),
        _Result(rowcount=1),
    )

    await _update_report(
        db,
        report_id=789,
        status="fixed",
        resolution_summary="   ",
    )

    assert sent_tasks == []


@pytest.mark.asyncio
async def test_update_bug_report_does_not_double_enqueue_for_already_fixed(sent_tasks):
    db = _Session(
        _Result(
            SimpleNamespace(
                status="fixed",
                resolution_summary="Fixed already.",
                notification_sent_at=None,
            )
        ),
        _Result(rowcount=1),
    )

    await _update_report(
        db,
        report_id=321,
        status="actioned",
        resolution_summary="Marked actioned after the fix.",
    )

    assert sent_tasks == []


@pytest.mark.asyncio
async def test_update_bug_report_does_not_enqueue_when_already_notified(sent_tasks):
    db = _Session(
        _Result(
            SimpleNamespace(
                status="in_progress",
                resolution_summary=None,
                notification_sent_at=datetime.now(timezone.utc),
            )
        ),
        _Result(rowcount=1),
    )

    await _update_report(
        db,
        report_id=654,
        status="fixed",
        resolution_summary="Fixed the issue.",
    )

    assert sent_tasks == []


@pytest.mark.asyncio
async def test_update_bug_report_enqueues_when_summary_added_after_fixed(sent_tasks):
    db = _Session(
        _Result(
            SimpleNamespace(
                status="fixed",
                resolution_summary=None,
                notification_sent_at=None,
            )
        ),
        _Result(rowcount=1),
    )

    await _update_report(
        db,
        report_id=777,
        resolution_summary="Fixed the two-step PATCH gap.",
    )

    assert sent_tasks == [
        {
            "name": "app.tasks.send_bug_fixed_email",
            "args": [777],
            "kwargs": None,
        }
    ]


@pytest.mark.asyncio
async def test_get_bug_report_reads_single_report_with_zero_writes_820a():
    import base64
    from fastapi import HTTPException
    from app.services import get_db

    # Confirm the route depends on read-only `get_db`, never `get_db_rw`.
    route = next(
        r
        for r in admin_engagement.router.routes
        if getattr(r, "path", None) == "/bug-reports/{report_id}"
        and "GET" in getattr(r, "methods", set())
    )
    dep_calls = {dep.call for dep in route.dependant.dependencies}
    assert get_db in dep_calls

    png_b64 = base64.b64encode(b"\x89PNG\r\n\x1a\nfake-shot").decode("ascii")
    report = SimpleNamespace(
        id=339,
        user_id=99,
        user_email="private@example.com",
        session_id="session-secret",
        description="The chart text is clipped beside the number.",
        screenshot_base64=png_b64,
        app_state={"screen": "EventDetail", "event_id": 123},
        status="new",
        category=None,
        admin_notes="internal note",
        backlog_ref=None,
        resolution_summary=None,
        notification_sent_at=None,
        created_at=datetime(2026, 12, 15, 17, 50, tzinfo=timezone.utc),
    )
    db = _Session(_Result(scalar=report))

    payload = await admin_engagement.get_bug_report(
        report_id=339,
        request=SimpleNamespace(),
        secret=None,
        db=db,
    )

    # One SELECT only, zero UPDATE/commit, category remains None, no viewed mark/counter.
    assert len(db.executed) == 1
    assert db.commit_count == 0
    assert report.category is None
    assert payload == {
        "id": 339,
        "description": "The chart text is clipped beside the number.",
        "app_state": {"screen": "EventDetail", "event_id": 123},
        "status": "new",
        "category": None,
        "has_screenshot": True,
        "screenshot_base64": png_b64,
        "screenshot_media_type": "image/png",
        "created_at": "2026-12-15T17:50:00+00:00",
    }
    assert "user_email" not in payload
    assert "user_id" not in payload
    assert "session_id" not in payload
    assert "admin_notes" not in payload

    missing_db = _Session(_Result(scalar=None))
    with pytest.raises(HTTPException) as exc:
        await admin_engagement.get_bug_report(
            report_id=999999,
            request=SimpleNamespace(),
            secret=None,
            db=missing_db,
        )
    assert exc.value.status_code == 404
    assert missing_db.commit_count == 0
