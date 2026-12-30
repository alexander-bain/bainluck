"""#11996 (Ruling 552) — scoped ``ADMIN_READONLY_TOKEN`` authorization and route pin."""

from __future__ import annotations

import ast
import inspect
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from app.main import app
from app.routes import admin_utils
from app.services import get_db


# Assembled from parts so gitleaks does not score a fake test token on entropy.
ADMIN_KEY = "-".join(["admin", "key", "for", "11996", "tests"])
READONLY_KEY = "-".join(["readonly", "token", "for", "fable", "ruling", "552", "11996"])
assert len(READONLY_KEY) >= admin_utils.READONLY_TOKEN_MIN_LENGTH

ALEX_UID = "firebase-casey-11996"
ALEX_EMAIL = "owner@example.com"
ALEX_USER_ID = 364


#: Exact set of routes opted into ``allow_readonly=True`` for #11996 (Ruling 552).
#: Adding or removing any ``allow_readonly=True`` route without updating this
#: pinned set fails ``test_pinned_readonly_routes_match_app_routes``.
PINNED_READONLY_ROUTES: frozenset[tuple[str, str]] = frozenset(
    {
        ("GET", "/api/admin/analytics/acquisition"),
        ("GET", "/api/admin/analytics/daily-funnel"),
        ("GET", "/api/admin/analytics/discover"),
        ("GET", "/api/admin/analytics/funnel"),
        ("GET", "/api/admin/analytics/overview"),
        ("GET", "/api/admin/analytics/pages"),
        ("GET", "/api/admin/analytics/realtime"),
        ("GET", "/api/admin/analytics/retention"),
        ("GET", "/api/admin/board-sentinel/last"),
        ("GET", "/api/admin/bug-reports/{report_id}"),
        ("GET", "/api/admin/calibration-sentinel/last"),
        ("GET", "/api/admin/celery/task-metrics/{task_name}"),
        ("GET", "/api/admin/cohort-market-type"),
        ("GET", "/api/admin/dashboard"),
        ("GET", "/api/admin/data-quality"),
        ("GET", "/api/admin/flow-sentinel/last"),
        ("GET", "/api/admin/grid-sentinel/last"),
        ("GET", "/api/admin/horizon-sentinel/last"),
        ("GET", "/api/admin/ops-snapshot"),
        ("GET", "/api/admin/prediction-markets/link-rate/cached"),
        ("GET", "/api/admin/prediction-markets/matured-linkage/cached"),
        ("GET", "/api/admin/prediction-markets/tier1-compliance"),
        ("GET", "/api/admin/prediction-markets/tier1-gaps"),
        ("GET", "/api/admin/ranking-judgments/coverage"),
        ("GET", "/api/admin/ranking-judgments/machinery-proposals"),
        ("GET", "/api/admin/ranking-judgments/summary"),
        ("GET", "/api/admin/ranking/all-grades"),
        ("GET", "/api/admin/ranking/evals/manifests"),
        ("GET", "/api/admin/ranking/evals/manifests/{trial_key}"),
        ("GET", "/api/admin/ranking/evals/manifests/{trial_key}/benchmark"),
        ("GET", "/api/admin/ranking/grades"),
        ("GET", "/api/admin/ranking/grading-sheet"),
        ("GET", "/api/admin/funnel-summary"),
        ("GET", "/api/admin/ranking/grouping-deck"),
        ("GET", "/api/admin/ranking/grouping-kind-proposals"),
        ("GET", "/api/admin/ranking/label/comparisons-export"),
        ("GET", "/api/admin/ranking/label/answers-export"),
        ("GET", "/api/admin/ranking/label/flagged"),
        ("GET", "/api/guess/admin/why-not-card"),
        ("GET", "/api/admin/ranking/scout-deck"),
        ("GET", "/api/admin/ranking/scout-deck/sealed-key"),
        ("GET", "/api/admin/ranking/size-report"),
        ("GET", "/api/admin/ranking/slates"),
        ("GET", "/api/admin/ranking/slates/{ref}"),
        ("GET", "/api/admin/schedule-sentinel/last"),
        ("GET", "/api/admin/schedule/accuracy"),
        ("GET", "/api/admin/schedule/accuracy/cached"),
        ("GET", "/api/admin/settled-concept-sentinel/last"),
        ("GET", "/api/admin/source-health"),
        ("GET", "/api/admin/source-health/futures-price-freshness"),
        ("GET", "/api/admin/taxonomy/dashboard"),
        ("GET", "/api/admin/team-clusters/pending"),
        ("GET", "/api/containers/preview/machinery"),
        ("GET", "/api/guess/admin/quality"),
        ("GET", "/api/guess/admin/return-counts"),
        ("GET", "/api/guess/showdown/admin/finished-rounds"),
        ("GET", "/api/telemetry/anonymous-counts/summary"),
    }
)


#: Mutating routes (method, path, json body) that must ALWAYS reject ``ADMIN_READONLY_TOKEN`` 403.
MUTATING_ROUTES: tuple[tuple[str, str, dict | None], ...] = (
    ("POST", "/api/admin/ranking/slates/capture", None),
    ("POST", "/api/admin/data-quality/check", None),
    ("POST", "/api/admin/prediction-markets/match", None),
    (
        "POST",
        "/api/admin/ranking/label/answers",
        {
            "batch_id": "news_top",
            "grader": "fable",
            "expert": False,
            "position": 1,
            "item_key": "k1",
            "answer": "keep",
        },
    ),
    ("PATCH", "/api/admin/bug-reports/1?status=resolved", None),
    ("POST", "/api/admin/teams/merge?source_id=1&target_id=2", None),
    (
        "POST",
        "/api/admin/ranking/evals/manifests",
        {
            "trial_key": "harbor-readonly-reject",
            "batch_id": "harbor-wave-1",
            "snapshot_id": "snap-1",
            "item_count": 1,
            "public_metadata": {"wave": 1},
            "sealed_payload": {"items": {"k1": {"item_key": "k1", "arm": "a"}}},
        },
    ),
)


#: Non-opted-in admin GET routes (secrets/config/PII/recompute-on-cold) that must stay off.
OFF_BY_DEFAULT_GET_ROUTES: tuple[str, ...] = (
    "/api/admin/whoami",
    "/api/admin/discover-config",
    "/api/admin/feed-config",
    "/api/admin/audit/all",
    "/api/admin/prediction-markets/link-rate",
    "/api/admin/prediction-markets/matured-linkage",
    "/api/admin/ranking/label/batches",
    "/api/admin/ranking/label/batch/news_top",
    "/api/admin/ranking/label/summary?batch_id=news_top",
    "/api/admin/ranking-judgments",
    "/api/admin/search-log/recent",
    "/api/notifications/admin/tokens",
    "/api/admin/bug-reports",
)


def _request(token: str | None = None, *, method: str = "GET", path: str = "/api/admin/dashboard"):
    headers = {"authorization": f"Bearer {token}"} if token is not None else {}
    return SimpleNamespace(
        headers=headers,
        method=method,
        url=SimpleNamespace(path=path, query=""),
        state=SimpleNamespace(),
    )


def _endpoint_opts_into_readonly(endpoint) -> bool:
    """Return True iff the endpoint source explicitly passes ``allow_readonly=True``."""
    try:
        src = inspect.getsource(endpoint)
    except (OSError, TypeError):
        return False
    tree = ast.parse(src)
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            for kw in node.keywords:
                if (
                    kw.arg == "allow_readonly"
                    and isinstance(kw.value, ast.Constant)
                    and kw.value.value is True
                ):
                    return True
    return False


class _FakeResult:
    def __init__(self, scalar_val=None, rows=None):
        self._scalar = scalar_val
        self._rows = rows or []

    def scalar_one_or_none(self):
        return self._scalar

    def scalar(self):
        return self._scalar

    def all(self):
        return list(self._rows)

    def scalars(self):
        rows = self._rows
        return SimpleNamespace(all=lambda: list(rows))

    def mappings(self):
        return iter(self._rows)


class _FakeAsyncDB:
    async def execute(self, stmt, *args, **kwargs):
        return _FakeResult(scalar_val=0, rows=[])

    async def scalars(self, stmt, *args, **kwargs):
        return _FakeResult(scalar_val=0, rows=[]).scalars()


@pytest.fixture(autouse=True)
def _readonly_env(monkeypatch):
    monkeypatch.setenv("ADMIN_TOKEN", ADMIN_KEY)
    monkeypatch.setenv("ADMIN_READONLY_TOKEN", READONLY_KEY)
    monkeypatch.delenv("ADMIN_USER_IDS", raising=False)
    monkeypatch.delenv("ADMIN_USER_EMAILS", raising=False)


def test_pinned_readonly_routes_match_app_routes():
    discovered: set[tuple[str, str]] = set()
    for route in app.routes:
        if not isinstance(route, APIRoute):
            continue
        if _endpoint_opts_into_readonly(route.endpoint):
            methods = sorted(m for m in (route.methods or set()) if m not in ("HEAD", "OPTIONS"))
            assert methods == ["GET"], (
                f"Only GET routes may set allow_readonly=True, found {methods} on {route.path}"
            )
            discovered.add(("GET", route.path))
    assert discovered == PINNED_READONLY_ROUTES


def test_readonly_key_off_when_unset_empty_or_too_short(monkeypatch):
    short_key = "r" * (admin_utils.READONLY_TOKEN_MIN_LENGTH - 1)
    assert len(short_key) == 31

    # Unset
    monkeypatch.delenv("ADMIN_READONLY_TOKEN", raising=False)
    with pytest.raises(HTTPException) as exc:
        admin_utils._check_admin_secret(
            request=_request(READONLY_KEY, method="GET"), allow_readonly=True
        )
    assert exc.value.status_code == 403

    # Empty or whitespace
    for configured in ("", "   ", "\t\n"):
        monkeypatch.setenv("ADMIN_READONLY_TOKEN", configured)
        for presented in ("", "   ", READONLY_KEY):
            with pytest.raises(HTTPException) as exc:
                admin_utils._check_admin_secret(
                    request=_request(presented, method="GET"), allow_readonly=True
                )
            assert exc.value.status_code == 403

    # Shorter than 32 characters (even when presented verbatim or padded)
    monkeypatch.setenv("ADMIN_READONLY_TOKEN", short_key)
    for presented in (short_key, "   " + short_key + "   ", ""):
        with pytest.raises(HTTPException) as exc:
            admin_utils._check_admin_secret(
                request=_request(presented, method="GET"), allow_readonly=True
            )
        assert exc.value.status_code == 403

    # Valid token configured, but caller sends empty bearer
    monkeypatch.setenv("ADMIN_READONLY_TOKEN", READONLY_KEY)
    with pytest.raises(HTTPException) as exc:
        admin_utils._check_admin_secret(
            request=_request("", method="GET"), allow_readonly=True
        )
    assert exc.value.status_code == 403


@pytest.mark.parametrize("method,path", sorted(PINNED_READONLY_ROUTES))
def test_readonly_key_allowed_on_each_pinned_get_and_rejected_if_mutating(method, path):
    get_req = _request(READONLY_KEY, method=method, path=path)
    assert admin_utils._check_admin_secret(request=get_req, allow_readonly=True) is True

    head_req = _request(READONLY_KEY, method="HEAD", path=path)
    assert admin_utils._check_admin_secret(request=head_req, allow_readonly=True) is True

    # Even if a route passes allow_readonly=True, any write method is refused 403.
    for write_method in ("POST", "PUT", "PATCH", "DELETE"):
        with pytest.raises(HTTPException) as exc:
            admin_utils._check_admin_secret(
                request=_request(READONLY_KEY, method=write_method, path=path),
                allow_readonly=True,
            )
        assert exc.value.status_code == 403


@pytest.mark.parametrize("path", OFF_BY_DEFAULT_GET_ROUTES)
def test_readonly_key_rejected_on_non_opted_in_gets_http(path):
    async def _override_db():
        yield _FakeAsyncDB()

    prior = dict(app.dependency_overrides)
    app.dependency_overrides[get_db] = _override_db
    try:
        client = TestClient(app)
        res = client.get(path, headers={"Authorization": f"Bearer {READONLY_KEY}"})
        assert res.status_code == 403, f"Expected 403 on {path}, got {res.status_code}"
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(prior)


@pytest.mark.parametrize("method,path,payload", MUTATING_ROUTES)
def test_readonly_key_rejected_on_mutating_routes_http(method, path, payload):
    async def _override_db():
        yield _FakeAsyncDB()

    prior = dict(app.dependency_overrides)
    app.dependency_overrides[get_db] = _override_db
    try:
        client = TestClient(app)
        kwargs = {"json": payload} if payload is not None else {}
        res = client.request(
            method,
            path,
            headers={"Authorization": f"Bearer {READONLY_KEY}"},
            **kwargs,
        )
        assert res.status_code == 403, f"Expected 403 on {method} {path}, got {res.status_code}"
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(prior)


@pytest.mark.parametrize(
    "path",
    [
        "/api/admin/ranking/slates",
        "/api/admin/funnel-summary",
        "/api/admin/ranking/grades",
        "/api/admin/ranking/grouping-deck",
        "/api/admin/ranking-judgments/summary",
        "/api/admin/team-clusters/pending",
        "/api/containers/preview/machinery",
        "/api/telemetry/anonymous-counts/summary",
    ],
)
def test_readonly_key_succeeds_end_to_end_on_pinned_http_reads(path):
    async def _override_db():
        yield _FakeAsyncDB()

    prior = dict(app.dependency_overrides)
    app.dependency_overrides[get_db] = _override_db
    try:
        client = TestClient(app)
        res = client.get(path, headers={"Authorization": f"Bearer {READONLY_KEY}"})
        assert res.status_code == 200, f"{path} returned {res.status_code}: {res.text}"
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(prior)


@pytest.mark.asyncio
async def test_readonly_token_short_circuits_account_resolution():
    req = _request(READONLY_KEY, method="GET", path="/api/admin/dashboard")
    stamped = await admin_utils._stamp_account_admin(req, db=None)
    assert stamped is None
    assert admin_utils.account_admin_email(req) is None


@pytest.mark.parametrize(
    "method,path",
    sorted(PINNED_READONLY_ROUTES) + [(m, p) for m, p, _ in MUTATING_ROUTES],
)
@pytest.mark.asyncio
async def test_admin_token_and_account_levels_unchanged(monkeypatch, method, path):
    allow_ro = (method, path) in PINNED_READONLY_ROUTES

    # 1. Real ADMIN_TOKEN behaves identically (allowed on all admin routes)
    req_token = _request(ADMIN_KEY, method=method, path=path)
    assert admin_utils._check_admin_secret(request=req_token, allow_readonly=allow_ro) is True

    # 2. Signed-in allowlisted account admin (364) behaves identically
    monkeypatch.setattr(
        "app.services.firebase_auth.verify_id_token",
        lambda _t: {"uid": ALEX_UID, "email": ALEX_EMAIL},
    )
    req_admin = _request("firebase-id-casey", method=method, path=path)
    admin_db = SimpleNamespace(
        execute=lambda _stmt: __import__("asyncio").sleep(
            0, result=_FakeResult(scalar_val=SimpleNamespace(id=ALEX_USER_ID, email=ALEX_EMAIL, deletion_retry_at=None))
        )
    )
    req_reader = _request("firebase-id-reader", method=method, path=path)
    reader_db = SimpleNamespace(
        execute=lambda _stmt: __import__("asyncio").sleep(
            0, result=_FakeResult(scalar_val=SimpleNamespace(id=999999, email="reader@example.com", deletion_retry_at=None))
        )
    )
    if "/admin" in path:
        assert await admin_utils._stamp_account_admin(req_admin, db=admin_db) == ALEX_EMAIL
        assert admin_utils._check_admin_secret(request=req_admin, allow_readonly=allow_ro) is True

        # 3. Signed-in regular reader (non-allowlisted) is still rejected 403
        assert await admin_utils._stamp_account_admin(req_reader, db=reader_db) is None
        with pytest.raises(HTTPException) as exc:
            admin_utils._check_admin_secret(request=req_reader, allow_readonly=allow_ro)
        assert exc.value.status_code == 403
    elif path == "/api/containers/preview/machinery":
        # Mixed/preview route calls _check_admin_auth directly instead of _stamp_account_admin
        assert await admin_utils._check_admin_auth(None, req_admin, admin_db, allow_readonly=allow_ro) is True
        assert await admin_utils._check_admin_auth(None, req_reader, reader_db, allow_readonly=allow_ro) is False


def test_readonly_key_writes_readonly_audit_line(monkeypatch):
    """Fable review item 2: accepting ADMIN_READONLY_TOKEN must call audit_admin_call(kind='readonly')."""
    audit_calls: list[tuple[object, str]] = []
    real_audit = admin_utils.audit_admin_call

    def _spy_audit(req, *, kind: str, sql: str | None = None):
        audit_calls.append((req, kind))
        return real_audit(req, kind=kind, sql=sql)

    monkeypatch.setattr(admin_utils, "audit_admin_call", _spy_audit)
    req = _request(READONLY_KEY, method="GET", path="/api/admin/dashboard")
    assert admin_utils._check_admin_secret(request=req, allow_readonly=True) is True
    assert audit_calls == [(req, "readonly")]


def test_planted_fault_removing_method_check_is_caught():
    """Carry #5 planted fault: removing the GET/HEAD check must turn the suite red."""
    # Verify real implementation refuses POST even with allow_readonly=True
    post_req = _request(READONLY_KEY, method="POST", path="/api/admin/dashboard")
    with pytest.raises(HTTPException) as exc:
        admin_utils._check_admin_secret(request=post_req, allow_readonly=True)
    assert exc.value.status_code == 403

    # Verify _check_admin_secret source contains the explicit method guard
    src = inspect.getsource(admin_utils._check_admin_secret)
    assert 'method in ("GET", "HEAD")' in src or "method in ('GET', 'HEAD')" in src

    # Planted fault: simulate omitting the GET/HEAD method guard and prove it fails the check
    faulty_src = src.replace('method in ("GET", "HEAD")\n            and ', "")
    assert faulty_src != src
    ns: dict = {}
    exec(compile(faulty_src, "<planted-fault>", "exec"), admin_utils.__dict__.copy(), ns)
    faulty_check = ns["_check_admin_secret"]
    # Under the fault, POST wrongly returns True instead of raising 403.
    with pytest.raises(AssertionError):
        try:
            faulty_check(request=post_req, allow_readonly=True)
            raise AssertionError("Planted fault allowed POST with ADMIN_READONLY_TOKEN")
        except HTTPException:
            pass


def test_readonly_key_opens_celery_task_metrics_and_refuses_celery_write(monkeypatch):
    """573: A (#14183) — read-only key reads a task's stored result; writes remain 403."""
    sample = {
        "task": "recategorize_other",
        "terminal": "complete",
        "duration_s": 12.5,
        "verdict": {"terminal": "complete"},
    }
    monkeypatch.setattr("app.tasks.redis_state.get_task_metrics", lambda name: sample)

    client = TestClient(app)
    ok_res = client.get(
        "/api/admin/celery/task-metrics/recategorize_other",
        headers={"Authorization": f"Bearer {READONLY_KEY}"},
    )
    assert ok_res.status_code == 200
    assert ok_res.json() == sample

    write_res = client.post(
        "/api/admin/celery-purge-background",
        headers={"Authorization": f"Bearer {READONLY_KEY}"},
    )
    assert write_res.status_code == 403
